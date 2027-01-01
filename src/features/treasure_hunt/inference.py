"""Weighted, non-overlapping placements for variable Treasure Hunt inventories."""

from concurrent.futures import CancelledError
from functools import lru_cache
from math import prod
from threading import Event

import numpy as np

from .library import Sample, thumbnail
from .solver import Result
from .vision import BoardObservation
from .yellow import similarity


def hypotheses(mask: bytes, library: list[Sample]) -> list[tuple[int, int, Sample | None, float]]:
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
    close = [s for score, s in matches[:4] if score >= 0.82 and score >= matches[0][0] - 0.04]
    learned = 0.9 if close else 0.0
    result: list[tuple[int, int, Sample | None, float]] = [
        (w, h, None, prior * (1 - learned)) for w, h, prior in options
    ]
    result.extend((s.width, s.height, s, learned / len(close)) for s in close)
    return result


@lru_cache(maxsize=64)
def footprints(w: int, h: int) -> list[tuple[int, int, int]]:
    return [
        (sum(1 << ((r + i) * 7 + c + j) for i in range(h) for j in range(w)), r, c)
        for r in range(8 - h)
        for c in range(8 - w)
    ]


def placements(
    mask: bytes,
    library: list[Sample],
    blocked: int,
    patches: dict[int, np.ndarray],
    *,
    detail: list[object] | None = None,
) -> dict[int, float]:
    weights: dict[int, float] = {}
    for w, h, sample, prior in hypotheses(mask, library):
        variants: list[tuple[int, int, dict[tuple[int, int], np.ndarray]]] = []
        if sample and patches:
            pieces = {
                divmod(int(k), w): np.frombuffer(bytes.fromhex(v), np.uint8)
                .reshape(12, 12, 3)
                .astype(np.int16)
                for k, v in sample.fragments.items()
            }
            for _ in range(4):
                variants.append((w, h, pieces))
                pieces = {(w - 1 - x, y): np.rot90(img) for (y, x), img in pieces.items()}
                w, h = h, w
        else:
            variants = [(w, h, {})]
            if w != h:
                variants.append((h, w, {}))
        valid = [
            (bits, r, c, parts)
            for width, height, parts in variants
            for bits, r, c in footprints(width, height)
            if not bits & blocked
        ]
        if detail is not None:
            detail.append(
                {
                    "shape": [w, h],
                    "weight": round(prior, 4),
                    "sample": sample.key[:16] if sample else None,
                    "placements": len(valid),
                }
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
            weights[bits] = weights.get(bits, 0.0) + value
    return weights


def estimate(
    board: BoardObservation,
    library: list[Sample],
    cancel: Event,
    *,
    stats: dict[str, object] | None = None,
) -> Result:
    blocked = sum(1 << i for i, c in enumerate(board.cells) if c in ("blocked", "empty"))
    required = sum(1 << i for i, c in enumerate(board.cells) if c == "hit" or i in board.aims)
    patches = {
        i: np.frombuffer(thumbnail(ppm), np.uint8).reshape(12, 12, 3).astype(np.int16)
        for i, ppm in board.patches
    }
    groups = []
    options: list[list[object]] = []
    for slot in board.shadows:
        if cancel.is_set():
            raise CancelledError
        options.append([])
        groups.append(
            placements(
                slot.mask,
                library,
                blocked,
                patches,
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
    # Accumulate one byte at a time instead of allocating a samples × 49 matrix.
    if stats is not None:
        stats.update(valid=len(occupied), reason="ok")
    scale = 1_000_000
    weights *= scale / weights.sum()
    counts: list[int] = []
    for shift in range(0, 49, 8):
        bins = np.bincount(((occupied >> shift) & 255).astype(np.intp), weights, minlength=256)
        counts.extend(
            round(float(bins.reshape(-1, 2, 1 << bit)[:, 1, :].sum())) for bit in range(8)
        )
    return Result(scale, tuple(counts[:49]))
