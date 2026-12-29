from threading import Event
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest
from gametool.core import Frame, Point, Rect
from gametool.features.rally.runner import (
    RallyEvent,
    RallyObservationChanged,
    RallyProgress,
    RallyRunner,
)
from gametool.features.rally.vision import RallyTarget, RallyVision


class Harness:
    def __init__(self, progress=None, start=0.0):
        self.now = start
        self.index = 0
        self.scene = "map"
        self.confirm = None
        self.map_tile = None
        self.targets = ()
        self.outcome = "unknown"
        self.signature = ((194, b"before"),)
        self.taps: list[tuple[float, Point]] = []
        self.swipes = []
        self.backs = []
        self.events: list[RallyEvent] = []
        self.stop = Event()
        self.map_button = Point(500, 755)
        self.reject = False
        self.vision = SimpleNamespace(
            chat_ready=lambda _: self.scene == "chat",
            screen=lambda _: self.scene,
            joins=lambda _frame, _scene: self.targets,
            result=lambda _frame, _scene, _target: self.outcome,
            matching_join=lambda frame, scene, target: RallyVision.matching_join(
                self.vision, frame, scene, target,
            ),
            nav_point=lambda _frame, action: self.map_button if action == "open_chat" else Point(30, 900),
            popup=lambda _: self.map_tile or (("confirm", self.confirm) if self.confirm else None),
            list_signature=lambda _: self.signature,
        )
        self.runner = RallyRunner(
            SimpleNamespace(), self, cast(RallyVision, self.vision),
            stop=self.stop, emit=self.events.append, monotonic=lambda: self.now, progress=progress,
        )

    def tap(self, point):
        if self.reject:
            raise RallyObservationChanged()
        self.taps.append((self.now, point))

    def back(self):
        self.backs.append(self.now)

    def swipe(self, *args):
        self.swipes.append(args)

    def frame(self, at, scene=None, captured_at=None):
        self.now = at
        self.index += 1
        if scene is not None:
            self.scene = scene
        self.runner.step(Frame(np.empty((0, 0, 3)), at if captured_at is None else captured_at, self.index))


def target(y, anchor, slots=None):
    return RallyTarget(Rect(200, y, 80, 24), bytes([anchor] * 240), slots)


def test_start_on_map_waits_three_seconds_and_retries_at_most_twice():
    h = Harness()
    h.frame(0)
    h.frame(0.3)
    h.map_button = Point(498, 750)
    for at in (1, 2, 3, 3.31, 4, 5, 6, 6.32, 7, 8, 9, 9.33):
        h.frame(at)
    assert h.taps == [
        (0.3, Point(500, 755)), (3.31, Point(498, 750)), (6.32, Point(498, 750)),
    ]
    assert h.events[-1].message == "Không mở được chat Liên Minh"


def test_delayed_chat_cancels_retry_and_opening_from_chat_skips_map_button():
    h = Harness()
    h.frame(0)
    h.frame(0.3)
    h.frame(2.9, "chat")
    h.frame(3.2)
    assert len(h.taps) == 1
    h = Harness()
    h.frame(0, "chat")
    h.frame(0.3)
    assert h.taps == []


def test_start_does_not_act_on_a_back_button_before_san_vang_or_chat_is_seen():
    h = Harness()
    h.targets = (target(880, 90),)
    for at in (0, 1, 3, 15):
        h.frame(at, "detail")
    assert h.taps == []
    assert h.events[-1].kind == "paused"


def test_full_green_rally_is_skipped_without_blocking_other_candidates():
    h = Harness()
    filled = target(300, 30, (12, 12))
    available = target(500, 90, (29, 30))
    h.targets = (filled, available)
    h.frame(0, "chat")
    h.frame(0.3)
    assert h.taps == [(0.3, available.point)]


def test_opening_detail_waits_for_the_join_target_to_settle():
    h = Harness()
    card = target(300, 30)
    h.targets = (card,)
    for at in (0, 0.1, 0.3, 0.6):
        h.frame(at, "chat")
    for at, y in ((0.7, 910), (0.72, 895), (0.74, 875)):
        h.targets = (target(y, 30),)
        h.frame(at, "detail")
    assert [point for _, point in h.taps] == [card.point]
    for at in (0.9, 1.1, 1.3, 1.5):
        h.frame(at)
    assert [point for _, point in h.taps] == [card.point, h.targets[0].point]


