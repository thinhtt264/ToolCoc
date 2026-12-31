import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point
from gametool.desktop.session import CampaignSettings
from gametool.features.campaign.deployment.direct import formation_signature
from gametool.features.campaign.pinball import PinballSession
from gametool.features.campaign.retry import CampaignLossTracker
from gametool.features.campaign.runtime import CampaignRuntime
from gametool.features.campaign.selection import CampaignFormationSelection
from gametool.features.campaign.transitions import TransitionHints


@pytest.fixture(scope="module")
def runtime():
    return CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")


def capture(name):
    image = cv2.imread(str(Path(__file__).parent / name))
    assert image is not None
    return image


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "[]",
        "null",
        '{"keep_winning":true}',
        '{"return_to_pinball":1}',
        '{"return_to_pinball":"true"}',
        '{"return_to_pinball":null}',
    ],
)
def test_invalid_or_legacy_settings_do_not_enable_pinball(tmp_path, raw):
    path = tmp_path / "settings.json"
    path.write_text(raw)
    assert not CampaignSettings.load(path).return_to_pinball


def test_current_sprites_locate_tv_and_auto_return_only(runtime):
    vision = runtime.pinball
    battle = capture("fixtures/campaign_36-69_battle.png")
    assert not runtime.auto_battle.detect(battle)  # Covered speed icon, fallback to stage + stats.
    point = vision.return_button(battle)
    assert 180 < point.x < 360 and 880 < point.y < 935
    assert vision.television(battle) is None
    intro = capture("campaign_captures/chapter_35-80_auto_battle.png")
    assert not vision.return_button(intro)
    for filename, expected in (("game_home_avd.png", "boss"), ("game_home_avd_night.png", "gold")):
        image = capture("campaign_captures/" + filename)
        state, point = vision.television(image)
        assert state == expected and 25 < point.x < 140 and 755 < point.y < 850
        assert vision.return_button(image) is None
        assert not runtime.retry_button.detect(image)


def test_popup_close_targets_upper_right_of_x(runtime):
    vision = runtime.pinball
    pack = capture("fixtures/campaign_pinball_fishing_pack.png")
    assert vision.popup_close(pack) == Point(513, 53)

    no_close = pack.copy()
    no_close[24:98, 470:540] = 0
    assert vision.popup_close(no_close) is None


def test_yellow_retry_requires_both_report_title_and_button(runtime):
    report = capture("fixtures/campaign_pinball_defeat_report.png")
    matcher = runtime.retry_button
    assert matcher.detect(report) == Point(313, 844)
    assert matcher.detect(capture("fixtures/campaign_defeat.png")) is not None

    no_title = report.copy()
    no_title[105:215] = 0
    assert matcher.detect(no_title) is None

    no_retry = report.copy()
    no_retry[815:875, 245:381] = (0, 204, 255)
    assert matcher.detect(no_retry) is None


def test_log_push_pop_scoped_to_pid_device_and_instance():
    def log(lines, pid=42, now=100):
        return (
            f"{pid}\n"
            + "".join(
                f"{stamp} {pid} 3 I igame: [ed.ViewManager] {action} view: "
                f'"ed.PetSelectGiftMainView" instanceId: {instance}\n'
                for stamp, action, instance in lines
            )
            + f"{pid}\n{now}"
        ).encode()

    push = (99.1, "push", 10)
    hints = TransitionHints(SimpleNamespace(serial="device-1"))
    hints.parse(log([push], now=120))
    assert not hints.gift
    hints.parse(log([push, (99.2, "push", 11), (99.3, "pop", 10)]))
    assert hints.gift == ("device-1", b"42", b"11")
    hints.parse(log([(99.4, "pop", 11)]))
    assert not hints.gift
    hints.parse(log([push]))
    assert not hints.gift
    hints.parse(log([(99.5, "push", 12)]))
    hints.parse(log([], pid=44))
    assert not hints.gift
    hints.parse(log([push], pid=44))
    assert hints.gift
    assert not hints.poll() and not hints.gift  # logcat unavailable


