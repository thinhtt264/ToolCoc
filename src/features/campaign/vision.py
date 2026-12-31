from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np
from gametool.core import Frame, Match, Point, Rect
from gametool.features.campaign.metrics import measure
from gametool.vision.common import make_close_button_detector
from gametool.vision.templates import TemplateMatcher

STAGE_SAMPLE_PATTERN = re.compile(r"stage_(\d+)-(\d+)\.png")


class ButtonMatcher(TemplateMatcher):
    """Try the nominal scale near the expected center, then search the full ROI."""

    def match(self, image: np.ndarray) -> Match | None:
        started = time.perf_counter()
        roi = self.roi
        if roi is None or image.shape[:2] != (960, 540):
            return super().match(image)
        primary = self.variants[len(self.variants) // 2][0]
        height, width = primary.shape
        x = max(roi.x, roi.center.x - width // 2 - 16)
        y = max(roi.y, roi.center.y - height // 2 - 16)
        region = image[
            y : min(y + height + 32, roi.y + roi.h), x : min(x + width + 32, roi.x + roi.w)
        ]
        if region.shape[0] >= height and region.shape[1] >= width:
            scores = cv2.matchTemplate(
                cv2.cvtColor(region, cv2.COLOR_BGR2GRAY), primary, cv2.TM_CCOEFF_NORMED
            )
            _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
            if score >= self.threshold:
                measure(
                    "button", started, roi=[roi.x, roi.y], fallback=False, score=round(score, 3)
                )
                return Match(score, Rect(x + dx, y + dy, width, height), len(self.variants) // 2)
        best = self.best(image)
        measure(
            "button",
            started,
            roi=[roi.x, roi.y],
            fallback=True,
            score=round(best.score, 3) if best else None,
        )
        return best if best and best.score >= self.threshold else None


class CampaignHomeDetector:
    """Recognize the deployment screen without taking any game action."""

    def __init__(
        self,
        reference_path: Path,
        report_visible: Callable[[np.ndarray], bool] | None = None,
    ):
        reference = cv2.imread(str(reference_path))
        if reference is None:
            raise FileNotFoundError(reference_path)
        reference = cv2.resize(reference, (540, 960), interpolation=cv2.INTER_LINEAR)
        self.anchors = (
            self._anchor(reference, Rect(13, 558, 280, 42)),
            self._anchor(reference, Rect(88, 887, 206, 65)),
            self._anchor(reference, Rect(500, 887, 18, 65)),
        )
        self.report_visible = report_visible

    @staticmethod
    def _anchor(reference: np.ndarray, rect: Rect) -> TemplateMatcher:
        return ButtonMatcher(
            rect.crop(reference),
            (0.97, 1.0, 1.03),
            0.65,
            roi=Rect(max(0, rect.x - 25), rect.y - 25, rect.w + 50, rect.h + 50),
        )

    def _bar_score(self, image: np.ndarray) -> float | None:
        if image.shape[:2] != (960, 540):
            return None
        scores = []
        for anchor in self.anchors[1:]:
            match = anchor.match(image)
            if match is None:
                return None
            scores.append(match.score)
        return min(scores)

    def detect(self, image: np.ndarray) -> float | None:
        score = self._bar_score(image)
        if score is not None and self.report_visible is not None and self.report_visible(image):
            return None
        return score

    def deployment_bar_visible(self, image: np.ndarray) -> bool:
        """Recognize the two deployment controls while the Tatari count changes."""
        return self._bar_score(image) is not None

    def deployment_ready(self, image: np.ndarray) -> bool:
        return self.detect(image) is not None


class GameHomeBattleDetector:
    """Find the crossed swords on the game's main screen."""

    def __init__(self, reference_path: Path):
        self.swords = ButtonMatcher.from_file(
            reference_path,
            (0.75, 0.8, 0.85),
            0.8,
            roi=Rect(0, 820, 120, 140),
        )
        self.mode_button = ButtonMatcher.from_file(
            reference_path.parent / "game_home_mode.png",
            (0.97, 1.0, 1.03),
            0.8,
            roi=Rect(105, 860, 120, 100),
        )

    def detect(self, image: np.ndarray) -> Point | None:
        if image.shape[:2] != (960, 540) or self.mode_button.match(image) is None:
            return None
        match = self.swords.match(image)
        return match.rect.center if match is not None else None


class CampaignAutoBattleDetector:
    """Recognize the x4 speed control shown during automatic battles."""

    def __init__(self, reference_path: Path):
        self.speed_control = ButtonMatcher.from_file(
            reference_path,
            (0.97, 1.0, 1.03),
            0.82,
            roi=Rect(450, 735, 90, 90),
        )

    def detect(self, image: np.ndarray) -> bool:
        return image.shape[:2] == (960, 540) and self.speed_control.match(image) is not None


class CampaignBossEntryDetector:
    """Recognize the chapter map's Trùm button before deployment opens."""

    def __init__(self, reference_path: Path):
        reference = cv2.imread(str(reference_path))
        if reference is None:
            raise FileNotFoundError(reference_path)
        self.button = ButtonMatcher(reference, (0.97, 1.0, 1.03), 0.8, roi=Rect(0, 780, 540, 125))

    def detect(self, image: np.ndarray) -> Point | None:
        if image.shape[:2] != (960, 540):
            return None
        match = self.button.match(image)
        if match is None:
            return None
        return Point(match.rect.x + match.rect.w // 2, match.rect.y + match.rect.h // 2)


class CampaignContinueDetector:
    """Find the Tiếp Tục button on a completed campaign screen."""

    def __init__(self, reference_path: Path):
        reference = cv2.imread(str(reference_path))
        if reference is None:
            raise FileNotFoundError(reference_path)
        self.button = ButtonMatcher(reference, (0.97, 1.0, 1.03), 0.8, roi=Rect(280, 830, 260, 130))

    def detect(self, image: np.ndarray) -> Point | None:
        if image.shape[:2] != (960, 540):
            return None
        match = self.button.match(image)
        if match is None:
            return None
        return Point(match.rect.x + match.rect.w // 2, match.rect.y + match.rect.h // 2)


class CampaignRetryDetector:
    """Find Thử Lại on either the direct defeat screen or the battle report."""

    def __init__(self, reference_path: Path):
        self.button = ButtonMatcher.from_file(
            reference_path, (0.97, 1.0, 1.03), 0.8, roi=Rect(50, 760, 300, 130)
        )
        title_path = reference_path.with_name("battle_report_title.png")
        title = cv2.imread(str(title_path))
        if title is None:
            raise FileNotFoundError(title_path)
        self.report_title = TemplateMatcher(
            title,
            (0.97, 1, 1.03), 0.85, roi=Rect(15, 107, 510, 108),
        )
        # The enemy lineup can cover the middle of the title during deployment.
        self.report_left = TemplateMatcher(
            title[4:-4, 5:77], (0.97, 1, 1.03), 0.85, roi=Rect(15, 107, 130, 108)
        )
        self.report_right = TemplateMatcher(
            title[4:-4, 388:437], (0.97, 1, 1.03), 0.85, roi=Rect(390, 107, 150, 108)
        )
        self.report_button = TemplateMatcher.from_file(
            reference_path.with_name("report_retry_button.png"),
            (0.97, 1, 1.03), 0.86, roi=Rect(145, 775, 325, 129),
        )

    def detect(self, image: np.ndarray) -> Point | None:
        if image.shape[:2] != (960, 540):
            return None
        match = self.button.match(image)
        return match.rect.center if match is not None else self.report_retry(image)

    def report_visible(self, image: np.ndarray) -> bool:
        if image.shape[:2] != (960, 540):
            return False
        left = self.report_left.match(image)
        right = self.report_right.match(image) if left is not None else None
        return (
            left is not None and right is not None
            and abs(left.rect.y - right.rect.y) <= 5
            and abs(right.rect.x - left.rect.x - 383) <= 15
        )

    def report_retry(self, image: np.ndarray) -> Point | None:
        if image.shape[:2] != (960, 540) or self.report_title.match(image) is None:
            return None
        match = self.report_button.match(image)
        if match is None:
            return None
        hsv = cv2.cvtColor(match.rect.crop(image), cv2.COLOR_BGR2HSV)
        yellow = cv2.inRange(hsv, (12, 110, 165), (37, 255, 255))
        return match.rect.center if np.mean(yellow > 0) >= 0.45 else None


class CampaignUnlockDetector:
    """Recognize the occasional chapter reward sequence after a campaign victory."""

    def __init__(self, campaign_assets: Path):
        self.unlock = ButtonMatcher.from_file(
            campaign_assets / "reward_unlocked_banner.png",
            (0.97, 1.0, 1.03),
            0.85,
            roi=Rect(80, 300, 440, 350),
        )
        self.close = make_close_button_detector(campaign_assets.parent, Rect(205, 810, 130, 140))
        self.next_banner = ButtonMatcher.from_file(
            campaign_assets / "reward_next_banner.png",
            (0.97, 1.0, 1.03),
            0.7,
            roi=Rect(80, 150, 440, 500),
        )
        self.received_banner = ButtonMatcher.from_file(
            campaign_assets / "reward_received_banner.png",
            (0.97, 1.0, 1.03),
            0.8,
            roi=Rect(30, 570, 300, 190),
        )
        self.battle = ButtonMatcher.from_file(
            campaign_assets / "unlock_battle.png",
            (0.97, 1.0, 1.03),
            0.8,
            roi=Rect(170, 790, 220, 120),
        )

    def unlock_button(self, image: np.ndarray) -> Point | None:
        match = self.unlock.match(image)
        return match.rect.center if match is not None else None

    def reward_received(self, image: np.ndarray) -> bool:
        return self.received_banner.match(image) is not None

    def close_button(self, image: np.ndarray) -> Point | None:
        if self.unlock_button(image) is not None or self.next_banner.match(image) is None:
            return None
        match = self.close.detect(Frame(image, 0, 0))
        if match is None:
            return None
        gray = cv2.cvtColor(match.rect.crop(image), cv2.COLOR_BGR2GRAY)
        if np.count_nonzero(gray > 180) < gray.size * 0.05:
            return None
        return match.rect.center

    def battle_button(self, image: np.ndarray) -> Point | None:
        match = self.battle.match(image)
        return match.rect.center if match is not None else None


class CampaignStageReader:
    """Read known stage samples, then decode title digits for new stages."""

    def __init__(self, asset_root: Path):
        directory = asset_root / "campaign"
        home = cv2.imread(str(directory / "home_reference.png"))
        if home is None:
            raise FileNotFoundError(directory / "home_reference.png")
        self.samples: list[tuple[tuple[int, int], TemplateMatcher]] = []
        for path in sorted(directory.glob("stage_*.png")):
            label = STAGE_SAMPLE_PATTERN.fullmatch(path.name)
            if label is None:
                continue
            sample = cv2.imread(str(path))
            if sample is None or sample.shape[0] < 27 or sample.shape[1] < 68:
                raise ValueError(f"Invalid campaign stage sample: {path}")
            text = sample[9:27, 23:68]
            text = cv2.resize(
                text,
                (
                    round(text.shape[1] * 540 / home.shape[1]),
                    round(text.shape[0] * 960 / home.shape[0]),
                ),
                interpolation=cv2.INTER_LINEAR,
            )
            self.samples.append(
                (
                    (int(label.group(1)), int(label.group(2))),
                    TemplateMatcher(text, (0.97, 1.0, 1.03), 0.9, roi=Rect(170, 45, 120, 75)),
                )
            )
        if not self.samples:
            raise ValueError("No campaign stage samples")
        self.digits = {
            str(digit): [
                cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
                for path in sorted((directory / "stage_digits").glob(f"{digit}*.png"))
            ]
            for digit in range(10)
        }

    def read(self, image: np.ndarray) -> tuple[int, int] | None:
        if image.shape[:2] != (960, 540):
            return None
        if float(np.mean(np.all(image[600:790, 15:520] > 200, axis=2))) > 0.8:
            return None
        matches = sorted(
            (
                (match.score, stage)
                for stage, matcher in self.samples
                if (match := matcher.match(image)) is not None
            ),
            reverse=True,
        )
        if matches and (len(matches) == 1 or matches[0][0] - matches[1][0] >= 0.05):
            return matches[0][1]
        return self._read_digits(image)

    def _read_digits(self, image: np.ndarray) -> tuple[int, int] | None:
        if any(
            not samples or any(value is None for value in samples)
            for samples in self.digits.values()
        ):
            return None
        for crop, dash_area, minimum_score, minimum_gap, threshold in (
            (image[60:100, 190:300], 8, 0.77, 0.06, 190),
            (image[10:50, 175:280], 5, 0.75, 0.045, 190),
            # A brighter cutoff can remove antialiasing that distorts the glyph outline.
            (image[10:50, 175:280], 5, 0.75, 0.045, 200),
        ):
            stage = self._decode_digits(crop, dash_area, minimum_score, minimum_gap, threshold)
            if stage is not None:
                return stage
        return None

    def _decode_digits(
        self,
        crop: np.ndarray,
        dash_area: int,
        minimum_score: float,
        minimum_gap: float,
        threshold: int,
    ) -> tuple[int, int] | None:
        binary = cv2.inRange(crop, (threshold, threshold, threshold), (255, 255, 255))
        _, _, components, _ = cv2.connectedComponentsWithStats(binary)
        glyphs = sorted(
            (int(x), int(y), int(width), int(height))
            for x, y, width, height, area in components[1:]
            if area >= 25 and 10 <= height <= 18 and width >= 4 and 5 <= y <= 20
        )
        dashes = [
            int(x + width / 2)
            for x, y, width, height, area in components[1:]
            if area >= dash_area and width >= 4 and height <= 3
        ]
        if len(dashes) != 1:
            return None
        dash = dashes[0]
        before_dash = sum(x + width <= dash for x, _, width, _ in glyphs)
        stage_digits = len(glyphs) - before_dash
        if before_dash not in (1, 2, 3) or stage_digits not in (1, 2):
            return None
        values: list[str] = []
        for x, y, width, height in glyphs:
            crop = binary[y : y + height, x : x + width]
            normalized = cv2.resize(crop, (16, 24), interpolation=cv2.INTER_NEAREST)
            inverted = cv2.copyMakeBorder(
                cv2.bitwise_not(crop), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=255
            )
            component_count, _, component_stats, _ = cv2.connectedComponentsWithStats(inverted)
            closed_loops = component_count - 2
            scores = {
                digit: max(float(np.mean(normalized == template)) for template in templates)
                for digit, templates in self.digits.items()
                if (digit != "9" or closed_loops >= 1) and (digit != "8" or closed_loops >= 2)
            }
            if max(scores.values()) < minimum_score:
                # Allow a one-pixel alignment correction without clipping any foreground.
                padded = cv2.copyMakeBorder(normalized, 2, 2, 2, 2, cv2.BORDER_CONSTANT)
                for digit in scores:
                    squared_error = min(
                        cv2.matchTemplate(
                            padded,
                            cv2.copyMakeBorder(template, 1, 1, 1, 1, cv2.BORDER_CONSTANT),
                            cv2.TM_SQDIFF,
                        ).min()
                        for template in self.digits[digit]
                        if template is not None
                    )
                    scores[digit] = 1.0 - float(squared_error) / (255**2 * normalized.size)
            (second_score, second_digit), (best_score, best_digit) = sorted(
                (score, digit) for digit, score in scores.items()
            )[-2:]
            gap = minimum_gap if stage_digits == 2 else min(minimum_gap, 0.015)
            if best_score < minimum_score:
                return None
            if best_score - second_score < gap:
                if {best_digit, second_digit} != {"9", "0"} or closed_loops != 1:
                    return None
                if any(best_score - score < gap for d, score in scores.items() if d not in "09"):
                    return None
                # The inverted glyph has a one-pixel border. A 9 has a short
                # upper loop and a tail, while a 0 has a tall, centered loop.
                holes = [
                    (int(y) - 1, int(hole_height))
                    for x, y, width, hole_height, _ in component_stats[1:]
                    if x > 0
                    and y > 0
                    and x + width < inverted.shape[1]
                    and y + hole_height < inverted.shape[0]
                ]
                if len(holes) != 1:
                    return None
                top, loop_height = holes[0]
                center = (top + loop_height / 2) / height
                if 0.25 <= loop_height / height < 0.5 and center < 0.4:
                    best_digit = "9"
                elif loop_height / height >= 0.6 and 0.4 <= center <= 0.6:
                    best_digit = "0"
                else:
                    return None
                if scores[best_digit] < minimum_score:
                    return None
            values.append(best_digit)
        return int("".join(values[:before_dash])), int("".join(values[before_dash:]))
