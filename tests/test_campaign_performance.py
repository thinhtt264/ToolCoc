import json
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point
from gametool.desktop.windows import Viewport, WgcSource
from gametool.features.campaign.capture import CampaignCapture
from gametool.features.campaign.card_cache import CampaignCardCache
from gametool.features.campaign.deployment.deploy import _identify_roster_card
from gametool.features.campaign.deployment.direct import DragTiming, _fresh
from gametool.features.campaign.metrics import CampaignMetrics, active_metrics
from gametool.features.campaign.runtime import CampaignRuntime
from gametool.features.campaign.transitions import TransitionHints
from gametool.vision.templates import FrameNormalizer


@pytest.fixture(scope="module")
def runtime():
    return CampaignRuntime(Path("assets"))


@pytest.mark.parametrize(
    ("fixture", "x", "count"),
    [
        ("63-61_grass", 240, 8),
        ("64-20_lightning", 360, 0),
        ("64-20_water", 120, 13),
    ],
)
def test_element_ring_accepts_real_gold_animation(runtime, fixture, x, count):
    from gametool.features.campaign.deployment.direct import _selected_elements

    image = cv2.imread(f"tests/fixtures/campaign_{fixture}_selected.png")
    assert runtime.count.read(image) == count
    assert _selected_elements(image) == (x,)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])
    assert ok and _selected_elements(cv2.imdecode(encoded, cv2.IMREAD_COLOR)) == (x,)


def test_filter_rejects_flashes_overlays_and_competing_rings():
    from gametool.features.campaign.deployment.direct import _element_filter_selected

    image = np.zeros((960, 540, 3), np.uint8)
    cv2.ellipse(image, (120, 835), (26, 26), 0, 0, 180, (0, 210, 255), 5)
    assert not _element_filter_selected(image, 120)
    image[806:865, 91:150] = 255
    assert not _element_filter_selected(image, 120)
    image.fill(0)
    cv2.circle(image, (120, 835), 26, (255, 255, 255), 3)
    assert _element_filter_selected(image, 120)
    cv2.circle(image, (240, 835), 26, (0, 210, 255), 3)
    assert not _element_filter_selected(image, 120)
    assert not _element_filter_selected(image, 240)


@pytest.mark.parametrize("reselect", [False, True])
def test_filter_recovery_preserves_count_and_waits_for_roster(reselect, monkeypatch, runtime):
    from gametool.features.campaign.deployment import direct

    water = cv2.imread("tests/fixtures/campaign_64-20_water_selected.png")
    grass = cv2.imread("tests/fixtures/campaign_63-61_grass_selected.png")
    wrong = water.copy()
    wrong[595:865] = grass[595:865]
    stale = wrong.copy()
    stale[806:865] = water[806:865]
    images = [wrong, wrong, stale, water] if reselect else [water]
    frames = iter(Frame(image, 0, i + 1) for i, image in enumerate(images))
    taps = []
    monkeypatch.setattr(direct.time, "sleep", lambda _: None)
    result = direct._recover_filter(
        SimpleNamespace(latest=lambda: next(frames)), SimpleNamespace(tap=taps.append),
        Frame(wrong, 0, 0), 120, 13, runtime.count, lambda: False,
    )
    assert result.image is water
    assert taps == ([Point(120, 835)] if reselect else [])


def test_filter_recovery_stops_on_count_change_or_stop(runtime):
    from gametool.features.campaign.deployment import direct

    image = cv2.imread("tests/fixtures/campaign_64-20_water_selected.png")
    args = (
        SimpleNamespace(latest=lambda: Frame(image, 0, 2)),
        SimpleNamespace(tap=lambda _: pytest.fail("unexpected tap")),
        Frame(image, 0, 1), 120, 12, runtime.count,
    )
    with pytest.raises(direct.DirectDeploymentError, match="count changed"):
        direct._recover_filter(*args, lambda: False)
    with pytest.raises(InterruptedError):
        direct._recover_filter(*args, lambda: True)