def test_quiet_log_keeps_popup_until_matching_pop_or_two_fresh_clear_frames():
    hints = TransitionHints(SimpleNamespace(serial="one"))

    def window(now, *entries):
        lines = [
            f"{stamp} 51 7 I [igame]: [ed.ViewManager] {action} view: "
            f'"ed.PetSelectGiftMainView" [instanceId: {instance}]'
            for stamp, action, instance in entries
        ]
        hints.parse("\n".join(["51", *lines, "51", str(now)]).encode())

    push = (100.001, "push", 7)
    window(101, push)
    window(130)
    window(131, (130.5, "pop", 6))
    assert hints.gift == ("one", b"51", b"7")
    window(140, (132.1, "pop", 7))
    assert hints.gift is None
    next_push = (140.01, "push", 8)
    window(141, next_push)
    assert hints.observe_gift(True, (1, 1))
    assert hints.observe_gift(False, (2, 2))
    assert hints.observe_gift(False, (2, 2))
    window(141, next_push)
    assert not hints.observe_gift(False, (3, 3))
    window(142, next_push)
    assert hints.gift is None
    window(143, (142.5, "push", 9), (142.5, "pop", 9))
    assert hints.gift is None
    window(144, (143.5, "push", 10))
    hints.adb.serial = "two"
    window(144)
    assert hints.gift is None


@pytest.fixture
def session(runtime):
    state = PinballSession(CampaignLossTracker("one"))
    taps, events = [], []
    hints = TransitionHints(SimpleNamespace(serial="one"))

    hints.next_poll = float("inf")

    def step(image, seconds, *, timestamp=None, log=None):
        if log is not None:
            hints.parse(log)
        stamp = seconds if timestamp is None else timestamp
        return state.step(
            Frame(image, stamp, int(stamp)),
            seconds,
            runtime,
            hints,
            SimpleNamespace(tap=taps.append),
            events.append,
        )

    return state, taps, step


def test_return_tv_transient_gold_missing_tv_and_boss(session):
    state, taps, step = session
    battle = capture("fixtures/campaign_36-69_battle.png")
    gold = capture("campaign_captures/game_home_avd_night.png")
    boss = capture("campaign_captures/game_home_avd.png")
    assert state.confirm_home(Point(55, 895), 0) is None
    assert step(battle, 1)
    assert step(gold, 2)
    assert step(gold, 3)
    assert step(gold, 7, timestamp=3)
    assert len(taps) == 1
    missing = gold.copy()
    missing[740:860, :165] = 0
    assert not step(missing, 8) and state.protect_home
    assert state.confirm_home(Point(55, 895), 8) is None
    for now in (9, 10, 11):
        assert step(gold, now)
    assert len(taps) == 1
    assert step(gold, 12) and len(taps) == 2
    assert not step(capture("campaign_captures/chapter_31_70_boss_button.png"), 13)
    assert state.deadline is None
    assert step(boss, 14) and len(taps) == 3


def popup_log(now, *views):
    lines = [
        f"{stamp} 51 7 I [igame]: [ed.ViewManager] {action} view: "
        f'"ed.{view}" [instanceId: {instance}]'
        for stamp, action, view, instance in views
    ]
    return "\n".join(["51", *lines, "51", str(now)]).encode()


def test_popup_identity_comes_from_logcat_and_clicks_are_bounded(session, runtime, monkeypatch):
    state, taps, step = session
    pack = capture("fixtures/campaign_pinball_fishing_pack.png")
    no_close = np.zeros_like(pack)
    push = (100.001, "push", "PetSelectGiftMainView", 7)
    assert not step(pack, 1)  # A close button alone cannot identify a popup.
    assert step(no_close, 2, log=popup_log(101, push))
    assert not taps
    for now in (3, 4, 5, 7):
        assert step(pack, now)
    assert taps == [Point(513, 53)] * 3
    with pytest.raises(RuntimeError, match="đóng quà"):
        step(pack, 9)
    assert state.tracker.pending_losses is None


def test_unknown_view_logs_instance_after_tatari_and_stays_open(session):
    _, taps, step = session
    battle = capture("fixtures/campaign_36-69_battle.png")
    pack = capture("fixtures/campaign_pinball_fishing_pack.png")
    push = (100.001, "push", "PetSelectGiftMainView", 7)
    other = (100.6, "push", "UnknownOfferView", 8)
    log = popup_log(101, push, other)
    assert step(battle, 1)
    assert step(pack, 14, log=popup_log(101, push))
    assert step(pack, 15, log=log)
    assert taps == [Point(266, 907), Point(513, 53)]
    with pytest.raises(RuntimeError, match="Hết thời gian"):
        step(pack, 18)

    hints = TransitionHints(SimpleNamespace(serial="one"))
    hints.parse(log)
    assert not hints.gift_on_top
    assert hints.popup_diagnostics()["last_unmatched_push"] == {
        "view": "ed.UnknownOfferView",
        "instanceId": 8,
    }
    pop = (101.4, "pop", "UnknownOfferView", 8)
    hints.parse(popup_log(102, push, other, pop))
    assert hints.gift_on_top
    assert hints.popup_diagnostics()["recent_views"][-1] == {
        "action": "pop",
        "view": "ed.UnknownOfferView",
        "instanceId": 8,
        "age_ms": 600,
    }


