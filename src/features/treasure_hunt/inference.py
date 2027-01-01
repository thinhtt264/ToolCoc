"""Weighted, non-overlapping placements for variable Treasure Hunt inventories."""

from concurrent.futures import CancelledError
from functools import lru_cache
from math import prod
from threading import Event

import numpy as np

from .model import Board, Evidence, Sample, thumbnail
from .solver import Result
from .yellow import similarity


def hypotheses(
    mask: bytes, library: list[Sample], evidence: dict[str, Evidence] | None = None
) -> list[tuple[int, int, Sample | None, float]]:
    # Aspect ratio is only a prior. Preserve alternatives even after a visual match.
    y, x = np.nonzero(np.unpackbits(np.frombuffer(mask, np.uint8)).reshape(32, 32))
    a, b = sorted((int(np.ptp(x)) + 1, int(np.ptp(y)) + 1))
    if b / a >= 2.15:
        options = [(1, 3, 0.56), (1, 2, 0.24), (1, 4, 0.20)]
    elif b / a >= 1.65:
        options = [(1, 2, 0.58), (1, 3, 0.32), (2, 3, 0.10)]
    elif b / a >= 1.25:
        options = [(2, 3, 0.50), (1, 2, 0.30), (2, 2, 0.20)]
    else:
        options = [(2, 2, 0.70), (2, 3, 0.20), (3, 3, 0.10)]
    matches = sorted(((similarity(mask, s.mask), s) for s in library), key=lambda pair: -pair[0])
    close = [(score, s) for score, s in matches if score >= 0.75 and score >= matches[0][0] - 0.09]
    # Nearby observations of the same shape support one another across pixel drift.
    shapes: dict[tuple[int, ...], list[tuple[float, Sample]]] = {}
    confirmed = False
    for score, sample in close:
        feedback = (evidence or {}).get(sample.key, Evidence())
        trust = feedback.confidence
        confirmed |= not feedback.provisional or (feedback.count >= 5 and trust >= 0.45)
        shape = canonical(sample)
        shapes.setdefault(shape, []).append((score * trust, sample))
    candidates = []
    for group in shapes.values():
        group.sort(key=lambda item: (-item[0], -len(item[1].fragments)))
        support = min(2.0, 1 + np.log1p(len(group) - 1) / 3)
        for score, sample in group[:4]:
            candidates.append((float(score * support / min(len(group), 4)), sample))
    candidates.sort(key=lambda item: -item[0])
    candidates = candidates[:12]
    total = sum(score for score, _ in candidates)
    learned = min(0.97 if confirmed else 0.5, total / (total + 0.055))
    result: list[tuple[int, int, Sample | None, float]] = [
        (w, h, None, prior * (1 - learned)) for w, h, prior in options
    ]
    result.extend((s.width, s.height, s, learned * score / total) for score, s in candidates)
    return result


def rotate(coords: tuple[tuple[int, int], ...], w: int) -> tuple[tuple[int, int], ...]:
    return tuple(sorted((w - 1 - x, y) for y, x in coords))


def canonical(sample: Sample) -> tuple[int, ...]:
    w, h = sample.width, sample.height
    coords = tuple(divmod(i, w) for i in sample.footprint)
    variants = []
    for _ in range(4):
        variants.append(tuple(y * 7 + x for y, x in coords))
        coords = rotate(coords, w)
        w, h = h, w
    return min(variants)


@lru_cache(maxsize=512)
def footprints(w: int, h: int, coords: tuple[tuple[int, int], ...]) -> list[tuple[int, int, int]]:
    bits = sum(1 << (7 * y + x) for y, x in coords)
    return [(bits << (7 * r + c), r, c) for r in range(8 - h) for c in range(8 - w)]


def placements(
    mask: bytes,
    library: list[Sample],
    blocked: int,
    patches: dict[int, np.ndarray],
    *,
    evidence: dict[str, Evidence] | None = None,
    contributions: dict[str, dict[int, float]] | None = None,
    detail: list[object] | None = None,
) -> dict[int, float]:
    weights: dict[int, float] = {}
    for w, h, sample, prior in hypotheses(mask, library, evidence):
        coords = tuple(divmod(i, w) for i in (sample.footprint if sample else range(w * h)))
        pieces = {}
        if sample and patches:
            pieces = {
                divmod(int(k), w): np.frombuffer(bytes.fromhex(v), np.uint8)
                .reshape(12, 12, 3)
                .astype(np.int16)
                for k, v in sample.fragments.items()
            }
        valid: list[tuple[int, int, int, dict[tuple[int, int], np.ndarray]]] = []
        seen = set()
        for _ in range(4):
            if pieces or coords not in seen:
                valid.extend(
                    (bits, r, c, pieces)
                    for bits, r, c in footprints(w, h, coords)
                    if not bits & blocked
                )
            seen.add(coords)
            coords = rotate(coords, w)
            pieces = {(w - 1 - x, y): np.rot90(img) for (y, x), img in pieces.items()}
            w, h = h, w
        if detail is not None:
            detail.append(
                {
                    "shape": [w, h],
                    "weight": round(prior, 4),
                    "sample": sample.key[:16] if sample else None,
                    "placements": len(valid),
                }
            )
        source = (
            contributions.setdefault(sample.key, {})
            if contributions is not None and sample
            else None
        )
        for bits, r, c, parts in valid:
            value = prior / len(valid)
            for index, patch in patches.items():
                row, col = divmod(index, 7)
                match = parts.get((row - r, col - c))
                if match is not None:
                    error = float(np.mean(np.abs(patch - match)))
                    # A close fragment is evidence, never a hard constraint.
                    value *= 30 if error < 12 else 4 if error < 24 else 0.15
            if source is not None:
                source[bits] = source.get(bits, 0.0) + value
            weights[bits] = weights.get(bits, 0.0) + value
    return weights


