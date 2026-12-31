"""Pinball navigation for one device and one user-initiated Campaign run."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from gametool.core import Frame, InputController, Point
from gametool.features.campaign.pinball_vision import TVState
from gametool.features.campaign.retry import CampaignLossTracker, CampaignRetry
from gametool.features.campaign.runtime import CampaignRuntime
from gametool.features.campaign.selection import match_in_range
from gametool.features.campaign.transitions import TransitionHints


@dataclass
class _Action:
    name: str = ""
    attempts: int = 0
    last: float = 0

    def tap(self, name: str, now: float, point: Point, controller: InputController) -> bool:
        if self.name == name:
            if now - self.last < 2:
                return False
            if self.attempts >= 3:
                raise RuntimeError(f"Không xác nhận được thao tác {name}")
        else:
            self.name = name
            self.attempts = 0
        self.attempts += 1
        self.last = now
        controller.tap(point)
        return True


class PinballSession:
    def __init__(self, tracker: CampaignLossTracker):
        self.tracker = tracker
        self.protect_home = False
        self.home_since: float | None = None
        self.action = _Action()
        self.retry = CampaignRetry()
        self.popup = _Action()
        self.popup_since: float | None = None
        self.gold_since: float | None = None
        self.gold_frames = 0
        self.gold_sample: np.ndarray | None = None
        self.last_timestamp = -1.0
        self.last_index = -1
        self.last_tv: TVState | None = None
        self.deadline: float | None = None
        self.next_stage: tuple[int, int] | None = None

    def confirm_home(self, point: Point | None, now: float) -> Point | None:
        """Give the TV time to load before considering the initial crossed swords."""
        if self.protect_home or point is None:
            self.home_since = None
            return None
        if self.home_since is None:
            self.home_since = now
        return point if now - self.home_since >= 2 else None

    def deployment(self, code: str, runtime: CampaignRuntime) -> None:
        """Only a readable deployment confirms a retry and its actual destination."""
        self.action = _Action()
        self.retry = CampaignRetry()
        self.deadline = None
        self.next_stage = None
        self.last_tv = None
        self.gold_since = None
        self.protect_home = False
        tracker = self.tracker
        if tracker.awaiting_retry:
            match = None
            if tracker.in_battle and tracker.stage and tracker.last is not None:
                match = match_in_range(runtime, tracker.stage, code, tracker.last, 0)
            tracker.defeated(
                code, pinball=True, matched_variant=match[0] if match is not None else None
            )

    def _watching(self, stage: tuple[int, int] | None) -> bool:
        watch = self.tracker.watch_stage
        if watch is None:
            return False
        chapter, level = map(int, watch.split("-"))
        if stage is not None and stage > (chapter, level) and stage == self.next_stage:
            self.tracker.watch_stage = None
            self.next_stage = None
            return False
        self.next_stage = stage
        return True

    def _settled_gold(self, frame: Frame, center: Point, now: float) -> bool:
        # Compare the broad cloud pattern, tolerating small animated monsters on top.
        area = frame.image[center.y - 36 : center.y + 36, center.x - 60 : center.x + 60]
        sample = cv2.resize(area, (10, 6), interpolation=cv2.INTER_AREA)
        if (
            self.gold_since is None
            or self.gold_sample is None
            or np.mean(cv2.absdiff(self.gold_sample, sample)) > 18
        ):
            self.gold_since = now
            self.gold_sample = sample
            self.gold_frames = 1
            return False
        self.gold_frames += 1
        return self.gold_frames >= 3 and now - self.gold_since >= 3

    def _television(
        self,
        frame: Frame,
        tv: tuple[TVState, Point],
        now: float,
        controller: InputController,
        emit: Callable[[dict[str, Any]], None],
    ) -> None:
        self.protect_home = True
        state, point = tv
        if self.action.name == "Quay lại":
            self.action = _Action()
        if not self.action.name:
            self.deadline = None
        if self.last_tv is None:
            emit({"event": "campaign_pinball", "message": "Đang theo dõi Chiến dịch ở Pinball"})
        self.last_tv = state
        if state == "gold" and not self._settled_gold(frame, point, now):
            return
        if state in ("boss", "gold", "defeat"):
            name = "Thất bại" if state == "defeat" else "Trùm"
            if self.action.tap(name, now, point, controller):
                self.deadline = now + 15
                emit({"event": "campaign_pinball", "message": f"Đang mở {name} từ Pinball"})

    def step(
        self,
        frame: Frame,
        now: float,
        runtime: CampaignRuntime,
        hints: TransitionHints,
        controller: InputController,
        emit: Callable[[dict[str, Any]], None],
    ) -> bool:
        """Consume waiting frames. Let verified campaign screens reach the existing runner."""
        if frame.timestamp and frame.timestamp <= self.last_timestamp:
            return True
        if not frame.timestamp and frame.index == self.last_index:
            return True
        self.last_timestamp = frame.timestamp
        self.last_index = frame.index
        image = frame.image
        vision = runtime.pinball
        hints.poll()
        if hints.gift_on_top:
            close = vision.popup_close(image)
            # If logcat misses the pop, two new unobstructed frames can confirm dismissal.
            if close is None and (
                runtime.home.deployment_ready(image) or vision.television(image) is not None
            ):
                if hints.observe_gift(False, (frame.timestamp, frame.index)):
                    return True
            else:
                hints.observe_gift(True, (frame.timestamp, frame.index))
                self.gold_since = None
                self.gold_frames = 0
                self.next_stage = None
                if self.popup_since is None:
                    self.popup_since = now
                if now - self.popup_since >= 15:
                    raise RuntimeError("Không đóng được Tuyển Chọn Tatari Mới")
                if close and self.popup.tap("đóng quà", now, close, controller):
                    emit(
                        {"event": "campaign_pinball", "message": "Đang đóng Tuyển Chọn Tatari Mới"}
                    )
                return True
        if self.popup_since is not None:
            if self.deadline is not None:
                self.deadline += now - self.popup_since
            self.popup_since = None
            self.popup = _Action()
            self.last_tv = None
            return True  # Re-read the TV on a fresh frame after dismissal.

        # The report can leave a dimmed but still matchable TV behind it.
        attempts = self.retry.attempts
        waiting, destination = self.retry.step(frame, now, runtime, controller)
        if destination is not None or (not waiting and runtime.home.deployment_ready(image)):
            return False
        if waiting:
            self.last_tv = None
            self.gold_since = None
            self.protect_home = True
            if self.retry.attempts > attempts:
                self.tracker.awaiting_retry = True
                emit({"event": "campaign_pinball", "message": "Đang xác nhận ải sau Thử Lại"})
            return True
        if self.deadline is not None and now >= self.deadline:
            raise RuntimeError("Hết thời gian xác nhận màn Chiến dịch từ Pinball")
        if self.tracker.awaiting_retry:
            return True
        tv = vision.television(image)
        if tv is None or tv[0] != "gold":
            self.gold_since = None
            self.gold_frames = 0
        if tv is not None:
            self._television(frame, tv, now, controller, emit)
            return True

        if self.last_tv is not None:
            self.last_tv = None
            if self.deadline is None:
                self.deadline = now + 60
        if self.deadline is not None and (
            runtime.boss.detect(image)
            or runtime.continue_button.detect(image)
            or runtime.unlock.unlock_button(image)
            or runtime.unlock.reward_received(image)
            or runtime.unlock.battle_button(image)
            or runtime.unlock.close_button(image)
        ):
            self.deadline = None
            self.action = _Action()
            return False

        back = vision.return_button(image)
        stage = runtime.stage.read(image) if back or self.tracker.watch_stage else None
        # The speed icon is sometimes obscured. A stage, side statistics and the return
        # icon together are independent evidence of an active automatic battle.
        if runtime.auto_battle.detect(image) or (back and stage):
            self.protect_home = True
            if self.action.name != "Quay lại":
                self.deadline = None
                self.action = _Action()
            if not self._watching(stage) and back is not None:
                if self.action.tap("Quay lại", now, back, controller):
                    self.deadline = now + 15
                    emit({"event": "campaign_pinball", "message": "Đang quay lại Pinball"})
                return True
        else:
            self.next_stage = None
        return False
