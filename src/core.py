from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import numpy as np


@dataclass(frozen=True)
class Point:
    x: int
    y: int


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def center(self) -> Point:
        return Point(self.x + self.w // 2, self.y + self.h // 2)

    def crop(self, image: np.ndarray) -> np.ndarray:
        height, width = image.shape[:2]
        x1, y1 = max(0, self.x), max(0, self.y)
        x2, y2 = min(width, self.x + self.w), min(height, self.y + self.h)
        return image[y1:y2, x1:x2]


@dataclass(frozen=True)
class Frame:
    image: np.ndarray
    timestamp: float
    index: int
    roster_strip: np.ndarray | None = None


@dataclass(frozen=True)
class Match:
    score: float
    rect: Rect
    variant: int = 0


@dataclass(frozen=True)
class DetectionResult:
    found: bool
    match: Match | None
    reason: str


class Clock(Protocol):
    def now(self) -> float: ...


class InputController(Protocol):
    def tap(self, point: Point) -> None: ...

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None: ...



@runtime_checkable
class TextInputController(Protocol):
    def replace_text(self, point: Point, value: str) -> None: ...


@runtime_checkable
class ZoomInputController(Protocol):
    def zoom_out(self) -> None: ...


class FrameSource(Protocol):
    def start(self) -> None: ...

    def latest(self) -> Frame | None: ...

    def stop(self) -> None: ...
