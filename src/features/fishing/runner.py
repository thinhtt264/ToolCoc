from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from gametool.core import Clock, Frame, Point, Rect
from gametool.features.artifact_adventure.engine import GatedInput, Runner
from gametool.vision.templates import TemplateMatcher

FISHING_READ_TIMEOUT_S = 3.0
FISHING_READ_MAX_GAP_S = 1.5
RESULT_OVERLAY_TIMEOUT_S = 20.0
RESULT_RETRY_INTERVAL_S = 0.15
POST_POPUP_DELAY_S = 0.25


@dataclass(frozen=True)
class ProgressObservation:
    yellow_left: int
    yellow_right: int
    marker_left: int
    marker_right: int
    track_left: int
    track_right: int

    @property
    def marker_center(self) -> float:
        return (self.marker_left + self.marker_right) / 2

    @property
    def ready(self) -> bool:
        return self.yellow_left <= self.marker_center <= self.yellow_right


class FishingProgressDetector:
    def __init__(self, asset_root: Path):
        self.bar = TemplateMatcher.from_file(
            asset_root / "fishing/progress_cap.png",
            [0.9375, 0.94, 1.0],
            0.82,
            roi=Rect(107, 535, 80, 255),
        )

    def observe(self, image: np.ndarray) -> ProgressObservation | None:
        cap = self.bar.match(image)
        if cap is None:
            return None
        x0 = cap.rect.x + 25
        x1 = min(image.shape[1], cap.rect.x + 315)
        y0 = cap.rect.y + 3
        y1 = min(image.shape[0], cap.rect.y + cap.rect.h)
        hsv = cv2.cvtColor(image[y0:y1, x0:x1], cv2.COLOR_BGR2HSV)
        yellow = hsv[27:45]
        yellow_columns = np.flatnonzero(
            np.count_nonzero(
                (yellow[:, :, 0] >= 15)
                & (yellow[:, :, 0] <= 40)
                & (yellow[:, :, 1] >= 100)
                & (yellow[:, :, 2] >= 130),
                axis=0,
            )
            >= 5
        )
        marker_columns = np.flatnonzero(
            np.count_nonzero(
                ((hsv[:, :, 0] <= 12) | (hsv[:, :, 0] >= 170))
                & (hsv[:, :, 1] >= 90)
                & (hsv[:, :, 2] >= 70),
                axis=0,
            )
            >= 8
        )
        if not len(yellow_columns) or not len(marker_columns):
            return None
        return ProgressObservation(
            x0 + int(yellow_columns[0]),
            x0 + int(yellow_columns[-1]),
            x0 + int(marker_columns[0]),
            x0 + int(marker_columns[-1]),
            cap.rect.x + 41,
            cap.rect.x + 275,
        )


