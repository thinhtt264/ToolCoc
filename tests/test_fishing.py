import json
import time
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import cv2
import pytest
from gametool.config import compile_flow, load_flow
from gametool.core import Frame
from gametool.desktop.adapters import AdbFrameSource, AdbInput
from gametool.desktop.session import (
    DesktopControl,
    DesktopSettings,
    save_settings,
    wait_for_start,
)
from gametool.desktop.windows import Viewport, WindowOrAdbInput
from gametool.features.artifact_adventure.engine import ClickGate, GatedInput, RealClock
from gametool.ui.app import GameToolWindow
from gametool.vision.templates import FrameNormalizer


@pytest.mark.parametrize(
    ("size", "density"),
    [((1080, 1920), 480), ((900, 1600), 400), ((720, 1280), 320), ((540, 960), 240)],
)
@pytest.mark.parametrize("changed_rod", [False, True])
def test_fishing_start_clicks_both_buttons_when_rod_changes(
    tmp_path: Path, monkeypatch, changed_rod: bool, size, density
):
    image = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_home.jpg"))
    assert image is not None
    if changed_rod:
        cv2.circle(image, (288, 1087), 45, (20, 120, 225), -1)
    ldplayer_frame = cv2.resize(image[180:1204], size)
    home_screenshot = cv2.imencode(".png", ldplayer_frame)[1].tobytes()
    bite = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_bite.jpg"))
    assert bite is not None
    bite_screenshot = cv2.imencode(".png", cv2.resize(bite[180:1204], size))[1].tobytes()
    adbs = []

    class FakeAdb:
        def __init__(self, path, serial):
            self.taps = []
            self.captures = 0
            adbs.append(self)

        def display_density(self):
            return density

        def device_state(self):
            return "device"

        def screencap(self):
            self.captures += 1
            if self.captures > 50:
                raise AssertionError("Fishing step 2 was not found")
            if self.taps:
                time.sleep(0.1)
                return bite_screenshot
            return home_screenshot

        def tap(self, x, y):
            self.taps.append((x, y))
            if len(self.taps) == 2:
                window.fishing_control.stop_event.set()

    monkeypatch.setattr(
        "gametool.features.fishing.session.discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer")
    )
    monkeypatch.setattr("gametool.features.fishing.session.AdbClient", FakeAdb)
    monkeypatch.setattr("gametool.features.fishing.session.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.features.fishing.session.sys", SimpleNamespace(platform="darwin"))
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.fishing_control = DesktopControl()

    window.run_fishing_worker()

    assert len(adbs[0].taps) == 2, list(window.messages.queue)
    for x, y in adbs[0].taps:
        assert 450 <= x * 1080 / size[0] <= 630
        assert 1550 <= y * 1920 / size[1] <= 1850
    assert any(event.get("event") == "stopped" for event in window.messages.queue)
    assert (tmp_path / "fishing/output/events.jsonl").exists()


