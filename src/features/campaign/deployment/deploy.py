"""Complete a campaign formation from the roster using cached formation and sprite data."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np
from gametool.core import Frame, FrameSource, InputController, Point
from gametool.features.campaign.card_cache import CampaignCardCache
from gametool.features.campaign.deployment.recall import (
    CampaignBoardDetector,
    CampaignDeploymentCountReader,
    CampaignSlot,
    DeployedTatari,
    campaign_board_grid,
    confirm_recall_count,
    recall_slot_reason,
)
from gametool.features.campaign.formations import FormationLookup
from gametool.features.campaign.metrics import measure
from gametool.tatari_assets import TatariReference


@dataclass(frozen=True, slots=True)
class DeploymentOutcome:
    frame: Frame
    deployed: tuple[str, ...]
    missing: tuple[str, ...]
    reason: str
    attempts: int


def missing_deployments(
    lookup: FormationLookup, slots: tuple[CampaignSlot, ...], recalled: set[tuple[int, int]]
) -> tuple[str, ...]:
    """Use the recall scan as the inventory; never scan the full board again."""
    recommended = {placement.tatari.family.casefold() for placement in lookup.positions}
    present = {
        slot.candidates[0].tatari.family.casefold()
        for slot in slots
        if (slot.row, slot.column) not in recalled
        and recall_slot_reason(slot, recommended) == "recommended"
    }
    return tuple(
        placement.tatari.name
        for placement in lookup.positions
        if placement.tatari.family.casefold() not in present
    )


def _roster(image: np.ndarray) -> np.ndarray:
    return image[595:795, 10:470]


def _same_roster(first: np.ndarray, second: np.ndarray) -> bool:
    return float(np.mean(cv2.absdiff(_roster(first), _roster(second)))) < 3


def _visible_cards(image: np.ndarray) -> tuple[Point, ...]:
    """Recover card centers even when level labels break their top borders."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    top_border = gray[594, :] < 70
    bottom_border = gray[694, :] < 70
    runs = np.flatnonzero(np.diff(np.r_[False, top_border, False])).reshape(-1, 2)
    anchors = [
        (int(left) + int(right)) // 2
        for left, right in runs
        if right - left >= 55 and left >= 10 and right <= 500
    ]
    if len(anchors) < 2:
        # Checked cards have a narrower dark border than available cards.
        anchors = [
            (int(left) + int(right)) // 2 + 16
            for left, right in runs
            if 45 <= right - left < 55 and left >= 10 and right <= 500
        ]
    if len(anchors) < 2:
        # Level labels can cover the top borders; use the second row instead.
        runs = np.flatnonzero(np.diff(np.r_[False, bottom_border, False])).reshape(-1, 2)
        anchors = [
            (int(left) + int(right)) // 2 - 1
            for left, right in runs
            if right - left >= 55 and left >= 10 and right <= 500
        ]
        if len(anchors) < 2:
            anchors = [
                (int(left) + int(right)) // 2 + 16
                for left, right in runs
                if 45 <= right - left < 55 and left >= 10 and right <= 500
            ]
    if len(anchors) < 2:
        return tuple(Point(x, y) for y in (645, 745) for x in anchors)
    first = anchors[0]
    while first - 89 >= 35:
        first -= 89
    # Both rows share column centers. A card border in either row can confirm
    # a column even when level labels hide the other row's border.
    centers = [
        x
        for x in range(first, image.shape[1] - 34, 89)
        if any(
            np.count_nonzero(border[x - 35 : x + 35]) >= 15
            for border in (top_border, bottom_border)
        )
    ]
    return tuple(Point(x, y) for y in (645, 745) for x in centers)


def _card_is_deployed(image: np.ndarray, point: Point) -> bool:
    card = image[point.y - 35 : point.y + 35, point.x - 35 : point.x + 35]
    if float(np.mean(card)) >= 95:
        return False
    center = image[point.y - 20 : point.y + 20, point.x - 20 : point.x + 20]
    blue, green, red = (channel.astype(np.int16) for channel in cv2.split(center))
    checkmark = (green > 100) & (green > red * 1.5) & (green > blue * 1.25)
    return int(np.count_nonzero(checkmark)) >= 200


