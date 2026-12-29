from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
from threading import Event
from typing import Literal, Protocol

from gametool.core import Frame, FrameSource, InputController, Point
from gametool.desktop.adapters import AdbDeviceOffline
from gametool.desktop.frame_guard import FrameGuard
from gametool.features.rally.vision import (
    CLOCK_TOLERANCE_S,
    RALLY_LIFETIME_S,
    ListSignature,
    RallyNavigation,
    RallyOutcome,
    RallyPopup,
    RallyScreen,
    RallyTarget,
    RallyVision,
    same_list,
)

JOIN_TIMEOUT_S = 6.0
DELAYED_JOIN_TIMEOUT_S = 16.0
SETTLE_S = 0.25
JOIN_SETTLE_S = 0.35
FRAME_MAX_AGE_S = 0.4
ADB_FRAME_MAX_AGE_S = 1.0
OBSERVATION_GAP_S = 1.5
RESPONSE_TIMEOUT_S = 8.0
NAV_RETRY_S = 2.5
OPEN_CHAT_RETRY_S = 3.0
UNKNOWN_TIMEOUT_S = 15.0
CHAT_REVISIT_S = 90.0
LIST_LOAD_S = 1.5
SCROLL_SETTLE_S = 0.25
ADB_RETRY_DELAY_S = 0.5


class RallyInput(InputController, Protocol):
    def back(self) -> None: ...


class RallyObservationChanged(RuntimeError):
    """The input route no longer matches the observed frame."""


@dataclass
class RallyProgress:
    joined: int = 0
    last_join_at: datetime | None = None
    # Slot counts can change independently of a request. Keep these keys even
    # when a capture failure creates a new runner.
    submitted: list[tuple[RallyScreen, RallyTarget, float]] = field(default_factory=list)
    recovery: Literal["arena", "player_profile"] | None = None


@dataclass(frozen=True)
class RallyEvent:
    kind: Literal["state", "joined", "skipped", "unconfirmed", "join_failed", "paused", "stopped"]
    message: str
    joined: int
    last_join_at: datetime | None
    input: dict[str, object] | None = None


@dataclass
class Navigation:
    action: RallyNavigation | Literal["open_card"]
    screen: RallyScreen
    sent_at: float
    attempts: int = 1


@dataclass
class Candidate:
    initial: RallyTarget
    current: RallyTarget
    since: float

    def matches(self, target: RallyTarget) -> bool:
        return (
            abs(self.initial.point.x - target.point.x) <= 3
            and abs(self.initial.point.y - target.point.y) <= 3
            and self.initial.full == target.full
            and self.initial.same_rally(target)
        )


@dataclass
class Popup:
    kind: RallyPopup
    first_seen: float
    stable_since: float
    point: Point | None
    sent_at: float | None = None
    clear_since: float | None = None


@dataclass
class Join:
    screen: RallyScreen
    target: RallyTarget
    sent_at: float
    joined_observations: int = 0
    timeout: float = JOIN_TIMEOUT_S


@dataclass
class Scroll:
    before: ListSignature
    sent_at: float
    observed: ListSignature | None = None
    observed_at: float = 0