def estimate(
    board: Board,
    library: list[Sample],
    cancel: Event,
    *,
    stats: dict[str, object] | None = None,
    evidence: dict[str, Evidence] | None = None,
    forecasts: dict[str, tuple[float, ...]] | None = None,
) -> Result:
    blocked = sum(1 << i for i, c in enumerate(board.cells) if c in ("blocked", "empty"))
    required = sum(1 << i for i, c in enumerate(board.cells) if c == "hit" or i in board.aims)
    patches = {
        i: np.frombuffer(thumbnail(ppm), np.uint8).reshape(12, 12, 3).astype(np.int16)
        for i, ppm in board.patches
    }
    groups = []
    sources: list[dict[str, dict[int, float]]] = []
    options: list[list[object]] = []
    for slot in board.shadows:
        if cancel.is_set():
            raise CancelledError
        options.append([])
        sources.append({})
        groups.append(
            placements(
                slot.mask,
                library,
                blocked,
                patches,
                evidence=evidence,
                contributions=sources[-1] if forecasts is not None else None,
                detail=options[-1] if stats is not None else None,
            )
        )
    if stats is not None:
        stats.update(
            hypotheses=options, choices=list(map(len, groups)), valid=0, reason="no_placements"
        )
    conflict = Result(0, (0,) * 49)
    if not groups or not all(groups):
        return conflict
    # Enumerate small products. For larger ones draw reproducible samples with
    # a bias towards known hits, then undo that bias by importance weighting.
    combinations = prod(map(len, groups))
    size = min(combinations, 131072)
    if stats is not None:
        stats.update(
            combinations=combinations,
            method="enumerate" if size == combinations else "sample",
            draws=size,
            reason="overlap",
        )
    rng = np.random.default_rng(0)
    active = np.arange(size)
    occupied = np.zeros(size, dtype=np.uint64)
    weights = np.ones(size)
    stride = 1
    choices: list[np.ndarray] = []
    for group in groups:
        if cancel.is_set():
            raise CancelledError
        masks = np.array(list(group), dtype=np.uint64)
        prior = np.array(list(group.values()), dtype=float)
        if combinations == size:
            indices = active // stride % len(masks)
            stride *= len(masks)
            weights *= prior[indices]
        else:
            bias = np.array([4.0 ** (m & required).bit_count() for m in group])
            proposal = prior * bias
            indices = rng.choice(len(masks), size=len(active), p=proposal / proposal.sum())
            weights /= bias[indices]
        chosen = masks[indices]
        ok = (occupied & chosen) == 0
        if not ok.any():
            return conflict
        if forecasts is not None:
            choices.append(indices[ok])
            for i in range(len(choices) - 1):
                choices[i] = choices[i][ok]
        active = active[ok]
        weights = weights[ok]
        occupied = (occupied | chosen)[ok]
    valid = occupied & required == required
    if stats is not None:
        stats.update(disjoint=len(occupied), reason="hits_uncovered")
    if not valid.any():
        return conflict
    occupied = occupied[valid]
    weights = weights[valid]
    if stats is not None:
        stats.update(valid=len(occupied), reason="ok")
    scale = 1_000_000
    result = Result(scale, counts_for(occupied, weights, scale))
    if forecasts is not None:
        # Condition on each candidate using the same valid joint placements.
        for group, indices, contributions in zip(groups, choices, sources):
            if cancel.is_set():
                raise CancelledError
            for key, source in contributions.items():
                if cancel.is_set():
                    raise CancelledError
                shares = np.array(
                    [source.get(bits, 0.0) / weight for bits, weight in group.items()]
                )
                conditional = weights * shares[indices[valid]]
                if conditional.sum() > 0:
                    forecasts[key] = Result(
                        scale, counts_for(occupied, conditional, scale)
                    ).probabilities
    return result


def counts_for(occupied: np.ndarray, weights: np.ndarray, scale: int) -> tuple[int, ...]:
    weights = weights * (scale / weights.sum())
    counts: list[int] = []
    for shift in range(0, 49, 8):
        bins = np.bincount(((occupied >> shift) & 255).astype(np.intp), weights, minlength=256)
        counts.extend(
            round(float(bins.reshape(-1, 2, 1 << bit)[:, 1, :].sum())) for bit in range(8)
        )
    return tuple(counts[:49])