def test_late_join_confirmation_does_not_replay_the_tap_over_the_map():
    h = Harness()
    card = target(300, 30)
    h.targets = (card,)
    for at in (0, 0.1, 0.3, 0.6):
        h.frame(at, "chat")
    button = target(875, 30)
    h.targets = (button,)
    h.outcome = "still_available"
    for at in (0.7, 0.8, 1.0, 1.2, 1.4, 1.9, 2.2, 2.5):
        h.frame(at, "detail")
    h.targets = ()
    h.outcome = "joined"
    h.frame(2.6)
    h.frame(2.7)
    h.frame(2.8, "map")
    assert [point for _, point in h.taps].count(button.point) == 1
    assert h.runner.progress.joined == 1


def open_rally(h, card, screen, button):
    h.targets = (card,)
    h.frame(0, "chat")
    h.frame(0.3)
    h.targets = (button,)
    h.frame(0.4, screen)
    h.frame(0.8)


def test_join_uses_post_tap_frame_counts_once_and_returns_via_the_map():
    h = Harness()
    card, button = target(300, 30), target(875, 90)
    h.targets = (card,)
    h.frame(0, "chat")
    h.frame(0.3)
    h.frame(0.4, "map")
    h.targets = (button,)
    h.frame(0.5, "detail")
    h.frame(0.9)
    assert h.events[-1].joined == 0
    assert h.events[-1].last_join_at is None
    h.outcome = "joined"
    h.frame(1.0, captured_at=0.8)
    h.frame(1.1)
    assert h.runner.pending_join is not None
    assert h.runner.progress.joined == 0
    h.frame(1.4)
    h.frame(1.5, "map")
    h.frame(1.55)
    assert len(h.taps) == 3
    h.frame(1.8)
    assert h.runner.progress.joined == 1
    assert [p for _, p in h.taps] == [card.point, button.point, Point(30, 900), h.map_button]


def test_unconfirmed_join_does_not_retry_when_unchanged_chat_button_remains():
    h = Harness()
    card = target(300, 30, (1, 4))
    open_rally(h, card, "detail", target(875, 60))
    h.targets = (card,)
    for at in range(1, 97):
        h.frame(at, "chat")
    assert h.runner.progress.joined == 0
    assert len(h.taps) == 2
    assert sum(e.kind == "unconfirmed" for e in h.events) == 1


@pytest.mark.parametrize("screen", ["detail", "list"])
def test_join_waits_without_navigating_and_logs_an_unexpected_return_to_chat(screen):
    h = Harness()
    card, button = target(300, 30), target(875, 90)
    open_rally(h, card, screen, button)
    h.targets = ()
    h.frame(1)
    h.frame(1.4)
    assert h.taps == [(0.3, card.point), (0.8, button.point)]
    assert not h.swipes
    h.targets = (card,)
    for at in range(2, 8):
        h.frame(at, "chat")
    failure = next(event for event in h.events if event.kind == "unconfirmed")
    assert "chat" in failure.message
    assert h.runner.progress.joined == 0
    assert len(h.taps) == 2


def test_detail_join_confirms_the_original_card_if_game_returns_to_chat():
    h = Harness()
    card = target(300, 30)
    open_rally(h, card, "detail", target(875, 90))
    h.vision.result = lambda _, screen, rally: (
        "joined" if screen == "chat" and rally == card else "unknown"
    )
    h.targets = ()
    h.frame(1, "chat")
    assert h.runner.progress.joined == 0
    h.frame(1.4)
    assert h.runner.progress.joined == 1
    assert len(h.taps) == 2


def test_rejected_join_tap_requires_fresh_observations_before_retry():
    h = Harness()
    button = target(300, 30)
    h.targets = (button,)
    h.frame(0, "chat")
    h.frame(0.3)
    h.frame(0.4, "detail")
    h.reject = True
    h.frame(0.8)
    assert h.runner.pending_join is None
    assert h.runner.progress.last_join_at is None
    h.reject = False
    h.frame(0.9)
    assert len(h.taps) == 1
    h.frame(1.3)
    assert h.taps == [(0.3, button.point), (1.3, button.point)]
    h.outcome = "joined"
    h.frame(1.4)
    h.frame(1.8)
    assert h.events[-1].joined == 1