class FishingBaitReader:
    """Read the white bait counter below the cast button on the fishing home screen."""

    def __init__(self) -> None:
        self.templates: dict[str, list[tuple[np.ndarray, int, float]]] = {
            str(digit): [] for digit in range(10)
        }
        for digit, samples in self.templates.items():
            for font in (
                cv2.FONT_HERSHEY_SIMPLEX,
                cv2.FONT_HERSHEY_PLAIN,
                cv2.FONT_HERSHEY_DUPLEX,
                cv2.FONT_HERSHEY_COMPLEX,
                cv2.FONT_HERSHEY_TRIPLEX,
            ):
                for scale in (0.45, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75):
                    for thickness in (1, 2, 3):
                        canvas = np.zeros((30, 25), dtype=np.uint8)
                        cv2.putText(
                            canvas, digit, (2, 22), font, scale, 255, thickness, cv2.LINE_AA
                        )
                        binary = (canvas > 170).astype(np.uint8)
                        rows, columns = np.where(binary)
                        if len(rows):
                            crop = binary[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
                            contours, hierarchy = cv2.findContours(
                                crop, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE
                            )
                            holes = (
                                sum(1 for item in hierarchy[0] if item[3] >= 0)
                                if contours and hierarchy is not None
                                else 0
                            )
                            expected_holes = 2 if digit == "8" else 1 if digit in "069" else 0
                            if holes != expected_holes and not (digit == "4" and holes == 1):
                                continue
                            samples.append(
                                (
                                    self._normalize_digit(crop),
                                    holes,
                                    crop.shape[1] / crop.shape[0],
                                )
                            )

    @staticmethod
    def _normalize_digit(glyph: np.ndarray) -> np.ndarray:
        # Sample pixel centers so unequal source widths don't shift thin strokes
        # relative to the template. Keep the mask binary for the L1 comparison.
        return cv2.resize(glyph, (24, 32), interpolation=cv2.INTER_NEAREST_EXACT)

    def _digit(self, glyph: np.ndarray, *, min_margin: float = 0.01) -> str | None:
        contours, hierarchy = cv2.findContours(glyph, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
        holes = (
            sum(1 for item in hierarchy[0] if item[3] >= 0)
            if contours and hierarchy is not None
            else 0
        )
        normalized = self._normalize_digit(glyph)
        scores = sorted(
            (
                max(
                    1.0
                    - cv2.norm(normalized, sample, cv2.NORM_L1) / normalized.size
                    - abs(glyph.shape[1] / glyph.shape[0] - sample_ratio) * 0.1
                    for sample, sample_holes, sample_ratio in samples
                    if sample_holes == holes
                ),
                digit,
            )
            for digit, samples in self.templates.items()
            if any(sample_holes == holes for _, sample_holes, _ in samples)
        )
        scores.reverse()
        if not scores or scores[0][0] < 0.68 or (
            len(scores) > 1 and scores[0][0] - scores[1][0] < min_margin
        ):
            return None
        return scores[0][1]

    def _read_binary(self, binary: np.ndarray) -> int | None:
        count, _, stats, _ = cv2.connectedComponentsWithStats(binary)
        glyphs = sorted(
            (
                (int(x), int(y), int(width), int(height))
                for x, y, width, height, area in stats[1:count]
                if x >= 2 and area >= 20 and 4 <= width <= 16 and 11 <= height <= 20
            ),
            key=lambda item: item[0],
        )
        if not 1 <= len(glyphs) <= 6 or not 2 <= glyphs[0][0] <= 30:
            return None
        digits = []
        for x, y, width, height in glyphs:
            digit = self._digit(binary[y : y + height, x : x + width])
            if digit is None:
                return None
            digits.append(digit)
        return int("".join(digits))

    def read(self, image: np.ndarray, cast_button: Rect) -> int | None:
        region = Rect(cast_button.x + 57, cast_button.y + 145, 80, 27).crop(image)
        if region.shape != (27, 80, 3):
            return None
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        otsu, _ = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        bright = self._read_binary((gray > 180).astype(np.uint8))
        middle = self._read_binary((gray > round((180 + otsu) / 2)).astype(np.uint8))
        if bright == middle:
            return bright
        adaptive = self._read_binary((gray > round(otsu)).astype(np.uint8))
        return adaptive if adaptive is not None and adaptive in (bright, middle) else None

    def multiplier(self, image: np.ndarray, cast_button: Rect) -> int | None:
        region = Rect(cast_button.x + 153, cast_button.y + 17, 54, 48).crop(image)
        if region.shape != (48, 54, 3):
            return None
        hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
        binary = ((hsv[:, :, 2] > 160) & (hsv[:, :, 1] < 110)).astype(np.uint8)
        count, _, stats, _ = cv2.connectedComponentsWithStats(binary)
        glyphs = sorted(
            (
                (int(x), int(y), int(width), int(height))
                for x, y, width, height, area in stats[1:count]
                if 14 <= x + width / 2 <= 46
                and 8 <= y <= 16
                and area >= 20
                and 4 <= width <= 16
                and 11 <= height <= 20
            ),
            key=lambda item: item[0],
        )
        if not 1 <= len(glyphs) <= 3:
            return None
        # The digits are centered at x=30 with a 12 px pitch. Check each center
        # so a wide leading digit fits and a missing zero can't turn x100 into x10.
        first_center = 30 - 6 * (len(glyphs) - 1)
        digits = []
        for index, (x, y, width, height) in enumerate(glyphs):
            if abs(x + width / 2 - (first_center + 12 * index)) > 3:
                return None
            # The multiplier uses one mask, without the counter's cross-threshold vote.
            digit = self._digit(binary[y : y + height, x : x + width], min_margin=0.02)
            if digit is None:
                return None
            digits.append(digit)
        value = int("".join(digits))
        return value if value in (1, 2, 3, 5, 10, 20, 40, 50, 100, 200, 500) else None


@dataclass
class FishingBaitBudget:
    reader: FishingBaitReader
    stop_at: int | None
    remaining: int | None = None


@dataclass
class StableFishingReading:
    since: float | None = None
    last_at: float | None = None
    candidate: int | None = None
    matches: int = 0

    def observe(self, value: int | None, at: float) -> int | None:
        if self.since is None:
            self.since = at
        if value is None or (
            self.last_at is not None and at - self.last_at > FISHING_READ_MAX_GAP_S
        ):
            self.candidate = None
            self.matches = 0
        if value is not None:
            if value == self.candidate:
                self.matches += 1
            else:
                self.candidate = value
                self.matches = 1
        self.last_at = at
        return value if self.matches >= 2 else None

    def expired(self, at: float) -> bool:
        return self.since is not None and at - self.since >= FISHING_READ_TIMEOUT_S

    def reset(self) -> None:
        self.since = None
        self.last_at = None
        self.candidate = None
        self.matches = 0


class FishingTimingPredictor:
    def __init__(self) -> None:
        self.previous: tuple[float, float] | None = None
        self.direction: int | None = None
        self.uncertainty = float("inf")

    def reset(self) -> None:
        self.previous = None
        self.direction = None
        self.uncertainty = float("inf")

    @staticmethod
    def _reflected(phase: float, left: int, right: int) -> float:
        distance = right - left
        position = phase % (2 * distance)
        return left + min(position, 2 * distance - position)

    def predict(
        self, observation: ProgressObservation, observed_at: float, now: float
    ) -> float | None:
        center = observation.marker_center
        previous = self.previous
        self.previous = (observed_at, center)
        if previous is None:
            return None
        elapsed = observed_at - previous[0]
        if not 0 < elapsed <= 1.2:
            self.direction = None
            self.uncertainty = float("inf")
            return None
        horizon = max(0, now - observed_at) + 0.01
        if horizon > 1.2:
            self.uncertainty = float("inf")
            return None
        distance = observation.track_right - observation.track_left
        candidates = []
        for direction in (self.direction,) if self.direction is not None else (-1, 1):
            phase = previous[1] - observation.track_left
            if direction < 0:
                phase = 2 * distance - phase
            next_phase = (phase + 178 * elapsed) % (2 * distance)
            expected = self._reflected(next_phase, observation.track_left, observation.track_right)
            candidates.append((abs(expected - center), next_phase))
        error, next_phase = min(candidates)
        if error > 20:
            self.direction = None
            self.uncertainty = float("inf")
            return None
        if len(candidates) == 2 and abs(candidates[0][0] - candidates[1][0]) < 3:
            self.direction = None
            self.uncertainty = float("inf")
            return None
        self.direction = 1 if next_phase < distance else -1
        phase = center - observation.track_left
        if self.direction < 0:
            phase = 2 * distance - phase
        self.uncertainty = max(4, error + horizon * 20)
        return self._reflected(
            phase + 178 * horizon,
            observation.track_left,
            observation.track_right,
        )

    def next_center_delay(self, observation: ProgressObservation, now: float) -> float | None:
        if self.direction is None or self.previous is None:
            return None
        distance = observation.track_right - observation.track_left
        phase = observation.marker_center - observation.track_left
        if self.direction < 0:
            phase = 2 * distance - phase
        phase = (phase + 178 * (max(0, now - self.previous[0]) + 0.01)) % (2 * distance)
        target = (observation.yellow_left + observation.yellow_right) / 2 - observation.track_left
        return (
            min(
                (target - phase) % (2 * distance),
                (2 * distance - target - phase) % (2 * distance),
            )
            / 178
        )


class FishingResultDetector:
    def __init__(self, asset_root: Path | None = None) -> None:
        root = asset_root or Path(__file__).resolve().parents[3] / "assets"
        self.close = TemplateMatcher.from_file(
            root / "common/btn_close.png", [0.9, 1.0, 1.1], 0.82, roi=Rect(205, 870, 130, 90)
        )

    def claim_point(self, image: np.ndarray) -> Point | None:
        height, width = image.shape[:2]
        top = image[
            round(height * 0.07) : round(height * 0.18), round(width * 0.07) : round(width * 0.33)
        ]
        if float(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY).mean()) >= 100:
            return None
        x0, y0 = round(width * 0.18), round(height * 0.7)
        region = image[y0 : round(height * 0.95), x0 : round(width * 0.82)]
        hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
        green = cv2.inRange(hsv, (35, 70, 70), (85, 255, 255))
        count, _, stats, _ = cv2.connectedComponentsWithStats(green)
        for x, y, w, h, area in sorted(stats[1:count], key=lambda item: item[4], reverse=True):
            if (
                width * 0.32 <= w <= width * 0.6
                and height * 0.035 <= h <= height * 0.1
                and area >= width * height * 0.012
            ):
                return Point(x0 + int(x + w / 2), y0 + int(y + h / 2))
        return None

    def result_overlay_visible(self, image: np.ndarray) -> bool:
        height = image.shape[0]
        top = image[round(height * 0.07) : round(height * 0.18), 40:180]
        top_brightness = float(cv2.cvtColor(top, cv2.COLOR_BGR2GRAY).mean())
        if top_brightness >= 100:
            return False
        panel = image[round(height * 0.33) : round(height * 0.7), 100:440]
        return float(cv2.cvtColor(panel, cv2.COLOR_BGR2GRAY).mean()) >= 80

    @staticmethod
    def clear_footer_point(image: np.ndarray, *, dimmed: bool) -> Point | None:
        # The empty strip between Collection and the exit X stays below the cast
        # button. Check it both before casting and through the dimmed overlay.
        height, width = image.shape[:2]
        if width != 540 or height < 960:
            return None
        point = Point(width // 3, height - 40)
        patch = Rect(point.x - 12, point.y - 12, 24, 24).crop(image)
        if (
            patch.max() > (24 if dimmed else 80)
            or cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).std() > 6
        ):
            return None
        return point

    def dismiss_point(self, image: np.ndarray) -> Point | None:
        if not self.result_overlay_visible(image):
            return None
        close = self.close.match(image)
        if close is None or abs(close.rect.center.y - (image.shape[0] - 40)) > 20:
            return None
        return self.clear_footer_point(image, dimmed=True)


class FishingRunner(Runner):
    def __init__(
        self,
        screens: dict[str, dict[str, Any]],
        interrupts: list[dict[str, Any]],
        input_control: GatedInput,
        clock: Clock,
        progress: FishingProgressDetector,
        change_timeout_s: float,
        max_retries: int,
        max_clicks_per_minute: int,
        unknown_screen_timeout_s: float,
        text_value: str | None = None,
        result: FishingResultDetector | None = None,
    ):
        super().__init__(
            screens,
            interrupts,
            input_control,
            clock,
            change_timeout_s,
            max_retries,
            max_clicks_per_minute,
            unknown_screen_timeout_s,
            text_value=text_value,
        )
        self.progress = progress
        self.predictor = FishingTimingPredictor()
        self.result = result or FishingResultDetector()
        self.timing_armed = True
        self.timing_clicks = 0
        self.last_progress_at: float | None = None
        self.last_result_click_at: float | None = None
        self.footer_blocked = False
        self.last_reward_click_at: float | None = None
        self.reward_clicks = 0
        self.result_overlay_since: float | None = None
        self.awaiting_progress_since: float | None = None
        self.progress_wait_since: float | None = None
        self.progress_was_missing = False
        self.fishing_diagnostic: dict[str, Any] = {"state": "waiting_for_bite"}
        self.bait_budget: FishingBaitBudget | None = None
        self.bait_checked = False
        self.bait_reported = False
        self.bait_reading = StableFishingReading()
        self.multiplier_reading = StableFishingReading()

    def new_round(self) -> FishingRunner:
        """Reuse loaded detectors but start with fresh timing and bait observations."""
        runner = FishingRunner(
            self.screens,
            self.interrupts,
            self.input,
            self.clock,
            self.progress,
            self.change_timeout_s,
            self.max_retries,
            self.max_clicks_per_minute,
            self.unknown_screen_timeout_s,
            text_value=self.text_value,
            result=self.result,
        )
        runner.bait_budget = self.bait_budget
        return runner

    def returned_to_home(self) -> None:
        if self.result_overlay_since is not None:
            # The gate is shared by successive rounds in both desktop and CLI.
            self.input.gate.defer(POST_POPUP_DELAY_S)
        self.finished = True
        self.finished_reason = "returned_to_home"

    def process(self, frame: Frame) -> None:
        if self.paused_reason or self.finished or frame.index == self.last_index:
            return
        now = self.clock.now()
        if self.result_overlay_since is None and self.bait_budget is not None and not self.bait_checked:
            cast_button = self.screens["init"]["detectors"][0].detect(frame)
            if cast_button is not None:
                budget = self.bait_budget
                bait_count = (
                    budget.remaining
                    if self.bait_reported
                    else self.bait_reading.observe(
                        budget.reader.read(frame.image, cast_button.rect), now
                    )
                )
                multiplier = self.multiplier_reading.observe(
                    budget.reader.multiplier(frame.image, cast_button.rect), now
                )
                if bait_count is None:
                    self.last_index = frame.index
                    if self.bait_reading.expired(now):
                        self._pause("fishing bait count unreadable", frame)
                    return
                budget.remaining = bait_count
                if not self.bait_reported:
                    self.events.append(
                        {"event": "bait_count", "count": bait_count, "estimated": False, "at": now}
                    )
                    self.bait_reported = True
                if budget.stop_at is not None and bait_count <= budget.stop_at:
                    self.last_index = frame.index
                    self.finished = True
                    self.finished_reason = "bait_limit"
                    self.events.append(
                        {"event": "bait_limit", "count": bait_count, "limit": budget.stop_at, "at": now}
                    )
                    return
                if multiplier is None:
                    self.last_index = frame.index
                    if self.multiplier_reading.expired(now):
                        self._pause("fishing multiplier unreadable", frame)
                    return
                if bait_count < multiplier:
                    self._pause(
                        f"fishing x{multiplier} requires {multiplier} rods; available {bait_count}",
                        frame,
                    )
                    return
                self.bait_checked = True
                self.events.append({"event": "fishing_multiplier", "value": multiplier, "at": now})
        claim_point = self.result.claim_point(frame.image)
        if claim_point is not None:
            self.last_index = frame.index
            self.unknown_since = None
            self.waiting_screen = None
            if self.result_overlay_since is None:
                self.result_overlay_since = now
            self.progress_wait_since = None
            self.awaiting_progress_since = None
            if self.last_reward_click_at is None or now - self.last_reward_click_at >= 5:
                if self.reward_clicks >= 3:
                    self._pause("fishing reward did not close", frame)
                    return
                if self.input.gate.ready():
                    self.input.tap(claim_point)
                    self.click_times.append(now)
                    self.events.append(
                        {"event": "click", "screen": "reward", "at": now, "score": 1.0}
                    )
                    self.last_clicked_screen = "reward"
                    self.last_reward_click_at = now
                    self.reward_clicks += 1
            return
        dismiss_point = self.result.dismiss_point(frame.image)
        if dismiss_point is not None or self.result.result_overlay_visible(frame.image):
            self.last_index = frame.index
            self.unknown_since = None
            self.waiting_screen = None
            if self.result_overlay_since is None:
                self.result_overlay_since = now
            self.progress_wait_since = None
            self.awaiting_progress_since = None
            if now - self.result_overlay_since >= RESULT_OVERLAY_TIMEOUT_S:
                self._pause("fishing result did not close", frame)
                return
            if (
                dismiss_point is not None
                and not self.footer_blocked
                and self.input.gate.ready()
                and (
                    self.last_result_click_at is None
                    or now >= self.last_result_click_at + RESULT_RETRY_INTERVAL_S
                )
            ):
                if not self._within_click_limit(now, frame):
                    return
                self.input.tap(dismiss_point)
                self.click_times.append(now)
                self.events.append({"event": "click", "screen": "result", "at": now, "score": 1.0})
                self.last_clicked_screen = "result"
                self.last_result_click_at = now
            return
        if self.result_overlay_since is not None:
            self.last_index = frame.index
            home = self.screens["init"]["detectors"][0].detect(frame)
            if home is not None:
                self.returned_to_home()
            elif now - self.result_overlay_since >= RESULT_OVERLAY_TIMEOUT_S:
                self._pause("fishing result did not close", frame)
            return
        observation = self.progress.observe(frame.image)
        if observation is None:
            self.fishing_diagnostic = {"state": "progress_not_detected"}
            self.progress_was_missing = self.last_progress_at is not None
            if self.last_clicked_screen in ("bite", "timing", "result", "reward"):
                home = self.screens["init"]["detectors"][0].detect(frame)
                if home is not None:
                    self.last_index = frame.index
                    self.returned_to_home()
                    return
            if self.awaiting_progress_since is not None and now - self.awaiting_progress_since >= 15:
                self._pause("fishing progress not detected after bite", frame)
                return
            if self.last_progress_at is not None and now - self.last_progress_at >= 1:
                self.timing_armed = True
                self.predictor.reset()
            if self.last_progress_at is not None and now - self.last_progress_at >= 10:
                self.finished = True
                self.finished_reason = "timing_complete"
                return
            event_count = len(self.events)
            super().process(frame)
            for event in self.events[event_count:]:
                if event.get("screen") == "init":
                    self.footer_blocked = (
                        self.result.clear_footer_point(frame.image, dimmed=False) is None
                    )
                elif event.get("screen") == "bite":
                    self.awaiting_progress_since = now
            return
        self.last_index = frame.index
        self.awaiting_progress_since = None
        if self.timing_armed and (
            self.progress_wait_since is None
            or self.progress_was_missing
            and self.last_progress_at is not None
            and now - self.last_progress_at >= 1
        ):
            self.progress_wait_since = now
        self.progress_was_missing = False
        previous_progress_at = self.last_progress_at
        self.last_progress_at = now
        self.unknown_since = None
        self.waiting_screen = None
        now = self.clock.now()
        predicted = self.predictor.predict(observation, frame.timestamp, now)
        uncertainty = self.predictor.uncertainty
        margin = (observation.yellow_right - observation.yellow_left) * 0.25
        ready = (
            predicted is not None
            and observation.yellow_left + margin <= predicted <= observation.yellow_right - margin
            and not (now - frame.timestamp > 0.25 and uncertainty > margin)
        )
        self.fishing_diagnostic = {
            "state": "evaluating_timing",
            "yellow": [observation.yellow_left, observation.yellow_right],
            "marker": [observation.marker_left, observation.marker_right],
            "predicted": round(predicted, 1) if predicted is not None else None,
            "uncertainty": round(uncertainty, 1) if math.isfinite(uncertainty) else None,
            "frame_age_ms": round(max(0, now - frame.timestamp) * 1000),
            "timing_armed": self.timing_armed,
        }
        delay = None
        if (
            not ready
            and self.timing_armed
            and predicted is not None
            and uncertainty <= (observation.yellow_right - observation.yellow_left) / 2
        ):
            delay = self.predictor.next_center_delay(observation, now)
            if delay is None or delay > 0.35:
                delay = None
        if not ready and delay is None:
            self.fishing_diagnostic["state"] = (
                "prediction_unavailable" if predicted is None else "timing_window_not_ready"
            )
            if self.progress_wait_since is not None and now - self.progress_wait_since >= 10:
                self._pause(f"fishing timing stalled: {self.fishing_diagnostic['state']}", frame)
            self.timing_armed = True
            return
        assert predicted is not None
        if not self.timing_armed:
            self.fishing_diagnostic["state"] = "timing_already_clicked"
            return
        button = self.screens["bite"]["detectors"][0].detect(frame)
        if button is None:
            self.fishing_diagnostic["state"] = "timing_button_not_detected"
            if self.progress_wait_since is not None and now - self.progress_wait_since >= 10:
                self._pause("fishing timing stalled: timing button not detected", frame)
            return
        if delay is not None:
            delay = self.predictor.next_center_delay(observation, self.clock.now())
            if delay is None or delay > 0.35:
                self.fishing_diagnostic["state"] = "scheduled_window_lost"
                if self.progress_wait_since is not None and now - self.progress_wait_since >= 10:
                    self._pause("fishing timing stalled: scheduled window lost", frame)
                return
            time.sleep(delay)
            now = self.clock.now()
        self.input.inner.tap(button.rect.center)
        self.click_times.append(now)
        self.events.append(
            {
                "event": "click",
                "screen": "timing",
                "at": now,
                "score": button.score,
                "yellow": [observation.yellow_left, observation.yellow_right],
                "marker": [observation.marker_left, observation.marker_right],
                "predicted": round(predicted, 1),
                "uncertainty": round(uncertainty, 1),
                "frame_age_ms": round(max(0, now - frame.timestamp) * 1000),
                "progress_gap_ms": (
                    round((now - previous_progress_at) * 1000)
                    if previous_progress_at is not None
                    else None
                ),
                "scheduled_ms": round(delay * 1000) if delay is not None else 0,
            }
        )
        self.last_clicked_screen = "timing"
        self.timing_armed = False
        self.progress_wait_since = None
        self.fishing_diagnostic["state"] = "timing_clicked"
        self.timing_clicks += 1