class RallyRunner:
    def __init__(
        self,
        source: FrameSource,
        controller: RallyInput,
        vision: RallyVision,
        *,
        stop: Event,
        emit: Callable[[RallyEvent], None],
        monotonic: Callable[[], float] = time.monotonic,
        wall_time: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        on_adb_retry: Callable[[AdbDeviceOffline, int], None] | None = None,
        on_frame: Callable[[Frame, float], None] | None = None,
        progress: RallyProgress | None = None,
    ):
        self.source, self.controller, self.vision = source, controller, vision
        self.stop, self.emit = stop, emit
        self.on_adb_retry = on_adb_retry
        self.on_frame = on_frame
        self.monotonic, self.wall_time = monotonic, wall_time
        self.progress = progress if progress is not None else RallyProgress()
        self.last_input: dict[str, object] | None = None
        self.frames = FrameGuard(
            source, monotonic, self._reset_observations, max_age_s=FRAME_MAX_AGE_S,
            adb_max_age_s=ADB_FRAME_MAX_AGE_S, max_gap_s=OBSERVATION_GAP_S,
        )
        self.observed_since = 0.0
        self.candidates: list[Candidate] = []
        self.recovery_started = monotonic()
        self.recovery_sent = self.progress.recovery is not None
        self.last_known_at = monotonic()
        self.screen: RallyScreen = "unknown"
        self.entered = False
        self.observed: RallyScreen = "unknown"
        self.observations = 0
        self.navigation: Navigation | None = None
        self.popup: Popup | None = None
        self.pending_join: Join | None = None
        self.chat_target: RallyTarget | None = None
        self.chat_seen: list[tuple[RallyTarget, float]] = []
        self.full_cards: list[tuple[RallyTarget, float]] = []
        self.detail_processed = False
        self.empty_since: float | None = None
        self.scroll: Scroll | None = None
        self.swipes = 0
        self.scroll_recheck: ListSignature | None = None
        self.list_end: ListSignature | None = None
        self.finished = False

    def _emit(
        self, kind: Literal["state", "joined", "skipped", "unconfirmed", "join_failed", "paused", "stopped"],
        message: str,
    ) -> None:
        self.emit(RallyEvent(kind, message, self.progress.joined, self.progress.last_join_at, self.last_input))
        self.last_input = None

    def _pause(self, message: str) -> None:
        self.finished = True
        self._emit("paused", message)

    def run(self) -> None:
        offline_attempts = 0
        while not self.stop.is_set() and not self.finished:
            try:
                capture_started_at = self.monotonic()
                frame = self.source.latest()
                previous_index = self.frames.last_index
                if self.on_frame is not None and frame is not None and frame.index > previous_index:
                    self.on_frame(frame, (self.monotonic() - capture_started_at) * 1000)
                self.step(frame)
            except AdbDeviceOffline as error:
                if offline_attempts >= 3:
                    raise
                offline_attempts += 1
                if self.on_adb_retry is not None:
                    self.on_adb_retry(error, offline_attempts)
                self._reset_observations()
                self.stop.wait(ADB_RETRY_DELAY_S)
                continue
            if self.frames.last_index != previous_index and (self.popup is None or self.popup.sent_at is not None):
                offline_attempts = 0
            if frame is None or self.frames.last_index == previous_index:
                self.stop.wait(0.02)
        if self.stop.is_set():
            self._emit("stopped", "Đã dừng")

    def _reset_observations(self) -> None:
        self.observed, self.observations = "unknown", 0
        self.candidates.clear()
        if self.pending_join:
            self.pending_join.joined_observations = 0
        if self.scroll:
            self.scroll.observed = None
        if self.popup:
            self.popup.clear_since = None
            if self.popup.sent_at is None:
                self.popup = None

    def _send(
        self, frame: Frame, send: Callable[[], None], point: Point | None = None,
    ) -> bool:
        # Recognition and the input route check can take longer than a frame.
        if self.stop.is_set() or not self.frames.can_send(frame):
            self._reset_observations()
            return False
        started = self.monotonic()
        try:
            send()
        except RallyObservationChanged:
            self._reset_observations()
            return False
        self.frames.sent()
        self.last_input = {
            "frame_index": frame.index,
            "age_ms": round((started - frame.timestamp) * 1000, 1),
            "duration_ms": round((self.frames.sent_at - started) * 1000, 1),
            "point": [point.x, point.y] if point else None,
        }
        return True

    def _tap(self, frame: Frame, point: Point) -> bool:
        return self._send(frame, lambda: self.controller.tap(point), point)

    def _start_navigation(
        self, frame: Frame, action: RallyNavigation | Literal["open_card"], point: Point,
        target: RallyTarget | None = None,
    ) -> None:
        if not self._tap(frame, point):
            return
        self.navigation = Navigation(action, self.screen, self.frames.sent_at)
        if action == "open_card" and target is not None:
            self.chat_target = target
            self.chat_seen.append((target, self.frames.sent_at + CHAT_REVISIT_S))
        self._emit("state", {
            "open_card": "Đang mở Tổng Tấn Công",
            "open_chat": "Đang mở chat Liên Minh",
            "back": "Đang quay lại bản đồ",
            "close_list": "Đang đóng danh sách",
        }[action])

    def _handle_popup(self, frame: Frame) -> bool:
        detected = self.vision.popup(frame)
        popup = self.popup
        now = self.monotonic()
        if detected is None:
            if popup is None:
                return False
            if popup.clear_since is None:
                popup.clear_since = frame.timestamp
            if frame.timestamp - popup.clear_since < SETTLE_S:
                return True
            self.popup = None
            self._reset_observations()
            return False

        kind, point = detected
        self.last_known_at = now
        if popup is None or popup.kind != kind:
            self._reset_observations()
            self.popup = Popup(kind, frame.timestamp, frame.timestamp, point)
            return True
        if popup.sent_at is None and (popup.clear_since is not None or point != popup.point):
            popup.stable_since, popup.point = frame.timestamp, point
        popup.clear_since = None
        if now - popup.first_seen >= RESPONSE_TIMEOUT_S:
            self._pause({
                "confirm": "Không đóng được popup Xác nhận",
                "map_tile": "Không đóng được popup ô đất",
                "collection": "Không đóng được bộ sưu tập",
            }[kind])
        elif (
            popup.sent_at is None and point is not None
            and frame.timestamp - popup.stable_since >= SETTLE_S and self._tap(frame, point)
        ):
            popup.sent_at = self.frames.sent_at
            self.popup = popup
            self._emit("state", {
                "confirm": "Đang xác nhận popup",
                "map_tile": "Đang đóng popup ô đất",
                "collection": "Đang đóng bộ sưu tập",
            }[kind])
        return True

    def _observe(self, frame: Frame) -> RallyScreen:
        observed = self.vision.screen(frame)
        if observed == self.observed:
            self.observations += 1
        else:
            if self.pending_join:
                self.pending_join.joined_observations = 0
            self.observed, self.observations = observed, 1
            self.observed_since = frame.timestamp
            self.candidates.clear()
        if observed != "unknown" and (self.entered or observed in ("map", "chat")):
            self.last_known_at = self.monotonic()

        # Compare with the first sample, not just the previous frame. Slow
        # scrolling can move the button a pixel at a time.
        if observed in ("chat", "list", "detail") and not self.pending_join:
            previous, self.candidates = self.candidates, []
            for target in self.vision.joins(frame, observed):
                previous_match = next((item for item in previous if item.matches(target)), None)
                if previous_match is None:
                    self.candidates.append(Candidate(target, target, frame.timestamp))
                else:
                    if target.expires_at is None and previous_match.current.expires_at is not None:
                        target = replace(target, expires_at=previous_match.current.expires_at)
                    previous_match.current = target
                    self.candidates.append(previous_match)
        else:
            self.candidates.clear()
        return observed

    def _stable(self, frame: Frame) -> bool:
        return self.observations >= 2 and frame.timestamp - self.observed_since >= SETTLE_S

    def _recover(self, frame: Frame, observed: RallyScreen) -> bool:
        now = self.monotonic()
        if observed in ("arena", "player_profile") and self.progress.recovery is None:
            self.progress.recovery = observed
            self.recovery_started = now
            self.recovery_sent = False
            self.navigation = None
            self.screen = "unknown"
            self.scroll = None
            self._emit("state", "Phát hiện Đấu trường" if observed == "arena" else "Phát hiện hồ sơ người chơi")
        if self.progress.recovery is None:
            return False
        if observed in ("chat", "map") and self._stable(frame):
            self.progress.recovery = None
            self.recovery_sent = False
            self._change_screen(observed)
            return False
        if now - self.recovery_started >= RESPONSE_TIMEOUT_S:
            self._pause("Chưa trở về bản đồ hoặc chat sau khi thoát màn hình ngoài Rally")
            return True
        if self.recovery_sent or not self._stable(frame) or observed != self.progress.recovery:
            return True
        point = self.vision.nav_point(frame, "back") if observed == "arena" else None
        if observed == "arena" and point is None:
            return True
        # Keep the latch set on transport errors. Only a rejected route is safe to retry.
        self.recovery_sent = True
        sent = self._tap(frame, point) if point else self._send(frame, self.controller.back)
        self.recovery_sent = sent
        if self.recovery_sent:
            self._emit("state", "Đang thoát Đấu trường" if observed == "arena" else "Đang đóng hồ sơ người chơi")
        return True

    def _change_screen(self, observed: RallyScreen) -> None:
        if observed == self.screen:
            return
        self.screen = observed
        self.empty_since = None
        self.scroll = self.scroll_recheck = self.list_end = None
        self.swipes = 0
        if observed in ("chat", "map") and not self.pending_join:
            self.chat_target = None
        if observed == "detail":
            self.detail_processed = False
        self._emit("state", {
            "chat": "Đang chờ Tổng Tấn Công trong chat",
            "detail": "Đang xem chi tiết Tổng Tấn Công",
            "list": "Đang quét danh sách Tổng Tấn Công",
            "map": "Đang ở bản đồ Săn Vàng",
            "unknown": "Đang nhận diện màn hình",
        }[observed])

    def _handle_navigation(self, frame: Frame, observed: RallyScreen) -> bool:
        nav = self.navigation
        if nav is None:
            return False
        arrived = {
            "open_card": ("detail", "list"),
            "open_chat": ("chat",),
            "back": ("map", "chat"),
            "close_list": ("map", "chat"),
        }[nav.action]
        if observed in arrived and self._stable(frame):
            self.navigation = None
            self._change_screen(observed)
            return False
        elapsed = self.monotonic() - nav.sent_at
        if elapsed >= UNKNOWN_TIMEOUT_S:
            self._pause("Màn hình không phản hồi sau thao tác điều hướng")
            return True
        if observed != nav.screen or not self._stable(frame):
            return True
        if nav.action == "open_chat":
            if elapsed < OPEN_CHAT_RETRY_S:
                return True
            point = self.vision.nav_point(frame, "open_chat")
            if nav.attempts >= 3:
                self._pause("Không mở được chat Liên Minh")
            elif point is not None and self._tap(frame, point):
                nav.attempts += 1
                nav.sent_at = self.frames.sent_at
                self._emit("state", f"Thử điều hướng lần {nav.attempts}")
        elif elapsed >= RESPONSE_TIMEOUT_S:
            if nav.action == "open_card":
                self.navigation, self.chat_target = None, None
                self._emit("skipped", "Chưa mở được thẻ, tạm bỏ qua Tổng Tấn Công này")
            elif nav.attempts == 1 and frame.timestamp - self.observed_since >= SETTLE_S * 2:
                # Only retry closing a positively identified, settled panel.
                # Never replay a stale coordinate after a transition or capture switch.
                point = self.vision.nav_point(frame, nav.action)
                if point is not None and self._tap(frame, point):
                    nav.attempts += 1
                    nav.sent_at = self.frames.sent_at
                    self._emit("state", "Thử đóng lại màn hình Tổng Tấn Công")
            elif nav.attempts > 1:
                self._pause("Không đóng được màn hình Tổng Tấn Công")
        return True

    def _handle_join(self, frame: Frame, observed: RallyScreen) -> bool:
        join = self.pending_join
        if join is None:
            return False
        outcome: RallyOutcome = "unknown"
        if observed == join.screen:
            outcome = self.vision.result(frame, join.screen, join.target)
        elif (
            observed == "chat" and join.screen == "detail" and self.chat_target is not None
            and self.vision.result(frame, "chat", self.chat_target) == "joined"
        ):
            outcome = "joined"
        join.joined_observations = join.joined_observations + 1 if outcome == "joined" else 0
        elapsed = self.monotonic() - join.sent_at
        if outcome == "delayed":
            join.timeout = DELAYED_JOIN_TIMEOUT_S
        if join.joined_observations >= 2:
            self.progress.joined += 1
            self.progress.last_join_at = self.wall_time()
            self._emit("joined", "Game đã xác nhận lượt bấm Tham gia")
        elif outcome == "unavailable" and self._stable(frame):
            self._emit("skipped", "Rally không còn chỗ")
        elif elapsed >= join.timeout and not join.joined_observations:
            self._emit("unconfirmed", (
                "Chưa xác nhận được lượt Tham gia: game đã quay lại chat Liên Minh"
                if observed == "chat" else
                "Chưa xác nhận được lượt Tham gia: hết thời gian chờ phản hồi của game"
            ))
        else:
            # A visible button is not evidence that the previous tap was lost.
            return True
        self.pending_join = None
        self.empty_since = None
        return False

    def _submitted(self, screen: RallyScreen, target: RallyTarget) -> bool:
        return any(
            previous == screen and old.same_rally(target)
            and (target.expires_at is None or old.expires_at is not None
                 or target.expires_at <= until + CLOCK_TOLERANCE_S)
            for previous, old, until in self.progress.submitted
        )

    def _join(self, frame: Frame, screen: RallyScreen, target: RallyTarget) -> None:
        def submit() -> None:
            # A transport error may arrive after the game received the input.
            # Preserve the lock unless the route rejected the command before sending.
            try:
                self.controller.tap(target.point)
            except RallyObservationChanged:
                raise
            except Exception:
                self._record_join(screen, target)
                raise
            self._record_join(screen, target)

        if self._send(frame, submit, target.point):
            self._emit("state", "Đang chờ game xác nhận lượt bấm Tham gia")

    def _record_join(self, screen: RallyScreen, target: RallyTarget) -> None:
        now = self.monotonic()
        until = target.expires_at if target.expires_at is not None else now + RALLY_LIFETIME_S
        if self.chat_target and not self._submitted("chat", self.chat_target):
            # A chat card opening a list is an entry point, not the identity of
            # every participant. Keep its revisit guard separate from row IDs.
            chat_until = until if screen == "detail" else now + CHAT_REVISIT_S
            self.progress.submitted.append(("chat", self.chat_target, chat_until))
            self.chat_seen = [(old, end) for old, end in self.chat_seen if old != self.chat_target]
        if screen == "list" or self.chat_target is None:
            self.progress.submitted.append((screen, target, until))
        self.scroll_recheck = self.list_end = None
        self.pending_join = Join(screen, target, now)
        self.detail_processed = screen == "detail"

    def _handle_scroll(self, frame: Frame) -> bool:
        scroll = self.scroll
        if scroll is None:
            return False
        now = self.monotonic()
        signature = self.vision.list_signature(frame)
        if scroll.observed is None or not same_list(signature, scroll.observed):
            scroll.observed, scroll.observed_at = signature, frame.timestamp
        if frame.timestamp - scroll.observed_at < SCROLL_SETTLE_S:
            if now - scroll.sent_at >= UNKNOWN_TIMEOUT_S:
                self._pause("Danh sách Tổng Tấn Công chưa ổn định sau khi cuộn")
            return True
        if not same_list(signature, scroll.before):
            self.scroll_recheck = None
            self.empty_since = now
        elif frame.timestamp - scroll.sent_at < NAV_RETRY_S:
            return True
        else:
            # A missed swipe or a bounce back to the same rows needs a second
            # independent gesture. Only compare settled positions.
            if self.scroll_recheck is not None and same_list(signature, self.scroll_recheck):
                self.list_end = signature
                self._emit("state", "Đã tới cuối danh sách Tổng Tấn Công")
            self.scroll_recheck = signature
            self.empty_since = now - LIST_LOAD_S
        self.scroll = None
        return False

    def _chat(self, frame: Frame) -> None:
        now = self.monotonic()
        self.chat_seen = [(target, until) for target, until in self.chat_seen if until > now]
        self.full_cards = [(target, until) for target, until in self.full_cards if until > now]
        for candidate in self.candidates:
            target, since = candidate.current, candidate.since
            if target.full or self._submitted("chat", target):
                continue
            if any(self._same_unchanged_target(target, old) for old, _ in self.chat_seen):
                continue
            if any(self._same_unchanged_target(target, old) for old, _ in self.full_cards):
                continue
            if frame.timestamp - since >= SETTLE_S:
                self._start_navigation(frame, "open_card", target.point, target)
                return

    @staticmethod
    def _same_unchanged_target(target: RallyTarget, old: RallyTarget) -> bool:
        return target.same_rally(old) and (
            target.slots is None or old.slots is None or (
                target.slots[1] == old.slots[1] and target.slots[0] >= old.slots[0]
            )
        )

    def _rallies(self, frame: Frame, screen: Literal["detail", "list"]) -> None:
        now = self.monotonic()
        if screen == "list" and self._handle_scroll(frame):
            return
        if screen == "list" or not self.detail_processed:
            if screen == "detail" and len(self.candidates) > 1:
                if frame.timestamp - self.observed_since >= RESPONSE_TIMEOUT_S:
                    self._pause("Không xác định được nút Tham gia trên màn chi tiết")
                return
            waiting = False
            for candidate in self.candidates:
                target, since = candidate.current, candidate.since
                if target.full or self._submitted(screen, target) or (
                    target.expires_at is not None and target.expires_at <= now
                ):
                    continue
                if screen == "detail" and self.chat_target and self._submitted("chat", self.chat_target):
                    continue
                self.empty_since = None
                if frame.timestamp - since >= JOIN_SETTLE_S:
                    self._join(frame, screen, target)
                    return
                waiting = True
            if waiting:
                if frame.timestamp - self.observed_since >= RESPONSE_TIMEOUT_S and screen == "detail":
                    self._pause("Nút Tham gia chưa ổn định trên màn chi tiết")
                return
            if self.empty_since is None:
                self.empty_since = now
            if self.candidates and screen == "detail":
                if self.chat_target:
                    full = next((c.current.slots for c in self.candidates if c.current.full), None)
                    if full:
                        self.full_cards.append((replace(self.chat_target, slots=full), now + RALLY_LIFETIME_S))
                self.detail_processed = True
            elif now - self.empty_since < LIST_LOAD_S:
                return
        if screen == "list":
            signature = self.vision.list_signature(frame)
            if self.list_end is None or not same_list(signature, self.list_end):
                self.list_end = None
                # Overlap by at least one complete card, with the retry in
                # another lane inside the scrollable panel, away from Join.
                x = 260 if self.scroll_recheck is None else 120
                if not self._send(frame, lambda: self.controller.swipe(Point(x, 730), Point(x, 385), 450)):
                    return
                self.scroll = Scroll(signature, self.frames.sent_at)
                self.swipes += 1
                self._emit("state", f"Đang cuộn danh sách · {self.swipes}")
                return
        action: RallyNavigation = "back" if screen == "detail" else "close_list"
        point = self.vision.nav_point(frame, action)
        if point is not None:
            self._start_navigation(frame, action, point)
        elif self.empty_since is not None and now - self.empty_since >= UNKNOWN_TIMEOUT_S:
            self._pause("Không tìm thấy nút đóng Tổng Tấn Công")

    def step(self, frame: Frame | None) -> None:
        if self.finished or self.stop.is_set():
            return
        now = self.monotonic()
        if now - self.last_known_at >= UNKNOWN_TIMEOUT_S:
            self._pause("Không nhận diện được màn hình Tổng Tấn Công")
            return
        if frame is None or not self.frames.observe(frame):
            return
        self.progress.submitted = [item for item in self.progress.submitted if item[2] > now]
        if self._handle_popup(frame):
            return
        observed = self._observe(frame)
        if self._recover(frame, observed):
            return
        if not self.entered:
            if not self._stable(frame):
                return
            # A capture retry can start with the previous list still open.
            # Verify its own close control as well as the list title before
            # resuming. An arbitrary screen with a Back button is insufficient.
            if observed == "list":
                if self.vision.nav_point(frame, "close_list") is None:
                    return
            elif observed not in ("map", "chat"):
                return
            self.entered = True
        if self._handle_navigation(frame, observed) or self._handle_join(frame, observed):
            return
        if observed == "unknown" or not self._stable(frame):
            return
        self._change_screen(observed)
        if observed == "chat":
            self._chat(frame)
        elif observed == "map":
            point = self.vision.nav_point(frame, "open_chat")
            if point is not None:
                self._start_navigation(frame, "open_chat", point)
            elif self.empty_since is None:
                self.empty_since = self.monotonic()
            elif self.monotonic() - self.empty_since >= UNKNOWN_TIMEOUT_S:
                self._pause("Không tìm thấy nút mở chat Liên Minh")
        elif observed in ("detail", "list"):
            self._rallies(frame, observed)