def test_filter_recovery_accepts_return_to_confirmed_roster_after_overlapping_rings(runtime):
    from gametool.features.campaign.deployment import direct

    water = cv2.imread("tests/fixtures/campaign_64-20_water_selected.png")
    overlap = water.copy()
    cv2.circle(overlap, (240, 835), 26, (255, 255, 255), 3)
    assert direct._selected_elements(overlap) == (120, 240)
    result = direct._recover_filter(
        SimpleNamespace(latest=lambda: Frame(water, 0, 3)),
        SimpleNamespace(tap=lambda _: pytest.fail("unexpected tap")),
        Frame(overlap, 0, 2), 120, 13, runtime.count, lambda: False, Frame(water, 0, 1),
    )
    assert result.image is water


@pytest.mark.parametrize("late_success", [True, False])
def test_short_retry_requires_consecutive_fresh_frames(monkeypatch, late_success):
    from gametool.features.campaign.deployment import direct

    image = cv2.imread("tests/fixtures/campaign_64-20_lightning_selected.png")
    clock = [10.0]
    frames = iter((10.1, 10.61, 10.62, 10.62, 10.64, 10.65, 10.66))
    timing = DragTiming()
    timing.select("wgc")

    def latest():
        clock[0] = next(frames)
        return Frame(image, clock[0], 1)

    monkeypatch.setattr(direct.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(direct.time, "sleep", lambda _: None)
    current, accepted, stable_miss = direct._wait_for_drag_count(
        SimpleNamespace(latest=latest, last_backend="wgc"),
        SimpleNamespace(read=lambda _: int(late_success and clock[0] >= 10.66)),
        0, Frame(image, 9.9, 0), Point(55, 645), 360, timing, lambda: False,
    )
    assert current.timestamp == 10.66
    assert accepted is late_success
    assert stable_miss is not late_success


def test_drag_refresh_keeps_verified_water_portrait_through_small_effects(monkeypatch):
    from gametool.features.campaign.deployment import direct

    image = cv2.imread("tests/fixtures/campaign_64-20_water_selected.png")
    point = Point(55, 645)
    before = Frame(image, 9.65, 1)
    monkeypatch.setattr(direct.time, "monotonic", lambda: 10.0)
    assert direct._drag_refresh_issue(before, None, point) == "missing_frame"
    assert direct._drag_refresh_issue(before, Frame(image, 9.8, 2), point) == "refresh_too_old"
    for index in range(13):
        animated = image.copy()
        animated[640:644, 44 + index : 48 + index] = 255
        animated[684:690, 24:84] = 255
        assert not direct._same_card(image, animated, point)
        assert direct._drag_refresh_issue(before, Frame(animated, 10, 2), point) is None
    replaced = image.copy()
    replaced[617:673, 27:83] = image[617:673, 116:172]
    assert direct._drag_refresh_issue(before, Frame(replaced, 10, 2), point) == "portrait_changed"
    moved = np.roll(image, 30, axis=1)
    assert direct._drag_refresh_issue(before, Frame(moved, 10, 2), point) == "card_moved"


def test_confirmed_miss_uses_short_retry_then_keeps_successful_pacing():
    timing = DragTiming()
    timing.select("wgc")
    assert timing.miss_check_s == pytest.approx(0.6)
    timing.feedback(True, 0.4)
    assert timing.miss_check_s == pytest.approx(1.2)
    timing.feedback(False, 1.25, missed=True, stable_miss=True)
    assert (timing.duration_ms, timing.hold_ms) == (150, 200)
    timing.feedback(False, 0.1)
    for _ in range(2):
        timing.feedback(True, 0.12)
    assert (timing.duration_ms, timing.hold_ms) == (150, 160)
    timing.feedback(False, 0.7, missed=True, stable_miss=True)
    timing.feedback(False, 0.7, missed=True, stable_miss=True)
    assert (timing.duration_ms, timing.hold_ms) == (900, 200)


def test_index_reuses_catalog_and_falls_back_on_weak_evidence(runtime, monkeypatch):
    image = cv2.imread("tests/campaign_captures/roster_31_66_rockwu.png")
    point = Point(144, 645)
    board = runtime.board
    assert _identify_roster_card(image, point, board, "rock").name == "Bastogard"
    index = board.portraits.indices["rock", "catalog"]
    assert index and index is board.portraits._index("rock", "catalog")
    assert all(ref.element == "rock" for ref, _ in index.entries)
    monkeypatch.setattr(index, "resolve", lambda *_: None)
    assert _identify_roster_card(image, point, board, "rock").family == "Gopher"


def test_native_strip_is_bound_to_correct_frame(runtime):
    frame = cv2.imread("tests/fixtures/campaign_roster_pandaroot.png")
    native = cv2.resize(frame, (1080, 1920))
    normalizer = FrameNormalizer()
    normalized, viewport = normalizer.normalize_with_viewport(native)
    assert normalizer.roster_strip(native, viewport) is None
    normalizer.retain_roster = True
    strip = normalizer.roster_strip(native, viewport)
    portraits = runtime.board.portraits
    portraits.native = normalized, strip
    try:
        assert np.array_equal(
            portraits.crop(normalized, Point(98, 645)), native[1198:1316, 120:270]
        )
        assert portraits.crop(normalized.copy(), Point(98, 645)).shape[:2] == (59, 75)
    finally:
        portraits.native = None


def test_limited_variants_and_conflicts_survive_restart(tmp_path, runtime):
    rng = np.random.default_rng(1)
    point = Point(60, 60)
    images = [rng.integers(0, 255, (120, 120, 3), dtype=np.uint8) for _ in range(4)]

    def load(build="4499"):
        return CampaignCardCache(tmp_path, "one", Path("assets"), build)

    cache = load()
    for image in images:
        cache.remember_available(image, point, runtime.catalog.find_name("Pandaroot")[0])
    restored = load()
    assert len(list(restored.directory.glob("*.png"))) == 3
    assert not restored.match(images[0], point, "available", "grass")
    assert all(
        restored.match(img, point, "available", "grass") == ("pandaroo", 2) for img in images[1:]
    )
    assert not load("4500").match(images[-1], point, "available", "grass")
    restored.remember_available(images[-1], point, runtime.catalog.find_name("Cluckeroo")[0])
    assert not load().match(images[-1], point, "available", "grass")
    (restored.directory / "index.json").write_text("[")
    assert not load().samples


def test_wgc_keeps_pickup_time_and_adb_only_speeds_up_after_verified_drags():
    timing = DragTiming()
    timing.select("wgc")
    for _ in range(15):
        assert timing.duration_ms == 150
        assert timing.hold_ms == 160
        timing.feedback(True, 0.2)
    assert timing.hold_ms == 160
    timing.feedback(False, 0.1)
    assert timing.duration_ms == 150
    assert timing.hold_ms == 160
    for _ in range(8):
        timing.feedback(True, 0.2)
    assert timing.hold_ms == 160
    timing.feedback(False, 0.1, missed=True)
    assert timing.duration_ms == 900
    assert timing.hold_ms == 200
    for _ in range(12):
        timing.feedback(True, 0.2)
    assert timing.duration_ms == 150
    assert timing.hold_ms == 160
    timing.select("adb")
    assert timing.duration_ms == 900
    for _ in range(12):
        timing.feedback(True, 0.2)
    assert timing.duration_ms == 600
    timing.feedback(True, 0.7)
    assert timing.duration_ms == 900
    timing.feedback(True, 0.2)
    timing.feedback(False, 0.1)
    assert timing.duration_ms == 900


def test_drop_offsets_require_distinct_cells_and_stay_with_their_layout():
    from gametool.features.campaign.deployment.direct import DropOffsets
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid

    grid = CampaignBoardGrid(False, True)
    offsets = DropOffsets()
    offsets.confirm(grid, (1, 1), 1)
    offsets.confirm(grid, (1, 1), 1)
    assert offsets.order(grid) == (0, 1, 2)
    offsets.confirm(grid, (1, 2), 1)
    assert offsets.order(grid) == (1, 0, 2)
    assert offsets.order(CampaignBoardGrid(True)) == (0, 1, 2)
    offsets.missed(grid, 1)
    assert offsets.order(grid) == (0, 1, 2)


def test_fast_drag_miss_uses_safe_retry_and_paced_movement():
    timing = DragTiming()
    timing.select("wgc")
    timing.feedback(False, 1.8, missed=True)
    assert (timing.duration_ms, timing.hold_ms) == (900, 200)
    timing.feedback(False, 0.1)
    assert (timing.duration_ms, timing.hold_ms) == (150, 160)
    timing.select("adb")
    timing.select("wgc")
    assert (timing.duration_ms, timing.hold_ms) == (150, 160)


def test_stage_64_20_does_not_repeat_missed_timing_every_third_card():
    timing = DragTiming()
    timing.select("wgc")
    assert (timing.hold_ms, timing.duration_ms) == (160, 150)
    for hold in (160, 180, 200, 200):
        timing.feedback(False, 1.8, missed=True)
        assert (timing.hold_ms, timing.duration_ms) == (200, 900)
        timing.feedback(False, 0.2)  # Successful retry, excluded from first-attempt streak.
        for _ in range(2):
            assert (timing.hold_ms, timing.duration_ms) == (hold, 150)
            timing.feedback(True, 0.1)
        assert (timing.hold_ms, timing.duration_ms) == (hold, 150)
    assert DragTiming(backend="wgc").hold_ms == 160


@pytest.mark.parametrize("bad", ["stale", "blank"])
def test_capture_rejects_bad_wgc_and_recovers_without_stale_drag(bad):
    image = cv2.imread("tests/fixtures/campaign_roster_pandaroot.png")
    fallback = SimpleNamespace(
        start=lambda: None, stop=lambda: None, latest=lambda: Frame(image, time.monotonic(), 2)
    )
    source = WgcSource(Viewport(1, "", 0, 0, 540, 960), fallback=fallback)
    source.running = True
    capture = CampaignCapture(source)
    source.pending = (
        (image, time.monotonic() - 2)
        if bad == "stale"
        else (np.zeros_like(image), time.monotonic())
    )
    first = capture.latest()
    assert first and capture.last_backend == "adb" and source.last_capture_reason == f"wgc_{bad}"
    source.pending = image, time.monotonic()
    second = capture.latest()
    assert second and capture.last_backend == "wgc"
    assert _fresh(second, first) and not _fresh(first, second)
    assert not _fresh(second, second) and not _fresh(None, first)


def test_hint_is_ephemeral_pid_scoped_and_does_not_log_payload(tmp_path):
    data = (
        b'522\n100.005 522 1 I [igame]: [ed.ViewManager] push view: "ed.StageBattlePrepareView" private\n'
        b'100.075 522 1 I [igame]: [ed.ViewManager] pop view: "ed.WorldMapView"\n522\n100.120\n'
    )
    hints = TransitionHints(SimpleNamespace(_run=lambda *args, **kwargs: data))
    assert hints.parse(data.replace(b"100.120", b"103.100")) is None
    assert hints.parse(data.replace(b"522 1", b"521 1")) is None
    assert hints.parse(data.replace(b"522\n100.120", b"523\n100.120")) is None
    metrics = CampaignMetrics(tmp_path, limit=500)
    token = active_metrics.set(metrics)
    try:
        assert hints.poll()
        assert hints.parse(data) is None
        assert not metrics.path.exists()
        assert metrics.finish()
        assert b"private" not in metrics.path.read_bytes()
        previous = metrics.path.read_bytes()
        metrics = CampaignMetrics(tmp_path, limit=500)
        for _ in range(20):
            metrics.record("drag", attempt=1)
        assert metrics.path.read_bytes() == previous
        assert metrics.finish() and metrics.finish()
        assert len(list(tmp_path.glob("*.jsonl"))) == 2
        assert metrics.path.with_suffix(".1.jsonl").read_bytes() == previous
        assert b"truncated" in metrics.path.read_bytes()
        for path in tmp_path.glob("*.jsonl"):
            assert path.stat().st_size <= 500
            assert len({json.loads(row)["run"] for row in path.read_text().splitlines()}) == 1
    finally:
        active_metrics.reset(token)


def test_stage_changes_during_lookup_prevent_deployment(tmp_path, monkeypatch, runtime):
    from gametool.desktop.session import DesktopControl
    from gametool.features.campaign import runner

    control = DesktopControl()
    image = cv2.imread("tests/fixtures/campaign_roster_pandaroot.png")
    stages = iter(((35, 35), (35, 36)))

    def read(_image):
        stage = next(stages)
        if stage == (35, 36):
            control.stop_event.set()
        return stage

    source = SimpleNamespace(
        start=lambda: None,
        stop=lambda: None,
        raw_width=1080,
        raw_height=1920,
        last_backend="adb",
        latest=lambda: Frame(image, time.monotonic(), 1),
    )
    monkeypatch.setattr(
        runner, "AdbClient", lambda *_: SimpleNamespace(display_density=lambda: 480)
    )
    monkeypatch.setattr(runner, "AdbFrameSource", lambda _: source)
    monkeypatch.setattr(runner, "AdbInput", lambda *_: object())
    monkeypatch.setattr(
        runner, "deploy_formation_direct", lambda *_args, **_kwargs: pytest.fail("Stale stage")
    )
    monkeypatch.setattr(runtime.stage, "read", read)
    monkeypatch.setattr(runtime, "formation", lambda _: runner_lookup)
    from gametool.features.campaign.formations import FormationLookup

    runner_lookup = FormationLookup(runtime.bundled.get(35, 35), "bundled", ())
    events = []
    runner.run_campaign(
        control,
        events.append,
        cache=SimpleNamespace(get=lambda: runtime),
        device=(tmp_path / "adb", "one", "AVD"),
        output=tmp_path,
        retry_after_error=False,
    )
    assert "stage_changed" in (tmp_path / "performance.jsonl").read_text()
    assert not any(e["event"] == "error" for e in events)


def test_native_crop_only_runs_after_weak_normalized_match(monkeypatch, runtime):
    index = runtime.board.portraits
    image = np.zeros((960, 540, 3), np.uint8)
    monkeypatch.setattr(index, "native", (image, np.zeros((500, 1080, 3), np.uint8)))
    widths = []
    card = runtime.catalog.find_name("Pandaroot")[0]

    def identify(crop, element):
        widths.append(crop.shape[1])
        return card if crop.shape[1] > 75 else None

    monkeypatch.setattr(index, "match", identify)
    assert index.identify(image, Point(276, 645), "grass") == card
    assert widths == [75, 150]
    assert index.identify(image.copy(), Point(276, 645), "grass") is None
    assert widths == [75, 150, 75]


def test_monitor_slow_disk_never_runs_on_gui_thread(tmp_path, monkeypatch):
    import threading
    from queue import Queue

    from gametool.features.campaign import runner
    from gametool.ui import session

    caller = threading.current_thread()
    messages = Queue()
    window = SimpleNamespace(active_module="campaign", messages=messages)
    stop = threading.Event()
    writing = threading.Event()
    release = threading.Event()
    writers = []
    real_open = Path.open

    def slow_open(path, *args, **kwargs):
        if path.parent == tmp_path and path.suffix == ".tmp":
            writers.append(threading.current_thread())
            writing.set()
            if not release.wait(5):
                raise OSError("GUI did not regain control")
        return real_open(path, *args, **kwargs)

    def preflight_error(*_args):
        raise runner.DisplayConfigurationError("test")

    monkeypatch.setattr(Path, "open", slow_open)
    monkeypatch.setattr(session, "discover_ldplayer", lambda: (tmp_path / "adb", "test", "test"))
    monkeypatch.setattr(
        session,
        "AdbClient",
        lambda *_: SimpleNamespace(
            framebuffer_size=lambda: (1080, 1920), display_density=lambda: 480
        ),
    )
    monkeypatch.setattr(session, "track_module_started", lambda *args, **kwargs: None)
    monkeypatch.setattr(runner, "AdbClient", preflight_error)

    def target():
        runner.run_campaign(
            SimpleNamespace(stop_event=stop),
            messages.put,
            device=(tmp_path / "adb", "test", "test"),
            output=tmp_path,
        )

    session.start_checked_worker(window, target, "CampaignWorker", stop)
    try:
        assert writing.wait(3)
        assert writers == [window.worker] and window.worker is not caller
        assert window.worker.is_alive()
        assert not (tmp_path / "performance.jsonl").exists()
        assert all(event["event"] != "worker_done" for event in messages.queue)
    finally:
        release.set()
        window.worker.join(3)
    assert not window.worker.is_alive()
    assert (tmp_path / "performance.jsonl").is_file()
    assert list(messages.queue)[-1]["event"] == "worker_done"



class CampaignReplayClock:
    def __init__(self):
        self.now = time.monotonic()

    def monotonic(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds

    perf_counter = staticmethod(time.perf_counter)


@pytest.mark.parametrize(
    ("relative_path", "event_name", "still_visible"),
    [
        ("fixtures/campaign_47-10_victory.png", "campaign_continue", False),
        ("fixtures/campaign_47-10_victory.png", "campaign_continue", True),
        ("campaign_captures/chapter_31_70_boss_button.png", "campaign_boss_entry", False),
        ("campaign_captures/chapter_36_map_with_battle_and_close.png",
         "campaign_chapter_battle_entry", False),
    ],
)
def test_campaign_recognizes_screen_from_adb_recheck(
    tmp_path, monkeypatch, runtime, relative_path, event_name, still_visible,
):
    from gametool.desktop.session import DesktopControl
    from gametool.features.campaign import capture, runner

    initial = cv2.imread(f"tests/{relative_path}")
    deployment = cv2.imread("tests/fixtures/campaign_47-11_deployment.png")
    assert initial is not None and deployment is not None
    clock = CampaignReplayClock()
    control = DesktopControl()
    monkeypatch.setattr(control.stop_event, "wait", clock.wait)
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(capture, "time", clock)
    inputs, events, ready_stages = [], [], []

    class Fallback:
        running = False
        last_backend = "adb"

        def __init__(self, _adb):
            pass

        def start(self):
            self.running = True

        def stop(self):
            self.running = False

        def latest(self):
            return Frame(initial if still_visible else deployment, clock.monotonic(), 1)

    class Primary:
        raw_width, raw_height = 540, 960
        last_backend = "adb"
        last_capture_reason = "window_mismatch"
        window_valid = False

        def __init__(self, *_args, **_kwargs):
            self.index = 0
            self.normalizer = FrameNormalizer()

        def start(self):
            pass

        def stop(self):
            pass

        def latest(self):
            self.index += 1
            clock.wait(2.1)
            screen = initial if self.index <= 2 else deployment
            if self.index == 3 and not still_visible:
                assert events[-1]["event"] == "campaign_formation", (
                    "The runner discarded the deployment screen returned by ADB"
                )
            return Frame(screen, clock.monotonic() - 0.1, self.index)

    def deploy(frame, *_args, **_kwargs):
        ready_stages.append(runtime.stage.read(frame.image))
        raise InterruptedError

    monkeypatch.setattr(runner, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        runner, "AdbClient", lambda *_: SimpleNamespace(display_density=lambda: 240)
    )
    monkeypatch.setattr(runner, "checked_framebuffer", lambda *_: (540, 960))
    monkeypatch.setattr(
        runner, "discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer")
    )
    monkeypatch.setattr(runner, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=1)])
    monkeypatch.setattr(runner, "locate_viewport", lambda **_: None)
    monkeypatch.setattr(runner, "PostMessageInput", lambda *_, **__: object())
    monkeypatch.setattr(runner, "AdbFrameSource", Fallback)
    monkeypatch.setattr(runner, "AdbInput", lambda *_: SimpleNamespace(tap=inputs.append))
    monkeypatch.setattr(runner, "WgcSource", Primary)
    monkeypatch.setattr(runner, "deploy_formation_direct", deploy)
    runner.run_campaign(
        control, events.append, cache=SimpleNamespace(get=lambda: runtime), output=tmp_path
    )
    attempts = [event for event in events if event["event"] == event_name]
    assert [event["input"] for event in attempts] == ["adb"] * (2 if still_visible else 1)
    assert len(inputs) == len(attempts)
    assert ready_stages == [(47, 11)]
    assert not any(event["event"] in ("error", "campaign_worker_retry") for event in events)
    if event_name == "campaign_continue":
        assert any(event["event"] == "campaign_continue_confirmed" for event in events)


