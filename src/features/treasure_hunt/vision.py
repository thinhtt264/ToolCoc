from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Generic, TypeVar

import cv2
import numpy as np
from gametool.features.treasure_hunt.stages import STAGES, Shape
from gametool.features.treasure_hunt.trace import Stamp
from gametool.features.treasure_hunt.yellow import Slot, inventory, read_tiles, similarity
from gametool.vision.glyph import GlyphNumberReader, UnknownGlyph

T = TypeVar("T")


@dataclass
class StableBoard(Generic[T]):
    published: T | None = None
    pending: T | None = None
    pending_since: float = 0.0

    def observe(self, cells: T | None, now: float) -> bool:
        if cells != self.pending:
            self.pending = cells
            self.pending_since = now
            return False
        return self.tick(now)

    def tick(self, now: float) -> bool:
        # Keep the last board during short overlays and reveal animations.
        delay = 0.65 if self.pending is None else 0.25
        if self.pending == self.published or now - self.pending_since < delay:
            return False
        self.published = self.pending
        return True


@dataclass(frozen=True)
class BoardObservation:
    cells: tuple[str, ...]
    stage: int | None
    item_set: int | None
    remaining: tuple[Shape, ...] | None = None
    patches: tuple[tuple[int, bytes], ...] = field(default=(), compare=False, repr=False)
    icons: tuple[bytes, ...] = field(default=(), compare=False, repr=False)
    joined: tuple[tuple[int, int], ...] = ()
    slots: tuple[Slot, ...] = ()
    aims: tuple[int, ...] = ()
    bounds: tuple[int, int, int, int] | None = field(default=None, compare=False, repr=False)
    stamp: Stamp | None = field(default=None, compare=False, repr=False)
    stage_estimated: bool = False

    @property
    def yellow(self) -> bool:
        return bool(self.slots)

    @property
    def shadows(self) -> tuple[Slot, ...]:
        return tuple(s for s in self.slots if s.shadow)


def same_round(old: BoardObservation, new: BoardObservation) -> bool:
    return old.stage == new.stage and same_layout(old, new)


def same_layout(old: BoardObservation, new: BoardObservation) -> bool:
    return (
        old.yellow
        and new.yellow
        and len(old.slots) == len(new.slots)
        and len(old.shadows) >= len(new.shadows)
        and all(
            (a == "blocked") == (b == "blocked") and not (a in {"empty", "hit"} and b == "unknown")
            for a, b in zip(old.cells, new.cells)
        )
        and all(
            any(
                abs(a.x - b.x) <= 6
                and abs(a.y - b.y) <= 6
                and (not b.shadow or (a.shadow and similarity(a.mask, b.mask.hex()) >= 0.7))
                for b in new.slots
            )
            for a in old.slots
        )
    )


def resolve_yellow_stage(old: BoardObservation, new: BoardObservation) -> BoardObservation:
    """Keep an uncertain digit from splitting a round or reversing a confirmed transition."""
    if not old.yellow or not new.yellow or old.stage is None:
        return new
    if same_layout(old, new):
        if new.stage is None or (old.stage_estimated and new.stage < old.stage):
            return replace(new, stage=old.stage, stage_estimated=old.stage_estimated)
        return new
    fresh = len(new.shadows) == len(new.slots) and all(
        state in ("unknown", "blocked") for state in new.cells
    )
    if (
        not old.shadows
        and fresh
        and old.stage < len(STAGES)
        and (new.stage is None or new.stage == old.stage or new.stage == old.stage - 1)
    ):
        return replace(new, stage=old.stage + 1, stage_estimated=True)
    return new


def stage_reader(assets: Path) -> GlyphNumberReader | None:
    templates = {}
    variants = []
    for path in sorted((assets / "campaign/stage_digits").glob("*.png")):
        label = path.stem.split("_", 1)[0]
        if len(label) != 1 or label not in "0123456789":
            continue
        image = cv2.imread(str(path))
        if image is not None:
            if path.stem == label:
                templates[label] = image
            else:
                variants.append((label, image))
    return GlyphNumberReader(templates, min_score=0.67, variants=variants) if templates else None


