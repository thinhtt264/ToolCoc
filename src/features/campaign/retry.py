"""Recognize campaign defeats and limit retries per deployed formation and AVD."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from gametool.core import Frame, FrameSource, InputController, Point


@dataclass(frozen=True, slots=True)
class CampaignRetryOutcome:
    frame: Frame
    stage: str | None
    reason: str


Signature = tuple[tuple[int, int, str], ...]


class CampaignLossTracker:
    """One user-initiated run. None identifies a full board without a recommendation."""

    def __init__(self, serial: str):
        self.serial = serial
        self.stage: str | None = None
        self.variant = 0
        self.last: Signature | None = None
        self._in_battle = False
        self._losses: dict[Signature | None, int] = {}

    def enter(self, stage: str) -> None:
        if stage != self.stage:
            self.stage = stage
            self.variant = 0
            self._losses.clear()
            self.last = None
            self._in_battle = False

    def started(self, signature: Signature | None) -> None:
        self.last = signature
        self._in_battle = True

    def count(self, signature: Signature | None) -> int:
        return self._losses.get(signature, 0)

    def defeated(self, stage: str | None) -> int | None:
        if not self._in_battle or self.stage != stage:
            return None
        self._in_battle = False
        losses = self.count(self.last) + 1
        self._losses[self.last] = losses
        return losses


def retry_if_defeated(
    frame: Frame,
    source: FrameSource,
    controller: InputController,
    detect_retry: Callable[[np.ndarray], Point | None],
    deployment_bar_visible: Callable[[np.ndarray], bool],
    read_stage: Callable[[np.ndarray], tuple[int, int] | None],
) -> CampaignRetryOutcome | None:
    if deployment_bar_visible(frame.image):
        return None
    point = detect_retry(frame.image)
    if point is None:
        return None
    controller.tap(point)
    clicked_at = time.monotonic()
    current = frame
    deadline = clicked_at + 15
    while time.monotonic() < deadline:
        time.sleep(0.5)
        next_frame = source.latest()
        if next_frame is None:
            continue
        current = next_frame
        if deployment_bar_visible(current.image):
            stage_code = read_stage(current.image)
            if stage_code is not None:
                stage = f"{stage_code[0]}-{stage_code[1]}"
                return CampaignRetryOutcome(current, stage, "retry")
        retry_point = detect_retry(current.image)
        if retry_point is not None:
            if time.monotonic() - clicked_at >= 2:
                controller.tap(retry_point)
                clicked_at = time.monotonic()
            continue
    return CampaignRetryOutcome(current, None, "retry_unverified")
