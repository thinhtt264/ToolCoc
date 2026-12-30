from __future__ import annotations

from pathlib import Path
from typing import Literal

import cv2
from gametool.core import DetectionResult, Frame, Match, Rect


class FishingButtonDetector:
    """Match the upper rim of a game sprite, independent of the equipped rod."""

    def __init__(
        self,
        path: Path,
        button: Literal["cast", "reel"],
        scale: float,
        threshold: float,
        roi: Rect,
    ) -> None:
        sprite = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if sprite is None:
            raise ValueError(f"Invalid fishing sprite: {path}")
        scaled = cv2.resize(sprite, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        # Coordinates on the 540-wide game surface. The cast target also anchors
        # the bait counter and multiplier, which sit outside the sprite.
        if button == "cast":
            rim = Rect(43, 1, 72, 28)
            self.target = Rect(-45, -9, 156, 156)
        else:
            rim = Rect(62, 17, 88, 30)
            self.target = Rect(-46, -6, 180, 180)
        self.template = rim.crop(scaled).copy()
        if self.template.shape[:2] != (rim.h, rim.w) or rim.w > roi.w or rim.h > roi.h:
            raise ValueError("Invalid fishing sprite region")
        self.roi = roi
        self.threshold = threshold

    def detect(self, frame: Frame) -> Match | None:
        result = self.explain(frame)
        return result.match if result.found else None

    def explain(self, frame: Frame) -> DetectionResult:
        # Tall phone captures add space above the bottom controls.
        top = self.roi.y + frame.image.shape[0] - 960
        area = Rect(self.roi.x, top, self.roi.w, self.roi.h).crop(frame.image)
        if area.shape[:2] != (self.roi.h, self.roi.w):
            return DetectionResult(False, None, "button outside frame")
        scores = cv2.matchTemplate(area, self.template, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        target = self.target
        rect = Rect(self.roi.x + x + target.x, top + y + target.y, target.w, target.h)
        match = Match(score, rect)
        if score < self.threshold:
            return DetectionResult(False, match, "score below threshold")
        # The disabled reel and dimmed overlays can retain the same outline.
        h, w = self.template.shape[:2]
        difference = cv2.absdiff(area[y : y + h, x : x + w], self.template)
        if sum(cv2.mean(difference)[:3]) / 3 > 35:
            return DetectionResult(False, match, "button color changed")
        return DetectionResult(True, match, "accepted")
