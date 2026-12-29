from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from gametool.core import DetectionResult, Frame, Match, Rect


class FrameNormalizer:
    def __init__(
        self,
        width: int = 540,
        height: int = 960,
        tolerance: float = 0.015,
        stretch_to_target: bool = False,
    ):
        self.width, self.height, self.tolerance = width, height, tolerance
        self.stretch_to_target = stretch_to_target
        self.retain_roster = False

    def roster_strip(self, image: np.ndarray, viewport: Rect) -> np.ndarray | None:
        if (
            not self.retain_roster
            or viewport.w < 675
            or abs(viewport.w / viewport.h - 540 / 960) > self.tolerance
        ):
            return None
        raw = viewport.crop(image)
        strip = raw[round(viewport.h * 550 / 960) : round(viewport.h * 800 / 960)]
        if viewport.w > 1080:
            return cv2.resize(strip, (1080, 500), interpolation=cv2.INTER_AREA)
        return strip.copy()

    def normalize(self, image: np.ndarray) -> np.ndarray:
        return self.normalize_with_viewport(image)[0]

    def normalize_with_viewport(
        self, image: np.ndarray, viewport: Rect | None = None
    ) -> tuple[np.ndarray, Rect]:
        if image.ndim != 3 or image.shape[2] != 3:
            raise ValueError("Expected BGR game frame")
        height, width = image.shape[:2]
        if viewport is None:
            viewport = Rect(0, 0, width, height)
            if (
                not self.stretch_to_target
                and abs(width / height - self.width / self.height) > self.tolerance
            ):
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                _, _, stats, _ = cv2.connectedComponentsWithStats(
                    (gray > 15).astype(np.uint8), connectivity=8
                )
                if len(stats) > 1:
                    x, y, candidate_width, candidate_height, pixels = max(
                        stats[1:], key=lambda item: item[4]
                    )
                    if (
                        pixels >= width * height * 0.15
                        and abs(candidate_width / candidate_height - self.width / self.height)
                        <= self.tolerance
                    ):
                        viewport = Rect(int(x), int(y), int(candidate_width), int(candidate_height))
        if (
            viewport.x < 0
            or viewport.y < 0
            or viewport.x + viewport.w > width
            or viewport.y + viewport.h > height
        ):
            raise ValueError("Game viewport moved outside capture")
        ratio = viewport.w / viewport.h
        if self.stretch_to_target or abs(ratio - self.width / self.height) <= self.tolerance:
            normalized_height = self.height
        elif 0.42 <= ratio <= 0.6:
            normalized_height = round(viewport.h * self.width / viewport.w)
        else:
            raise ValueError(f"Game aspect ratio changed: {viewport.w}x{viewport.h}")
        content = viewport.crop(image)
        if content.shape[:2] == (normalized_height, self.width):
            return content, viewport
        return (
            cv2.resize(content, (self.width, normalized_height), interpolation=cv2.INTER_AREA),
            viewport,
        )


def normalize_campaign_screenshot(image: np.ndarray) -> np.ndarray:
    """Normalize a game frame or an LDPlayer window screenshot for offline checks."""
    if image.ndim != 3 or image.shape[2] != 3:
        raise ValueError("Expected BGR screenshot")
    height, width = image.shape[:2]
    normalizer = FrameNormalizer()
    if image.shape[:2] == (960, 540) or abs(width / height - 540 / 960) <= 0.015:
        return normalizer.normalize(image)

    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    row_mean = gray[:, : round(width * 0.85)].mean(axis=1)
    top_edges = np.flatnonzero(np.diff(row_mean)[5 : round(height * 0.12)] > 40)
    if not len(top_edges):
        raise ValueError("Could not find game below emulator title bar")
    top = int(top_edges[0]) + 6
    column_mean = gray[top : round(height * 0.9), :].mean(axis=0)
    right_start = round(width * 0.75)
    right_edges = np.flatnonzero(np.diff(column_mean)[right_start:] < -40)
    if not len(right_edges):
        raise ValueError("Could not find game beside emulator toolbar")
    right = min(
        (int(edge) + right_start + 1 for edge in right_edges),
        key=lambda candidate: abs(candidate / (height - top) - 540 / 960),
    )
    if abs(right / (height - top) - 540 / 960) > 0.015:
        raise ValueError("Emulator game viewport has an unexpected aspect ratio")
    return normalizer.normalize_with_viewport(image, Rect(0, top, right, height - top))[0]


@dataclass(frozen=True)
class Quality:
    sharpness: float
    brightness: float
    fill_lab: tuple[float, float, float]


def quality_metrics(image: np.ndarray, fill_rect: Rect | None = None) -> Quality:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    fill = fill_rect.crop(image) if fill_rect else image
    if fill.size == 0:
        raise ValueError("Empty fill color region")
    lab = cv2.cvtColor(fill, cv2.COLOR_BGR2LAB).reshape(-1, 3).mean(axis=0)
    return Quality(
        float(cv2.Laplacian(gray, cv2.CV_64F).var()),
        float(gray.mean()),
        (float(lab[0]), float(lab[1]), float(lab[2])),
    )