def test_join_count_accumulates_across_workers_in_the_same_runtime():
    progress = RallyProgress()
    for prior_count in (0, 1):
        h = Harness(progress)
        open_rally(h, target(300, 30 + prior_count * 50), "detail", target(875, 90))
        assert h.events[-1].joined == prior_count
        assert h.events[-1].last_join_at == progress.last_join_at
        h.outcome = "joined"
        h.frame(1)
        h.frame(1.4)
        assert h.events[-1].joined == prior_count + 1
        assert h.events[-1].last_join_at is not None
    assert Harness().runner.progress.joined == 0


@pytest.mark.parametrize("screen", ["detail", "list"])
@pytest.mark.parametrize("result", ["joined", "unavailable", "still_available", "unknown"])
def test_visible_join_is_not_repeated_during_lag_or_on_timeout(screen, result):
    h = Harness()
    button = target(500, 90, (1, 4))
    open_rally(h, target(300, 30), screen, button)
    h.outcome = "still_available"
    for moment in (1, 2, 3, 4, 5):
        h.frame(moment)
    assert h.runner.progress.joined == 0
    assert h.runner.pending_join is not None
    h.outcome = result
    h.frame(5.5)
    assert h.runner.progress.joined == 0
    h.frame(6)
    h.frame(7)
    assert h.runner.pending_join is None
    assert [p for _, p in h.taps].count(button.point) == 1
    assert h.runner.progress.joined == (result == "joined")
    assert sum(e.kind == "unconfirmed" for e in h.events) == (result in ("still_available", "unknown"))


def test_full_detail_does_not_reopen_unknown_chat_card_until_observed_slot_opens():
    h = Harness()
    card = target(300, 30)
    open_rally(h, card, "detail", target(875, 90, (8, 8)))
    h.targets = (card,)
    for moment in range(1, 94):
        h.frame(moment, "chat")
    assert h.taps == [(0.3, card.point), (0.8, Point(30, 900))]
    h.targets = (target(300, 30, (7, 8)),)
    h.frame(94)
    assert h.taps[-1] == (94, card.point)


def test_persistent_confirm_is_clicked_once_then_pauses():
    h = Harness()
    h.confirm = Point(270, 610)
    for at in range(10):
        h.frame(at, "unknown")
    assert [p for _, p in h.taps] == [h.confirm]
    assert h.events[-1].kind == "paused"


def test_fresh_confirm_popup_is_processed_before_screen_timeout():
    h = Harness()
    h.frame(0, "unknown")
    h.confirm = Point(270, 606)
    h.frame(14.9)
    h.frame(15.2)
    assert h.taps == [(15.2, h.confirm)]
    h.confirm = None
    for at in (15.3, 15.4, 15.6, 16.0):
        h.frame(at, "chat")
    assert h.runner.entered
    assert not h.runner.finished


def test_confirm_does_not_rearm_after_a_short_detection_gap():
    h = Harness()
    button = Point(270, 606)
    h.confirm = button
    h.frame(0, "unknown")
    h.frame(0.3)
    h.confirm = None
    h.frame(0.4)
    h.frame(0.5)
    h.confirm = button
    for at in (0.6, 1, 2, 3):
        h.frame(at)
    assert h.taps == [(0.3, button)]


def test_map_tile_takes_priority_after_confirm_and_releases_map_when_clear():
    h = Harness()
    confirm, close = Point(270, 606), Point(270, 930)
    h.confirm = confirm
    h.frame(0, "unknown")
    h.frame(0.3)
    h.map_tile = ("map_tile", None)
    h.frame(0.4, "map")
    h.map_tile = ("map_tile", close)
    h.frame(0.5, captured_at=0)
    h.frame(0.6)
    h.frame(1)
    assert h.taps == [(0.3, confirm), (1, close)]
    h.map_tile = h.confirm = None
    h.frame(1.1)
    h.frame(1.4)
    h.frame(1.5)
    assert len(h.taps) == 2
    h.frame(1.8)
    assert h.taps[-1] == (1.8, h.map_button)


def test_map_tile_without_close_button_blocks_navigation_and_pauses():
    h = Harness()
    h.map_tile = ("map_tile", None)
    for at in range(10):
        h.frame(at)
    assert h.taps == []
    assert h.events[-1].message == "Không đóng được popup ô đất"


