from __future__ import annotations

import random
import threading
import time
from collections import deque
from typing import Any, Literal

from gametool.core import (
    Clock,
    Frame,
    InputController,
    Match,
    Point,
    Rect,
    TextInputController,
    ZoomInputController,
)
from gametool.vision.glyph import UnknownGlyph


class ClickTooSoon(RuntimeError):
    def __init__(self, wait_time: float):
        super().__init__(f"Next click allowed in {wait_time:.3f}s")
        self.wait_time = wait_time


class RealClock:
    def now(self) -> float:
        return time.monotonic()


class ClickGate:
    def __init__(
        self, clock: Clock, min_interval_s: float = 1.0, jitter: tuple[float, float] = (0.0, 0.2)
    ):
        if (min_interval_s != 0 and min_interval_s < 1) or jitter[0] < 0 or jitter[1] < jitter[0]:
            raise ValueError("Click interval must be zero or at least one second")
        self.clock, self.min_interval_s, self.jitter = clock, min_interval_s, jitter
        self.next_at = float("-inf")

    def ready(self) -> bool:
        return self.clock.now() >= self.next_at

    def wait_time(self) -> float:
        return max(0.0, self.next_at - self.clock.now())

    def defer(self, delay_s: float) -> None:
        self.next_at = max(self.next_at, self.clock.now() + delay_s)

    def commit(self) -> None:
        self.next_at = self.clock.now() + self.min_interval_s + random.uniform(*self.jitter)


class GatedInput:
    def __init__(self, inner: InputController, gate: ClickGate):
        self.inner, self.gate = inner, gate
        self._lock = threading.Lock()

    def tap(self, point: Point) -> None:
        with self._lock:
            if not self.gate.ready():
                raise ClickTooSoon(self.gate.wait_time())
            self.inner.tap(point)
            self.gate.commit()

    def replace_text(self, point: Point, value: str) -> None:
        with self._lock:
            if not self.gate.ready():
                raise ClickTooSoon(self.gate.wait_time())
            if not isinstance(self.inner, TextInputController):
                raise TypeError("Text input is unavailable")
            self.inner.replace_text(point, value)
            self.gate.commit()

    def zoom_out(self) -> None:
        with self._lock:
            if not self.gate.ready():
                raise ClickTooSoon(self.gate.wait_time())
            if not isinstance(self.inner, ZoomInputController):
                raise TypeError("Zoom input is unavailable")
            self.inner.zoom_out()
            self.gate.commit()

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        with self._lock:
            if not self.gate.ready():
                raise ClickTooSoon(self.gate.wait_time())
            self.inner.swipe(start, end, duration_ms)
            self.gate.commit()