class TemplateMatcher:
    def __init__(
        self,
        template: np.ndarray,
        scales: Sequence[float],
        threshold: float,
        mask: np.ndarray | None = None,
        roi: Rect | None = None,
        mask_mode: str | None = None,
    ):
        if not 0 <= threshold <= 1 or not scales or any(scale <= 0 for scale in scales):
            raise ValueError("Invalid matcher threshold or scale")
        self.threshold, self.roi = threshold, roi
        if mask_mode == "text" and mask is None:
            gray_source = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
            _, mask = cv2.threshold(gray_source, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        elif mask_mode is not None and mask_mode != "text":
            raise ValueError(f"Unsupported mask mode: {mask_mode}")
        self.variants: list[tuple[np.ndarray, np.ndarray | None, np.ndarray]] = []
        self.coarse_variants: list[tuple[np.ndarray, np.ndarray | None, int]] = []
        for scale in scales:
            size = (round(template.shape[1] * scale), round(template.shape[0] * scale))
            if min(size) < 8:
                raise ValueError("Scaled template too small")
            resized = cv2.resize(
                template, size, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
            )
            gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
            resized_mask = None
            if mask is not None:
                resized_mask = cv2.resize(mask, size, interpolation=cv2.INTER_NEAREST)
                if resized_mask.ndim == 3:
                    resized_mask = cv2.cvtColor(resized_mask, cv2.COLOR_BGR2GRAY)
                resized_mask = np.where(resized_mask > 127, 255, 0).astype(np.uint8)
            self.variants.append((gray, resized_mask, resized))
            factor = 3 if min(size) >= 24 else 2
            coarse_size = (max(1, size[0] // factor), max(1, size[1] // factor))
            coarse_template = cv2.resize(gray, coarse_size, interpolation=cv2.INTER_AREA)
            coarse_mask = (
                cv2.resize(resized_mask, coarse_size, interpolation=cv2.INTER_NEAREST)
                if resized_mask is not None
                else None
            )
            self.coarse_variants.append((coarse_template, coarse_mask, factor))

    @classmethod
    def from_file(
        cls,
        path: Path,
        scales: Sequence[float],
        threshold: float,
        mask_path: Path | None = None,
        roi: Rect | None = None,
        mask_mode: str | None = None,
    ) -> TemplateMatcher:
        image = cv2.imread(str(path))
        if image is None:
            raise FileNotFoundError(path)
        mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE) if mask_path else None
        if mask_path and mask is None:
            raise FileNotFoundError(mask_path)
        return cls(image, scales, threshold, mask, roi, mask_mode)

    def match(self, image: np.ndarray) -> Match | None:
        area, roi = self._region(image)
        if area.size == 0:
            return None
        gray = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)
        coarse_frames: dict[int, np.ndarray] = {}
        best: Match | None = None
        for index, (template, mask, _) in enumerate(self.variants):
            height, width = template.shape
            if height > gray.shape[0] or width > gray.shape[1]:
                continue
            coarse_template, coarse_mask, factor = self.coarse_variants[index]
            if factor not in coarse_frames:
                coarse_frames[factor] = cv2.resize(
                    gray,
                    (max(1, gray.shape[1] // factor), max(1, gray.shape[0] // factor)),
                    interpolation=cv2.INTER_AREA,
                )
            coarse = coarse_frames[factor]
            if (
                coarse_template.shape[0] > coarse.shape[0]
                or coarse_template.shape[1] > coarse.shape[1]
            ):
                continue
            candidates = cv2.matchTemplate(
                coarse, coarse_template, cv2.TM_CCOEFF_NORMED, mask=coarse_mask
            )
            candidates = np.nan_to_num(candidates, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, coarse_score, _, coarse_location = cv2.minMaxLoc(candidates)
            if coarse_score < 0.4:
                continue
            x0 = max(0, coarse_location[0] * factor - 6)
            y0 = max(0, coarse_location[1] * factor - 6)
            x1 = min(gray.shape[1], coarse_location[0] * factor + width + 9)
            y1 = min(gray.shape[0], coarse_location[1] * factor + height + 9)
            patch = gray[y0:y1, x0:x1]
            if patch.shape[0] < height or patch.shape[1] < width:
                continue
            scores = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED, mask=mask)
            scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, score, _, location = cv2.minMaxLoc(scores)
            if score < self.threshold or (best is not None and score <= best.score):
                continue
            x = x0 + location[0] + (roi.x if roi else 0)
            y = y0 + location[1] + (roi.y if roi else 0)
            best = Match(float(score), Rect(x, y, width, height), index)
        if best is None and roi is not None:
            candidate = self.best(image)
            if candidate is not None and candidate.score >= self.threshold:
                return candidate
        return best

    def best(self, image: np.ndarray) -> Match | None:
        area, roi = self._region(image)
        if area.size == 0:
            return None
        gray = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)
        best: Match | None = None
        for index, (template, mask, _) in enumerate(self.variants):
            height, width = template.shape
            if height > gray.shape[0] or width > gray.shape[1]:
                continue
            scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED, mask=mask)
            scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
            _, score, _, location = cv2.minMaxLoc(scores)
            if best is None or score > best.score:
                x = location[0] + (roi.x if roi else 0)
                y = location[1] + (roi.y if roi else 0)
                best = Match(float(score), Rect(x, y, width, height), index)
        return best

    def _region(self, image: np.ndarray) -> tuple[np.ndarray, Rect | None]:
        roi = self.roi
        if roi is not None and image.shape[0] != 960:
            ratio = image.shape[0] / 960
            roi = Rect(roi.x, round(roi.y * ratio), roi.w, round(roi.h * ratio))
        return (roi.crop(image) if roi else image), roi


class TemplateDetector:
    def __init__(
        self,
        matcher: TemplateMatcher,
        sharpness_ratio_min: float | None = None,
        brightness_tolerance: float | None = None,
        fill_color_distance: float | None = None,
        fill_rect: Rect | None = None,
    ):
        self.matcher = matcher
        self.sharpness_ratio_min = sharpness_ratio_min
        self.brightness_tolerance = brightness_tolerance
        self.fill_color_distance = fill_color_distance
        self.fill_rect = fill_rect
        self.reference = [quality_metrics(color, fill_rect) for _, _, color in matcher.variants]

    def detect(self, frame: Frame) -> Match | None:
        match = self.matcher.match(frame.image)
        result = self._judge(match, frame)
        return result.match if result.found else None

    def explain(self, frame: Frame) -> DetectionResult:
        fast = self.matcher.match(frame.image)
        best = self.matcher.best(frame.image)
        if fast is None and best is not None and best.score >= self.matcher.threshold:
            return DetectionResult(False, best, "coarse search missed candidate")
        return self._judge(fast or best, frame)

    def _judge(self, match: Match | None, frame: Frame) -> DetectionResult:
        if match is None:
            return DetectionResult(False, None, "template larger than ROI")
        if match.score < self.matcher.threshold:
            return DetectionResult(False, match, "score below threshold")
        observed = quality_metrics(match.rect.crop(frame.image), self.fill_rect)
        reference = self.reference[match.variant]
        if (
            self.sharpness_ratio_min is not None
            and observed.sharpness < reference.sharpness * self.sharpness_ratio_min
        ):
            return DetectionResult(False, match, "blurred match")
        if (
            self.brightness_tolerance is not None
            and abs(observed.brightness - reference.brightness)
            > reference.brightness * self.brightness_tolerance
        ):
            return DetectionResult(False, match, "brightness changed")
        if (
            self.fill_color_distance is not None
            and np.linalg.norm(np.subtract(observed.fill_lab, reference.fill_lab))
            > self.fill_color_distance
        ):
            return DetectionResult(False, match, "fill color changed")
        return DetectionResult(True, match, "accepted")


@dataclass(frozen=True)
class ColorResult:
    label: str | None
    distance: float
    pixel_count: int


class ColorClassifier:
    def __init__(
        self,
        rect: tuple[int, int, int, int],
        references: dict[str, tuple[int, int, int]],
        s_min: int = 110,
        v_min: int = 170,
        min_pixels: int = 300,
        max_distance: float = 40,
    ):
        self.rect = Rect(*rect)
        self.references = {
            label: cv2.cvtColor(np.array([[color]], dtype=np.uint8), cv2.COLOR_BGR2LAB)[
                0, 0
            ].astype(float)
            for label, color in references.items()
        }
        self.s_min, self.v_min, self.min_pixels, self.max_distance = (
            s_min,
            v_min,
            min_pixels,
            max_distance,
        )

    def classify(
        self, image: np.ndarray, rect: tuple[int, int, int, int] | None = None
    ) -> ColorResult:
        region = (Rect(*rect) if rect else self.rect).crop(image)
        if region.size == 0:
            return ColorResult(None, float("inf"), 0)
        hsv = cv2.cvtColor(region, cv2.COLOR_BGR2HSV)
        selected = (hsv[:, :, 1] >= self.s_min) & (hsv[:, :, 2] >= self.v_min)
        count = int(selected.sum())
        if count < self.min_pixels:
            return ColorResult(None, float("inf"), count)
        lab = cv2.cvtColor(region, cv2.COLOR_BGR2LAB)[selected]
        color = np.median(lab, axis=0)
        label, distance = min(
            (
                (label, float(np.linalg.norm(color - reference)))
                for label, reference in self.references.items()
            ),
            key=lambda item: item[1],
        )
        return ColorResult(label if distance <= self.max_distance else None, distance, count)