@pytest.mark.parametrize(("lost", "use_window"), [(False, False), (True, False), (False, True)])
def test_slow_adb_pinball_observations_do_not_end_or_send_input(
    tmp_path, monkeypatch, runtime, lost, use_window,
):
    from gametool.desktop.session import DesktopControl
    from gametool.features.campaign import capture, runner

    image = cv2.imread("tests/fixtures/campaign_47-11_pinball.png")
    assert image is not None
    clock = CampaignReplayClock()
    control = DesktopControl()
    monkeypatch.setattr(control.stop_event, "wait", clock.wait)
    monkeypatch.setattr(runner, "time", clock)
    monkeypatch.setattr(capture, "time", clock)
    starts, events = [], []

    class Source:
        raw_width, raw_height = 540, 960
        last_backend = "adb"
        last_capture_reason = "window_mismatch"

        def __init__(self, *args, **kwargs):
            self.index = 0
            self.viewport = None

        def start(self):
            starts.append(clock.monotonic())

        def stop(self):
            pass

        def latest(self):
            self.index += 1
            if lost and self.index > 6:
                clock.wait(2.282)
                return None
            started = clock.monotonic()
            delays = (1.219, 1.859, 2.766, 2.282)
            duration = delays[min(self.index, len(delays)) - 1]
            clock.wait(duration)
            if self.index == 12:
                control.stop_event.set()
            return Frame(image, started, self.index)

    monkeypatch.setattr(
        runner, "AdbClient", lambda *_: SimpleNamespace(display_density=lambda: 240)
    )
    monkeypatch.setattr(runner, "AdbFrameSource", Source)
    monkeypatch.setattr(
        runner, "AdbInput", lambda *_: SimpleNamespace(tap=lambda _: pytest.fail("Unsafe input"))
    )
    device = (tmp_path / "adb", "one", "LDPlayer")
    viewport_requests = []
    window_input = SimpleNamespace(tap=lambda _: pytest.fail("Unsafe window input"))
    if use_window:
        def locate(*, root_hwnd):
            viewport_requests.append(root_hwnd)
            if len(viewport_requests) == 1:
                return Viewport(5, "", 0, 0, 540, 960)
            return Viewport(5, "", 0, 0, 720, 1280)

        monkeypatch.setattr(runner, "sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(runner, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=11)])
        monkeypatch.setattr(runner, "locate_viewport", locate)
        monkeypatch.setattr(runner, "PostMessageInput", lambda *_, **__: window_input)
        monkeypatch.setattr(runner, "WgcSource", Source)
        monkeypatch.setattr(runner, "checked_framebuffer", lambda *_: (540, 960))
        monkeypatch.setattr(runner, "discover_ldplayer", lambda: device)
    runner.run_campaign(
        control, events.append, cache=SimpleNamespace(get=lambda: runtime), return_to_pinball=True,
        device=None if use_window else device, output=tmp_path,
    )
    assert len(starts) == 3
    if use_window:
        assert viewport_requests == [11, 11, 11]
        assert (window_input.viewport.w, window_input.viewport.h) == (720, 1280)
    assert not any(event["event"] == "campaign_worker_retry" for event in events)
    assert [event["reason"] for event in events if event["event"] == "error"] == (
        ["Không nhận được khung hình mới từ LDPlayer"] if lost else []
    )
    rows = [json.loads(line) for line in (tmp_path / "performance.jsonl").read_text().splitlines()]
    slow = [row for row in rows if row["phase"] == "capture" and row.get("age_ms") == 2282.0]
    assert slow and all(row["rejected"] is None and not row["input_ready"] for row in slow)
    assert any(row["phase"] == "capture_observation" and row["pinball_tv"] for row in rows)