def test_worker_error_saves_view_and_instance_from_logcat(tmp_path, runtime, monkeypatch):
    from gametool.desktop.session import DesktopControl
    from gametool.features.campaign import runner

    frame = Frame(capture("fixtures/campaign_pinball_fishing_pack.png"), 0.0, 1)
    source = SimpleNamespace(
        start=lambda: None,
        stop=lambda: None,
        raw_width=1080,
        raw_height=1920,
        latest=lambda: frame,
    )
    log = popup_log(101, (100.1, "push", "UnknownOfferView", 42)) + b"\n"
    adb = SimpleNamespace(display_density=lambda: 480, _run=lambda *_a, **_kw: log)
    monkeypatch.setattr(runner, "AdbClient", lambda *_: adb)
    monkeypatch.setattr(runner, "AdbFrameSource", lambda _: source)
    monkeypatch.setattr(runner, "AdbInput", lambda *_: None)
    monkeypatch.setattr(runner, "CampaignCardCache", lambda *_: object())

    def time_out(*_args):
        raise RuntimeError("Hết thời gian xác nhận màn Chiến dịch từ Pinball")

    monkeypatch.setattr(PinballSession, "step", time_out)
    runner.run_campaign(
        DesktopControl(),
        lambda _: None,
        cache=SimpleNamespace(get=lambda: runtime),
        return_to_pinball=True,
        device=(tmp_path / "adb", "one", "AVD"),
        output=tmp_path,
        retry_after_error=False,
    )
    rows = [json.loads(row) for row in (tmp_path / "errors.jsonl").read_text().splitlines()]
    assert rows[-1]["logcat"]["last_unmatched_push"] == {
        "view": "ed.UnknownOfferView",
        "instanceId": 42,
    }
    assert "ViewManager" not in json.dumps(rows[-1]["logcat"])


def test_report_loss_waits_for_deployment_and_watch_requires_actual_progress(
    session, runtime, monkeypatch
):
    state, taps, step = session
    tracker = state.tracker
    team = formation_signature(runtime.formation("67-16", 1))
    tracker.enter("67-16")
    tracker.started(team)
    report = capture("fixtures/campaign_pinball_defeat_report.png")
    assert step(report, 1)
    assert step(report, 2)
    assert tracker.count(team) == 0
    state.deployment("67-17", runtime)
    state.deployment("67-17", runtime)
    assert tracker.count(team) == 1
    assert tracker.rotate_after == 1
    assert tracker.watch_stage == "67-17"
    tracker.started(formation_signature(runtime.formation("67-17", 2)))
    battle = capture("fixtures/campaign_36-69_battle.png")
    stages = iter([(67, 17), (67, 18), None, (67, 18), (67, 18)])
    monkeypatch.setattr(runtime.stage, "read", lambda _: next(stages))
    for now in (4, 5, 6, 7):
        assert not step(battle, now)
    assert len(taps) == 1
    assert step(battle, 8) and len(taps) == 2
    assert not tracker.watch_stage


def test_reordered_tiers_gap_and_pending_team(runtime):
    teams = [runtime.formation("67-16", i) for i in range(3)]
    unit = teams[0].positions[0].tatari
    board = tuple(
        tuple(replace(t, tier=t.tier + 1) if t is unit else t for t in row)
        for row in teams[0].formation.board
    )
    updated = replace(teams[0], formation=replace(teams[0].formation, board=board))
    reordered = [teams[2], updated, teams[1]]

    def load(stage, variant=0):
        if stage == "67-18":
            return teams[2]
        return reordered[variant]

    provider = SimpleNamespace(formation=load)
    for destination, rotation in (("67-17", 1), ("67-19", None), ("68-1", None)):
        tracker = CampaignLossTracker("one")
        state = PinballSession(tracker)
        tracker.enter("67-16")
        tracker.started(formation_signature(teams[0]))
        tracker.awaiting_retry = True
        state.deployment(destination, provider)
        assert tracker.rotate_after == rotation
        assert bool(tracker.watch_stage) == (rotation is not None)
        assert tracker.count(formation_signature(teams[0])) == 1
        assert tracker.count(formation_signature(teams[2])) == 0
        selection = CampaignFormationSelection()
        selection.load("67-16", teams[0])
        selection.select("67-16", teams[2], 2, defer=True)
        selection.begin_turn(destination, provider, rotate_after=rotation)
        assert selection.active_lookup() == teams[2]


