from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import cv2
import yaml
from gametool.core import Clock, Rect
from gametool.features.artifact_adventure.engine import GatedInput, Runner
from gametool.features.fishing.buttons import FishingButtonDetector
from gametool.features.fishing.runner import (
    FishingProgressDetector,
    FishingResultDetector,
    FishingRunner,
)
from gametool.vision.glyph import GlyphNumberReader
from gametool.vision.templates import ColorClassifier, TemplateDetector, TemplateMatcher
from pydantic import BaseModel, Field, model_validator


class MatchConfig(BaseModel):
    name: str | None = None
    fishing_button: Literal["cast", "reel"] | None = None
    template: str
    scales: list[float] = Field(min_length=1)
    threshold: float = Field(ge=0, le=1)
    mask: str | None = None
    mask_mode: str | None = None
    roi: tuple[int, int, int, int] | None = None
    sharpness_ratio_min: float | None = Field(default=None, ge=0, le=1)
    brightness_tolerance: float | None = Field(default=None, ge=0, le=1)
    fill_color_distance: float | None = Field(default=None, ge=0)
    fill_rect: tuple[int, int, int, int] | None = None

    @model_validator(mode="after")
    def valid_matcher(self) -> MatchConfig:
        if any(scale <= 0 for scale in self.scales):
            raise ValueError("All template scales must be positive")
        if self.mask and self.mask_mode:
            raise ValueError("Use a mask file or mask_mode, not both")
        if self.mask_mode not in (None, "text"):
            raise ValueError("Unsupported mask_mode")
        return self


class ColorConfig(BaseModel):
    rect: tuple[int, int, int, int]
    relative_to: str | None = None
    references: dict[str, tuple[int, int, int]] = Field(min_length=1)
    s_min: int = 110
    v_min: int = 170
    min_pixels: int = 300
    max_distance: float = 40


class DecisionConfig(BaseModel):
    type: str
    classifier: ColorConfig
    map: dict[str, str]
    fallback_digits: FallbackDigitsConfig | None = None


class FallbackDigitsConfig(BaseModel):
    relative_to: str
    rect: tuple[int, int, int, int]
    glyph_templates: dict[str, str]
    fight: str
    retreat: str
    min_score: float = Field(default=0.8, ge=0, le=1)
    mode: Literal["white", "color"] = "color"

    @model_validator(mode="after")
    def valid_glyphs(self) -> FallbackDigitsConfig:
        if not set("0123456789%+").issubset(self.glyph_templates):
            raise ValueError("Fallback needs glyphs 0-9, % and +")
        return self


class ActionConfig(BaseModel):
    type: Literal["click", "click_anywhere", "swipe", "replace_text"]
    offset: tuple[int, int] = (0, 0)
    point: tuple[float, float] = (0.5, 0.5)
    jitter_px: int = Field(default=0, ge=0)
    start: tuple[int, int] | None = None
    end: tuple[int, int] | None = None
    duration_ms: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def valid_action(self) -> ActionConfig:
        if self.type == "swipe" and (
            self.start is None or self.end is None or self.duration_ms is None
        ):
            raise ValueError("Swipe requires start, end and duration_ms")
        if self.type == "click_anywhere" and any(not 0 <= value <= 1 for value in self.point):
            raise ValueError("Click point must be inside the game frame")
        return self


class ScreenConfig(BaseModel):
    detect: MatchConfig | None = None
    detect_all: list[MatchConfig] | None = None
    detect_any: list[MatchConfig] | None = None
    action: ActionConfig | None = None
    decide: DecisionConfig | None = None
    session_end: bool = False
    expect_change: bool = True
    retry_interval_s: float | None = Field(default=None, gt=0)
    once: bool = False
    next: list[str] = Field(default_factory=list)
    requires_previous: str | None = None

    @model_validator(mode="after")
    def valid_detector(self) -> ScreenConfig:
        if sum(value is not None for value in (self.detect, self.detect_all, self.detect_any)) != 1:
            raise ValueError("Specify exactly one of detect, detect_all and detect_any")
        if self.detect_all is not None and not self.detect_all:
            raise ValueError("detect_all requires at least one template")
        if self.detect_any is not None and not self.detect_any:
            raise ValueError("detect_any requires at least one template")
        if self.detect_any is not None and self.decide is not None:
            raise ValueError("detect_any cannot be used with decide")
        if self.action is None and self.decide is None:
            raise ValueError("Screen needs action or decide")
        return self