def test_closing_map_tile_preserves_pending_join_until_the_result_returns():
    h = Harness()
    button = target(885, 30)
    h.runner.entered = True
    h.targets = (button,)
    h.frame(0, "detail")
    h.frame(0.4)
    h.map_tile = ("map_tile", Point(270, 930))
    h.frame(1, "unknown")
    h.frame(1.4)
    h.map_tile = None
    h.outcome = "joined"
    h.frame(3.2, "detail")
    h.frame(3.5)
    assert h.runner.pending_join is not None
    h.frame(3.9)
    assert h.runner.progress.joined == 1
    assert h.taps == [(0.4, button.point), (1.4, Point(270, 930)), (3.9, Point(30, 900))]


def test_rejected_route_does_not_start_pending_action_and_stop_blocks_input():
    h = Harness()
    h.reject = True
    h.frame(0)
    h.frame(0.3)
    assert h.runner.navigation is None
    h.reject = False
    h.stop.set()
    h.frame(0.5)
    assert h.taps == []


def test_eighth_swipe_revealed_rally_is_processed_before_leaving():
    h = Harness()
    h.runner.entered = True
    h.frame(0, "list")
    h.frame(0.3)
    h.frame(1.0)
    h.frame(1.81)
    assert len(h.swipes) == 1
    h.runner.swipes = 8
    h.signature = ((194, b"after!"),)
    h.targets = (target(500, 80),)
    h.frame(1.9)
    h.frame(2.2)
    h.frame(2.6)
    assert h.taps == [(2.6, h.targets[0].point)]
    assert len(h.swipes) == 1


@pytest.mark.parametrize("screen", ["arena", "player_profile"])
def test_recovery_sends_one_back_and_waits_for_stable_destination(screen):
    h = Harness()
    h.runner.entered = True
    h.targets = (target(350, 30),)
    for at in (0, 0.02, 0.05):
        h.frame(at, screen)
    assert not h.taps and not h.backs
    for at in (0.4, 0.6, 1.5, 3.1, 4):
        h.frame(at)
    if screen == "arena":
        assert [p for _, p in h.taps] == [Point(30, 900)]
        assert not h.backs
    else:
        assert len(h.backs) == 1 and not h.taps
    h.frame(4.1, "map")
    h.frame(4.15)
    h.frame(4.2, screen)
    h.frame(4.6)
    assert len(h.taps) + len(h.backs) == 1
    h.frame(4.8, "map")
    h.frame(5.2)
    assert h.taps[-1] == (5.2, h.map_button)


def test_stale_frame_and_capture_switch_invalidate_chat_card():
    h = Harness()
    h.runner.source.last_backend = "wgc"
    h.targets = (target(300, 30),)
    h.frame(0, "chat")
    h.frame(4.2, captured_at=0.1)
    h.frame(4.4)
    h.runner.source.last_backend = "adb"
    h.frame(4.9)
    assert not h.taps
    h.frame(5.3)
    assert h.taps == [(5.3, Point(240, 312))]


def test_sent_join_stays_locked_across_restart_and_slot_drop_but_not_other_cards():
    progress = RallyProgress()
    h = Harness(progress)
    h.targets = (target(300, 30, (2, 4)),)
    h.frame(0, "chat")
    h.frame(0.4)
    h.targets = (target(875, 90),)
    h.frame(0.5, "detail")
    h.frame(0.9)
    assert len(h.taps) == 2
    h = Harness(progress)
    h.targets = (target(500, 30, (1, 4)), target(600, 120))
    h.frame(1.1, "chat")
    h.frame(1.5)
    assert h.taps == [(1.5, Point(240, 612))]


def test_pending_join_survives_one_profile_recovery_and_delayed_confirmation():
    h = Harness()
    h.targets = (target(300, 30),)
    h.frame(0, "chat")
    h.frame(0.4)
    h.targets = (target(875, 90),)
    h.frame(0.5, "detail")
    h.frame(0.9)
    h.frame(1, "player_profile")
    h.frame(1.4)
    h.outcome = "joined"
    for at in (1.6, 2.0, 2.4):
        h.frame(at, "chat")
    assert len(h.backs) == 1
    assert h.runner.progress.joined == 1
    assert len(h.taps) == 2