def test_moving_cloud_does_not_open_tv(session):
    state, taps, step = session
    gold = capture("campaign_captures/game_home_avd_night.png")
    moving = gold.copy()
    moving[765:840, 15:138] = (0, 160, 255)
    for now, frame in enumerate((gold, moving, gold, moving, gold, moving), 1):
        assert step(frame, now)
        assert state.last_tv == "gold"
    assert not taps


@pytest.mark.parametrize("enabled", [False, True])
def test_campaign_replay_both_modes_on_same_stage(tmp_path, runtime, monkeypatch, enabled):
    from gametool.desktop.session import DesktopControl
    from gametool.features.campaign import runner

    deployment = capture("fixtures/campaign_36-69_deployment.png")
    battle = capture("fixtures/campaign_36-69_battle.png")
    home = capture("campaign_captures/game_home_avd.png")
    tv = home.copy()
    area = tv[760:844, 12:143]
    during = cv2.imread("assets/campaign/pinball/txui_battle_tv_during_05.png")
    area[:] = cv2.resize(during, (131, 84))
    assert runtime.pinball.television(tv)[0] == "battle"
    defeat = home.copy()
    area = defeat[760:844, 12:143]
    area[:] = (40, 15, 25)
    cv2.putText(area, "That bai", (6, 53), 0, 0.88, (255, 111, 184), 3)
    area[44:][area[44:, :, 0] > 200] = (245, 222, 105)
    assert runtime.pinball.television(defeat)[0] == "defeat"
    report = capture("fixtures/campaign_pinball_defeat_report.png")
    overlap = capture("fixtures/campaign_47-25_report_over_deployment.jpg")

    monkeypatch.setattr(
        runner, "AdbClient", lambda *_: SimpleNamespace(display_density=lambda: 480)
    )
    monkeypatch.setattr(runner, "CampaignCardCache", lambda *_: object())
    events, taps, teams = [], [], []
    control = DesktopControl()
    monkeypatch.setattr(control.stop_event, "wait", lambda _: False)
    frames = iter(
        [deployment, battle, tv, defeat, report, report, overlap, overlap, deployment, deployment]
        if enabled
        else [deployment, battle, report, report, overlap, overlap, deployment, deployment]
    )
    sequence = (Frame(image, 0.0, index) for index, image in enumerate(frames, 1))
    source = SimpleNamespace(
        start=lambda: None,
        stop=lambda: None,
        raw_width=1080,
        raw_height=1920,
        latest=lambda: next(sequence),
    )
    monkeypatch.setattr(runner, "AdbFrameSource", lambda _: source)
    monkeypatch.setattr(runner, "AdbInput", lambda *_: SimpleNamespace(tap=taps.append))
    monkeypatch.setattr(
        runner,
        "deploy_formation_direct",
        lambda frame, *_a, **_kw: SimpleNamespace(frame=frame, deployed=()),
    )

    def start(*args):
        teams.append(editor.variant_for("36-69"))
        if len(teams) == 2:
            control.stop_event.set()
        return SimpleNamespace(frame=Frame(battle, 0, 0), started=True)

    editor = CampaignFormationSelection()
    monkeypatch.setattr(runner, "start_auto_battle", start)
    runner.run_campaign(
        control,
        events.append,
        cache=SimpleNamespace(get=lambda: runtime),
        editor=editor,
        return_to_pinball=enabled,
        device=(tmp_path / "adb", "one", "AVD"),
        output=tmp_path / str(enabled),
        retry_after_error=False,
    )
    assert not [e for e in events if e["event"] == "error"]
    assert teams == ([0, 1] if enabled else [0, 0])
    assert len(taps) == (3 if enabled else 1)
    assert [e["losses"] for e in events if e["event"] == "campaign_retry"] == [1]
