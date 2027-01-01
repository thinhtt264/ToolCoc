"""Read the new seven-by-seven board independently of the legacy stage table."""

from dataclasses import dataclass, field
from functools import lru_cache

import cv2
import numpy as np


@dataclass(frozen=True)
class Slot:
    x: int
    y: int
    shadow: bool
    mask: bytes = field(compare=False, repr=False)
    icon: bytes = field(compare=False, repr=False)


def tray_crop(bounds: tuple[int, int, int, int]) -> tuple[slice, slice]:
    left, top, width, height = bounds
    # Include the top and bottom rows of the inventory before rejecting edge components.
    return (
        slice(max(0, round(top - 0.69 * height)), round(top - 0.23 * height)),
        slice(round(left + 0.267 * width), round(left + 0.733 * width)),
    )


def inventory(image: np.ndarray, bounds: tuple[int, int, int, int]) -> tuple[Slot, ...]:
    rows, cols = tray_crop(bounds)
    panel = image[rows, cols]
    _, top, _, height = bounds
    # Preserve coordinates used by same-round matching and existing SQLite checkpoints.
    core_top = round(top - 0.64 * height) - rows.start
    core_height = round(top - 0.28 * height) - round(top - 0.64 * height)
    # The rim touches the crop boundary. Reject it, even if it has the icon colour.
    foreground = (np.max(np.abs(panel.astype(np.int16) - [85, 91, 119]), axis=2) > 22).astype(
        np.uint8
    )
    connected = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(connected)
    slots = []
    for i, (x, y, w, h, area) in enumerate(stats[1:], 1):
        if (
            x <= 0
            or y <= 0
            or x + w >= panel.shape[1]
            or y + h >= panel.shape[0]
            or area < panel.size * 0.0015
        ):
            continue
        inside = labels[y : y + h, x : x + w] == i
        item = panel[y : y + h, x : x + w]
        pixels = item[inside].astype(np.int16)
        silhouette = np.mean(np.max(abs(pixels - [69, 61, 82]), axis=1) < 20) > 0.72
        scale = 30 / max(w, h)
        a, b = max(1, round(h * scale)), max(1, round(w * scale))
        mask = np.zeros((32, 32), np.uint8)
        mask[(32 - a) // 2 : (32 - a) // 2 + a, (32 - b) // 2 : (32 - b) // 2 + b] = cv2.resize(
            inside.astype(np.uint8) * 255, (b, a), interpolation=cv2.INTER_AREA
        )
        icon_width = min(72, max(1, round(24 * w / h)))
        rgb = cv2.cvtColor(
            cv2.resize(item, (icon_width, 24), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB
        )
        slots.append(
            Slot(
                round((x + w / 2) * 100 / panel.shape[1]),
                round((y + h / 2 - core_top) * 100 / core_height),
                bool(silhouette),
                np.packbits(mask > 127).tobytes(),
                f"P6\n{icon_width} 24\n255\n".encode() + rgb.tobytes(),
            )
        )
    return tuple(sorted(slots, key=lambda s: (s.y, s.x)))


def ratio(tile: np.ndarray, low: tuple[int, int, int], high: tuple[int, int, int]) -> float:
    return float(cv2.countNonZero(cv2.inRange(tile, low, high)) / (tile.shape[0] * tile.shape[1]))


def read_tiles(
    hsv: np.ndarray, soil: np.ndarray, cx: float, cy: float, dx: float, dy: float
) -> tuple[tuple[str, ...], tuple[int, ...]] | None:
    # Sample inside the bevel. During a scan the moving ring can cross many cells.
    cells = []
    aims = []
    for i in range(49):
        r, c = divmod(i, 7)
        x, y = cx + (c - 3) * dx, cy + (r - 3) * dy
        crop = np.s_[
            round(y - 0.42 * dy) : round(y + 0.42 * dy), round(x - 0.42 * dx) : round(x + 0.42 * dx)
        ]
        tile = hsv[crop]
        if not tile.size:
            return None

        if ratio(tile, (69, 21, 64), (100, 110, 134)) > 0.78:
            cells.append("blocked")
        elif ratio(tile, (14, 65, 175), (32, 206, 255)) > 0.54:
            cells.append("unknown")
            aim = cv2.inRange(tile, (80, 12, 210), (104, 125, 255))
            h, w = aim.shape
            # A reticle has a clear centre and cyan arcs in all four quarters.
            if (
                cv2.countNonZero(aim) > 0.07 * h * w
                and cv2.countNonZero(aim[h * 2 // 5 : h * 3 // 5, w * 2 // 5 : w * 3 // 5]) == 0
                and all(
                    cv2.countNonZero(q) > 0.009 * h * w
                    for half in np.array_split(aim, 2)
                    for q in np.array_split(half, 2, axis=1)
                )
            ):
                aims.append(i)
        elif np.mean(soil[crop] > 0) > 0.94 or (
            np.mean(soil[crop] > 0) > 0.80 and np.max(tile[:, :, 2]) < 150
        ):
            cells.append("empty")
        elif ratio(tile, (71, 10, 180), (104, 130, 255)) > 0.35 or (
            np.mean(soil[crop] > 0) < 0.06 and np.mean(tile[:, :, 2] > 165) < 0.28
        ):
            return None
        else:
            cells.append("hit")
    if cells.count("hit") > 16 or ("unknown" not in cells and "blocked" not in cells):
        return None
    return tuple(cells), tuple(aims)


@lru_cache(maxsize=256)
def rotations(mask: bytes) -> tuple[int, ...]:
    pixels = np.unpackbits(np.frombuffer(mask, np.uint8)).reshape(32, 32)
    return tuple(
        int.from_bytes(np.packbits(np.rot90(pixels, k)).tobytes(), "big") for k in range(4)
    )


def similarity(mask: bytes, other: str) -> float:
    reference = int(other, 16)
    return max(
        (x & reference).bit_count() / max(1, (x | reference).bit_count()) for x in rotations(mask)
    )