class CampaignCardFeatureMatcher:
    """Match cropped card portraits against sprite details, reusing descriptors."""

    def __init__(self, board: CampaignBoardDetector):
        self.board = board
        self.sift = cv2.SIFT_create(nfeatures=200, contrastThreshold=0.01, edgeThreshold=5)  # type: ignore[attr-defined]
        self.matcher = cv2.BFMatcher()
        self.templates: dict[str, list[tuple[TatariReference, np.ndarray, np.ndarray]]] = {}

    def _templates(self, element: str) -> list[tuple[TatariReference, np.ndarray, np.ndarray]]:
        if element in self.templates:
            return self.templates[element]
        found: list[tuple[TatariReference, np.ndarray, np.ndarray]] = []
        seen: set[str] = set()
        for tatari, _, _, _, _ in self.board.templates:
            if tatari.element != element or tatari.name in seen:
                continue
            seen.add(tatari.name)
            sprite = cv2.imread(str(tatari.image_path), cv2.IMREAD_UNCHANGED)
            if sprite is None or sprite.shape[2] != 4:
                continue
            color = cv2.resize(sprite[:, :, :3], (280, 260))
            mask = np.uint8(cv2.resize(sprite[:, :, 3], (280, 260)) > 128) * 255
            keypoints, descriptors = self.sift.detectAndCompute(color, mask)
            if descriptors is not None and len(descriptors) >= 2:
                coordinates = np.asarray([point.pt for point in keypoints], dtype=np.float32)
                found.append((tatari, descriptors, coordinates))
        self.templates[element] = found
        return found

    def match(
        self,
        image: np.ndarray,
        point: Point,
        element: str,
        color_best: tuple[float, TatariReference] | None = None,
        color_gap: float = 0.0,
        color_scores: dict[str, float] | None = None,
    ) -> TatariReference | None:
        card = cv2.resize(
            image[point.y - 35 : point.y + 30, point.x - 35 : point.x + 35],
            (280, 260),
        )
        card_keypoints, card_descriptors = self.sift.detectAndCompute(card, None)
        if card_descriptors is None or len(card_descriptors) < 2:
            return None
        card_coordinates = np.asarray([keypoint.pt for keypoint in card_keypoints], dtype=np.float32)
        ranked: dict[str, tuple[int, TatariReference]] = {}
        geometric_candidates: list[tuple[int, TatariReference, np.ndarray, np.ndarray]] = []
        color_candidate: tuple[np.ndarray, np.ndarray] | None = None
        color_leads = color_best is not None and color_best[0] >= 0.4 and color_gap >= 0.045
        for tatari, descriptors, coordinates in self._templates(element):
            pairs = self.matcher.knnMatch(descriptors, card_descriptors, k=2)
            good = [first for first, second in pairs if first.distance < 0.75 * second.distance]
            count = len(good)
            if count >= 7:
                source_points = coordinates[[match.queryIdx for match in good]]
                card_points = card_coordinates[[match.trainIdx for match in good]]
                geometric_candidates.append((count, tatari, source_points, card_points))
            if color_leads and color_best is not None and tatari == color_best[1] and count >= 5:
                possible = [
                    first for first, second in pairs if first.distance < 0.85 * second.distance
                ]
                color_candidate = (
                    coordinates[[match.queryIdx for match in possible]],
                    card_coordinates[[match.trainIdx for match in possible]],
                )
            family = tatari.family.casefold()
            if family not in ranked or count > ranked[family][0]:
                ranked[family] = (count, tatari)
        if not ranked:
            return None
        ordered = sorted(ranked.values(), reverse=True, key=lambda item: item[0])
        best = ordered[0]
        second = ordered[1] if len(ordered) > 1 else (0, None)
        # Repeated details can give an unrelated sprite many descriptor matches.
        # Rank nondegenerate placements before letting raw counts or color win.
        geometric_ranked: list[tuple[int, TatariReference]] = []
        geometric_near_leader: list[tuple[int, TatariReference]] = []
        for count, tatari, source_points, card_points in geometric_candidates:
            transform, inliers = cv2.estimateAffinePartial2D(
                source_points, card_points, method=cv2.RANSAC, ransacReprojThreshold=8
            )
            if transform is None or inliers is None:
                continue
            scale = float(np.hypot(transform[0, 0], transform[0, 1]))
            if not 0.6 <= scale <= 2.5:
                continue
            locations = np.unique(card_points[inliers.ravel() != 0], axis=0)
            support = int(inliers.sum())
            if scale > 2.1:
                # Zoomed portraits can be cropped by the card. Require
                # consistent matches spread across the visible portrait, then
                # rank distinct locations by the same minimum as other matches.
                if support / count < 0.8:
                    continue
                coverage = np.ptp(locations, axis=0) / (card.shape[1], card.shape[0])
                if np.any(coverage < 0.2):
                    continue
                support = len(locations)
            geometric_ranked.append((len(locations), tatari))
            if count >= best[0] - 4:
                geometric_near_leader.append((support, tatari))
        geometric_ranked.sort(reverse=True, key=lambda item: item[0])
        if geometric_ranked:
            support, tatari = geometric_ranked[0]
            competitor = next(
                (score for score, other in geometric_ranked if other.family != tatari.family),
                0,
            )
            if support >= 10 and support - competitor >= 4:
                return tatari

        if color_best is None or color_scores is None:
            return None
        if color_best[0] >= 0.6 and color_gap >= 0.08:
            return color_best[1]
        if best[0] >= 15 and best[0] - second[0] >= 6:
            return best[1]
        feature_color = color_scores.get(best[1].family, 0.0)
        if (
            best[0] >= 11
            and best[0] - second[0] >= 3
            and feature_color >= 0.4
            and color_best[0] - feature_color <= 0.1
        ):
            return best[1]
        if (
            best[0] >= 10
            and best[0] - second[0] >= 3
            and color_best[1].family == best[1].family
            and color_leads
        ):
            return best[1]
        geometric_near_leader.sort(reverse=True, key=lambda item: item[0])
        if geometric_near_leader and geometric_near_leader[0][0] >= 7:
            if (
                len(geometric_near_leader) == 1
                or geometric_near_leader[0][0] - geometric_near_leader[1][0] >= 4
            ):
                return geometric_near_leader[0][1]
            return None
        if color_candidate is not None:
            # Costumes and stars can hide fine details. Admit weaker descriptor
            # pairs only for the color leader and verify their spatial agreement.
            source_points, card_points = color_candidate
            transform, inliers = cv2.estimateAffinePartial2D(
                source_points, card_points, method=cv2.RANSAC, ransacReprojThreshold=8
            )
            if transform is not None and inliers is not None:
                scale = float(np.hypot(transform[0, 0], transform[1, 0]))
                locations = np.unique(card_points[inliers.ravel() != 0], axis=0)
                if 0.6 <= scale <= 2.1 and transform[0, 0] >= 0.9 * scale and len(locations) >= 7:
                    coverage = np.ptp(locations, axis=0) / (card.shape[1], card.shape[0])
                    if np.all(coverage >= 0.2):
                        return color_best[1]
        return None