def test_fishing_worker_uses_adb_when_windows_capture_loses_viewport(
    tmp_path: Path, monkeypatch
):
    class FakeAdb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 320

        def framebuffer_size(self):
            return 720, 1280

    class FakeSource:
        def __init__(self, viewport, locator, fallback=None):
            self.viewport = viewport
            self.locator = locator
            self.fallback = fallback
            self.starts = 0
            self.stops = 0

        def start(self):
            self.starts += 1

        def stop(self):
            self.stops += 1

    class FakeInput:
        def __init__(self, viewport, delay_s):
            self.viewport = viewport
            self.delay_s = delay_s

    viewport = Viewport(2, "", 103, 35, 336, 594)
    observed = {}

    def fake_run_session(source, make_runner, control, emit, output, density, **kwargs):
        runner = make_runner()
        observed["source"] = source
        observed["input"] = runner.input.inner.inner
        observed["framebuffer_size"] = kwargs.get("framebuffer_size")
        observed["manage_source"] = kwargs.get("manage_source")
        observed["runs"] = observed.get("runs", 0) + 1
        observed.setdefault("gates", []).append(runner.input.gate)
        if observed["runs"] == 1:
            runner.input.gate.commit()
            emit({"event": "session_end", "reason": "timing_complete"})
        else:
            emit({"event": "session_end", "reason": "returned_to_home"})
        return "finished"

    def fake_wait_for_start(source, make_runner, control, **kwargs):
        observed["wait_manage_source"] = kwargs.get("manage_source")
        observed["waits"] = observed.get("waits", 0) + 1
        observed.setdefault("gates", []).append(make_runner().input.gate)
        return True

    def fake_repeated(run_once, wait_until_ready, control, emit, *, max_consecutive_failures):
        assert max_consecutive_failures == 2
        assert run_once() == "finished"
        assert wait_until_ready()
        assert run_once() == "finished"
        assert wait_until_ready()
        assert run_once() == "finished"

    monkeypatch.setattr("gametool.features.fishing.session.sys.platform", "win32")
    monkeypatch.setattr(
        "gametool.features.fishing.session.discover_ldplayer", lambda: (tmp_path / "adb", "one", "clone 22kg team")
    )
    monkeypatch.setattr("gametool.features.fishing.session.AdbClient", FakeAdb)
    monkeypatch.setattr(
        "gametool.features.fishing.session.find_ldplayer_windows",
        lambda: [SimpleNamespace(hwnd=42, title="clone 22kg team")],
    )
    def locate_viewport(*, root_hwnd):
        observed["root_hwnd"] = root_hwnd
        return viewport

    monkeypatch.setattr("gametool.features.fishing.session.locate_viewport", locate_viewport)
    monkeypatch.setattr("gametool.features.fishing.session.WgcSource", FakeSource, raising=False)
    monkeypatch.setattr("gametool.features.fishing.session.PostMessageInput", FakeInput)
    monkeypatch.setattr("gametool.features.fishing.session.run_session", fake_run_session)
    monkeypatch.setattr("gametool.features.fishing.session.wait_for_start", fake_wait_for_start)
    monkeypatch.setattr("gametool.features.fishing.session.run_repeated_sessions", fake_repeated)
    monkeypatch.setattr("gametool.features.fishing.session.data_root", lambda: tmp_path)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.fishing_control = DesktopControl()

    window.run_fishing_worker()

    assert isinstance(observed["source"], FakeSource), list(window.messages.queue)
    assert isinstance(observed["source"].fallback, AdbFrameSource)
    assert isinstance(observed["input"], WindowOrAdbInput)
    assert isinstance(observed["input"].window_input, FakeInput)
    assert isinstance(observed["input"].adb_input, AdbInput)
    assert observed["input"].source is observed["source"]
    assert observed["input"].adb_input.source is observed["source"].fallback
    assert observed["source"].viewport == viewport
    assert observed["input"].window_input.delay_s <= 0.02
    assert observed["framebuffer_size"] == (720, 1280)
    assert observed["manage_source"] is False
    assert observed["wait_manage_source"] is False
    assert observed["runs"] == 3
    assert observed["waits"] == 1
    assert all(gate is observed["gates"][0] for gate in observed["gates"])
    assert observed["gates"][0].ready()
    assert observed["root_hwnd"] == 42
    assert (observed["source"].starts, observed["source"].stops) == (1, 1)


@pytest.mark.parametrize("popup", ["reward", "result"])
def test_fishing_wait_for_start_closes_leftover_popup(tmp_path: Path, popup: str):
    root = Path(__file__).resolve().parents[1]
    assets = root / "assets"
    popup_path = "fishing_reward.png" if popup == "reward" else "fishing_result_avd.png"
    popup_image = cv2.imread(str(root / "tests/fixtures" / popup_path))
    home_image = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    assert popup_image is not None and home_image is not None
    clicks = []
    emitted = []

    class Input:
        def tap(self, point):
            clicks.append(point)

        def swipe(self, start, end, duration_ms):
            raise AssertionError("unexpected swipe")

    class Source:
        raw_width = 540
        raw_height = 960

        def __init__(self):
            self.index = 0

        def start(self):
            pass

        def latest(self):
            self.index += 1
            if self.index > 4:
                raise AssertionError("popup was not closed")
            image = popup_image if not clicks else home_image
            return Frame(image, time.monotonic(), self.index)

        def stop(self):
            pass

    flow = load_flow(root / "config/fishing.yaml", assets)

    clock = SimpleNamespace(now=lambda: 0.0)
    gate = ClickGate(clock, 0, (0, 0))
    runner = compile_flow(flow, assets, GatedInput(Input(), gate), clock)

    ready = wait_for_start(
        Source(),
        runner.new_round,
        DesktopControl(),
        verify_resolution=False,
        output=tmp_path,
        emit=emitted.append,
    )

    assert ready
    assert len(clicks) == 1
    assert any(event.get("screen") == popup for event in emitted)
    assert gate.wait_time() == pytest.approx(0.25)


