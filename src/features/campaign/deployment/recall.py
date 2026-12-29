"""Find deployed campaign Tatari and recall units outside the recommended formation."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import cv2
import numpy as np
from gametool.core import Frame, FrameSource, InputController, Point, Rect
from gametool.features.campaign.portrait_index import PortraitIndex
from gametool.tatari_assets import TatariCatalog, TatariReference

if TYPE_CHECKING:
    from gametool.features.campaign.deployment.deploy import CampaignCardFeatureMatcher


@dataclass(frozen=True, slots=True)
class DeployedTatari:
    tatari: TatariReference
    score: float
    rect: Rect

    @property
    def point(self) -> Point:
        return self.rect.center


@dataclass(frozen=True, slots=True)
class CampaignSlot:
    row: int
    column: int
    candidates: tuple[DeployedTatari, ...]
    badge_pixels: int = 0
    hidden: bool = False


@dataclass(frozen=True, slots=True)
class CampaignBoardGrid:
    compact: bool
    intermediate: bool = False

    def center(self, row: int, column: int) -> Point:
        return _grid_center(self, row, column)

    @property
    def board_rect(self) -> Rect:
        if self.compact:
            return Rect(135, 275, 270, 255)
        if self.intermediate:
            return Rect(115, 220, 310, 310)
        return Rect(105, 194, 330, 336)


@lru_cache(maxsize=75)
def _grid_center(grid: CampaignBoardGrid, row: int, column: int) -> Point:
    if grid.compact:
        return Point(180 + 45 * (column - 1), 312 + 46 * (row - 1))
    if grid.intermediate:
        return Point(160 + 54 * (column - 1), 270 + 55 * (row - 1))
    return Point(150 + 60 * (column - 1), 244 + 58 * (row - 1))


def preload_drag_targets() -> None:
    """Build the 25 targets and retry offsets once for each supported layout."""
    for grid in (CampaignBoardGrid(False), CampaignBoardGrid(False, True), CampaignBoardGrid(True)):
        for row in range(1, 6):
            for column in range(1, 6):
                for attempt in range(3):
                    _drag_destination(grid, row, column, 1, attempt)
                    if not grid.compact:
                        _drag_destination(grid, row, column, 0, attempt)


def _drag_destination(
    grid: CampaignBoardGrid, row: int, column: int, count: int, attempt: int
) -> Point:
    return _drop_point(grid, row, column, bool(count), attempt)


@lru_cache(maxsize=375)
def _drop_point(
    grid: CampaignBoardGrid, row: int, column: int, count: bool, attempt: int
) -> Point:
    intermediate = CampaignBoardGrid(False, True)
    if not count and grid.intermediate:
        center = grid.center(row, column)
        return Point(center.x, center.y + (0, -8, 8)[attempt])
    if count and not grid.compact:
        center = intermediate.center(row, column)
        return Point(center.x, center.y + (0, -16, 16)[attempt])

    center = grid.center(row, column)
    intermediate_center = intermediate.center(row, column)
    x = (center.x + intermediate_center.x) // 2
    y = (center.y + intermediate_center.y) // 2
    # Without reliable floor lines, stay inside the overlapping layouts.
    grids = (grid, intermediate) if count else (grid, intermediate, CampaignBoardGrid(True))
    for options in (grids, (grid, intermediate)):
        cells = [
            (option.center(row, column), option.center(2, 2), option.center(1, 1))
            for option in options
        ]
        left = max(cell.x - (second.x - first.x) // 2 for cell, second, first in cells) + 3
        right = min(cell.x + (second.x - first.x) // 2 for cell, second, first in cells) - 3
        top = max(cell.y - (second.y - first.y) // 2 for cell, second, first in cells) + 3
        bottom = min(cell.y + (second.y - first.y) // 2 for cell, second, first in cells) - 3
        if not count:
            # The dashed drop tiles start lower than the sprite-based hit boxes.
            tile_top = 253 + 54 * (row - 1)
            top = max(top, tile_top + 3)
            bottom = min(bottom, tile_top + 51)
        if left <= right and top <= bottom:
            if not top <= y <= bottom or (not count and min(y - top, bottom - y) < 4):
                y = (top + bottom) // 2
            return Point(
                min(max(x, left), right),
                min(max(y + (0, -16, 16)[attempt], top), bottom),
            )
    return intermediate_center


def _has_intermediate_board_rows(image: np.ndarray) -> bool:
    # The four interior tile boundaries remain visible when units have no badges.
    # Cap each pixel's contribution so a sprite cannot dominate a row's contrast.
    floor = image[280:490, 145:395]
    contrast = cv2.absdiff(floor[6:], floor[:-6]).mean(axis=2)
    row_contrast = np.minimum(contrast, 12).mean(axis=1)
    for boundary in (307, 361, 415, 469):
        index = boundary - 283
        edge = row_contrast[index - 2 : index + 3].max()
        surrounding = (row_contrast[index - 12] + row_contrast[index + 12]) / 2
        if edge < 3 or edge < 2 * surrounding:
            return False
    return True


def campaign_board_grid(image: np.ndarray) -> CampaignBoardGrid:
    """Infer the camera layout of the five-by-five board."""
    hsv = cv2.cvtColor(image[215:530, 115:420], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, (35, 80, 140), (90, 255, 255))
    _, _, components, centers = cv2.connectedComponentsWithStats(mask)
    # Red badges wrap around the HSV hue range. Use their positions as grid
    # evidence, while keeping the size-only fallback restricted to green.
    red = cv2.bitwise_or(
        cv2.inRange(hsv, (0, 80, 140), (12, 255, 255)),
        cv2.inRange(hsv, (165, 80, 140), (179, 255, 255)),
    )
    _, _, red_components, red_centers = cv2.connectedComponentsWithStats(red)
    small = sum(
        55 <= area <= 80 and 11 <= width <= 13 and 11 <= height <= 13
        for _, _, width, height, area in components[1:]
    )
    large = sum(
        80 <= area <= 130 and 14 <= width <= 18 and 13 <= height <= 18
        for _, _, width, height, area in components[1:]
    )
    badges = [
        (x + 115, y + 215, width, height, area)
        for (_, _, width, height, area), (x, y) in zip(components[1:], centers[1:])
        if 55 <= area <= 130 and 11 <= width <= 18 and 11 <= height <= 18
    ]
    for (_, _, width, height, area), (x, y) in zip(red_components[1:], red_centers[1:]):
        if not (55 <= area <= 130 and 11 <= width <= 18 and 11 <= height <= 18):
            continue
        cx, cy = round(x) + 115, round(y) + 215
        center = image[cy - 4 : cy + 5, cx - 4 : cx + 5]
        # The white element symbol distinguishes a badge from red sprite pixels.
        if np.count_nonzero(np.min(center, axis=2) > 190) >= 15:
            badges.append((x + 115, y + 215, width, height, area))
    intermediate_badges = sum(
        any(
            abs(x - (145 + 54 * column)) <= 3 and abs(y - (256 + 55 * row)) <= 3
            for row in range(5) for column in range(5)
        )
        for x, y, _, _, _ in badges
    )
    if intermediate_badges >= 1:
        return CampaignBoardGrid(False, True)
    compact_badges = sum(
        any(
            abs(x - (165 + 45 * column)) <= 3
            and abs(y - (300 + 46 * row)) <= 3
            for row in range(5) for column in range(5)
        )
        for x, y, width, height, area in badges
        if 55 <= area <= 80 and 11 <= width <= 13 and 11 <= height <= 13
    )
    if compact_badges >= 1 or (small >= 2 and small >= large):
        return CampaignBoardGrid(True)
    return CampaignBoardGrid(False, _has_intermediate_board_rows(image))


def _board_slots(image: np.ndarray | None = None) -> tuple[tuple[int, int, Point], ...]:
    grid = campaign_board_grid(image) if image is not None else CampaignBoardGrid(False)
    return tuple(
        (row, column, grid.center(row + 1, column + 1))
        for row in range(5) for column in range(5)
    )


def recall_slot_reason(
    slot: CampaignSlot,
    recommended: set[str],
    handled_slots: set[tuple[int, int]] | None = None,
) -> str:
    if handled_slots is not None and (slot.row, slot.column) in handled_slots:
        return "already_handled"
    if slot.badge_pixels < 50 and not slot.hidden:
        return "empty_slot"
    if not slot.candidates:
        return "no_match"
    seen_families: set[str] = set()
    candidates: list[DeployedTatari] = []
    for item in slot.candidates:
        family = item.tatari.family.casefold()
        if family not in seen_families:
            seen_families.add(family)
            candidates.append(item)
    best = candidates[0]
    if slot.hidden and (
        best.score < 0.6
        or (len(candidates) > 1 and best.score - candidates[1].score < 0.1)
    ):
        return "ambiguous_match"
    if best.score < 0.5:
        return "low_score"
    if best.score >= 0.6 and all(
        item.tatari.family.casefold() not in recommended
        and item.tatari.name.casefold() not in recommended
        for item in candidates
        if best.score - item.score < 0.15
    ):
        return "recall_candidate"
    if len(candidates) > 1 and best.score - candidates[1].score < 0.08:
        return "ambiguous_match"
    if (
        best.tatari.family.casefold() in recommended
        or best.tatari.name.casefold() in recommended
    ):
        return "recommended"
    best_recommended = max(
        (
            item.score
            for item in candidates
            if item.tatari.family.casefold() in recommended
            or item.tatari.name.casefold() in recommended
        ),
        default=-1.0,
    )
    if best.score - best_recommended < 0.15:
        return "recommended_alternative_close"
    return "recall_candidate"


def select_recall_candidates(
    slots: tuple[CampaignSlot, ...],
    recommended: set[str],
    handled_slots: set[tuple[int, int]] | None = None,
) -> tuple[tuple[CampaignSlot, DeployedTatari], ...]:
    """Select only confident deployed units absent from the proposed formation."""
    return tuple(
        (slot, slot.candidates[0])
        for slot in slots
        if recall_slot_reason(slot, recommended, handled_slots) == "recall_candidate"
    )


class CampaignDeploymentCountReader:
    """Read the deployed number before the '/15' counter on the campaign home."""

    def __init__(self, asset_root: Path):
        self.templates: dict[int, list[np.ndarray]] = {digit: [] for digit in range(10)}
        for digit in range(10):
            for font in (
                cv2.FONT_HERSHEY_SIMPLEX,
                cv2.FONT_HERSHEY_DUPLEX,
                cv2.FONT_HERSHEY_COMPLEX,
            ):
                for scale in (0.6, 0.7, 0.8, 0.9, 1.0):
                    for thickness in (1, 2, 3):
                        canvas = np.zeros((50, 40), np.uint8)
                        cv2.putText(
                            canvas, str(digit), (4, 36), font, scale, 255, thickness, cv2.LINE_AA
                        )
                        self.templates[digit].append(self._normalize(canvas > 150))
        reference_path = asset_root / "campaign/deployment_count_15.png"
        reference = cv2.imread(str(reference_path))
        if reference is None:
            raise FileNotFoundError(reference_path)
        binary, intervals = self._glyphs(reference)
        if len(intervals) < 5:
            raise ValueError("Campaign deployment count sample is incomplete")
        start, end = intervals[2]
        self.slash = self._normalize(binary[:, start:end])
        for index, template_digit in ((0, 1), (1, 5), (3, 1), (4, 5)):
            start, end = intervals[index]
            self.templates[template_digit].append(self._normalize(binary[:, start:end]))
        for value in (12, 13, 14):
            sample_path = asset_root / f"campaign/deployment_count_{value}.png"
            sample = cv2.imread(str(sample_path))
            if sample is None:
                raise FileNotFoundError(sample_path)
            sample_binary, sample_intervals = self._glyphs(sample)
            if len(sample_intervals) != 5:
                raise ValueError(f"Campaign deployment count sample is incomplete: {sample_path}")
            for index, sample_digit in enumerate(str(value)):
                start, end = sample_intervals[index]
                self.templates[int(sample_digit)].append(
                    self._normalize(sample_binary[:, start:end])
                )
        eight_path = asset_root / "campaign/deployment_count_8.png"
        eight = cv2.imread(str(eight_path))
        if eight is None:
            raise FileNotFoundError(eight_path)
        eight_binary, eight_intervals = self._glyphs(eight)
        if len(eight_intervals) < 2:
            raise ValueError("Campaign deployment count sample is incomplete")
        start, end = eight_intervals[0]
        self.templates[8].append(self._normalize(eight_binary[:, start:end]))

    @staticmethod
    def _normalize(image: np.ndarray) -> np.ndarray:
        rows, columns = np.where(image)
        if not len(rows):
            raise ValueError("Empty deployment count glyph")
        cropped = image[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
        return cv2.resize(cropped.astype(np.uint8), (20, 28), interpolation=cv2.INTER_NEAREST)

    @staticmethod
    def _glyphs(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        if image.shape[:2] == (960, 540):
            crop = image[556:585, 190:245]
        elif image.shape[:2] == (29, 55):
            crop = image
        else:
            raise ValueError("Campaign count reading requires a frame or a count crop")
        binary = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) > 175
        # The white roster panel can slide into the bottom of the counter crop.
        binary[binary.all(axis=1)] = False
        intervals = np.flatnonzero(np.diff(np.r_[False, np.any(binary, axis=0), False])).reshape(
            -1, 2
        )
        return binary, intervals

    def _joined_slash_count(
        self, binary: np.ndarray, intervals: np.ndarray, glyphs: list[np.ndarray]
    ) -> int | None:
        """Read a count whose last digit touches the slash in the game font."""
        candidates: list[tuple[float, int]] = []
        for joined_index in (0, 1):
            if joined_index + 2 >= len(glyphs):
                continue
            if any(
                max(
                    1.0 - float(np.abs(glyphs[joined_index + offset].astype(float) - sample.astype(float)).mean())
                    for sample in self.templates[digit]
                ) < 0.75
                for offset, digit in ((1, 1), (2, 5))
            ):
                continue
            if joined_index and max(
                1.0 - float(np.abs(glyphs[0].astype(float) - sample.astype(float)).mean())
                for sample in self.templates[1]
            ) < 0.85:
                continue
            start, end = (int(value) for value in intervals[joined_index])
            if end - start < 14:
                continue
            for split in range(start + 6, end - 4):
                left = binary[:, start:split]
                right = binary[:, split:end]
                if not left.any() or not right.any():
                    continue
                digit_glyph = self._normalize(left)
                slash_glyph = self._normalize(right)
                slash_score = 1.0 - float(
                    np.abs(slash_glyph.astype(float) - self.slash.astype(float)).mean()
                )
                if slash_score < 0.9:
                    continue
                digit_scores = sorted(
                    (
                        max(
                            1.0 - float(np.abs(digit_glyph.astype(float) - sample.astype(float)).mean())
                            for sample in samples
                        ),
                        digit,
                    )
                    for digit, samples in self.templates.items()
                )
                score, digit = digit_scores[-1]
                value = 10 * joined_index + digit
                if score >= 0.85 and score - digit_scores[-2][0] >= 0.05 and value <= 15:
                    candidates.append((score + slash_score, value))
        return max(candidates)[1] if candidates else None

    def read(self, image: np.ndarray) -> int | None:
        binary, intervals = self._glyphs(image)
        if not 4 <= len(intervals) <= 6:
            return None
        glyphs = [self._normalize(binary[:, start:end]) for start, end in intervals]
        slash_scores = [
            1.0 - float(np.abs(glyph.astype(float) - self.slash.astype(float)).mean())
            for glyph in glyphs
        ]
        slash_candidates = [
            index
            for index in (1, 2)
            if index + 2 < len(glyphs)
            and slash_scores[index] >= 0.7
            and all(
                max(
                    1.0 - float(np.abs(glyphs[index + offset].astype(float) - sample.astype(float)).mean())
                    for sample in self.templates[digit]
                ) >= 0.75
                for offset, digit in ((1, 1), (2, 5))
            )
        ]
        if not slash_candidates:
            joined_count = self._joined_slash_count(binary, intervals, glyphs)
            if joined_count is not None:
                return joined_count
            if any(slash_scores[index] >= 0.7 for index in (1, 2) if index < len(glyphs)):
                return None
            badge_count = self._occupied_count(image)
            if badge_count is not None and 0 <= badge_count <= 15 and any(
                all(
                    max(
                        1.0 - float(np.abs(glyph.astype(float) - sample.astype(float)).mean())
                        for sample in self.templates[digit]
                    )
                    >= 0.75
                    for glyph, digit in zip(glyphs[index : index + 2], (1, 5), strict=True)
                )
                for index in range(1, len(glyphs) - 1)
            ):
                return badge_count
            return None
        slash_index = max(slash_candidates, key=lambda index: slash_scores[index])
        suffix = glyphs[slash_index + 1 :]
        if len(suffix) < 2 or any(
            max(
                1.0 - float(np.abs(glyph.astype(float) - sample.astype(float)).mean())
                for sample in self.templates[digit]
            )
            < 0.75
            for glyph, digit in zip(suffix[:2], (1, 5), strict=True)
        ):
            return None
        badge_count = self._occupied_count(image)
        digits = []
        for (start, end), glyph in zip(intervals[:slash_index], glyphs[:slash_index], strict=True):
            scores = sorted(
                (
                    (
                        max(
                            1.0 - float(np.abs(glyph.astype(float) - sample.astype(float)).mean())
                            for sample in samples
                        ),
                        digit,
                    )
                    for digit, samples in self.templates.items()
                ),
                reverse=True,
            )
            if scores[0][0] < 0.7:
                return badge_count
            if scores[0][0] - scores[1][0] < 0.02:
                raw = binary[:, start:end]
                inverted = cv2.copyMakeBorder(
                    (~raw).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1
                )
                _, _, regions, _ = cv2.connectedComponentsWithStats(inverted)
                holes = sum(
                    x > 0 and y > 0 and x + width < inverted.shape[1]
                    and y + height < inverted.shape[0]
                    for x, y, width, height, _ in regions[1:]
                )
                if not (
                    {scores[0][1], scores[1][1]} == {6, 8}
                    and holes == (1 if scores[0][1] == 6 else 2)
                ):
                    return badge_count
            digits.append(str(scores[0][1]))
        value = int("".join(digits)) if digits else None
        return value

    @staticmethod
    def _occupied_count(image: np.ndarray) -> int | None:
        if image.shape[:2] != (960, 540):
            return None
        return sum(
            CampaignBoardDetector._badge_pixels(image, center) >= 50
            for _, _, center in _board_slots(image)
        )

    def diagnose(self, image: np.ndarray) -> dict[str, object]:
        binary, intervals = self._glyphs(image)
        candidates = []
        slash_scores = []
        for start, end in intervals:
            glyph = self._normalize(binary[:, start:end])
            slash_scores.append(
                round(1.0 - float(np.abs(glyph.astype(float) - self.slash.astype(float)).mean()), 3)
            )
            scores = sorted(
                (
                    (
                        max(
                            1.0 - float(np.abs(glyph.astype(float) - sample.astype(float)).mean())
                            for sample in samples
                        ),
                        digit,
                    )
                    for digit, samples in self.templates.items()
                ),
                reverse=True,
            )
            candidates.append([(digit, round(score, 3)) for score, digit in scores[:3]])
        return {
            "intervals": intervals.tolist(),
            "slash_scores": slash_scores,
            "candidates": candidates,
            "badge_count": self._occupied_count(image),
        }


@dataclass(frozen=True, slots=True)
class CampaignCountConfirmation:
    frame: Frame | None
    count: int | None
    readings: tuple[int | None, ...]
    verified: bool
    stopped: bool
    elapsed_ms: float


def confirm_recall_count(
    source: FrameSource,
    reader: CampaignDeploymentCountReader,
    expected: int,
    *,
    timeout_s: float,
    on_read: Callable[[int | None, float], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
    stable_for_s: float = 0,
) -> CampaignCountConfirmation:
    """Capture immediately, then keep reading until the deployed count settles."""
    started = time.monotonic()
    last_frame: Frame | None = None
    last_count: int | None = None
    readings: list[int | None] = []
    expected_since: float | None = None
    while True:
        elapsed_ms = (time.monotonic() - started) * 1000
        if should_stop is not None and should_stop():
            return CampaignCountConfirmation(
                last_frame, last_count, tuple(readings), False, True, elapsed_ms
            )
        frame = source.latest()
        if frame is not None:
            last_frame = frame
            last_count = reader.read(frame.image)
            changed = not readings or readings[-1] != last_count
            if changed:
                readings.append(last_count)
            elapsed_ms = (time.monotonic() - started) * 1000
            if on_read is not None and changed:
                on_read(last_count, elapsed_ms)
            if last_count != expected:
                expected_since = None
            elif expected_since is None:
                expected_since = time.monotonic()
            if expected_since is not None and time.monotonic() - expected_since >= stable_for_s:
                return CampaignCountConfirmation(
                    frame, last_count, tuple(readings), True, False, elapsed_ms
                )
        if time.monotonic() - started >= timeout_s:
            return CampaignCountConfirmation(
                last_frame, last_count, tuple(readings), False, False, elapsed_ms
            )
        if frame is None:
            time.sleep(0.05)
        else:
            time.sleep(0.02)


def confirm_recall_with_adb_retry(
    source: FrameSource,
    reader: CampaignDeploymentCountReader,
    expected: int,
    before: int,
    adb_source: FrameSource,
    adb_input: InputController,
    retry_point: Point,
    *,
    timeout_s: float,
    retry_timeout_s: float,
    on_read: Callable[[int | None, float], None] | None = None,
    on_retry: Callable[[], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> CampaignCountConfirmation:
    """Retry an unchanged window click through ADB after checking the Android frame."""
    started = time.monotonic()
    first = confirm_recall_count(
        source, reader, expected, timeout_s=timeout_s,
        on_read=on_read, should_stop=should_stop,
    )
    if first.verified or first.stopped or first.count != before:
        return first
    if should_stop is not None and should_stop():
        return CampaignCountConfirmation(
            first.frame, first.count, first.readings, False, True,
            (time.monotonic() - started) * 1000,
        )
    started_adb = not getattr(adb_source, "running", False)
    if started_adb:
        adb_source.start()
    try:
        frame = adb_source.latest()
        if frame is None:
            return first
        current = reader.read(frame.image)
        if current == expected:
            return CampaignCountConfirmation(
                frame, current, (*first.readings, current), True, False,
                (time.monotonic() - started) * 1000,
            )
        if current != before:
            return first
        if on_retry is not None:
            on_retry()
        adb_input.tap(retry_point)
        second = confirm_recall_count(
            adb_source, reader, expected, timeout_s=retry_timeout_s,
            on_read=on_read, should_stop=should_stop,
        )
        return CampaignCountConfirmation(
            second.frame, second.count,
            (*first.readings, *(value for value in second.readings if value != before)),
            second.verified, second.stopped,
            (time.monotonic() - started) * 1000,
        )
    finally:
        if started_adb:
            adb_source.stop()


class CampaignBoardDetector:
    """Match catalog sprites only inside the 5×5 deployment board."""

    def __init__(self, asset_root: Path, catalog: TatariCatalog | None = None):
        preload_drag_targets()
        self._assignment_features: dict[str, list[np.ndarray]] = {}
        self._roster_feature_matcher: CampaignCardFeatureMatcher | None = None
        self._verified_inventory_cache: tuple[
            tuple[frozenset[str], frozenset[str], int],
            np.ndarray,
            dict[tuple[int, int], str],
        ] | None = None
        self.templates: list[
            tuple[TatariReference, np.ndarray, np.ndarray, np.ndarray, np.ndarray]
        ] = []
        self._large_slot_templates: list[tuple[TatariReference, np.ndarray, np.ndarray]] = []
        self._quick_roster_templates: dict[
            str, list[tuple[TatariReference, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]
        ] = {}
        self._compact_hidden_templates: list[
            tuple[TatariReference, np.ndarray, np.ndarray]
        ] | None = None
        self.color_ratios: dict[str, float] = {}
        verified: dict[tuple[str, int], list[np.ndarray]] = {}
        for path in sorted((asset_root / "campaign/roster_verified").glob("*/*/*.png")):
            sample = cv2.imread(str(path))
            if sample is None or sample.shape != (65, 70, 3):
                raise ValueError(f"Invalid verified roster portrait: {path}")
            verified.setdefault((path.parent.parent.name, int(path.parent.name)), []).append(
                sample
            )
        self.verified_roster_templates = {
            key: tuple(samples) for key, samples in verified.items()
        }
        entries = tuple((catalog or TatariCatalog(asset_root)).entries)
        self.portraits = PortraitIndex(asset_root, entries)
        for tatari in entries:
            sprite = cv2.imread(str(tatari.image_path), cv2.IMREAD_UNCHANGED)
            if sprite is None or sprite.shape[2] != 4:
                raise ValueError(f"Invalid Tatari sprite: {tatari.image_path}")
            hsv = cv2.cvtColor(sprite[:, :, :3], cv2.COLOR_BGR2HSV)
            vivid = (sprite[:, :, 3] > 150) & (hsv[:, :, 1] > 70) & (hsv[:, :, 2] > 80)
            orange = np.count_nonzero(vivid & (hsv[:, :, 0] < 25))
            blue = np.count_nonzero(vivid & (hsv[:, :, 0] >= 80) & (hsv[:, :, 0] < 140))
            self.color_ratios[tatari.name.casefold()] = int(orange) / max(int(orange + blue), 1)
            for scale in (0.21, 0.23, 0.25, 0.27, 0.29, 0.33, 0.35, 0.37):
                size = (round(sprite.shape[1] * scale), round(sprite.shape[0] * scale))
                resized = cv2.resize(sprite, size, interpolation=cv2.INTER_AREA)
                mask = np.where(resized[:, :, 3] > 128, 255, 0).astype(np.uint8)
                eroded_mask = cv2.erode(mask, np.ones((3, 3), np.uint8))
                if cv2.countNonZero(eroded_mask) < 100:
                    continue
                color = resized[:, :, :3]
                if scale > 0.29:
                    self._large_slot_templates.append((tatari, color, eroded_mask))
                    continue
                gray = cv2.cvtColor(color, cv2.COLOR_BGR2GRAY)
                coarse_size = (max(8, gray.shape[1] // 2), max(8, gray.shape[0] // 2))
                coarse_gray = cv2.resize(gray, coarse_size, interpolation=cv2.INTER_AREA)
                coarse_mask = cv2.resize(eroded_mask, coarse_size, interpolation=cv2.INTER_NEAREST)
                self.templates.append((tatari, coarse_gray, color, eroded_mask, coarse_mask))

    def rank_slots(
        self,
        image: np.ndarray,
        recommended: set[str] | None = None,
        previous_slots: tuple[CampaignSlot, ...] | None = None,
    ) -> tuple[CampaignSlot, ...]:
        if image.shape[:2] != (960, 540):
            raise ValueError("Campaign board detection requires a 540×960 frame")
        grid = campaign_board_grid(image)
        board = grid.board_rect
        board_image = board.crop(image)
        slots = _board_slots(image)
        occupied = [self._badge_pixels(image, center) for _, _, center in slots]
        hidden = []
        for index, (_, _, center) in enumerate(slots):
            if occupied[index] >= 50:
                hidden.append(False)
                continue
            portrait = image[center.y - 25 : center.y + 25, center.x - 25 : center.x + 25]
            gray = cv2.cvtColor(portrait, cv2.COLOR_BGR2GRAY)
            hidden.append(
                float(np.std(gray)) > 35
                and cv2.countNonZero(cv2.Canny(gray, 60, 120)) > 250
            )
        recommended_names = {
            tatari.name.casefold()
            for tatari, _, _, _, _ in self.templates
            if recommended is not None
            and (
                tatari.family.casefold() in recommended
                or tatari.name.casefold() in recommended
            )
        }
        if previous_slots is not None:
            if len(previous_slots) != len(slots):
                raise ValueError("Previous campaign scan has a different board size")
            shortlisted = [
                {item.tatari.name.casefold() for item in slot.candidates} | recommended_names
                if occupied[index] >= 50 or hidden[index]
                else set()
                for index, slot in enumerate(previous_slots)
            ]
        else:
            board_gray = cv2.cvtColor(board_image, cv2.COLOR_BGR2GRAY)
            coarse_board = cv2.resize(board_gray, (165, 168), interpolation=cv2.INTER_AREA)
            coarse: list[dict[str, float]] = [{} for _ in slots]
            for tatari, gray, _, _, mask in self.templates:
                height, width = gray.shape
                if height > coarse_board.shape[0] or width > coarse_board.shape[1]:
                    continue
                scores = cv2.matchTemplate(coarse_board, gray, cv2.TM_CCOEFF_NORMED, mask=mask)
                scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
                for index, (_, _, center) in enumerate(slots):
                    if occupied[index] < 50 and not hidden[index]:
                        continue
                    center_x = round((center.x - board.x) / 2)
                    center_y = round((center.y - board.y) / 2)
                    left = max(0, center_x - width // 2 - 12)
                    top = max(0, center_y - height // 2 - 12)
                    right = min(scores.shape[1], center_x - width // 2 + 13)
                    bottom = min(scores.shape[0], center_y - height // 2 + 13)
                    if left >= right or top >= bottom:
                        continue
                    _, score, _, _ = cv2.minMaxLoc(scores[top:bottom, left:right])
                    name = tatari.name.casefold()
                    coarse[index][name] = max(coarse[index].get(name, -1.0), score)
            shortlisted = [
                {
                    *(
                        name
                        for name, _ in sorted(
                            names.items(), key=lambda item: item[1], reverse=True
                        )[:12]
                    ),
                    *recommended_names,
                }
                if occupied[index] >= 50 or hidden[index]
                else set()
                for index, names in enumerate(coarse)
            ]
        selected_names = set().union(*shortlisted)
        ranked: list[dict[str, DeployedTatari]] = [{} for _ in slots]
        for tatari, _, color, mask, _ in self.templates:
            name = tatari.name.casefold()
            if name not in selected_names:
                continue
            height, width = color.shape[:2]
            max_left = board_image.shape[1] - width + 1
            max_top = board_image.shape[0] - height + 1
            if max_left <= 0 or max_top <= 0:
                continue
            for index, (_, _, center) in enumerate(slots):
                if name not in shortlisted[index]:
                    continue
                left = max(0, center.x - board.x - width // 2 - 24)
                top = max(0, center.y - board.y - height // 2 - 24)
                right = min(max_left, center.x - board.x - width // 2 + 25)
                bottom = min(max_top, center.y - board.y - height // 2 + 25)
                if left >= right or top >= bottom:
                    continue
                search = board_image[top : bottom + height - 1, left : right + width - 1]
                scores = cv2.matchTemplate(search, color, cv2.TM_CCOEFF_NORMED, mask=mask)
                scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
                _, score, _, location = cv2.minMaxLoc(scores)
                current = ranked[index].get(name)
                if current is None or score > current.score:
                    ranked[index][name] = DeployedTatari(
                        tatari,
                        float(score),
                        Rect(
                            board.x + left + location[0], board.y + top + location[1], width, height
                        ),
                    )
        weak = [
            index for index, candidates in enumerate(ranked)
            if (occupied[index] >= 50 or hidden[index])
            and (not candidates or max(item.score for item in candidates.values()) < 0.5)
        ]
        for tatari, _, color, mask, _ in self.templates:
            name = tatari.name.casefold()
            height, width = color.shape[:2]
            max_left = board_image.shape[1] - width + 1
            max_top = board_image.shape[0] - height + 1
            if max_left <= 0 or max_top <= 0:
                continue
            for index in weak:
                if name in shortlisted[index]:
                    continue
                center = slots[index][2]
                left = max(0, center.x - board.x - width // 2 - 24)
                top = max(0, center.y - board.y - height // 2 - 24)
                right = min(max_left, center.x - board.x - width // 2 + 25)
                bottom = min(max_top, center.y - board.y - height // 2 + 25)
                if left >= right or top >= bottom:
                    continue
                search = board_image[top : bottom + height - 1, left : right + width - 1]
                scores = cv2.matchTemplate(search, color, cv2.TM_CCOEFF_NORMED, mask=mask)
                scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
                _, score, _, location = cv2.minMaxLoc(scores)
                if score < 0.5:
                    continue
                current = ranked[index].get(name)
                if current is None or score > current.score:
                    ranked[index][name] = DeployedTatari(
                        tatari,
                        float(score),
                        Rect(board.x + left + location[0], board.y + top + location[1], width, height),
                    )
        if grid.compact and any(hidden):
            if self._compact_hidden_templates is None:
                self._compact_hidden_templates = []
                unique = {tatari.name.casefold(): tatari for tatari, *_ in self.templates}
                for tatari in unique.values():
                    sprite = cv2.imread(str(tatari.image_path), cv2.IMREAD_UNCHANGED)
                    if sprite is None:
                        continue
                    for scale in (0.15, 0.17):
                        resized = cv2.resize(
                            sprite,
                            (round(sprite.shape[1] * scale), round(sprite.shape[0] * scale)),
                            interpolation=cv2.INTER_AREA,
                        )
                        mask = cv2.erode(
                            np.where(resized[:, :, 3] > 128, 255, 0).astype(np.uint8),
                            np.ones((3, 3), np.uint8),
                        )
                        if cv2.countNonZero(mask) >= 100:
                            self._compact_hidden_templates.append((tatari, resized[:, :, :3], mask))
            for tatari, color, mask in self._compact_hidden_templates:
                height, width = color.shape[:2]
                max_left = board_image.shape[1] - width + 1
                max_top = board_image.shape[0] - height + 1
                if max_left <= 0 or max_top <= 0:
                    continue
                for index, is_hidden in enumerate(hidden):
                    if not is_hidden:
                        continue
                    center = slots[index][2]
                    left = max(0, center.x - board.x - width // 2 - 24)
                    top = max(0, center.y - board.y - height // 2 - 24)
                    right = min(max_left, center.x - board.x - width // 2 + 25)
                    bottom = min(max_top, center.y - board.y - height // 2 + 25)
                    if left >= right or top >= bottom:
                        continue
                    search = board_image[top : bottom + height - 1, left : right + width - 1]
                    scores = cv2.matchTemplate(search, color, cv2.TM_CCOEFF_NORMED, mask=mask)
                    scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
                    _, score, _, location = cv2.minMaxLoc(scores)
                    name = tatari.name.casefold()
                    current = ranked[index].get(name)
                    if current is None or score > current.score:
                        ranked[index][name] = DeployedTatari(
                            tatari,
                            float(score),
                            Rect(
                                board.x + left + location[0], board.y + top + location[1],
                                width, height,
                            ),
                        )
        return tuple(
            CampaignSlot(
                row + 1,
                column + 1,
                tuple(
                    sorted(ranked[index].values(), key=lambda item: item.score, reverse=True)[:5]
                ),
                occupied[index],
                hidden[index],
            )
            for index, (row, column, center) in enumerate(slots)
        )

    def identify_slot(
        self, image: np.ndarray, row: int, column: int, element: str, *, require_badge: bool = True
    ) -> CampaignSlot:
        """Identify one newly deployed unit using the already loaded sprite templates."""
        if image.shape[:2] != (960, 540) or not (1 <= row <= 5 and 1 <= column <= 5):
            raise ValueError("Invalid campaign slot or frame")
        grid = campaign_board_grid(image)
        center = grid.center(row, column)
        badge_pixels = self._badge_pixels(image, center)
        if require_badge and badge_pixels < 50:
            return CampaignSlot(row, column, (), badge_pixels)
        board = grid.board_rect
        board_image = board.crop(image)
        ranked: dict[str, DeployedTatari] = {}
        templates = [(tatari, color, mask) for tatari, _, color, mask, _ in self.templates]
        for tatari, color, mask in templates + self._large_slot_templates:
            if tatari.element != element:
                continue
            height, width = color.shape[:2]
            if height > board_image.shape[0] or width > board_image.shape[1]:
                continue
            left = max(0, center.x - board.x - width // 2 - 24)
            top = max(0, center.y - board.y - height // 2 - 24)
            right = min(board.w - width + 1, center.x - board.x - width // 2 + 25)
            bottom = min(board.h - height + 1, center.y - board.y - height // 2 + 25)
            if left >= right or top >= bottom:
                continue
            search = board_image[top : bottom + height - 1, left : right + width - 1]
            scores = cv2.matchTemplate(search, color, cv2.TM_CCOEFF_NORMED, mask=mask)
            scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, score, _, location = cv2.minMaxLoc(scores)
            name = tatari.name.casefold()
            current = ranked.get(name)
            if current is None or score > current.score:
                ranked[name] = DeployedTatari(
                    tatari,
                    float(score),
                    Rect(board.x + left + location[0], board.y + top + location[1], width, height),
                )
        return CampaignSlot(
            row,
            column,
            tuple(sorted(ranked.values(), key=lambda item: item.score, reverse=True)[:5]),
            badge_pixels,
        )

    @staticmethod
    def _badge_pixels(image: np.ndarray, center: Point) -> int:
        crop = image[center.y - 26 : center.y - 4, center.x - 27 : center.x - 6]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        if float(np.mean(hsv[:, :, 0])) < 30 and float(np.std(hsv[:, :, 1])) < 20:
            return 0
        bright = (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 100)
        yellow_effect = (hsv[:, :, 0] >= 12) & (hsv[:, :, 0] <= 42)
        blue_background = (hsv[:, :, 0] >= 90) & (hsv[:, :, 0] <= 110) & bright
        if int(np.count_nonzero(blue_background)) >= bright.size * 2 // 3:
            # A blue campaign board can otherwise look like a badge in every empty cell.
            bright &= ~blue_background
        return int(np.count_nonzero(bright & ~yellow_effect))