def test_click_is_cancelled_if_vision_consumes_the_frame_age_budget():
    h = Harness()
    h.targets = (target(300, 30),)
    h.frame(0, "chat")
    def slow_scan(*args):
        h.now += 2
        return h.targets
    h.vision.joins = slow_scan
    h.frame(0.4)
    assert not h.taps


def test_popup_motion_cannot_extend_the_timeout_forever():
    h = Harness()
    for i in range(101):
        h.confirm = Point(270, 600 + i % 2 * 20)
        h.frame(i / 10, "unknown")
    assert not h.taps
    assert h.events[-1].kind == "paused"


@pytest.mark.parametrize("screen", ["detail", "list"])
def test_ambiguous_adb_join_failure_still_locks_original_chat_card(screen):
    from gametool.desktop.adapters import AdbDeviceOffline

    h = Harness()
    h.targets = (target(300, 30),)
    h.frame(0, "chat")
    h.frame(0.3)
    h.frame(0.4, screen)
    def fail_after_send(_point):
        raise AdbDeviceOffline("device offline", "tap")
    h.tap = fail_after_send
    with pytest.raises(AdbDeviceOffline):
        h.frame(0.9)
    resumed = Harness(h.runner.progress)
    resumed.targets = h.targets
    resumed.frame(1, "chat")
    resumed.frame(1.4)
    assert resumed.taps == []


def test_list_candidate_is_not_joined_while_moves_accumulate():
    h = Harness()
    h.runner.entered = True
    for i in range(10):
        h.targets = (target(500 + 2 * i, 50),)
        h.frame(i / 10, "list")
    assert not h.taps
    h.frame(1.4)
    assert h.taps == [(1.4, Point(240, 530))]


def test_unknown_input_during_profile_back_does_not_cause_a_second_back():
    from gametool.desktop.adapters import AdbDeviceOffline

    h = Harness()
    h.runner.entered = True
    def fail_after_back():
        h.backs.append(h.now)
        raise AdbDeviceOffline("device offline", "keyevent")
    h.back = fail_after_back
    h.frame(0, "player_profile")
    with pytest.raises(AdbDeviceOffline):
        h.frame(0.4)
    h.frame(0.8)
    h.frame(1.2)
    assert len(h.backs) == 1
    for at in range(2, 10):
        h.frame(at)
    assert h.events[-1].kind == "paused"


def test_closing_detail_never_replays_back_when_map_only_flashes():
    h = Harness()
    open_rally(h, target(310, 33), "detail", target(875, 70))
    h.outcome = "joined"
    h.frame(1)
    h.frame(1.4)
    h.frame(1.5, "map")
    h.frame(1.6)
    for at in (1.7, 2, 3, 4, 5):
        h.frame(at, "detail")
    assert [p for _, p in h.taps] == [Point(240, 322), Point(240, 887), Point(30, 900)]
    h.frame(5.1, "map")
    h.frame(5.4)
    assert h.taps[-1] == (5.4, h.map_button)


def test_recovery_restores_chat_status_if_profile_opened_over_idle_chat():
    h = Harness()
    for at in (0, 0.4):
        h.frame(at, "chat")
    waiting = h.events[-1].message
    for at in (0.5, 0.9):
        h.frame(at, "player_profile")
    for at in (1, 1.4):
        h.frame(at, "chat")
    assert len(h.backs) == 1
    assert h.events[-1].message == waiting


def test_unstable_rally_detail_does_not_spin_forever():
    h = Harness()
    h.targets = (target(310, 30),)
    h.frame(0, "chat")
    h.frame(0.3)
    for i in range(1, 22):
        h.targets = (target(875, 70), target(900, 90))
        h.frame(i, "detail")
    assert h.runner.finished
    assert h.events[-1].kind == "paused"
    assert len(h.taps) == 1


def test_late_confirmation_must_not_trigger_back_during_a_screen_change():
    h = Harness()
    open_rally(h, target(310, 30), "detail", target(875, 70))
    h.outcome = "joined"
    h.frame(1)
    h.frame(1.02, "chat")
    assert h.runner.progress.joined == 0
    h.frame(1.4)
    assert h.runner.progress.joined == 1
    assert len(h.taps) == 2