def test_fishing_terminal_forever_restarts_after_reward(tmp_path: Path, monkeypatch):
    from gametool.cli import main

    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    reward = cv2.imread(str(root / "tests/fixtures/fishing_reward.png"))
    assert home is not None and reward is not None
    taps = []

    class FakeClock:
        value = 0

        def now(self):
            self.value += 2
            return float(self.value)

    class FakeAdb:
        def __init__(self, executable, serial):
            pass

        def display_density(self):
            return 480

        def tap(self, x, y):
            taps.append((x, y))

        def zoom_out(self):
            pass

    class FakeSource:
        def __init__(self, adb):
            self.index = 0
            self.raw_width = 1080
            self.raw_height = 1920

        def start(self):
            pass

        def stop(self):
            pass

        def latest(self):
            self.index += 1
            images = (home, reward, home, home, reward, home)
            return Frame(images[self.index - 1], float(self.index), self.index)

    class FakeInput:
        def tap(self, point):
            taps.append((point.x, point.y))

    monkeypatch.setattr("gametool.cli.AdbClient", FakeAdb)
    monkeypatch.setattr("gametool.cli.AdbFrameSource", FakeSource)
    monkeypatch.setattr("gametool.cli.AdbInput", lambda adb, source, zoom_out: FakeInput())
    monkeypatch.setattr("gametool.cli.RealClock", FakeClock)

    result = main(
        [
            "run",
            "--config",
            str(root / "config/fishing.yaml"),
            "--assets",
            str(root / "assets"),
            "--output",
            str(tmp_path),
            "--forever",
            "--max-frames",
            "6",
        ]
    )

    assert result == 0
    assert len(taps) == 4


@pytest.mark.usefixtures("collect_tk_cycles")
def test_fishing_tab_has_start_and_stop(tmp_path: Path, monkeypatch):
    import tkinter as tk

    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    save_settings(tmp_path / "fishing/settings.json", DesktopSettings(session_interval_ms=150))
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        assert [window.notebook.tab(tab, "text") for tab in window.notebook.tabs()] == [
            "Phiêu Lưu Cổ Vật",
            "Câu Cá",
            "Chiến dịch",
            "Săn vàng",
            "Treasure Hunt",
        ]
        assert window.fishing_start_button.cget("text") == "Start"
        assert window.fishing_stop_button.instate(["disabled"])
        assert window.fishing_counts_var.get() == "Thành công: 0 · Thất bại: 0"
        assert not hasattr(window, "fishing_run_count_var")
        assert not hasattr(window, "fishing_forever_var")
        assert window.fishing_control.run_forever
        assert not hasattr(window, "fishing_interval_var")
        assert window.fishing_control.settings().session_interval_ms == 0
        window.run_fishing_worker = lambda: None
        window.fishing_start_button.invoke()
        assert window.active_module == "fishing"
        assert window.fishing_control.settings().session_interval_ms == 0
        assert window.fishing_control.run_forever
        assert window.fishing_stop_button.instate(["!disabled"])
        window.fishing_stop_button.invoke()
        assert window.fishing_control.stop_event.is_set()
    finally:
        root.destroy()