class Runner:
    def __init__(
        self,
        screens: dict[str, dict[str, Any]],
        interrupts: list[dict[str, Any]],
        input_control: GatedInput,
        clock: Clock,
        change_timeout_s: float = 5,
        max_retries: int = 3,
        max_clicks_per_minute: int = 40,
        unknown_screen_timeout_s: float = 30,
        retreat_at: Literal["yellow", "red", "never"] = "red",
        text_value: str | None = None,
    ):
        self.screens = screens
        self.interrupts = interrupts
        self.input = input_control
        self.clock = clock
        self.change_timeout_s = change_timeout_s
        self.max_retries = max_retries
        self.max_clicks_per_minute = max_clicks_per_minute
        self.unknown_screen_timeout_s = unknown_screen_timeout_s
        self.retreat_at = retreat_at
        self.text_value = text_value
        self.last_index = -1
        self.waiting_screen: str | None = None
        self.wait_since = 0.0
        self.retry_count = 0
        self.unknown_since: float | None = None
        self.unready_color_since: float | None = None
        self.cooldowns: dict[str, float] = {}
        self.click_times: deque[float] = deque()
        self.preferred_screen: str | None = "init" if "init" in screens else None
        self.last_clicked_screen: str | None = None
        self.clicked_screens: set[str] = set()
        self.left_start = False
        self.paused_reason: str | None = None
        self.finished = False
        self.finished_reason: str | None = None
        self.events: list[dict[str, Any]] = []

    def process(self, frame: Frame) -> None:
        if self.paused_reason or self.finished or frame.index == self.last_index:
            return
        self.last_index = frame.index
        now = self.clock.now()
        for interrupt in self.interrupts:
            matches = self._matches(interrupt, frame)
            if matches is None:
                continue
            self.unready_color_since = None
            if (
                now >= self.cooldowns.get(interrupt["name"], 0)
                and self.input.gate.ready()
                and self._act(interrupt["action"], matches[0], frame)
            ):
                self.cooldowns[interrupt["name"]] = now + interrupt.get("cooldown_ms", 1000) / 1000
                self.events.append({"event": "interrupt", "name": interrupt["name"], "at": now})
            return

        recognized: list[tuple[str, dict[str, Any], list[Match]]] = []
        tried: set[str] = set()
        for preferred in (self.waiting_screen, self.preferred_screen):
            if preferred is None or preferred in tried or preferred not in self.screens:
                continue
            tried.add(preferred)
            screen = self.screens[preferred]
            if (
                screen.get("once")
                and preferred in self.clicked_screens
                and preferred != self.waiting_screen
            ):
                continue
            matches = self._matches(screen, frame)
            if matches is not None:
                recognized = [(preferred, screen, matches)]
                break
        if not recognized:
            recognized = [
                (name, screen, matches)
                for name, screen in self.screens.items()
                if name not in tried
                and (not screen.get("once") or name not in self.clicked_screens)
                and (matches := self._matches(screen, frame)) is not None
            ]
        if len(recognized) > 1:
            self._pause("ambiguous screen", frame)
            return
        if not recognized:
            self.unready_color_since = None
            if self.unknown_since is None:
                self.unknown_since = now
            elif now - self.unknown_since >= self.unknown_screen_timeout_s:
                self._pause("unknown screen timeout", frame)
            return
        self.unknown_since = None
        name, screen, matches = recognized[0]
        if name == "init" and self.left_start:
            self.finished = True
            self.finished_reason = "returned_to_start"
            return
        if name != "init":
            self.left_start = True
        if "decide" not in screen:
            self.unready_color_since = None
        if self.waiting_screen is not None:
            if name != self.waiting_screen:
                self.waiting_screen, self.retry_count = None, 0
            elif (
                now - self.wait_since < screen.get("retry_interval_s", self.change_timeout_s)
                or not self.input.gate.ready()
            ):
                return
            elif self.retry_count >= self.max_retries:
                self._pause(f"{name} did not change after {self.max_retries} retries", frame)
                return
            else:
                self.retry_count += 1
                self.waiting_screen = None
        if not self.input.gate.ready():
            return
        action = screen.get("action")
        selected = matches[0]
        if "decide" in screen:
            decision = screen["decide"]
            classifier = decision["classifier"]
            anchor_index = decision.get("relative_to")
            rect = None
            if anchor_index is not None:
                anchor = matches[anchor_index].rect
                dx, dy, width, height = decision["rect"]
                rect = (anchor.x + dx, anchor.y + dy, width, height)
            result = classifier.classify(frame.image, rect)
            targets = decision["map"]
            key = targets.get(result.label)
            if result.label in ("green", "yellow", "red") and {
                "green",
                "red",
            }.issubset(targets):
                retreat = (self.retreat_at == "yellow" and result.label != "green") or (
                    self.retreat_at == "red" and result.label == "red"
                )
                key = targets["red" if retreat else "green"]
            fallback = decision.get("fallback")
            if key is None and fallback is not None:
                anchor = matches[fallback["relative_to"]].rect
                dx, dy, width, height = fallback["rect"]
                region = Rect(anchor.x + dx, anchor.y + dy, width, height).crop(frame.image)
                if region.shape[:2] != (height, width):
                    self._pause("glyph region outside game frame", frame)
                    return
                try:
                    value = fallback["reader"].read(region)
                    key = (
                        fallback["fight"]
                        if fallback["reader"].should_fight(value)
                        else fallback["retreat"]
                    )
                except UnknownGlyph as error:
                    self._pause(f"unknown win-rate glyph: {error}", frame)
                    return
            if key is None:
                if result.distance == float("inf"):
                    if self.unready_color_since is None:
                        self.unready_color_since = now
                    elif now - self.unready_color_since >= self.unknown_screen_timeout_s:
                        self._pause("choice color region unavailable", frame)
                    return
                self.unready_color_since = None
                self._pause(
                    f"unknown choice color: {result.distance:.1f}, pixels={result.pixel_count}",
                    frame,
                )
                return
            self.unready_color_since = None
            selected = matches[key]
            action = {"type": "click"}
        if action is None or not self._act(action, selected, frame):
            return
        self.events.append({"event": "click", "screen": name, "at": now, "score": selected.score})
        self.last_clicked_screen = name
        self.clicked_screens.add(name)
        self.preferred_screen = next(iter(screen.get("next", [])), name)
        if screen.get("session_end"):
            self.finished = True
            self.finished_reason = name
        else:
            self.waiting_screen = name if screen.get("expect_change", True) else None
            self.wait_since = now

    def _matches(self, entry: dict[str, Any], frame: Frame) -> list[Match] | None:
        required = entry.get("requires_previous")
        if required is not None and required != self.last_clicked_screen:
            return None
        if entry.get("match_mode") == "any":
            for detector in entry["detectors"]:
                match = detector.detect(frame)
                if match is not None:
                    return [match]
            return None
        matches = []
        for detector in entry["detectors"]:
            match = detector.detect(frame)
            if match is None:
                return None
            matches.append(match)
        return matches

    def _within_click_limit(self, now: float, frame: Frame) -> bool:
        while self.click_times and now - self.click_times[0] >= 60:
            self.click_times.popleft()
        if len(self.click_times) >= self.max_clicks_per_minute:
            self._pause("max clicks per minute", frame)
            return False
        return True

    def _act(self, action: dict[str, Any], match: Match, frame: Frame) -> bool:
        now = self.clock.now()
        if not self._within_click_limit(now, frame):
            return False
        kind = action["type"]
        if kind in ("click", "replace_text"):
            offset = action.get("offset", [0, 0])
            center = match.rect.center
            point = Point(center.x + offset[0], center.y + offset[1])
        elif kind == "click_anywhere":
            fraction = action.get("point", [0.5, 0.5])
            point = Point(
                round(frame.image.shape[1] * fraction[0]), round(frame.image.shape[0] * fraction[1])
            )
        elif kind == "swipe":
            start, end = Point(*action["start"]), Point(*action["end"])
            if not self._inside(start, frame) or not self._inside(end, frame):
                self._pause("click outside game frame", frame)
                return False
            self.input.swipe(start, end, action["duration_ms"])
        elif kind == "zoom_out":
            self.input.zoom_out()
        else:
            raise ValueError(f"Unsupported action: {kind}")
        if kind in ("click", "click_anywhere", "replace_text"):
            jitter = action.get("jitter_px", 0)
            point = Point(
                point.x + random.randint(-jitter, jitter), point.y + random.randint(-jitter, jitter)
            )
            if not self._inside(point, frame):
                self._pause("click outside game frame", frame)
                return False
            if kind == "replace_text":
                if self.text_value is None:
                    raise ValueError("Text action requires a value")
                self.input.replace_text(point, self.text_value)
            else:
                self.input.tap(point)
        self.click_times.append(now)
        return True

    @staticmethod
    def _inside(point: Point, frame: Frame) -> bool:
        return bool(0 <= point.x < frame.image.shape[1] and 0 <= point.y < frame.image.shape[0])

    def _pause(self, reason: str, frame: Frame) -> None:
        self.paused_reason = reason
        self.events.append(
            {"event": "pause", "reason": reason, "at": self.clock.now(), "frame": frame.index}
        )