def test_source_change_after_recognition_blocks_send_until_new_observations():
    h = Harness()
    h.runner.source.last_backend = "wgc"
    h.targets = (target(300, 30),)
    h.frame(0, "chat")

    def switch_backend(*args):
        h.runner.source.last_backend = "adb"
        return h.targets

    h.vision.joins = switch_backend
    h.frame(0.3)
    h.frame(0.4)
    assert not h.taps
    h.frame(0.8)
    assert h.taps == [(0.8, Point(240, 312))]


def test_long_list_keeps_scanning_and_only_closes_after_two_settled_swipes():
    h = Harness()
    h.runner.entered = True
    for i in range(300):
        page = min(len(h.swipes), 12)
        h.signature = ((194, bytes([page * 15] * 16)),)
        if page == 12:
            h.targets = (target(400, 75),)
            h.outcome = "joined"
        h.frame(i * 0.2, "list")
        if h.runner.navigation:
            break
    assert h.runner.progress.joined == 1
    assert len(h.swipes) == 14
    assert h.swipes[-2][0].x != h.swipes[-1][0].x
    assert [p for _, p in h.taps] == [h.targets[0].point, Point(30, 900)]
    assert h.runner.navigation.action == "close_list"


def test_bounce_and_dropped_swipe_do_not_end_scan_when_retry_moves():
    h = Harness()
    h.runner.entered = True
    for i in range(50):
        h.signature = ((240 if i == 12 else 194, b"before"),)
        if len(h.swipes) >= 2:
            h.signature = ((194, b"after!"),)
        h.frame(i * 0.2, "list")
        if len(h.swipes) == 3:
            break
    assert len(h.swipes) == 3
    assert h.runner.scroll_recheck is None
    assert not h.taps


def test_same_owner_new_countdown_can_join_even_while_previous_id_is_live():
    from dataclasses import replace

    h = Harness()
    h.runner.entered = True
    first = replace(target(500, 90, (2, 4)), expires_at=100)
    h.targets = (first,)
    h.frame(0, "list")
    h.frame(0.4)
    h.outcome = "joined"
    h.frame(0.5)
    h.frame(0.9)
    assert h.runner.progress.joined == 1

    resumed = Harness(h.runner.progress)
    resumed.runner.entered = True
    moved = replace(target(280, 90, (1, 4)), expires_at=101)
    other = replace(target(580, 90, (1, 4)), expires_at=275)
    resumed.targets = (moved, other)
    resumed.frame(2, "list")
    resumed.frame(2.5)
    assert resumed.taps == [(2.5, other.point)]
    assert len(resumed.runner.progress.submitted) == 2


def test_missing_clock_does_not_unlock_sent_row_and_expired_ids_are_pruned():
    from dataclasses import replace

    h = Harness()
    h.runner.entered = True
    button = target(500, 90)
    h.targets = (replace(button, expires_at=5),)
    h.frame(0, "list")
    h.frame(0.4)
    h.outcome = "joined"
    h.frame(0.6)
    h.frame(1)
    h.targets = (button,)
    h.frame(1.5)
    h.frame(2)
    assert len(h.taps) == 1
    h.targets = (replace(button, expires_at=5),)
    h.frame(5.1)
    h.frame(5.6)
    assert not h.runner.progress.submitted
    assert len(h.taps) == 1


def test_delayed_join_behind_results_waits_for_confirmation_before_back():
    h = Harness()
    card, button = target(300, 30), target(875, 90)
    open_rally(h, card, "detail", button)
    h.outcome = "delayed"
    for i in range(1, 14):
        h.frame(i)
    assert [p for _, p in h.taps] == [card.point, button.point]
    h.outcome = "joined"
    h.frame(13.2)
    h.frame(13.6)
    assert h.runner.progress.joined == 1
    assert h.taps[-1] == (13.6, Point(30, 900))
    assert not any(e.kind == "unconfirmed" for e in h.events)


def test_delayed_join_timeout_is_bounded_and_never_replays_join():
    h = Harness()
    card, button = target(300, 30), target(875, 90)
    open_rally(h, card, "detail", button)
    h.outcome = "delayed"
    for i in range(1, 18):
        h.frame(i)
    assert [p for _, p in h.taps] == [card.point, button.point, Point(30, 900)]
    assert sum(e.kind == "unconfirmed" for e in h.events) == 1