def _roster_feature_matcher(board: CampaignBoardDetector) -> CampaignCardFeatureMatcher:
    matcher = getattr(board, "_roster_feature_matcher", None)
    if matcher is None:
        matcher = CampaignCardFeatureMatcher(board)
        board._roster_feature_matcher = matcher
    return matcher


def _identify_roster_card(
    image: np.ndarray,
    point: Point,
    board: CampaignBoardDetector,
    element: str,
    card_cache: CampaignCardCache | None = None,
) -> TatariReference | None:
    started = time.perf_counter()
    result = _classify(image, point, board, element, card_cache)
    measure(
        "recognition",
        started,
        element=element,
        x=point.x,
        y=point.y,
        family=result.family if result else None,
    )
    return result


def _classify(
    image: np.ndarray,
    point: Point,
    board: CampaignBoardDetector,
    element: str,
    card_cache: CampaignCardCache | None,
) -> TatariReference | None:
    # Curated portraits exclude the star row, which changes without changing the Tatari.
    verified: list[tuple[float, TatariReference]] = []
    for (family, tier), samples in board.verified_roster_templates.items():
        reference = next(
            (
                tatari
                for tatari, _, _, _, _ in board.templates
                if tatari.family.casefold() == family
                and tatari.tier == tier
                and tatari.element == element
            ),
            None,
        )
        if reference is None:
            continue
        distances = [
            float(np.mean(cv2.absdiff(crop, sample)))
            for dx in range(-2, 3)
            for dy in range(-1, 2)
            for sample in samples
            if (
                crop := image[
                    point.y - 35 + dy : point.y + 30 + dy,
                    point.x - 35 + dx : point.x + 35 + dx,
                ]
            ).shape
            == sample.shape
        ]
        if distances:
            verified.append((min(distances), reference))
    verified.sort(key=lambda item: item[0])
    if verified and verified[0][0] < 20 and (
        len(verified) == 1 or verified[1][0] - verified[0][0] >= 12
    ):
        measure("verified", distance=round(verified[0][0], 2))
        return verified[0][1]
    partly_visible = point.x - 40 < 10 or point.x + 40 > image.shape[1] - 20
    if card_cache is not None and not partly_visible:
        cached = card_cache.match(image, point, "available", element)
        if cached is not None:
            for tatari, _, _, _, _ in board.templates:
                if (
                    tatari.element == element
                    and tatari.family.casefold() == cached[0]
                    and tatari.tier == cached[1]
                ):
                    return tatari
    if not partly_visible and point.y >= 46:
        indexed = board.portraits.identify(image, point, element)
        if indexed is not None:
            return indexed
    measure("fallback", element=element, edge=partly_visible)
    portrait = image[point.y - 40 : point.y + 40, point.x - 40 : point.x + 40]
    ranked: dict[str, tuple[float, TatariReference]] = {}
    for tatari, _, color, mask, _ in board.templates:
        if tatari.element != element or any(
            size > limit for size, limit in zip(color.shape[:2], portrait.shape[:2])
        ):
            continue
        scores = cv2.matchTemplate(portrait, color, cv2.TM_CCOEFF_NORMED, mask=mask)
        score = float(np.nanmax(np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)))
        previous = ranked.get(tatari.family)
        if previous is None or score > previous[0]:
            ranked[tatari.family] = (score, tatari)
    if not ranked:
        return None
    ordered = sorted(ranked.values(), reverse=True, key=lambda item: item[0])
    best = ordered[0]
    second = ordered[1] if len(ordered) > 1 else (0.0, None)
    measure("color", score=round(best[0], 4), gap=round(best[0] - second[0], 4))
    confident_color = best[0] >= 0.5 and best[0] - second[0] >= 0.08
    if partly_visible and not confident_color:
        return None
    matcher = _roster_feature_matcher(board)
    featured = matcher.match(
        image,
        point,
        element,
        best,
        best[0] - second[0],
        {family: score for family, (score, _) in ranked.items()},
    )
    if featured is not None:
        return featured
    if best[0] >= 0.4 and best[0] - second[0] >= 0.045:
        card = cv2.resize(image[point.y - 35 : point.y + 30, point.x - 35 : point.x + 35], (280, 260))
        _, descriptors = matcher.sift.detectAndCompute(card, None)
        if descriptors is not None and len(descriptors) >= 2:
            same_family = []
            for tatari, template, _ in matcher._templates(element):
                if tatari.family != best[1].family:
                    continue
                pairs = matcher.matcher.knnMatch(template, descriptors, k=2)
                score = sum(first.distance < 0.75 * second.distance for first, second in pairs)
                same_family.append((score, tatari))
            same_family.sort(reverse=True, key=lambda item: item[0])
            if same_family and same_family[0][0] >= 12 and (
                len(same_family) == 1 or same_family[0][0] - same_family[1][0] >= 4
            ):
                return same_family[0][1]
    if confident_color or (best[0] >= 0.45 and best[0] - second[0] >= 0.07):
        return best[1]
    # Equipment and star effects can cover the face. Compare the unobstructed
    # lower part of every sprite before giving up on the card.
    lower_ranked: dict[str, tuple[float, TatariReference]] = {}
    for tatari, _, color, mask, _ in board.templates:
        if tatari.element != element or any(
            size > limit for size, limit in zip(color.shape[:2], portrait.shape[:2])
        ):
            continue
        lower_mask = mask.copy()
        lower_mask[: int(color.shape[0] * 0.55)] = 0
        if cv2.countNonZero(lower_mask) < 50:
            continue
        scores = cv2.matchTemplate(portrait, color, cv2.TM_CCOEFF_NORMED, mask=lower_mask)
        score = float(np.nanmax(np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)))
        previous = lower_ranked.get(tatari.family)
        if previous is None or score > previous[0]:
            lower_ranked[tatari.family] = (score, tatari)
    if not lower_ranked:
        return None
    lower_best, lower_second = (
        sorted(lower_ranked.values(), reverse=True, key=lambda item: item[0]) + [(0.0, None)]
    )[:2]
    if (
        lower_best[0] >= 0.52
        and lower_best[0] - lower_second[0] >= 0.018
        and lower_best[1] is not None
        and lower_best[1].family in {tatari.family for _, tatari in ordered[:5]}
        and ranked[lower_best[1].family][0] >= 0.3
    ):
        return lower_best[1]
    return None