def _stage_number(image: np.ndarray, digits: GlyphNumberReader) -> int | None:
    if image.size == 0:
        return None
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    _, _, stats, _ = cv2.connectedComponentsWithStats((gray > 180).astype(np.uint8))
    glyphs = sorted(
        (tuple(map(int, stat[:4])) for stat in stats[1:] if stat[4] >= 9),
        key=lambda box: box[0],
    )
    for i in range(len(glyphs) - 3):
        (x, y, w, h), a, n, digit = glyphs[i : i + 4]
        if not (
            0.83 <= w / h <= 1.40
            and 0.55 <= a[3] / h <= 0.83
            and 0.55 <= n[3] / h <= 0.83
            and abs(digit[3] - h) <= 2
            and abs(digit[1] - y) <= 2
            and 0 <= a[0] - x - w <= h * 0.55
            and 0 <= n[0] - a[0] - a[2] <= h * 0.55
            and 0 < digit[0] - n[0] - n[2] <= h * 0.85
        ):
            continue
        end = digit[0] + digit[2]
        if i + 4 < len(glyphs):
            second = glyphs[i + 4]
            if second[0] - end <= 3 and abs(second[1] - digit[1]) <= 2:
                end = second[0] + second[2]
        try:
            value = int(digits.read(gray[y : y + h + 1, digit[0] : end]))
        except (UnknownGlyph, ValueError):
            continue
        if 1 <= value <= len(STAGES):
            return value
    return None


def _inventory(
    panel: np.ndarray,
    stage: int,
    tray_width: int,
) -> tuple[int | None, tuple[Shape, ...] | None, tuple[bytes, ...]]:
    sets = STAGES[stage - 1].sets
    if panel.size == 0:
        return (0 if len(sets) == 1 else None), None, ()
    # The inventory shows both the silhouettes and the recovered items.
    foreground = ((panel[:, :, 1] > 52) | (panel[:, :, 2] < 66) | (panel[:, :, 2] > 148)).astype(
        np.uint8
    )
    connected = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(connected)
    shapes: Counter[tuple[int, int]] = Counter()
    remaining: Counter[tuple[int, int]] = Counter()
    icons = []
    for x, y, w, h, area in stats[1:]:
        if (
            area < tray_width**2 * 0.0015
            or x <= 0
            or y <= 0
            or x + w >= panel.shape[1]
            or y + h >= panel.shape[0]
        ):
            continue
        short, long = sorted((w, h))
        # A 2×3 item can be narrower in silhouette than when recovered.
        # Use the long axis to separate it from square magazines.
        if short / tray_width >= 0.11 and long / tray_width >= 0.15 and long / short < 1.65:
            shape = (2, 3)
        elif short / tray_width >= 0.085 and long / short < 1.52:
            shape = (2, 2)
        elif long / tray_width < 0.111:
            shape = (1, 2)
        else:
            shape = (1, 3)
        shapes[shape] += 1
        if np.mean(panel[y : y + h, x : x + w, 2] > 160) < 0.10:
            remaining[shape] += 1
        patch = cv2.cvtColor(panel[y : y + h, x : x + w], cv2.COLOR_HSV2RGB)
        icon_width = int(np.clip(round(24 * w / h), 1, 72))
        icons.append(_ppm(cv2.resize(patch, (icon_width, 24), interpolation=cv2.INTER_AREA)))
    candidates = []
    for index, items in enumerate(sets):
        expected = Counter({(w, h): count for w, h, count in items})
        if expected == shapes:
            return (
                index,
                tuple((w, h, remaining[w, h]) for w, h, _ in items if remaining[w, h]),
                tuple(icons),
            )
        if expected.total() == shapes.total() and remaining <= expected:
            candidates.append(index)
    # Collected items can change appearance. Their dimensions are useful for
    # naming the original set, but only the dark slots constrain the board.
    if candidates:
        return (
            candidates[0] if len(candidates) == 1 else None,
            tuple((w, h, remaining[w, h]) for w, h, _ in sets[candidates[0]] if remaining[w, h]),
            tuple(icons),
        )
    if len(sets) == 1 and sum(shapes.values()) == sum(count for _, _, count in sets[0]):
        if shapes == remaining:
            return 0, sets[0], tuple(icons)
        if not remaining:
            return 0, (), tuple(icons)
    return (0 if len(sets) == 1 else None), None, ()


def _ppm(rgb: np.ndarray) -> bytes:
    height, width = rgb.shape[:2]
    return f"P6\n{width} {height}\n255\n".encode("ascii") + rgb.tobytes()