@pytest.mark.parametrize("result_screen", ["reward", "result"])
@pytest.mark.usefixtures("collect_tk_cycles")
def test_fishing_gui_counts_catches_and_completed_failures_once(
    tmp_path: Path, monkeypatch, result_screen: str
):
    import tkinter as tk

    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        window.active_module = "fishing"
        for event in (
            {"event": "click", "screen": "init", "score": 1.0},
            {
                "event": "click",
                "screen": "timing",
                "score": 1.0,
                "marker": [1, 2],
                "yellow": [1, 2],
            },
            {"event": "click", "screen": result_screen, "score": 1.0},
            {"event": "click", "screen": result_screen, "score": 1.0},
            {"event": "session_end", "reason": "returned_to_home"},
        ):
            window.messages.put(event)
        window.poll()

        assert window.fishing_counts_var.get() == "Thành công: 1 · Thất bại: 0"

        for event in (
            {"event": "click", "screen": "init", "score": 1.0},
            {
                "event": "click",
                "screen": "timing",
                "score": 1.0,
                "marker": [1, 2],
                "yellow": [1, 2],
            },
            {"event": "session_end", "reason": "timing_complete"},
            {"event": "session_end", "reason": "timing_complete"},
        ):
            window.messages.put(event)
        window.poll()

        assert window.fishing_counts_var.get() == "Thành công: 1 · Thất bại: 1"

        window.messages.put({"event": "pause", "reason": "capture failed", "frame": "frame.png"})
        window.poll()
        assert window.fishing_counts_var.get() == "Thành công: 1 · Thất bại: 1"
        window.messages.put(
            {"event": "session_failed", "reason": "capture failed", "consecutive_failures": 1}
        )
        window.poll()
        assert window.fishing_counts_var.get() == "Thành công: 1 · Thất bại: 2"
    finally:
        root.destroy()


def test_fishing_clicks_new_states_immediately_except_first_cast_after_popup():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    clock = SimpleNamespace(now=lambda: 0.0)
    gate = ClickGate(
        clock,
        flow.safety.min_click_interval_ms / 1000,
        (flow.safety.click_jitter_ms[0] / 1000, flow.safety.click_jitter_ms[1] / 1000),
    )
    taps = []
    controller = GatedInput(SimpleNamespace(tap=taps.append), gate)
    runner = compile_flow(flow, root / "assets", controller, clock)
    for index, (fixture, count) in enumerate(
        [
            ("fishing_avd_home.png", 1),
            ("fishing_avd_home.png", 1),
            ("fishing_waiting_avd.png", 1),
            ("fishing_bite.jpg", 2),
            ("fishing_bite.jpg", 2),
            ("fishing_result_avd.png", 3),
            ("fishing_result_avd.png", 3),
            ("fishing_reward.png", 4),
            ("fishing_reward.png", 4),
            ("fishing_avd_home.png", 4),
        ]
    ):
        image = FrameNormalizer().normalize(cv2.imread(str(root / "tests/fixtures" / fixture)))
        runner.process(Frame(image, 0, index))
        assert len(taps) == count, fixture
    assert runner.finished_reason == "returned_to_home"
    assert [event["screen"] for event in runner.events] == ["init", "bite", "result", "reward"]
    next_round = runner.new_round()
    assert next_round.screens is runner.screens
    assert next_round.predictor is not runner.predictor
    next_round.process(Frame(image, 0, 10))
    assert len(taps) == 4
    clock.now = lambda: 0.25
    next_round.process(Frame(image, 0.25, 11))
    assert len(taps) == 5


@pytest.mark.parametrize(
    ("fixture", "cast", "reel"),
    [
        ("fishing_avd_home.png", True, False),
        ("fishing_waiting_avd.png", False, False),
        ("fishing_bite.jpg", False, True),
        ("fishing_progress_avd.png", False, True),
        ("fishing_result_avd.png", False, False),
        ("fishing_reward.png", False, False),
    ],
)
def test_fishing_sprites_only_match_active_buttons(fixture, cast, reel):
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    clock = RealClock()
    runner = compile_flow(flow, root / "assets", GatedInput(None, ClickGate(clock)), clock)
    image = FrameNormalizer().normalize(cv2.imread(str(root / "tests/fixtures" / fixture)))
    frame = Frame(image, 0, 1)
    for name, expected in (("init", cast), ("bite", reel)):
        detector = runner.screens[name]["detectors"][0]
        assert (detector.detect(frame) is not None) == expected
        assert detector.explain(frame).found == expected