def _wait_for_roster(source: FrameSource, frame: Frame) -> Frame:
    """Element changes can show empty card backgrounds while portraits load."""
    current = frame
    for _ in range(10):
        edges = []
        for x in (145, 235, 325, 415):
            portrait = cv2.cvtColor(current.image[625:675, x - 25 : x + 25], cv2.COLOR_BGR2GRAY)
            edges.append(float(np.mean(cv2.Canny(portrait, 50, 120))))
        if max(edges) >= 30:
            return current
        time.sleep(0.3)
        next_frame = source.latest()
        if next_frame is None:
            raise RuntimeError("No frame while campaign cards load")
        current = next_frame
    raise RuntimeError("Campaign cards did not load")


def _scroll_roster(
    source: FrameSource,
    frame: Frame,
    controller: InputController,
    start: Point,
    end: Point,
) -> tuple[Frame, bool]:
    controller.swipe(start, end, 300)
    previous: Frame | None = None
    for capture_number in range(1, 11):
        time.sleep(0.3)
        current = source.latest()
        if current is None:
            raise RuntimeError("No frame after campaign roster scroll")
        if (
            capture_number >= 3
            and previous is not None
            and float(np.mean(cv2.absdiff(_roster(previous.image), _roster(current.image))))
            < 0.5
        ):
            settled = _wait_for_roster(source, current)
            return settled, _same_roster(frame.image, settled.image)
        previous = current
    raise RuntimeError("Campaign roster did not settle after scrolling")