class InterruptConfig(BaseModel):
    name: str
    priority: int = 0
    detect: MatchConfig
    action: ActionConfig
    cooldown_ms: int = Field(default=1000, ge=0)


class SafetyConfig(BaseModel):
    min_click_interval_ms: int = Field(default=1000, ge=0)
    click_jitter_ms: tuple[int, int] = (0, 200)
    change_timeout_s: float = Field(default=5, gt=0)
    max_retries_per_screen: int = Field(default=3, ge=0)
    max_clicks_per_minute: int = Field(default=40, ge=1)
    unknown_screen_timeout_s: float = Field(default=30, gt=0)


class FlowConfig(BaseModel):
    module: str
    standard_resolution: tuple[int, int] = (540, 960)
    safety: SafetyConfig = Field(default_factory=SafetyConfig)
    screens: dict[str, ScreenConfig] = Field(min_length=1)
    interrupts: list[InterruptConfig] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_click_interval(self) -> FlowConfig:
        interval = self.safety.min_click_interval_ms
        if interval < 1000 and not (self.module == "fishing" and interval == 0):
            raise ValueError("min_click_interval_ms must be at least 1000 outside fast fishing")
        return self


def _validate_rect(rect: tuple[int, int, int, int], resolution: tuple[int, int]) -> None:
    x, y, width, height = rect
    if (
        x < 0
        or y < 0
        or width <= 0
        or height <= 0
        or x + width > resolution[0]
        or y + height > resolution[1]
    ):
        raise ValueError(f"ROI outside {resolution[0]}x{resolution[1]}: {rect}")


def _asset_path(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"Template escapes asset directory: {name}")
    if not path.is_file():
        raise FileNotFoundError(path)
    return path


def load_flow(path: Path, asset_root: Path) -> FlowConfig:
    flow = FlowConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
    if flow.standard_resolution != (540, 960):
        raise ValueError("This module requires 540x960 normalized frames")
    if (
        flow.safety.click_jitter_ms[0] < 0
        or flow.safety.click_jitter_ms[1] < flow.safety.click_jitter_ms[0]
    ):
        raise ValueError("Invalid click jitter")
    specs = [
        spec
        for screen in flow.screens.values()
        for spec in (
            [screen.detect] if screen.detect else screen.detect_all or screen.detect_any or []
        )
    ]
    specs += [interrupt.detect for interrupt in flow.interrupts]
    for spec in specs:
        _asset_path(asset_root, spec.template)
        if spec.mask:
            _asset_path(asset_root, spec.mask)
        if spec.roi:
            _validate_rect(spec.roi, flow.standard_resolution)
        if spec.fill_rect and (
            spec.fill_rect[0] < 0
            or spec.fill_rect[1] < 0
            or spec.fill_rect[2] <= 0
            or spec.fill_rect[3] <= 0
        ):
            raise ValueError("Invalid fill region")
    for name, screen in flow.screens.items():
        if screen.decide and screen.decide.classifier.relative_to is None:
            _validate_rect(screen.decide.classifier.rect, flow.standard_resolution)
        if screen.decide and screen.decide.type != "by_color":
            raise ValueError("Unsupported decision type")
        if screen.decide and screen.decide.fallback_digits:
            fallback = screen.decide.fallback_digits
            for glyph_path in fallback.glyph_templates.values():
                _asset_path(asset_root, glyph_path)
        if any(target not in flow.screens for target in screen.next):
            raise ValueError("Unknown next screen")
        if screen.requires_previous is not None and (
            screen.requires_previous not in flow.screens or screen.requires_previous == name
        ):
            raise ValueError("Unknown previous screen")
    return flow