def test_fishing_flow_waits_for_bite_then_clicks_purple_button():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    waiting = cv2.imread(str(root / "tests/fixtures/fishing_waiting_avd.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    assert image is not None
    assert waiting is not None
    assert bite is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )

    runner.process(Frame(image, clock.now(), 1))

    assert len(taps) == 1
    assert not runner.finished
    assert 245 <= taps[0].x <= 295
    assert 755 <= taps[0].y <= 805

    clock.value = 6
    runner.process(Frame(image, clock.now(), 2))
    assert len(taps) == 2
    assert not runner.finished

    clock.value = 8
    runner.process(Frame(waiting, clock.now(), 3))
    assert len(taps) == 2
    assert not runner.finished

    clock.value = 10
    runner.process(Frame(FrameNormalizer().normalize(bite), clock.now(), 4))
    assert len(taps) == 3
    assert 245 <= taps[2].x <= 295
    assert 985 <= taps[2].y <= 1070
    assert not runner.finished

    clock.value = 12
    runner.process(Frame(image, clock.now(), 5))
    assert runner.finished_reason == "returned_to_home"
    assert len(taps) == 3


@pytest.mark.usefixtures("collect_tk_cycles")
def test_fishing_ignores_old_session_limits_and_only_saves_bait(tmp_path: Path, monkeypatch):
    import tkinter as tk

    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    path = tmp_path / "fishing/settings.json"
    save_settings(path, DesktopSettings(session_interval_ms=3000, run_count=3, bait_stop_at=5))
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        assert not hasattr(window, "fishing_multiplier_var")
        assert window.fishing_bait_limit_var.get() == "5"
        window.fishing_bait_limit_var.set("12")
        window.run_fishing_worker = lambda: None
        window.fishing_start_button.invoke()
        assert window.fishing_control.run_forever is True
        assert window.fishing_control.session_interval_ms == 0
        assert window.fishing_control.bait_stop_at == 12
        assert json.loads(path.read_text()) == {"bait_stop_at": 12}
        assert not (tmp_path / "settings.json").exists()
        for child in root.winfo_children():
            child.destroy()
        restored = GameToolWindow(root)
        assert restored.fishing_bait_limit_var.get() == "12"
        assert restored.fishing_control.run_forever
    finally:
        root.destroy()


def test_fishing_worker_repeats_without_progress_bar(tmp_path: Path, monkeypatch):
    home = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_bite.jpg"))
    assert home is not None
    assert bite is not None
    home_screenshot = cv2.imencode(".png", cv2.resize(home, (1080, 1920)))[1].tobytes()
    bite_screenshot = cv2.imencode(".png", cv2.resize(bite[180:1204], (1080, 1920)))[1].tobytes()
    adbs = []
    capture_lifecycle = {"starts": 0, "stops": 0}
    from gametool.desktop.adapters import AdbFrameSource

    original_start = AdbFrameSource.start
    original_stop = AdbFrameSource.stop

    def capture_start(source):
        capture_lifecycle["starts"] += 1
        original_start(source)

    def capture_stop(source):
        capture_lifecycle["stops"] += 1
        original_stop(source)

    monkeypatch.setattr(AdbFrameSource, "start", capture_start)
    monkeypatch.setattr(AdbFrameSource, "stop", capture_stop)

    class FakeAdb:
        def __init__(self, path, serial):
            self.taps = []
            self.captures = 0
            adbs.append(self)

        def display_density(self):
            return 480

        def device_state(self):
            return "device"

        def screencap(self):
            self.captures += 1
            if self.captures > 150:
                raise AssertionError("Fishing did not complete both sessions")
            if len(self.taps) % 2:
                time.sleep(0.05)
                return bite_screenshot
            return home_screenshot

        def tap(self, x, y):
            self.taps.append((x, y))

    monkeypatch.setattr(
        "gametool.features.fishing.session.discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer")
    )
    monkeypatch.setattr("gametool.features.fishing.session.AdbClient", FakeAdb)
    monkeypatch.setattr("gametool.features.fishing.session.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.features.fishing.session.sys", SimpleNamespace(platform="darwin"))
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.fishing_control = DesktopControl(session_interval_ms=0, run_count=2)

    window.run_fishing_worker()

    assert len(adbs[0].taps) == 4, list(window.messages.queue)
    progress = [event for event in window.messages.queue if event["event"] == "run_progress"]
    assert [(event["completed"], event["total"]) for event in progress] == [(1, 2), (2, 2)]
    assert capture_lifecycle == {"starts": 1, "stops": 1}
    assert not any(event["event"] == "interval" for event in window.messages.queue)
