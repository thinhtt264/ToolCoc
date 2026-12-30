"""Place a proposed campaign formation directly from roster cards."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from gametool.core import Frame, FrameSource, InputController, Point
from gametool.display_profiles import RosterLayout
from gametool.features.campaign.board.assignment import campaign_board_candidate_positions
from gametool.features.campaign.card_cache import CampaignCardCache
from gametool.features.campaign.deployment.arrange import arrange_formation
from gametool.features.campaign.deployment.deploy import (
    _card_is_deployed,
    _identify_roster_card,
    _new_slot,
    _roster_feature_matcher,
    _same_roster,
    _scroll_roster,
    _visible_cards,
    _wait_for_roster,
)
from gametool.features.campaign.deployment.recall import (
    CampaignBoardDetector,
    CampaignBoardGrid,
    CampaignDeploymentCountReader,
    _drag_destination,
    _has_intermediate_board_rows,
    campaign_board_grid,
    confirm_recall_count,
)
from gametool.features.campaign.formations import FormationLookup
from gametool.features.campaign.metrics import measure
from gametool.tatari_assets import TatariReference

RECALL_STABILITY_INTERVAL_S = 0.6


@dataclass(frozen=True, slots=True)
class DirectDeploymentOutcome:
    frame: Frame
    deployed: tuple[str, ...]
    substitutions: tuple[tuple[str, str], ...] = ()


@dataclass(slots=True)
class DragTiming:
    backend: str = ""
    successes: int = 0
    wgc_misses: int = 0
    recovery: bool = False
    response_s: float = 0.2
    quick_retry: bool = False

    def select(self, backend: str) -> None:
        if self.backend != backend:
            self.backend = backend
            self.successes = 0
            self.recovery = False
            self.response_s = 0.2
            self.quick_retry = False

    @property
    def duration_ms(self) -> int:
        if self.backend == "wgc":
            if self.recovery:
                return 150 if self.quick_retry else 900
            # Space out PostMessage moves from the first card, including after recall.
            return 150
        return 900 - 100 * min(3, self.successes // 2)

    @property
    def hold_ms(self) -> int:
        if self.recovery:
            return 200
        if self.wgc_misses <= 1:
            return 160
        return 180 if self.wgc_misses == 2 else 200

    @property
    def miss_check_s(self) -> float:
        return min(1.5, max(0.6, 3 * self.response_s))

    def feedback(
        self, verified: bool, latency: float, *, missed: bool = False, stable_miss: bool = False
    ) -> None:
        if missed and self.backend == "wgc":
            self.quick_retry = not self.recovery and stable_miss
            self.wgc_misses += 1
            self.recovery = True
            self.successes = 0
            return
        self.recovery = False
        if verified:
            self.response_s = max(latency, 0.75 * self.response_s + 0.25 * latency)
        if verified and latency < 0.45:
            self.successes += 1
        else:
            self.successes = 0


class DropOffsets:
    """Learn only from confirmed retries on distinct cells in the same layout."""

    def __init__(self) -> None:
        self.samples: dict[tuple[CampaignBoardGrid, int], set[tuple[int, int]]] = {}

    def order(self, grid: CampaignBoardGrid) -> tuple[int, int, int]:
        for offset in (1, 2):
            if len(self.samples.get((grid, offset), ())) >= 2:
                return (offset, 0, 3 - offset)
        return (0, 1, 2)

    def confirm(self, grid: CampaignBoardGrid, cell: tuple[int, int], offset: int) -> None:
        if offset:
            self.samples.pop((grid, 3 - offset), None)
            self.samples.setdefault((grid, offset), set()).add(cell)

    def missed(self, grid: CampaignBoardGrid, offset: int) -> None:
        self.samples.pop((grid, offset), None)


def _fresh(frame: Frame | None, previous: Frame) -> bool:
    if frame is None:
        return False
    # Offline replay sources can use a zero clock.
    if frame.timestamp == previous.timestamp == 0:
        return frame is not previous
    return frame.timestamp > previous.timestamp and 0 <= time.monotonic() - frame.timestamp <= 1.5


def _same_card(before: np.ndarray, after: np.ndarray, point: Point) -> bool:
    x, y = point.x, point.y
    return np.array_equal(
        before[y - 46 : y + 48, x - 40 : x + 40], after[y - 46 : y + 48, x - 40 : x + 40]
    )


def _drag_refresh_issue(
    before: Frame, fresh: Frame | None, point: Point, layout: RosterLayout | None = None
) -> str | None:
    """Check continuity of an already verified card without trusting a new label."""
    if fresh is None:
        return "missing_frame"
    if not _fresh(fresh, before):
        return "stale"
    if time.monotonic() - fresh.timestamp > 0.15:
        return "refresh_too_old"
    if not any(
        abs(p.x - point.x) <= 3 and p.y == point.y for p in _visible_cards(fresh.image, layout)
    ):
        return "card_moved"
    if _card_is_deployed(fresh.image, point):
        return "card_unavailable"
    # Ignore animated borders. Bound both overall drift and localized changes
    # in the portrait so a small sparkle cannot restart the entire scan.
    x, y = point.x, point.y
    diff = cv2.absdiff(
        before.image[y - 28 : y + 28, x - 28 : x + 28],
        fresh.image[y - 28 : y + 28, x - 28 : x + 28],
    )
    if float(diff.mean()) > 4 or np.mean(diff.max(axis=2) > 30) > 0.04:
        return "portrait_changed"
    return None


class DirectDeploymentError(RuntimeError):
    def __init__(self, message: str, frame: Frame, diagnostics: dict[str, object]):
        super().__init__(message)
        self.frame = frame
        self.diagnostics = diagnostics


class MissingTatariError(DirectDeploymentError):
    """No matching units after a complete, readable roster scan."""

    def describe(self, stage: str, team: str) -> str:
        missing = self.diagnostics["missing"]
        assert isinstance(missing, list)
        names = "\n".join(f"• {unit['name']} T{unit['tier']}" for unit in missing)
        return (
            f"Đã dừng ở ải {stage} · {team}\n\n"
            "Không tìm thấy các Tatari sau hoặc dạng tiến hóa tương ứng trong túi\n"
            f"{names}\n\nVui lòng kiểm tra lại danh sách Tatari."
        )


def _quick_cached_roster_agreement(
    image: np.ndarray,
    point: Point,
    board: CampaignBoardDetector,
    element: str,
    cached: tuple[str, int],
) -> TatariReference | None:
    portrait = image[point.y - 40 : point.y + 40, point.x - 40 : point.x + 40]
    if portrait.shape != (80, 80, 3):
        return None
    templates = board._quick_roster_templates
    if element not in templates:
        templates[element] = [
            (
                tatari,
                cv2.resize(color, (round(color.shape[1] / 2), round(color.shape[0] / 2))),
                cv2.resize(
                    mask,
                    (round(mask.shape[1] / 2), round(mask.shape[0] / 2)),
                    interpolation=cv2.INTER_NEAREST,
                ),
                color,
                mask,
            )
            for tatari, _, color, mask, _ in board.templates
            if tatari.element == element
        ]
    coarse_portrait = cv2.resize(portrait, (40, 40), interpolation=cv2.INTER_AREA)
    grouped: dict[
        tuple[str, int], list[tuple[TatariReference, np.ndarray, np.ndarray, np.ndarray, np.ndarray]]
    ] = {}
    for template in templates[element]:
        tatari = template[0]
        grouped.setdefault((tatari.family.casefold(), tatari.tier), []).append(template)
    representatives = [samples[len(samples) // 2] for samples in grouped.values()]
    leading: dict[tuple[str, int], float] = {}
    for tatari, color, mask, _, _ in representatives:
        if color.shape[0] > 40 or color.shape[1] > 40:
            continue
        scores = cv2.matchTemplate(coarse_portrait, color, cv2.TM_CCOEFF_NORMED, mask=mask)
        leading[tatari.family.casefold(), tatari.tier] = float(
            np.nanmax(np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0))
        )
    shortlisted = {
        key for key, _ in sorted(leading.items(), key=lambda item: item[1], reverse=True)[:5]
    }
    if cached not in shortlisted:
        return None
    ranked: dict[tuple[str, int], tuple[float, TatariReference]] = {}
    for key in shortlisted:
        for tatari, color, mask, _, _ in grouped[key]:
            if color.shape[0] > 40 or color.shape[1] > 40:
                continue
            scores = cv2.matchTemplate(coarse_portrait, color, cv2.TM_CCOEFF_NORMED, mask=mask)
            score = float(
                np.nanmax(np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0))
            )
            if key not in ranked or score > ranked[key][0]:
                ranked[key] = (score, tatari)
    ordered = sorted(ranked.items(), key=lambda item: item[1][0], reverse=True)
    if len(ordered) < 2 or ordered[0][0] != cached:
        return None
    if ordered[0][1][0] < 0.4 or ordered[0][1][0] - ordered[1][1][0] < 0.045:
        return None
    shortlisted = {key for key, _ in ordered[:3]}
    full_scores: dict[tuple[str, int], float] = {}
    for tatari, _, _, color, mask in templates[element]:
        key = (tatari.family.casefold(), tatari.tier)
        if key not in shortlisted:
            continue
        scores = cv2.matchTemplate(portrait, color, cv2.TM_CCOEFF_NORMED, mask=mask)
        score = float(np.nanmax(np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)))
        full_scores[key] = max(score, full_scores.get(key, -1.0))
    full_ordered = sorted(full_scores.items(), key=lambda item: item[1], reverse=True)
    if (
        len(full_ordered) < 2
        or full_ordered[0][0] != cached
        or full_ordered[0][1] - full_ordered[1][1] < 0.05
    ):
        return None
    return ordered[0][1][1]


def _confirmed_roster_card(
    before: np.ndarray,
    after: np.ndarray,
    point: Point,
    board: CampaignBoardDetector,
    element: str,
    card_cache: CampaignCardCache | None,
) -> TatariReference | None:
    """Require stable visual identity before a cached roster label can drive a drag."""
    if isinstance(card_cache, CampaignCardCache):
        first_cached = card_cache.match(before, point, "available", element)
        second_cached = card_cache.match(after, point, "available", element)
        if first_cached is not None and first_cached == second_cached:
            indexed = None
            if 50 <= point.x <= after.shape[1] - 60:
                indexed = board.portraits.identify(after, point, element)
            if indexed and (indexed.family.casefold(), indexed.tier) == first_cached:
                return indexed
            quick = (
                None
                if indexed
                else _quick_cached_roster_agreement(after, point, board, element, first_cached)
            )
            if quick is None:
                observed = _identify_roster_card(after, point, board, element, None)
            else:
                geometric = _roster_feature_matcher(board).match(after, point, element)
                if geometric is None or (geometric.family.casefold(), geometric.tier) == first_cached:
                    return quick
                observed = geometric
            if observed is None:
                return None
            if (observed.family.casefold(), observed.tier) != first_cached:
                card_cache.discard_available(*first_cached, element)
            return observed
    first = _identify_roster_card(before, point, board, element, None)
    second = _identify_roster_card(after, point, board, element, None)
    if first is not None and second is not None:
        return second if (first.family, first.tier) == (second.family, second.tier) else None
    return None


def _available_roster_card(
    image: np.ndarray,
    board: CampaignBoardDetector,
    element: str,
    card: TatariReference,
    layout: RosterLayout | None = None,
) -> Point | None:
    for point in _visible_cards(image, layout):
        if not _fully_visible(image, point) or _card_is_deployed(image, point):
            continue
        found = _identify_roster_card(image, point, board, element, None)
        if found is not None and (found.name, found.tier) == (card.name, card.tier):
            return point
    return None


def _confirmed_new_slot(
    before: np.ndarray,
    after: np.ndarray,
    board: CampaignBoardDetector,
    target: tuple[int, int],
    card: TatariReference,
) -> tuple[int, int] | None:
    return _confirmed_new_slot_evidence(before, after, board, target, card)[0]


def _confirmed_new_slot_evidence(
    before: np.ndarray,
    after: np.ndarray,
    board: CampaignBoardDetector,
    target: tuple[int, int],
    card: TatariReference,
) -> tuple[tuple[int, int] | None, bool | None]:
    observed = _new_slot(before, after, board)
    slot = board.identify_slot(after, target[0], target[1], card.element, require_badge=False)
    if slot.candidates:
        best = slot.candidates[0]
        other_score = max(
            (candidate.score for candidate in slot.candidates if candidate.tatari.family != best.tatari.family),
            default=0.0,
        )
        grid = campaign_board_grid(after)
        match_center = best.rect.center
        distances = sorted(
            (
                (match_center.x - grid.center(row, column).x) ** 2
                + (match_center.y - grid.center(row, column).y) ** 2,
                (row, column),
            )
            for row in range(1, 6)
            for column in range(1, 6)
        )
        nearest_target = distances[0][1] == target and distances[0][0] < distances[1][0]
        centered_match = nearest_target and distances[0][0] * 16 < distances[1][0]
        if nearest_target and best.score - other_score >= 0.05 and best.score >= 0.44:
            if best.tatari.family == card.family:
                return target, True
            if centered_match and best.score >= 0.6:
                return None, False
        if (
            nearest_target
            and observed == target
            and best.tatari.family != card.family
            and best.score >= 0.4
            and centered_match
        ):
            if any(
                candidate.tatari.family == card.family
                and best.score - candidate.score <= 0.05
                for candidate in slot.candidates
            ):
                return observed, None
            return None, None
    if observed is None and _overlapping_target_badge(before, after, board, target):
        return target, None
    return observed, None


def _cell_changes(before: np.ndarray, after: np.ndarray) -> list[dict[str, object]]:
    before_grid = campaign_board_grid(before)
    after_grid = campaign_board_grid(after)
    changed: list[dict[str, object]] = []
    for row in range(1, 6):
        for column in range(1, 6):
            previous = before_grid.center(row, column)
            current = after_grid.center(row, column)
            old_crop = before[previous.y - 45 : previous.y + 15, previous.x - 25 : previous.x + 25]
            new_crop = after[current.y - 45 : current.y + 15, current.x - 25 : current.x + 25]
            difference = float(np.mean(cv2.absdiff(old_crop, new_crop)))
            if difference >= 20:
                changed.append({"row": row, "column": column, "difference": round(difference, 1)})
    return changed


def _target_is_only_changed_open_slot(
    before: np.ndarray,
    after: np.ndarray,
    target: tuple[int, int],
    occupied: set[tuple[int, int]],
) -> bool:
    before_grid = campaign_board_grid(before)
    after_grid = campaign_board_grid(after)
    if target in occupied or before_grid != after_grid:
        return False
    changes = {}
    for row in range(1, 6):
        for column in range(1, 6):
            if (row, column) in occupied:
                continue
            previous = before_grid.center(row, column)
            current = after_grid.center(row, column)
            old_crop = before[previous.y - 30 : previous.y + 10, previous.x - 20 : previous.x + 20]
            new_crop = after[current.y - 30 : current.y + 10, current.x - 20 : current.x + 20]
            changes[row, column] = float(np.mean(cv2.absdiff(old_crop, new_crop)))
    target_change = changes[target]
    return target_change >= 8 and all(
        target_change >= 2 * change
        for slot, change in changes.items()
        if slot != target
    )


def _confirmed_drag_position(
    before: np.ndarray,
    after: np.ndarray,
    target: tuple[int, int],
    occupied: set[tuple[int, int]],
    card_point: Point,
    expected_count: int,
    count_reader: CampaignDeploymentCountReader,
) -> bool:
    return (
        count_reader.read(after) == expected_count
        and _card_is_deployed(after, card_point)
        and _target_is_only_changed_open_slot(before, after, target, occupied)
    )


def _same_checked_portrait(before: np.ndarray, after: np.ndarray, point: Point) -> bool:
    """Compare texture outside the green checkmark, allowing the game to dim the card."""
    x, y = point.x, point.y
    if x < 35 or x + 35 > before.shape[1]:
        return False
    regions = (
        np.s_[y - 35 : y - 20, x - 35 : x + 35],
        np.s_[y - 20 : y + 15, x - 35 : x - 20],
        np.s_[y - 20 : y + 15, x + 20 : x + 35],
    )
    original = np.concatenate([before[region].ravel() for region in regions])
    checked = np.concatenate([after[region].ravel() for region in regions])
    if original.std() < 10 or checked.std() < 5:
        return False
    return bool(cv2.matchTemplate(checked, original, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.9)


def _verified_placement(
    before: Frame,
    after: Frame,
    board: CampaignBoardDetector,
    target: tuple[int, int],
    occupied: set[tuple[int, int]],
    point: Point,
    card: TatariReference,
    expected_count: int,
    count_reader: CampaignDeploymentCountReader,
) -> bool:
    # A timed, fresh frame establishes the checked card belongs to this drag.
    if not before.timestamp or not _fresh(after, before):
        return False
    if not _confirmed_drag_position(
        before.image, after.image, target, occupied, point, expected_count, count_reader
    ) or not _same_checked_portrait(before.image, after.image, point):
        return False
    observed = _new_slot(before.image, after.image, board)
    if observed is not None and observed != target and observed not in occupied:
        return False
    # A competing family on the board must still go through full verification.
    center = campaign_board_grid(after.image).center(*target)
    crop = after.image[center.y - 50 : center.y + 15, center.x - 30 : center.x + 30]
    found = board.portraits.match(crop, card.element)
    return found is None or found.family == card.family


def _checked_drag_identity(
    before: np.ndarray,
    after: np.ndarray,
    board: CampaignBoardDetector,
    target: tuple[int, int],
    point: Point,
    expected: TatariReference,
) -> TatariReference | None:
    if not _card_is_deployed(after, point):
        return None
    checked = _identify_roster_card(after, point, board, expected.element)
    if checked is None or checked.family == expected.family:
        return None
    _, verified = _confirmed_new_slot_evidence(before, after, board, target, checked)
    return checked if verified else None


def _complete_direct_board_positions(
    image: np.ndarray,
    board: CampaignBoardDetector,
    targets: set[tuple[int, int]],
) -> bool:
    """Check final positions after roster identity and deployment count were confirmed."""
    if image.shape[:2] != (960, 540):
        return False
    visible, hidden = campaign_board_candidate_positions(image, board)
    return (visible | hidden) == targets


def _overlapping_target_badge(
    before: np.ndarray,
    after: np.ndarray,
    board: CampaignBoardDetector,
    target: tuple[int, int],
) -> bool:
    """Confirm a new target badge when its sprite also colors a neighboring slot."""
    grid = campaign_board_grid(after)
    if campaign_board_grid(before) != grid:
        return False
    new_badges: list[tuple[int, int, int]] = []
    for row in range(1, 6):
        for column in range(1, 6):
            center = grid.center(row, column)
            before_pixels = board._badge_pixels(before, center)
            after_pixels = board._badge_pixels(after, center)
            if before_pixels < 50 <= after_pixels:
                new_badges.append((row, column, after_pixels))
    target_pixels = next(
        (pixels for row, column, pixels in new_badges if (row, column) == target), None
    )
    if target_pixels is None or len(new_badges) < 2:
        return False
    if any(
        abs(row - target[0]) + abs(column - target[1]) != 1
        or target_pixels - pixels < 20
        for row, column, pixels in new_badges
        if (row, column) != target
    ):
        return False

    def visual_change(row: int, column: int) -> float:
        center = grid.center(row, column)
        old_crop = before[center.y - 45 : center.y + 15, center.x - 25 : center.x + 25]
        new_crop = after[center.y - 45 : center.y + 15, center.x - 25 : center.x + 25]
        return float(np.mean(cv2.absdiff(old_crop, new_crop)))

    target_change = visual_change(*target)
    return target_change >= 50 and all(
        target_change >= 2 * visual_change(row, column)
        for row, column, _ in new_badges
        if (row, column) != target
    )


def _diagnose_drags(
    drag_attempts: list[tuple[str, int, int, Point, Point, Frame, Frame]],
    count_reader: CampaignDeploymentCountReader | None = None,
) -> list[dict[str, object]]:
    attempts: list[dict[str, object]] = []
    for name, row, column, source_point, destination, before, after in drag_attempts:
        changed_cells = _cell_changes(before.image, after.image)
        camera_transition = (
            campaign_board_grid(before.image) != campaign_board_grid(after.image)
            or len(changed_cells) > 8
        )
        attempts.append(
            {
                "name": name,
                "target": [row, column],
                "source": [source_point.x, source_point.y],
                "destination": [destination.x, destination.y],
                "count_before": count_reader.read(before.image) if count_reader else None,
                "count_after": count_reader.read(after.image) if count_reader else None,
                "card_checked_before": _card_is_deployed(before.image, source_point),
                "card_checked_after": _card_is_deployed(after.image, source_point),
                "camera_transition": camera_transition,
                "target_changed": (
                    None
                    if camera_transition
                    else any(
                        cell["row"] == row and cell["column"] == column for cell in changed_cells
                    )
                ),
                "changed_cells": changed_cells,
            }
        )
    return attempts


def formation_signature(lookup: FormationLookup) -> tuple[tuple[int, int, str], ...]:
    """Identify a board layout independently of its campaign stage."""
    return tuple(
        (placement.row, placement.column, placement.tatari.family.casefold())
        for placement in lookup.positions
    )


def should_rebuild_formation(
    deployed: tuple[tuple[int, int, str], ...] | None,
    proposed: tuple[tuple[int, int, str], ...],
) -> bool:
    return deployed is None or deployed != proposed


def _fully_visible(image: np.ndarray, point: Point) -> bool:
    return 50 <= point.x <= int(image.shape[1]) - 60


@lru_cache(maxsize=1)
def _filter_regions() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    yy, xx = np.ogrid[-29:30, -29:30]
    radius = xx * xx + yy * yy
    ring = (radius >= 23 * 23) & (radius <= 29 * 29)
    sectors = ((np.arctan2(yy, xx) * 4 / np.pi + 4).astype(int) % 8)[ring]
    return ring, sectors, radius >= 30 * 30


def _selected_elements(image: np.ndarray) -> tuple[int, ...]:
    if image.shape[:2] != (960, 540):
        return ()
    ring, sectors, outside = _filter_regions()
    strip = image[806:865, 91:390]
    hue, saturation, value = cv2.split(cv2.cvtColor(strip, cv2.COLOR_BGR2HSV))
    white = (cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY) > 200) & (saturation < 80)
    gold = (hue >= 15) & (hue <= 38) & (saturation >= 80) & (value >= 185)
    highlight = white | gold
    selected = []
    for x in (120, 180, 240, 300, 360):
        left = x - 120
        patch = highlight[:, left : left + 59]
        pixels = patch[ring]
        # The selected ring pulses between white and gold. Reject a flash or solid overlay.
        if (
            np.count_nonzero(pixels) >= 300
            and np.count_nonzero(patch[outside]) < 200
            and np.bincount(sectors[pixels], minlength=8).min() >= 12
        ):
            selected.append(x)
    return tuple(selected)


def _element_filter_selected(image: np.ndarray, x: int) -> bool:
    return _selected_elements(image) == (x,)


def _wait_for_element_filter(
    source: FrameSource,
    controller: InputController,
    before: Frame,
    x: int,
    should_stop: Callable[[], bool],
) -> Frame:
    already_selected = _element_filter_selected(before.image, x)
    controller.tap(Point(x, 835))
    deadline = time.monotonic() + 6
    next_retry = time.monotonic() + 1
    while time.monotonic() < deadline:
        if should_stop():
            raise InterruptedError("Campaign deployment stopped")
        frame = source.latest()
        if frame is not None:
            selected = _element_filter_selected(frame.image, x)
            changed = not _same_roster(before.image, frame.image)
            if selected and (already_selected or changed):
                return _wait_for_roster(source, frame)
            if not selected and time.monotonic() >= next_retry:
                controller.tap(Point(x, 835))
                next_retry = time.monotonic() + 1
        time.sleep(0.05)
    raise RuntimeError("Campaign element filter did not switch")


def _recover_filter(
    source: FrameSource,
    controller: InputController,
    frame: Frame,
    x: int,
    count: int,
    reader: CampaignDeploymentCountReader,
    should_stop: Callable[[], bool],
    confirmed: Frame | None = None,
    layout: RosterLayout | None = None,
) -> Frame:
    """Recover the selected tab without recalling cards already placed."""
    started = time.monotonic()
    last = frame
    prior = _selected_elements(frame.image)
    previous_roster = confirmed.image if confirmed is not None else None
    tapped = False
    for poll in range(32):
        if should_stop():
            raise InterruptedError("Campaign deployment stopped")
        if time.monotonic() - started >= 2:
            break
        fresh = source.latest()
        if fresh is None or not _fresh(fresh, last):
            time.sleep(0.03)
            continue
        last = fresh
        observed = reader.read(fresh.image)
        if observed is None:
            continue
        if observed != count:
            raise DirectDeploymentError(
                "Campaign count changed during filter recovery", fresh,
                {"expected_count": count, "observed_count": observed},
            )
        selected = _selected_elements(fresh.image)
        if selected == (x,):
            unchanged = previous_roster is not None and _same_roster(previous_roster, fresh.image)
            ready = not prior or unchanged or not _same_roster(frame.image, fresh.image)
            if ready and _visible_cards(fresh.image, layout):
                measure("filter_recovery", result="reselected" if tapped else "rechecked")
                return fresh
        elif not tapped and poll >= 1 and len(selected) <= 1 and _visible_cards(fresh.image, layout):
            controller.tap(Point(x, 835))
            tapped = True
        time.sleep(0.03)
    measure("filter_recovery", result="unconfirmed")
    raise DirectDeploymentError(
        "Campaign element filter unconfirmed", last,
        {"expected_filter_x": x, "expected_count": count, "reselected": tapped},
    )


def _wait_for_drag_count(
    source: FrameSource,
    reader: CampaignDeploymentCountReader,
    count: int,
    before: Frame,
    point: Point,
    filter_x: int,
    timing: DragTiming,
    should_stop: Callable[[], bool],
) -> tuple[Frame, bool, bool]:
    """Return early only with fresh evidence of a placement or a stable, untouched card."""
    started = time.perf_counter()
    returned = time.monotonic()
    current = before
    accepted = False
    unchanged = 0
    polls = 0
    while polls < 240 and time.monotonic() - returned < 1.8:
        if should_stop():
            raise InterruptedError("Campaign deployment stopped")
        polls += 1
        frame = source.latest()
        if (
            frame is None
            or not _fresh(frame, current)
            or (frame.timestamp and frame.timestamp < returned)
        ):
            unchanged = 0
            time.sleep(0.03)
            continue
        current = frame
        observed = reader.read(frame.image)
        if observed == count + 1:
            accepted = True
            break
        if (
            timing.backend == "wgc"
            and getattr(source, "last_backend", None) == "wgc"
            and frame.timestamp >= returned + timing.miss_check_s
            and observed == count
            and _same_card(before.image, frame.image, point)
            and _element_filter_selected(frame.image, filter_x)
            and not _card_is_deployed(frame.image, point)
        ):
            unchanged += 1
            if unchanged >= 3:
                break
        else:
            unchanged = 0
        if not frame.timestamp and polls >= 12:
            break
        if timing.backend != "wgc":
            time.sleep(0.03)
    stable_miss = unchanged >= 3
    measure(
        "count_wait", started, polls=polls, accepted=accepted, expected=count + 1,
        stable_miss=stable_miss, miss_check_ms=round(timing.miss_check_s * 1000),
    )
    return current, accepted, stable_miss


def _wait_for_deployment_layout(
    frame: Frame,
    source: FrameSource,
    controller: InputController,
    count_reader: CampaignDeploymentCountReader,
    should_stop: Callable[[], bool],
) -> Frame:
    """Wait for the collapsed roster layout used by the deployment controls."""
    current = source.latest()
    deadline = time.monotonic() + 3
    collapse_requested = False
    while True:
        if should_stop():
            raise InterruptedError("Campaign deployment stopped")
        if current is None:
            if time.monotonic() >= deadline:
                raise DirectDeploymentError("No fresh deployment frame", frame, {})
            time.sleep(0.05)
            current = source.latest()
            continue
        if count_reader.read(current.image) is not None:
            return current
        if time.monotonic() >= deadline:
            raise DirectDeploymentError("Campaign deployment count is unreadable", current, {})
        if (
            not collapse_requested
            and current.image.shape[:2] == (960, 540)
            and count_reader.read(current.image[492:521, 190:245]) is not None
        ):
            controller.tap(Point(495, 773))
            collapse_requested = True
        time.sleep(0.05)
        current = source.latest()


def deploy_formation_direct(
    frame: Frame,
    lookup: FormationLookup,
    source: FrameSource,
    controller: InputController,
    board: CampaignBoardDetector,
    count_reader: CampaignDeploymentCountReader,
    *,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[str], None] = lambda _message: None,
    card_cache: CampaignCardCache | None = None,
    max_duration_s: float = 300,
    verify_board: bool = False,
    layout: RosterLayout | None = None,
) -> DirectDeploymentOutcome:
    """Recall once, then drag each identified roster card to its proposed cell."""
    if lookup.formation is None:
        raise ValueError("Campaign formation is missing")
    targets = {placement.tatari.family.casefold(): placement for placement in lookup.positions}
    if len(targets) != len(lookup.positions):
        raise ValueError("Campaign formation contains duplicate Tatari families")
    drag = getattr(controller, "drag", None)
    if not callable(drag):
        raise TypeError("Direct drag input is unavailable")
    if should_stop():
        raise InterruptedError("Campaign deployment stopped")
    frame = _wait_for_deployment_layout(frame, source, controller, count_reader, should_stop)

    on_progress("Đang thu hồi toàn bộ Tatari")
    for attempt in range(2):
        recall_started = time.perf_counter()
        if attempt:
            on_progress("Đang thử thu hồi lại toàn bộ Tatari")
        controller.tap(Point(505, 443))
        cleared = confirm_recall_count(
            source,
            count_reader,
            0,
            timeout_s=6,
            should_stop=should_stop,
            stable_for_s=RECALL_STABILITY_INTERVAL_S,
        )
        measure(
            "recall",
            recall_started,
            attempt=attempt + 1,
            accepted=cleared.verified,
            observed=cleared.count,
        )
        if cleared.stopped or cleared.verified or cleared.frame is None or cleared.count is None:
            break
    if cleared.stopped:
        raise InterruptedError("Campaign deployment stopped")
    if not cleared.verified or cleared.frame is None:
        raise DirectDeploymentError(
            "Recall all did not clear the campaign board",
            cleared.frame or frame,
            {"expected_count": 0, "observed_count": cleared.count, "readings": cleared.readings},
        )

    current = cleared.frame
    timing = DragTiming()
    offsets = DropOffsets()
    count = 0
    deployed: list[str] = []
    occupied_slots: set[tuple[int, int]] = set()
    substitutions: list[tuple[str, str]] = []
    drag_attempts: list[tuple[str, int, int, Point, Point, Frame, Frame]] = []
    deferred_slots: list[dict[str, object]] = []
    deadline = time.monotonic() + max_duration_s
    for group in lookup.groups:
        wanted = {family.family.casefold(): family.placements[0] for family in group.families}
        seen_alternates: dict[str, set[str]] = {}
        if should_stop():
            raise InterruptedError("Campaign deployment stopped")
        on_progress(f"Đang tìm hệ {group.element}: {len(wanted)} Tatari")
        filter_started = time.perf_counter()
        filter_x = {"water": 120, "fire": 180, "grass": 240, "rock": 300, "lightning": 360}[
            group.element
        ]
        current = _wait_for_element_filter(
            source,
            controller,
            current,
            filter_x,
            should_stop,
        )
        measure("filter", filter_started, element=group.element)
        observed_count = count_reader.read(current.image)
        if observed_count != count:
            raise DirectDeploymentError(
                "Campaign deployment count changed while switching elements",
                current,
                {"expected_count": count, "observed_count": observed_count},
            )
        seen_cards: list[np.ndarray] = []
        confirmed_filter = current
        direction = -1
        final_rescan = False
        consecutive_rescans = 0
        scan_complete = False
        identified_card = False
        unreadable_card = False
        for _ in range(160):
            if not wanted:
                break
            if should_stop():
                raise InterruptedError("Campaign deployment stopped")
            if time.monotonic() >= deadline:
                raise RuntimeError("Direct deployment timed out")
            fresh = source.latest()
            if fresh is None:
                time.sleep(0.05)
                continue
            current = fresh
            observed_count = count_reader.read(current.image)
            if observed_count != count:
                raise DirectDeploymentError(
                    "Campaign deployment count changed while scanning roster",
                    current,
                    {"expected_count": count, "observed_count": observed_count},
                )
            selected = _selected_elements(current.image)
            if selected == (filter_x,):
                confirmed_filter = current
            elif selected or not _same_roster(confirmed_filter.image, current.image):
                confirmed_filter = _recover_filter(
                    source, controller, current, filter_x, count, count_reader, should_stop,
                    confirmed_filter, layout,
                )
                seen_cards.clear()
                direction = -1
                final_rescan = False
                continue
            board.portraits.native = (
                (current.image, current.roster_strip) if current.roster_strip is not None else None
            )
            cards = _visible_cards(current.image, layout)
            scan_started = time.perf_counter()
            measure("scan", element=group.element, visible=len(cards), remaining=len(wanted))
            if not cards:
                raise RuntimeError("Campaign roster is unrecognized")
            placed = False
            rescan: str | None = None
            for point in cards:
                if not _fully_visible(current.image, point):
                    measure("edge_deferred", element=group.element, x=point.x)
                    continue
                if _card_is_deployed(current.image, point):
                    continue
                portrait = cv2.resize(
                    current.image[point.y - 25 : point.y + 25, point.x - 25 : point.x + 25],
                    (16, 16),
                    interpolation=cv2.INTER_AREA,
                )
                if any(float(np.mean(cv2.absdiff(portrait, seen))) < 8 for seen in seen_cards):
                    continue
                cached = (
                    card_cache.match(current.image, point, "available", group.element)
                    if card_cache is not None
                    else None
                )
                card = _identify_roster_card(
                    current.image, point, board, group.element, card_cache if cached else None
                )
                if card is None:
                    unreadable_card = True
                    continue
                identified_card = True
                seen_cards.append(portrait)
                family = card.family.casefold()
                if family not in wanted:
                    if cached is None:
                        continue
                    uncached = _identify_roster_card(current.image, point, board, group.element, None)
                    if uncached is None or uncached.family.casefold() not in wanted:
                        continue
                if should_stop():
                    raise InterruptedError("Campaign deployment stopped")
                candidate_image = current.image
                timing.select(getattr(source, "last_backend", "unknown"))
                stability_started = time.perf_counter()
                for _ in range(2):
                    if should_stop():
                        raise InterruptedError("Campaign deployment stopped")
                    fresh = source.latest()
                    if fresh is None or not _fresh(fresh, current):
                        rescan = "stale"
                        break
                    fresh_portrait = cv2.resize(
                        fresh.image[point.y - 25 : point.y + 25, point.x - 25 : point.x + 25],
                        (16, 16),
                        interpolation=cv2.INTER_AREA,
                    )
                    if (
                        _card_is_deployed(fresh.image, point)
                        or not any(
                            abs(visible.x - point.x) <= 3 and visible.y == point.y
                            for visible in _visible_cards(fresh.image, layout)
                        )
                        or float(np.mean(cv2.absdiff(portrait, fresh_portrait))) >= 12
                    ):
                        current = fresh
                        rescan = "unstable_card"
                        break
                    current = fresh
                if rescan:
                    break
                measure("stability", stability_started)
                board.portraits.native = (
                    (current.image, current.roster_strip)
                    if current.roster_strip is not None
                    else None
                )
                confirmed_card: TatariReference | None
                if cached is None and _same_card(candidate_image, current.image, point):
                    confirmed_card = card
                    measure("reuse", element=group.element)
                else:
                    confirmed_card = _confirmed_roster_card(
                        candidate_image, current.image, point, board, group.element, card_cache
                    )
                if confirmed_card is None:
                    rescan = "unconfirmed_identity"
                    break
                card = confirmed_card
                family = card.family.casefold()
                if family not in wanted:
                    continue
                placement = wanted[family]
                seen_alternates.setdefault(family, set()).add(f"{card.name} T{card.tier}")
                measure("scan_to_candidate", scan_started, family=family)
                card_frame = current
                accepted = False
                identity_verified = False
                redirected = False
                offset_order = (0, 1, 2)
                for drag_number in range(3):
                    before = current
                    if (
                        getattr(source, "last_backend", "unknown") == "wgc"
                        and before.timestamp
                        and time.monotonic() - before.timestamp > 0.15
                    ):
                        refreshed = source.latest()
                        rescan = _drag_refresh_issue(before, refreshed, point, layout)
                        if rescan or refreshed is None:
                            break
                        before = current = refreshed
                        measure("reuse", element=group.element, family=family, reason="drag_refresh")
                    grid = (
                        campaign_board_grid(before.image)
                        if count
                        else CampaignBoardGrid(False, _has_intermediate_board_rows(before.image))
                    )
                    if drag_number == 0 and count:
                        offset_order = offsets.order(grid)
                    offset = offset_order[drag_number]
                    attempt_destination = _drag_destination(
                        grid, placement.row, placement.column, count, offset
                    )
                    if should_stop():
                        raise InterruptedError("Campaign deployment stopped")
                    timing.select(getattr(source, "last_backend", "unknown"))
                    age = time.monotonic() - before.timestamp if before.timestamp else 0
                    if count_reader.read(before.image) != count:
                        raise DirectDeploymentError(
                            "Campaign count changed or card unavailable", before, {}
                        )
                    selected = _selected_elements(before.image)
                    if selected != (filter_x,):
                        if not selected and _same_roster(confirmed_filter.image, before.image):
                            measure("filter_recovery", result="stable_roster")
                        else:
                            confirmed_filter = _recover_filter(
                                source, controller, before, filter_x, count, count_reader,
                                should_stop, confirmed_filter, layout,
                            )
                            direction = -1
                            final_rescan = False
                            rescan = "filter_changed"
                            break
                    if _card_is_deployed(before.image, point):
                        raise DirectDeploymentError("Campaign card unavailable", before, {})
                    if age > 1.5:
                        rescan = "drag_frame_too_old"
                        break
                    action = "Đang kéo lại" if drag_number else "Đang kéo"
                    on_progress(f"{action} {card.name} vào ô {placement.row}-{placement.column}")
                    if should_stop():
                        raise InterruptedError("Campaign deployment stopped")
                    started = time.perf_counter()
                    hold_ms = timing.hold_ms if timing.backend == "wgc" else None
                    if hold_ms is None:
                        drag(point, attempt_destination, timing.duration_ms)
                    else:
                        drag(point, attempt_destination, timing.duration_ms, hold_ms=hold_ms)
                    measure(
                        "drag",
                        started,
                        backend=timing.backend,
                        duration_ms=timing.duration_ms,
                        hold_ms=hold_ms,
                        offset=offset,
                        start=[point.x, point.y],
                        end=[attempt_destination.x, attempt_destination.y],
                        family=family,
                        slot=[placement.row, placement.column],
                        attempt=drag_number + 1,
                        age_ms=round(age * 1000),
                    )
                    confirming = time.perf_counter()
                    current, accepted, stable_miss = _wait_for_drag_count(
                        source, count_reader, count, before, point, filter_x, timing, should_stop
                    )
                    response_s = time.perf_counter() - confirming
                    drag_attempts.append(
                        (
                            card.name,
                            placement.row,
                            placement.column,
                            point,
                            attempt_destination,
                            Frame(before.image, before.timestamp, before.index),
                            Frame(current.image, current.timestamp, current.index),
                        )
                    )
                    if accepted:
                        target_slot = (placement.row, placement.column)
                        position_verified = _verified_placement(
                            before, current, board, target_slot, occupied_slots, point, card,
                            count + 1, count_reader,
                        )
                        if position_verified:
                            break
                        observed_slot, slot_identity = _confirmed_new_slot_evidence(
                            before.image, current.image, board, target_slot, card
                        )
                        identity_verified = slot_identity is True
                        wrong_identity = slot_identity is False
                        position_verified = (
                            not wrong_identity
                            and _confirmed_drag_position(
                                before.image,
                                current.image,
                                target_slot,
                                occupied_slots,
                                point,
                                count + 1,
                                count_reader,
                            )
                        )
                        if not identity_verified and not position_verified:
                            for _ in range(6):
                                if should_stop():
                                    raise InterruptedError("Campaign deployment stopped")
                                confirmation = source.latest()
                                if confirmation is None or not _fresh(confirmation, current):
                                    time.sleep(0.03)
                                    continue
                                current = confirmation
                                if count_reader.read(current.image) != count + 1:
                                    continue
                                confirmed_slot, confirmed_identity = _confirmed_new_slot_evidence(
                                    before.image, current.image, board, target_slot, card
                                )
                                identity_verified = confirmed_identity is True
                                wrong_identity = (
                                    False
                                    if confirmed_identity is True
                                    else wrong_identity or confirmed_identity is False
                                )
                                observed_slot = confirmed_slot or observed_slot
                                position_verified = (
                                    not wrong_identity
                                    and _confirmed_drag_position(
                                        before.image,
                                        current.image,
                                        target_slot,
                                        occupied_slots,
                                        point,
                                        count + 1,
                                        count_reader,
                                    )
                                )
                                if identity_verified or position_verified:
                                    break
                        actual = (
                            _checked_drag_identity(
                                before.image, current.image, board, target_slot, point, card
                            )
                            if not identity_verified and count_reader.read(current.image) == count + 1
                            else None
                        )
                        if actual is not None:
                            actual_family = actual.family.casefold()
                            actual_placement = wanted.get(actual_family)
                            if actual_placement is not None:
                                actual_slot = (actual_placement.row, actual_placement.column)
                                if should_stop():
                                    raise InterruptedError("Campaign deployment stopped")
                                on_progress(
                                    f"Đang chuyển {actual.name} sang ô {actual_slot[0]}-{actual_slot[1]}"
                                )
                                measure(
                                    "wrong_family",
                                    family=family,
                                    observed=actual_family,
                                    slot=target_slot,
                                )
                                misplaced_frame = current
                                grid = campaign_board_grid(current.image)
                                controller.swipe(grid.center(*target_slot), grid.center(*actual_slot), 900)
                                for _ in range(6):
                                    if should_stop():
                                        raise InterruptedError("Campaign deployment stopped")
                                    refreshed = source.latest()
                                    if refreshed is None or not _fresh(refreshed, current):
                                        time.sleep(0.03)
                                        continue
                                    current = refreshed
                                    if count_reader.read(current.image) != count + 1:
                                        continue
                                    _, verified = _confirmed_new_slot_evidence(
                                        misplaced_frame.image, current.image, board, actual_slot, actual
                                    )
                                    if verified:
                                        card, family, placement = actual, actual_family, actual_placement
                                        redirected = True
                                        identity_verified = True
                                        break
                                if redirected:
                                    break
                            wrong_identity = True
                        if wrong_identity:
                            if actual is None or actual.family.casefold() not in wanted:
                                measure("wrong_family", family=family, slot=target_slot)
                            raise DirectDeploymentError(
                                f"Campaign drag placed wrong Tatari: {card.name}",
                                current,
                                {
                                    "expected_slot": list(target_slot),
                                    "expected_family": card.family,
                                    "observed_family": actual.family if actual else None,
                                },
                            )
                        if observed_slot != target_slot and not position_verified:
                            observed_count = count_reader.read(current.image)
                            card_deployed = _card_is_deployed(current.image, point)
                            if (
                                observed_slot is not None
                                or observed_count != count + 1
                                or not card_deployed
                            ):
                                measure(
                                    "wrong_slot" if observed_slot else "unverified_slot",
                                    expected=target_slot,
                                    observed=observed_slot,
                                )
                                raise DirectDeploymentError(
                                    (
                                        f"Campaign drag landed in wrong slot: {card.name}"
                                        if observed_slot is not None
                                        else f"Campaign drag slot unverified: {card.name}"
                                    ),
                                    current,
                                    {
                                        "expected_slot": list(target_slot),
                                        "observed_slot": list(observed_slot) if observed_slot else None,
                                        "expected_count": count + 1,
                                        "observed_count": observed_count,
                                        "attempts": _diagnose_drags(drag_attempts, count_reader),
                                    },
                                )
                        if not identity_verified and not position_verified:
                            deferred_slots.append(
                                {
                                    "name": card.name,
                                    "expected_slot": list(target_slot),
                                    "observed_slot": list(observed_slot) if observed_slot else None,
                                    "expected_count": count + 1,
                                    "observed_count": count_reader.read(current.image),
                                }
                            )
                            on_progress(f"Đang chờ kiểm tra {card.name} trên toàn bàn")
                        break
                    timing.feedback(False, response_s, missed=True, stable_miss=stable_miss)
                    offsets.missed(grid, offset)
                    if (
                        current is before
                        or count_reader.read(current.image) != count
                        or _card_is_deployed(current.image, point)
                    ):
                        break
                    if drag_number < 2:
                        retry_frame = source.latest()
                        if (
                            retry_frame is None
                            or not _fresh(retry_frame, current)
                            or count_reader.read(retry_frame.image) != count
                        ):
                            break
                        current = retry_frame
                        measure("retry", attempt=drag_number + 2, family=family)
                        refreshed_point = _available_roster_card(
                            current.image, board, group.element, card, layout
                        )
                        if refreshed_point is None:
                            rescan = "retry_card_missing"
                            break
                        point = refreshed_point
                        card_frame = current
                if not accepted:
                    if rescan:
                        break
                    raise DirectDeploymentError(
                        f"Campaign drag was not accepted: {card.name}",
                        current,
                        {
                            "expected_count": count + 1,
                            "observed_count": count_reader.read(current.image),
                            "attempts": _diagnose_drags(drag_attempts, count_reader),
                        },
                    )
                measure(
                    "confirmation",
                    confirming,
                    family=family,
                    identity=identity_verified,
                    position=position_verified,
                    redirected=redirected,
                    slot=[placement.row, placement.column],
                )
                timing.feedback(
                    (identity_verified or position_verified)
                    and not redirected
                    and drag_number == 0
                    and timing.backend == getattr(source, "last_backend", "unknown"),
                    response_s,
                )
                if (
                    count and drag_number and identity_verified and not redirected
                    and campaign_board_grid(current.image) == grid
                ):
                    offsets.confirm(grid, (placement.row, placement.column), offset)
                count += 1
                deployed.append(card.name)
                occupied_slots.add((placement.row, placement.column))
                if (
                    card_cache is not None
                    and identity_verified
                    and not redirected
                ):
                    card_cache.remember_available(card_frame.image, point, card)
                if (
                    card.name.casefold() != placement.tatari.name.casefold()
                    or card.tier != placement.tatari.tier
                ):
                    substitutions.append(
                        (f"{placement.tatari.name} T{placement.tatari.tier}", f"{card.name} T{card.tier}")
                    )
                wanted.pop(family)
                placed = True
                break
            if rescan:
                consecutive_rescans += 1
                measure(
                    "rescan", reason=rescan, consecutive=consecutive_rescans,
                    family=family, element=group.element, x=point.x, y=point.y,
                )
                if consecutive_rescans >= 5:
                    raise DirectDeploymentError(
                        f"Campaign roster unstable: {family} ({rescan})",
                        current,
                        {"reason": rescan, "consecutive": consecutive_rescans, "family": family},
                    )
                seen_cards.clear()
                timing.successes = 0
                continue
            consecutive_rescans = 0
            if placed:
                continue
            start, end = (
                (Point(470, 650), Point(90, 650))
                if direction == -1
                else (Point(90, 650), Point(470, 650))
            )
            scroll_started = time.perf_counter()
            current, same = _scroll_roster(source, current, controller, start, end)
            measure("scroll", scroll_started, element=group.element, same=same)
            if same:
                if direction == 1:
                    if final_rescan:
                        scan_complete = True
                        break
                    final_rescan = True
                    seen_cards.clear()
                    continue
                direction = 1
                seen_cards.clear()
        if wanted:
            missing = [
                {
                    "name": placement.tatari.name,
                    "tier": placement.tatari.tier,
                    "seen_alternates": sorted(
                        seen_alternates.get(placement.tatari.family.casefold(), ())
                    ),
                }
                for placement in wanted.values()
            ]
            names = ", ".join(
                f"{placement.tatari.name} T{placement.tatari.tier}"
                + (
                    f" (saw {', '.join(sorted(seen_alternates[family]))})"
                    if (family := placement.tatari.family.casefold()) in seen_alternates
                    else ""
                )
                for placement in wanted.values()
            )
            failure = (
                MissingTatariError
                if scan_complete
                and identified_card
                and not unreadable_card
                and wanted.keys().isdisjoint(seen_alternates)
                else DirectDeploymentError
            )
            raise failure(
                f"Tatari not found in roster: {names}",
                current,
                {
                    "expected_count": len(lookup.positions),
                    "observed_count": count_reader.read(current.image),
                    "missing": missing,
                    "attempts": _diagnose_drags(drag_attempts, count_reader),
                },
            )
    if count != len(lookup.positions):
        raise RuntimeError("Campaign deployment count is incomplete")
    confirmed = confirm_recall_count(
        source, count_reader, count, timeout_s=5, should_stop=should_stop
    )
    if confirmed.stopped:
        raise InterruptedError("Campaign deployment stopped")
    if not confirmed.verified or confirmed.frame is None:
        raise DirectDeploymentError(
            f"Campaign final deployment count is not {count}",
            confirmed.frame or current,
            {
                "expected_count": count,
                "observed_count": confirmed.count,
                "deferred_slots": deferred_slots,
                "attempts": _diagnose_drags(drag_attempts, count_reader),
            },
        )
    result_frame = confirmed.frame
    positions_verified = not deferred_slots
    if deferred_slots and not verify_board:
        on_progress("Đang xác nhận các ô đã đặt")
        expected_positions = {(placement.row, placement.column) for placement in lookup.positions}
        for attempt in range(3):
            if should_stop():
                raise InterruptedError("Campaign deployment stopped")
            if _complete_direct_board_positions(result_frame.image, board, expected_positions):
                positions_verified = True
                break
            if attempt < 2:
                time.sleep(0.4)
                refreshed = source.latest()
                if refreshed is not None and count_reader.read(refreshed.image) == count:
                    result_frame = refreshed
    if verify_board or not positions_verified:
        on_progress("Đang kiểm tra và chỉnh lại toàn bộ đội hình")
        arrangement = arrange_formation(
            result_frame,
            lookup,
            source,
            controller,
            board,
            count_reader.read,
            should_stop=should_stop,
        )
        if arrangement.reason == "stopped":
            raise InterruptedError("Campaign deployment stopped")
        if not arrangement.verified:
            raise DirectDeploymentError(
                f"Campaign board unverified: {arrangement.reason}",
                arrangement.frame,
                {
                    "reason": arrangement.reason,
                    "unresolved": arrangement.unresolved,
                    "expected_count": count,
                    "observed_count": count_reader.read(arrangement.frame.image),
                    "deferred_slots": deferred_slots,
                    "attempts": _diagnose_drags(drag_attempts, count_reader),
                },
            )
        result_frame = arrangement.frame
    return DirectDeploymentOutcome(result_frame, tuple(deployed), tuple(substitutions))