def _new_slot(
    before: np.ndarray, after: np.ndarray, board: CampaignBoardDetector
) -> tuple[int, int] | None:
    strong: list[tuple[int, int]] = []
    newly_visible: list[tuple[int, int]] = []
    faint: list[tuple[int, int]] = []
    noisy: list[tuple[int, int]] = []
    before_grid = campaign_board_grid(before)
    after_grid = campaign_board_grid(after)
    for row in range(1, 6):
        for column in range(1, 6):
            before_center = before_grid.center(row, column)
            after_center = after_grid.center(row, column)
            before_pixels = board._badge_pixels(before, before_center)
            after_pixels = board._badge_pixels(after, after_center)
            if before_pixels < 50 <= after_pixels:
                strong.append((row, column))
                if after_pixels - before_pixels >= 20:
                    newly_visible.append((row, column))
            elif before_pixels < 30 <= after_pixels and after_pixels - before_pixels >= 20:
                faint.append((row, column))
            elif after_pixels >= 50 and after_pixels - before_pixels >= 50:
                noisy.append((row, column))
    if strong:
        if len(strong) == 1:
            return strong[0]
        # Ignore small threshold crossings when one cell shows a clear increase.
        return newly_visible[0] if len(newly_visible) == 1 else None
    if faint:
        return faint[0] if len(faint) == 1 else None
    return noisy[0] if len(noisy) == 1 else None


def _confident_identity(slot: CampaignSlot | None) -> DeployedTatari | None:
    if slot is None or not slot.candidates:
        return None
    candidate = slot.candidates[0]
    if candidate.score < 0.5:
        return None
    other_family = next(
        (item for item in slot.candidates[1:] if item.tatari.family != candidate.tatari.family),
        None,
    )
    if other_family is not None and candidate.score - other_family.score < 0.08:
        return None
    return candidate


def _identify_added_from_board(
    before: np.ndarray, after: np.ndarray, board: CampaignBoardDetector, element: str
) -> DeployedTatari | None:
    """Compare board identities when units shift and badge changes do not locate one slot."""
    identities: list[dict[str, DeployedTatari]] = []
    for image in (before, after):
        found: dict[str, DeployedTatari] = {}
        for row in range(1, 6):
            for column in range(1, 6):
                center = campaign_board_grid(image).center(row, column)
                if board._badge_pixels(image, center) < 50:
                    continue
                candidate = _confident_identity(board.identify_slot(image, row, column, element))
                if candidate is not None:
                    found[candidate.tatari.name.casefold()] = candidate
        identities.append(found)
    added = identities[1].keys() - identities[0].keys()
    return identities[1][next(iter(added))] if len(added) == 1 else None