def _joined_cells(
    hsv: np.ndarray,
    cells: list[str],
    size: int,
    left: float,
    top: float,
    step_x: float,
    step_y: float,
) -> tuple[tuple[int, int], ...]:
    joins = []
    for index, state in enumerate(cells):
        if state != "hit":
            continue
        row, col = divmod(index, size)
        x, y = left + col * step_x, top + row * step_y
        for dr, dc in ((0, 1), (1, 0)):
            if row + dr >= size or col + dc >= size:
                continue
            neighbor = (row + dr) * size + col + dc
            if cells[neighbor] != "hit":
                continue
            # A continuous strip of artwork across two opened edges
            # identifies one item even before its outer bounds are visible.
            cx, cy = x + dc * step_x / 2, y + dr * step_y / 2
            dx, dy = step_x * (0.04 if dc else 0.32), step_y * (0.04 if dr else 0.32)
            seam = hsv[round(cy - dy) : round(cy + dy), round(cx - dx) : round(cx + dx)]
            soil = cv2.inRange(seam, (150, 35, 55), (179, 145, 150))
            artwork = (seam[:, :, 2] > 110) & (soil == 0)
            if np.mean(np.all(artwork, axis=1 if dc else 0)) >= 0.28:
                joins.append((index, neighbor))
        x0, y0 = round(x - step_x * 0.43), round(y - step_y * 0.43)
        opened = hsv[y0 : round(y + step_y * 0.43), x0 : round(x + step_x * 0.43)]
        bright = (opened[:, :, 2] > 150).astype(np.uint8)
        connected = cv2.morphologyEx(bright, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(connected)
        if count < 2:
            continue
        component = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        center_x, center_y = round(x) - x0, round(y) - y0
        center = labels[
            center_y - round(step_y * 0.16) : center_y + round(step_y * 0.16),
            center_x - round(step_x * 0.16) : center_x + round(step_x * 0.16),
        ]
        if np.mean(center == component) < 0.25:
            continue
        candidates = []
        for dr, dc in ((0, -1), (0, 1), (-1, 0), (1, 0)):
            if not (0 <= row + dr < size and 0 <= col + dc < size):
                continue
            neighbor = (row + dr) * size + col + dc
            if cells[neighbor] != "unknown":
                continue
            # Look inside the opened tile. Sampling across the seam would
            # confuse the blue cover of the unopened neighbor with the item.
            fractions = []
            for offset in (0.34, 0.39):
                cx, cy = x + dc * offset * step_x, y + dr * offset * step_y
                dx, dy = step_x * (0.035 if dc else 0.26), step_y * (0.035 if dr else 0.26)
                strip = labels[
                    round(cy - dy) - y0 : round(cy + dy) - y0,
                    round(cx - dx) - x0 : round(cx + dx) - x0,
                ]
                fractions.append(float(np.mean(strip == component)))
            if min(fractions) >= 0.65:
                candidates.append(neighbor)
        if len(candidates) == 1:
            joins.append((index, candidates[0]))
    return tuple(sorted(joins))


@dataclass
class BoardTracker(StableBoard[tuple[str, ...]]):
    def __init__(self, size: int):
        super().__init__()
        self.size = size

    def read(self, image: np.ndarray) -> tuple[str, ...] | None:
        observation = read_board(image, self.size)
        return observation.cells if observation else None


def yellow_header(bounds: tuple[int, int, int, int]) -> tuple[slice, slice]:
    left, top, width, height = bounds
    return (
        slice(max(0, round(top - 0.92 * height)), max(0, round(top - 0.85 * height))),
        slice(round(left + 0.16 * width), round(left + 0.47 * width)),
    )


def read_board(
    image: np.ndarray,
    fallback_size: int,
    digits: GlyphNumberReader | None = None,
    *,
    diagnostics: dict[str, object] | None = None,
) -> BoardObservation | None:
    if diagnostics is not None:
        diagnostics["reason"] = "no_tray"
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    soil = cv2.inRange(hsv, (150, 35, 55), (179, 145, 150))
    cover = cv2.inRange(hsv, (80, 45, 110), (135, 255, 255))
    tray = cv2.morphologyEx(soil, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(tray)
    for left, top, width, height, area in sorted(components[1:], key=lambda row: -row[4]):
        if width < image.shape[1] * 0.35 or not 0.92 <= width / height <= 1.08:
            continue
        if area < 0.075 * width * height:
            continue
        bounds = (int(left), int(top), int(width), int(height))
        if diagnostics is not None:
            diagnostics.update(reason="legacy_grid", bounds=bounds)
        header_top = round(top - height * 0.881)
        header_end = round(top - height * 0.831)
        stage = (
            _stage_number(
                image[
                    header_top:header_end, round(left + width * 0.13) : round(left + width * 0.53)
                ],
                digits,
            )
            if digits is not None and header_top >= 0
            else None
        )
        board = hsv[top : top + height, left : left + width]
        yellow = cv2.countNonZero(cv2.inRange(board, (14, 65, 175), (32, 206, 255)))
        outside = cv2.countNonZero(cv2.inRange(board, (69, 21, 64), (100, 110, 134)))
        if (
            yellow > 0.006 * width * height or outside > 0.10 * width * height
        ) and top >= height * 0.64:
            panel = image[
                round(top - 0.64 * height) : round(top - 0.28 * height),
                round(left + 0.267 * width) : round(left + 0.733 * width),
            ]
            slots = inventory(panel)
            if diagnostics is not None:
                diagnostics.update(reason="inventory", slot_count=len(slots), yellow_pixels=yellow)
            if 1 <= len(slots) <= 8:
                cx, cy = left + width / 2, top + height / 2
                dx, dy = width * 0.133, height * 0.132
                if diagnostics is not None:
                    diagnostics["reason"] = "tiles"
                tiles = read_tiles(hsv, soil, cx, cy, dx, dy)
                if tiles is not None:
                    states, aims = tiles
                    if "unknown" not in states and any(s.shadow for s in slots):
                        if diagnostics is not None:
                            diagnostics["reason"] = "no_yellow_cells"
                        continue
                    if digits is not None and top >= 0.92 * height:
                        stage = _stage_number(image[yellow_header(bounds)], digits)
                    fragments = []
                    for index, state in enumerate(states):
                        if state != "hit":
                            continue
                        row, col = divmod(index, 7)
                        x, y = cx + (col - 3) * dx, cy + (row - 3) * dy
                        tile = image[
                            round(y - 0.43 * dy) : round(y + 0.43 * dy),
                            round(x - 0.43 * dx) : round(x + 0.43 * dx),
                        ]
                        patch = cv2.resize(tile, (28, 28), interpolation=cv2.INTER_AREA)
                        fragments.append((index, _ppm(cv2.cvtColor(patch, cv2.COLOR_BGR2RGB))))
                    return BoardObservation(
                        states,
                        stage,
                        None,
                        patches=tuple(fragments),
                        icons=tuple(s.icon for s in slots),
                        slots=slots,
                        aims=aims,
                        bounds=bounds,
                    )
        if area < 0.13 * width * height:
            continue
        size = STAGES[stage - 1].size if stage is not None else fallback_size
        # The game centers all three grid sizes in the same square tray.
        step_x, step_y = width * 0.129, height * 0.127
        center_x, center_y = left + width / 2, top + height / 2
        left_x = center_x - (size - 1) / 2 * step_x
        top_y = center_y - (size - 1) / 2 * step_y
        cells = []
        patches = []
        for row in range(size):
            for col in range(size):
                x, y = left_x + col * step_x, top_y + row * step_y
                inner = np.s_[
                    round(y - step_y * 0.29) : round(y + step_y * 0.29),
                    round(x - step_x * 0.29) : round(x + step_x * 0.29),
                ]
                blue = np.count_nonzero(cover[inner]) / cover[inner].size
                brown = np.count_nonzero(soil[inner]) / soil[inner].size
                if blue >= 0.60:
                    cells.append("unknown")
                elif brown >= 0.94:
                    cells.append("empty")
                elif blue < 0.55:
                    outer = np.s_[
                        round(y - step_y * 0.44) : round(y + step_y * 0.44),
                        round(x - step_x * 0.44) : round(x + step_x * 0.44),
                    ]
                    patch = hsv[outer]
                    # A large exposed sprite can cover nearly the whole tile.
                    # Its bright artwork is also evidence of an opened item.
                    if np.mean(soil[outer] > 0) < 0.19 and np.mean(patch[:, :, 2] > 150) < 0.30:
                        break
                    cells.append("hit")
                    crop = cv2.resize(image[outer], (28, 28), interpolation=cv2.INTER_AREA)
                    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
                    patches.append((row * size + col, _ppm(rgb)))
                else:
                    break
            else:
                continue
            break

        if len(cells) != size**2 or "unknown" not in cells:
            continue
        if not any(
            cell == "unknown"
            for index, cell in enumerate(cells)
            if 0 in divmod(index, size) or size - 1 in divmod(index, size)
        ):
            continue
        # Covered tiles outside the expected grid indicate a different grid size.
        y1, y2 = round(top_y - step_y * 0.56), round(top_y + step_y * (size - 0.44))
        x1, x2 = round(left_x - step_x * 0.56), round(left_x + step_x * (size - 0.44))
        tray_cover = np.count_nonzero(cover[top : top + height, left : left + width])
        grid_cover = np.count_nonzero(cover[y1:y2, x1:x2])
        if tray_cover - grid_cover < step_x * step_y:
            panel_top = round(top - height * 0.60)
            item_set, remaining, icons = (
                _inventory(
                    hsv[
                        panel_top : round(top - height * 0.24),
                        round(left + width * 0.287) : round(left + width * 0.71),
                    ],
                    stage,
                    int(width),
                )
                if stage is not None and panel_top >= 0
                else (None, None, ())
            )
            joined = _joined_cells(hsv, cells, size, left_x, top_y, step_x, step_y)
            return BoardObservation(
                tuple(cells),
                stage,
                item_set,
                remaining,
                tuple(patches),
                icons,
                joined,
                bounds=bounds,
            )
    return None