def test_collection_popup_closes_once_and_resumes_chat():
    h = Harness()
    h.frame(0, "chat")
    h.frame(0.4)
    h.map_tile = ("collection", Point(270, 919))
    for i in range(1, 5):
        h.frame(i, "unknown")
    h.map_tile = None
    for i in range(5, 8):
        h.frame(i, "chat")
    assert h.taps == [(2, Point(270, 919))]
    assert h.runner.screen == "chat"
    assert not h.runner.finished


def test_closing_stuck_detail_relocates_back_only_once_after_capture_switch():
    h = Harness()
    h.runner.source.last_backend = "wgc"
    open_rally(h, target(300, 30), "detail", target(875, 70))
    h.outcome = "joined"
    h.frame(1)
    h.frame(1.4)
    for i in range(2, 10):
        h.frame(i)
    assert h.taps[-1] == (1.4, Point(30, 900))
    h.runner.source.last_backend = "adb"
    h.vision.nav_point = lambda frame, action: Point(45, 910)
    h.frame(9.5)
    assert len(h.taps) == 3
    h.frame(10.1)
    assert h.taps[-1] == (10.1, Point(45, 910))
    for i in range(11, 20):
        h.frame(i)
    assert len(h.taps) == 4
    assert h.events[-1].kind == "paused"


def test_unknown_countdown_still_allows_a_provably_later_rally():
    from dataclasses import replace

    h = Harness()
    h.runner.entered = True
    button = target(500, 90)
    h.targets = (button,)
    h.frame(0, "list")
    h.frame(0.4)
    h.outcome = "joined"
    h.frame(0.6)
    h.frame(1)
    h.targets = (replace(button, expires_at=240),)
    h.frame(1.5)
    h.frame(2)
    assert len(h.taps) == 1
    h.targets = (replace(button, expires_at=310),)
    h.frame(11)
    h.frame(11.5)
    assert len(h.taps) == 2


def test_runner_scans_repeating_list_layout_with_real_row_detection():
    from pathlib import Path

    import cv2
    from gametool.vision.templates import FrameNormalizer

    root = Path(__file__).resolve().parents[1]
    photo = cv2.imread(str(root / "tests/fixtures/rally/list.jpg"))
    base, _ = FrameNormalizer().normalize_with_viewport(photo, Rect(1, 40, 556, 989))
    button = cv2.imread(str(root / "assets/common/btn_join.png"))
    button = cv2.resize(button, None, fx=0.6, fy=0.6)
    height, width = button.shape[:2]
    h = Harness()
    h.runner.entered = True
    h.runner.vision = RallyVision(root / "assets")
    # Simulate successive pages with the same thumbnails and different owners.
    # Only the twelfth page reached by swiping contains an available row.
    for index in range(1, 110):
        h.now = index * 0.5
        page = min(len(h.swipes), 12)
        image = base.copy()
        image[178:796] = np.roll(base[178:796], -206 * (page % 3), axis=0)
        if page == 12 and not h.taps:
            image[315:315 + height, 373:373 + width] = button
        h.runner.step(Frame(image, h.now, index))
        if h.runner.navigation:
            break
    assert h.runner.progress.joined == 1
    assert len(h.swipes) == 14
    assert len(h.taps) == 2
    assert abs(h.taps[0][1].y - 327) <= 2
    assert abs(h.taps[1][1].y - 925) <= 2


def test_start_on_list_needs_stable_header_and_verified_close():
    h = Harness()
    h.targets = (target(500, 80),)
    h.vision.nav_point = lambda *_: None
    h.frame(0, "list")
    h.frame(0.5)
    assert not h.runner.entered
    assert not h.taps
    h.vision.nav_point = lambda *_: Point(270, 926)
    h.frame(0.6)
    assert h.runner.entered
    assert h.taps == [(0.6, h.targets[0].point)]


def test_list_restart_keeps_submitted_rally_after_scroll_and_clock_tick():
    from pathlib import Path

    import cv2

    root = Path(__file__).resolve().parents[1]
    vision = RallyVision(root / "assets")
    progress = RallyProgress()
    for name, start in (("list_bottom", 0), ("list_scrolling", 12.781), ("list_retry", 29.265)):
        image = cv2.imread(str(root / "tests/fixtures/rally" / f"{name}.png"))
        h = Harness(progress, start=start)
        h.runner.vision = vision
        for index in range(6):
            h.now = start + index * 0.4
            h.runner.step(Frame(image, h.now, index + 1))
        assert h.runner.entered and h.runner.screen == "list"
        if name == "list_bottom":
            assert len(h.taps) == 1
            assert abs(h.taps[0][1].y - 443) <= 2
        else:
            assert not h.taps
            assert len(h.swipes) == 1
    assert len(progress.submitted) == 1