def deploy_missing(
    frame: Frame,
    lookup: FormationLookup,
    slots: tuple[CampaignSlot, ...],
    recalled: set[tuple[int, int]],
    source: FrameSource,
    controller: InputController,
    board: CampaignBoardDetector,
    count_reader: CampaignDeploymentCountReader,
    *,
    known_families: set[str] | None = None,
    can_act: Callable[[np.ndarray], bool] = lambda image: True,
    should_stop: Callable[[], bool] = lambda: False,
    on_progress: Callable[[str], None] = lambda _message: None,
    max_attempts: int = 12,
    max_duration_s: float = 120,
    card_cache: CampaignCardCache | None = None,
) -> DeploymentOutcome:
    """Probe undeployed cards by element, keep confirmed matches and undo other probes."""
    if lookup.formation is None:
        raise ValueError("Campaign formation is missing")
    missing_names = (
        {
            placement.tatari.name
            for placement in lookup.positions
            if placement.tatari.family.casefold() not in known_families
        }
        if known_families is not None
        else set(missing_deployments(lookup, slots, recalled))
    )
    target_count = len(lookup.positions)
    missing = {
        placement.tatari.family.casefold(): placement.tatari.name
        for placement in lookup.positions
        if placement.tatari.name in missing_names
    }
    deployed: list[str] = []
    attempts = 0
    current = frame
    if not can_act(current.image):
        return DeploymentOutcome(current, (), tuple(missing.values()), "screen_unavailable", 0)
    count = count_reader.read(current.image)
    if count is None:
        return DeploymentOutcome(current, (), tuple(missing.values()), "count_unknown", 0)
    if not missing:
        return DeploymentOutcome(
            current, (), (), "complete" if count == target_count else "inventory_unverified", 0
        )
    if count >= target_count:
        return DeploymentOutcome(current, (), tuple(missing.values()), "capacity", 0)
    deadline = time.monotonic() + max_duration_s
    for group in lookup.groups:
        if not missing:
            break
        if attempts >= max_attempts or time.monotonic() >= deadline:
            reason = "attempt_limit" if attempts >= max_attempts else "time_limit"
            return DeploymentOutcome(
                current, tuple(deployed), tuple(missing.values()), reason, attempts
            )
        wanted = {
            placement.tatari.family.casefold()
            for family in group.families
            for placement in family.placements
        } & missing.keys()
        if not wanted:
            continue
        if should_stop():
            return DeploymentOutcome(
                current, tuple(deployed), tuple(missing.values()), "stopped", attempts
            )
        if not can_act(current.image):
            return DeploymentOutcome(
                current, tuple(deployed), tuple(missing.values()), "screen_unavailable", attempts
            )
        on_progress(f"Đang tìm hệ {group.element}: {len(wanted)} Tatari còn thiếu")
        controller.tap(
            Point(
                {"water": 120, "fire": 180, "grass": 240, "rock": 300, "lightning": 360}[
                    group.element
                ],
                835,
            )
        )
        time.sleep(0.3)
        next_frame = source.latest()
        if next_frame is None:
            raise RuntimeError("No frame after campaign element filter")
        current = _wait_for_roster(source, next_frame)
        # Most filters open at the left edge; some retain the previous offset.
        seen_cards: list[np.ndarray] = []
        direction = -1
        for _ in range(160):
            if not wanted:
                break
            if not can_act(current.image):
                return DeploymentOutcome(
                    current, tuple(deployed), tuple(missing.values()), "screen_unavailable", attempts
                )
            cards = _visible_cards(current.image)
            if not cards:
                return DeploymentOutcome(
                    current,
                    tuple(deployed),
                    tuple(missing.values()),
                    "roster_unrecognized",
                    attempts,
                )
            for point in cards:
                if should_stop():
                    return DeploymentOutcome(
                        current, tuple(deployed), tuple(missing.values()), "stopped", attempts
                    )
                if not wanted or count >= target_count:
                    break
                if attempts >= max_attempts or time.monotonic() >= deadline:
                    reason = "attempt_limit" if attempts >= max_attempts else "time_limit"
                    return DeploymentOutcome(
                        current, tuple(deployed), tuple(missing.values()), reason, attempts
                    )
                if _card_is_deployed(current.image, point):
                    if card_cache is not None:
                        cached = card_cache.match(current.image, point, "checked", group.element)
                        if cached is not None and cached[0] in wanted:
                            missing.pop(cached[0])
                            wanted.remove(cached[0])
                            on_progress(f"Đã có family {cached[0]} trong đội hình")
                    continue
                portrait = cv2.resize(
                    current.image[point.y - 25 : point.y + 25, point.x - 25 : point.x + 25],
                    (16, 16),
                    interpolation=cv2.INTER_AREA,
                )
                if any(float(np.mean(cv2.absdiff(portrait, seen))) < 8 for seen in seen_cards):
                    continue
                seen_cards.append(portrait)
                card = _identify_roster_card(current.image, point, board, group.element, None)
                if card is None or card.family.casefold() not in wanted:
                    continue
                if not can_act(current.image):
                    return DeploymentOutcome(
                        current,
                        tuple(deployed),
                        tuple(missing.values()),
                        "screen_unavailable",
                        attempts,
                    )
                on_progress(f"Đang chọn {card.name} từ thẻ hệ {group.element}")
                before = current
                controller.tap(point)
                confirmation = confirm_recall_count(
                    source, count_reader, count + 1, timeout_s=12, should_stop=should_stop
                )
                attempts += 1
                if confirmation.stopped:
                    return DeploymentOutcome(
                        current, tuple(deployed), tuple(missing.values()), "stopped", attempts
                    )
                if confirmation.frame is None:
                    return DeploymentOutcome(
                        current,
                        tuple(deployed),
                        tuple(missing.values()),
                        "count_unverified",
                        attempts,
                    )
                current = confirmation.frame
                if not confirmation.verified:
                    time.sleep(0.3)
                    refreshed = source.latest()
                    if refreshed is None:
                        return DeploymentOutcome(
                            current,
                            tuple(deployed),
                            tuple(missing.values()),
                            "count_unverified",
                            attempts,
                        )
                    current = refreshed
                    observed = count_reader.read(current.image)
                    if observed == count:
                        on_progress(f"Thẻ không thêm quân ({attempts} đã kiểm tra)")
                        continue
                    if observed != count + 1:
                        return DeploymentOutcome(
                            current,
                            tuple(deployed),
                            tuple(missing.values()),
                            "count_unverified",
                            attempts,
                        )
                slot_position = _new_slot(before.image, current.image, board)
                identified = (
                    board.identify_slot(current.image, *slot_position, group.element)
                    if slot_position is not None
                    else None
                )
                candidate = _confident_identity(identified)
                if candidate is not None and candidate.tatari.family != card.family:
                    on_progress("Tên Tatari trên thẻ và trên bàn không khớp; giữ nguyên và dừng")
                    return DeploymentOutcome(
                        current,
                        tuple(deployed),
                        tuple(missing.values()),
                        "identity_conflict",
                        attempts,
                    )
                family = card.family.casefold()
                missing.pop(family)
                deployed.append(card.name)
                wanted.remove(family)
                count += 1
                if card_cache is not None:
                    card_cache.remember(before.image, current.image, point, card)
                on_progress(f"Đã thêm {deployed[-1]} ({count}/15)")
            if count >= target_count or not wanted:
                break
            if not can_act(current.image):
                return DeploymentOutcome(
                    current, tuple(deployed), tuple(missing.values()), "screen_unavailable", attempts
                )
            start, end = (
                (Point(315, 625), Point(230, 625))
                if direction == -1
                else (Point(230, 625), Point(315, 625))
            )
            current, same = _scroll_roster(source, current, controller, start, end)
            if same:
                if direction == 1:
                    break
                direction = 1
        if count >= target_count:
            break
    reason = (
        "complete"
        if not missing and count == target_count
        else "inventory_unverified"
        if not missing
        else "capacity"
        if count >= target_count
        else "not_found"
    )
    return DeploymentOutcome(current, tuple(deployed), tuple(missing.values()), reason, attempts)
