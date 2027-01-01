"""Recognize campaign defeats and limit retries per deployed formation and AVD."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from gametool.core import Frame, InputController, Point

if TYPE_CHECKING:
    from gametool.features.campaign.runtime import CampaignRuntime


class CampaignRetryTimeout(RuntimeError):
    """The retry button or the clean deployment screen never settled."""


@dataclass
class CampaignRetry:
    started_at: float | None = None
    last_click_at: float | None = None
    retry_candidate: tuple[Point, bool] | None = None
    deployment_stage: tuple[int, int] | None = None
    last_frame: tuple[float, int] | None = None
    attempts: int = 0

    def step(
        self, frame: Frame, now: float, runtime: CampaignRuntime, controller: InputController
    ) -> tuple[bool, str | None]:
        """Return whether retry owns this frame and the confirmed destination, if any."""
        image = frame.image
        deployment = runtime.home.deployment_ready(image)
        if self.started_at is None:
            if deployment or (
                runtime.retry_button.detect(image) is None
                and not runtime.retry_button.report_visible(image)
            ):
                return False, None
            self.started_at = now

        clicked_at = self.last_click_at
        if now - (clicked_at if clicked_at is not None else self.started_at) >= 15:
            if clicked_at is None:
                raise CampaignRetryTimeout("Hết thời gian chờ nút Thử Lại sẵn sàng")
            raise CampaignRetryTimeout("Hết thời gian chờ màn kết quả đóng và bàn triển khai ổn định")

        key = frame.timestamp, frame.index
        if key == self.last_frame:
            return True, None
        self.last_frame = key
        stage = runtime.stage.read(image) if deployment else None
        if stage is not None and stage == self.deployment_stage:
            self.started_at = None
            self.last_click_at = None
            self.retry_candidate = None
            self.deployment_stage = None
            self.attempts = 0
            return False, f"{stage[0]}-{stage[1]}"
        self.deployment_stage = stage

        point = None
        is_report = False
        if not deployment and not runtime.home.deployment_bar_visible(image):
            point = runtime.retry_button.report_retry(image)
            is_report = point is not None
            # Give a report time to open before using the direct defeat button.
            if (
                point is None and now - self.started_at >= 2
                and not runtime.retry_button.report_visible(image)
            ):
                point = runtime.retry_button.detect(image)
        previous, previous_is_report = self.retry_candidate or (None, False)
        self.retry_candidate = (point, is_report) if point is not None else None
        if (
            point is not None and previous is not None
            and is_report == previous_is_report
            and abs(point.x - previous.x) <= 12 and abs(point.y - previous.y) <= 12
            and self.attempts < 3
            and (clicked_at is None or now - clicked_at >= 2)
        ):
            controller.tap(point)
            self.attempts += 1
            self.last_click_at = now
            self.retry_candidate = None
        return True, None


Signature = tuple[tuple[int, int, str], ...]


class CampaignLossTracker:
    """One user-initiated run. None identifies a full board without a recommendation."""

    def __init__(self, serial: str):
        self.serial = serial
        self.stage: str | None = None
        self.last: Signature | None = None
        self._in_battle = False
        self.watch_stage: str | None = None
        self.rotate_after: int | None = None
        self.pending_losses: int | None = None
        self.awaiting_retry = False
        self._losses: dict[Signature | None, int] = {}

    def enter(self, stage: str) -> None:
        if stage != self.stage:
            self.stage = stage
            self._losses.clear()
            self.watch_stage = None
            self.pending_losses = None
            self.rotate_after = None
            self.last = None
            self._in_battle = False

    def started(self, signature: Signature | None) -> None:
        self.pending_losses = None
        self.rotate_after = None
        self.last = signature
        self._in_battle = True

    @property
    def in_battle(self) -> bool:
        return self._in_battle

    def count(self, signature: Signature | None) -> int:
        return self._losses.get(signature, 0)

    def defeated(
        self, stage: str | None, *, pinball: bool = False, matched_variant: int | None = None
    ) -> int | None:
        self.awaiting_retry = False
        if not self._in_battle or stage is None:
            return None
        if self.stage != stage:
            if not pinball:
                return None
            deployed = self.last
            self.enter(stage)
            self.last = deployed
        if pinball and self.watch_stage is None and matched_variant is not None:
            self.watch_stage = stage
            self.rotate_after = matched_variant
        self._in_battle = False
        losses = self.count(self.last) + 1
        self._losses[self.last] = losses
        self.pending_losses = losses
        return losses