def compile_flow(
    flow: FlowConfig,
    asset_root: Path,
    input_control: GatedInput,
    clock: Clock,
    text_value: str | None = None,
) -> Runner:
    if text_value is None and any(
        screen.action is not None and screen.action.type == "replace_text"
        for screen in flow.screens.values()
    ):
        raise ValueError("Text action requires a value")

    def detector(spec: MatchConfig) -> TemplateDetector | FishingButtonDetector:
        if spec.fishing_button is not None:
            if flow.module != "fishing" or spec.roi is None or len(spec.scales) != 1:
                raise ValueError("Fishing buttons require one scale and a search region")
            return FishingButtonDetector(
                _asset_path(asset_root, spec.template),
                spec.fishing_button,
                spec.scales[0],
                spec.threshold,
                Rect(*spec.roi),
            )
        matcher = TemplateMatcher.from_file(
            _asset_path(asset_root, spec.template),
            spec.scales,
            spec.threshold,
            _asset_path(asset_root, spec.mask) if spec.mask else None,
            Rect(*spec.roi) if spec.roi else None,
            spec.mask_mode,
        )
        return TemplateDetector(
            matcher,
            spec.sharpness_ratio_min,
            spec.brightness_tolerance,
            spec.fill_color_distance,
            Rect(*spec.fill_rect) if spec.fill_rect else None,
        )

    screens: dict[str, dict[str, Any]] = {}
    for name, spec in flow.screens.items():
        match_specs = [spec.detect] if spec.detect else spec.detect_all or spec.detect_any or []
        # Older asset packs ended the adventure before the milestone popup could appear.
        legacy_adventure_accept = (
            flow.module == "artifact_adventure"
            and name == "accept"
            and spec.session_end
            and "init" in flow.screens
        )
        entry: dict[str, Any] = {
            "detectors": [detector(item) for item in match_specs],
            "action": spec.action.model_dump(exclude_none=True) if spec.action else None,
            "session_end": spec.session_end and not legacy_adventure_accept,
            "expect_change": spec.expect_change,
            "once": spec.once,
            "next": ["init"] if legacy_adventure_accept else spec.next,
            "requires_previous": spec.requires_previous,
        }
        if spec.retry_interval_s is not None:
            entry["retry_interval_s"] = spec.retry_interval_s
        if spec.detect_any is not None:
            entry["match_mode"] = "any"
        if spec.decide:
            names = {item.name: index for index, item in enumerate(match_specs)}
            if any(target not in names for target in spec.decide.map.values()):
                raise ValueError(f"Unknown decision target in {name}")
            color = spec.decide.classifier
            if color.relative_to is not None and color.relative_to not in names:
                raise ValueError(f"Unknown color anchor in {name}")
            entry["decide"] = {
                "classifier": ColorClassifier(
                    color.rect,
                    color.references,
                    color.s_min,
                    color.v_min,
                    color.min_pixels,
                    color.max_distance,
                ),
                "relative_to": names[color.relative_to] if color.relative_to else None,
                "rect": color.rect,
                "map": {label: names[target] for label, target in spec.decide.map.items()},
            }
            fallback = spec.decide.fallback_digits
            if fallback:
                if any(
                    target not in names
                    for target in (fallback.relative_to, fallback.fight, fallback.retreat)
                ):
                    raise ValueError(f"Unknown glyph fallback target in {name}")
                glyphs = {}
                for label, path in fallback.glyph_templates.items():
                    glyph_image = cv2.imread(str(_asset_path(asset_root, path)), cv2.IMREAD_COLOR)
                    if glyph_image is None:
                        raise ValueError("Invalid glyph image")
                    glyphs[label] = glyph_image
                entry["decide"]["fallback"] = {
                    "reader": GlyphNumberReader(glyphs, fallback.min_score, fallback.mode),
                    "relative_to": names[fallback.relative_to],
                    "rect": fallback.rect,
                    "fight": names[fallback.fight],
                    "retreat": names[fallback.retreat],
                }
        screens[name] = entry
    interrupts = [
        {
            "name": item.name,
            "detectors": [detector(item.detect)],
            "action": item.action.model_dump(exclude_none=True),
            "cooldown_ms": item.cooldown_ms,
        }
        for item in sorted(flow.interrupts, key=lambda item: item.priority, reverse=True)
    ]
    safety = flow.safety
    if flow.module == "fishing":
        return FishingRunner(
            screens,
            interrupts,
            input_control,
            clock,
            FishingProgressDetector(asset_root),
            safety.change_timeout_s,
            safety.max_retries_per_screen,
            safety.max_clicks_per_minute,
            safety.unknown_screen_timeout_s,
            text_value=text_value,
            result=FishingResultDetector(asset_root),
        )
    return Runner(
        screens,
        interrupts,
        input_control,
        clock,
        safety.change_timeout_s,
        safety.max_retries_per_screen,
        safety.max_clicks_per_minute,
        safety.unknown_screen_timeout_s,
        text_value=text_value,
    )