def test_actual_list_confirmation_survives_worker_restart():
    from pathlib import Path

    import cv2

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/rally/list_available.png"))
    after = cv2.imread(str(root / "tests/fixtures/rally/list_waiting.png"))
    h = Harness()
    h.runner.vision = RallyVision(root / "assets")
    for index, elapsed in enumerate((0, 0.4, 2.578, 2.594, 2.610)):
        h.now = elapsed
        h.runner.step(Frame(before if index < 2 else after, elapsed, index + 1))
    assert len(h.taps) == 1
    assert abs(h.taps[0][1].y - 535) <= 2
    assert h.runner.progress.joined == 1
    assert not any(e.kind == "unconfirmed" for e in h.events)
    restarted = Harness(h.runner.progress)
    restarted.runner.vision = h.runner.vision
    for index, elapsed in enumerate((2.7, 3.0)):
        restarted.now = elapsed
        restarted.runner.step(Frame(before, elapsed, index + 1))
    assert restarted.runner.entered and not restarted.taps


@pytest.mark.parametrize(
    ("destination", "expected"),
    [("detail_after_popup", Point(309, 905)), ("map_after_popup", Point(500, 749))],
)
def test_wgc_same_tick_frames_allow_popup_to_clear_and_navigation_to_finish(destination, expected):
    from pathlib import Path

    import cv2

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/rally" / f"{destination}.png"))
    h = Harness()
    h.runner.source.last_backend = "wgc"
    if destination == "detail_after_popup":
        h.targets = (target(706, 30),)
        h.frame(0, "chat")
        h.frame(0.3)
    else:
        open_rally(h, target(300, 30), "detail", target(875, 70))
        h.outcome = "joined"
        h.frame(1)
        h.frame(1.4)
    h.confirm = Point(269, 802)
    h.frame(2, "unknown")
    h.frame(2.3)
    assert h.taps[-1][1] == h.confirm
    taps_before_clear = len(h.taps)
    h.runner.vision = RallyVision(root / "assets")
    # Repeat the 15 ms / 0 ms spacing seen at WGC indices 22426..22428.
    # Separate ticks must still span both the popup and target settle times.
    for i in range(90):
        h.now = 2.4 + (i // 3 * 31 + (0, 15, 15)[i % 3]) / 1000
        h.runner.step(Frame(image, h.now, 22426 + i))
        if h.now < 2.9:
            assert len(h.taps) == taps_before_clear
        if len(h.taps) > taps_before_clear:
            break
    assert [point for _, point in h.taps[taps_before_clear:]] == [expected]


def test_same_tick_does_not_count_as_second_confirmation_or_break_continuity():
    h = Harness()
    open_rally(h, target(300, 30), "detail", target(875, 70))
    h.outcome = "joined"
    h.frame(1)
    h.frame(1.01, captured_at=1)
    assert h.runner.progress.joined == 0
    h.frame(1.02)
    assert h.runner.progress.joined == 1


def test_same_tick_frame_cannot_authorize_input():
    h = Harness()
    h.now = 1
    image = np.empty((0, 0, 3))
    first, duplicate = Frame(image, 1, 1), Frame(image, 1, 2)
    guard = h.runner.frames
    assert guard.observe(first)
    assert not guard.observe(duplicate)
    assert not guard.can_send(duplicate)
    assert not guard.can_send(first)


@pytest.mark.parametrize("cause", ["backend", "older", "stale"])
def test_discontinuous_capture_still_invalidates_settled_card(cause):
    h = Harness()
    h.runner.source.last_backend = "wgc"
    h.targets = (target(500, 120),)
    h.frame(1, "chat")
    if cause == "backend":
        h.runner.source.last_backend = "adb"
    h.frame(1.5 if cause == "stale" else 1.1, captured_at=0.95 if cause == "older" else 1)
    h.frame(1.6)
    assert not h.taps
    h.frame(1.9)
    assert h.taps == [(1.9, h.targets[0].point)]
