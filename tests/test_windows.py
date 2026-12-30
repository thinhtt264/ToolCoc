import ctypes
import sys
from pathlib import Path
from time import monotonic
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.cli import main
from gametool.core import Frame, Point
from gametool.desktop import windows
from gametool.desktop.adapters import AdbFrameSource
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import (
    DxcamSource,
    PostMessageInput,
    SendInputInput,
    Viewport,
    select_viewport,
)


def test_window_locator_selects_portrait_game_child_over_toolbar():
    windows = [
        Viewport(1, "LDPlayer", 100, 100, 700, 1000),
        Viewport(2, "", 120, 130, 540, 960),
        Viewport(3, "", 660, 130, 60, 960),
    ]
    assert select_viewport(windows).hwnd == 2


def test_window_locator_selects_small_portrait_game_child():
    windows = [
        Viewport(1, "LDPlayer", 0, 0, 528, 682),
        Viewport(2, "", 103, 35, 336, 594),
    ]
    assert select_viewport(windows).hwnd == 2


def test_window_locator_ignores_portrait_ldplayer_chrome():
    windows = [
        Viewport(1, "LDPlayer", 0, 0, 540, 931),
        Viewport(2, "", 0, 36, 503, 895),
    ]

    assert select_viewport(windows).hwnd == 2


def test_window_locator_requires_game_child_when_root_looks_portrait():
    windows = [Viewport(1, "LDPlayer", 0, 0, 540, 931)]

    with pytest.raises(ValueError, match="game viewport"):
        select_viewport(windows)


def test_window_locator_uses_selected_handle_when_ldplayer_title_is_custom(monkeypatch):
    class Function:
        def __init__(self, callback):
            self.callback = callback

        def __call__(self, *args):
            return self.callback(*args)

    titles = {42: "clone 22kg team", 43: "", 99: "LDPlayer guide", 100: ""}
    sizes = {42: (700, 1000), 43: (540, 960), 99: (700, 1000), 100: (540, 960)}

    class User32:
        SetProcessDPIAware = Function(lambda: True)
        EnumWindows = Function(lambda callback, _: [callback(hwnd, 0) for hwnd in (42, 99)])
        EnumChildWindows = Function(
            lambda root, callback, _: [callback(hwnd, 0) for hwnd in ({42: [43], 99: [100]}[root])]
        )
        GetWindowTextLengthW = Function(lambda hwnd: len(titles[hwnd]))
        GetWindowTextW = Function(
            lambda hwnd, buffer, _: setattr(buffer, "value", titles[hwnd]) or len(titles[hwnd])
        )
        IsWindowVisible = Function(lambda hwnd: True)
        GetClientRect = Function(
            lambda hwnd, rect: (
                setattr(rect._obj, "right", sizes[hwnd][0]),
                setattr(rect._obj, "bottom", sizes[hwnd][1]),
                True,
            )[-1]
        )
        ClientToScreen = Function(lambda hwnd, point: True)

    monkeypatch.setattr(windows.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: User32(), raising=False)
    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *_args: lambda callback: callback, raising=False)

    assert windows.locate_viewport(root_hwnd=42).hwnd == 43
    assert windows.locate_viewport().hwnd == 100
    with pytest.raises(ValueError, match="window handle 777"):
        windows.locate_viewport(root_hwnd=777)


def test_dxcam_selects_monitor_containing_ldplayer_and_uses_local_coordinates(monkeypatch):
    class Output:
        attached_to_desktop = True

        def __init__(self, left: int, top: int, right: int, bottom: int):
            self.desc = SimpleNamespace(
                DesktopCoordinates=SimpleNamespace(left=left, top=top, right=right, bottom=bottom)
            )

        def update_desc(self):
            pass

    outputs = [[Output(0, 0, 1920, 1080), Output(1920, 0, 3840, 1080)]]
    viewport = Viewport(2, "", 2000, 100, 400, 700)

    class Camera:
        def __init__(self, output_idx):
            self.output_idx = output_idx
            self.started = None

        def start(self, region, target_fps):
            if not (0 <= region[0] < region[2] <= 1920 and 0 <= region[1] < region[3] <= 1080):
                raise ValueError("Invalid Region: Region should be in 1920x1080")
            self.started = (region, target_fps)

        def get_latest_frame(self):
            return np.zeros((700, 400, 3), np.uint8)

        def stop(self):
            pass

    fake_dxcam = SimpleNamespace(create=lambda **kwargs: Camera(kwargs["output_idx"]))
    fake_dxcam.__factory = SimpleNamespace(outputs=outputs)
    monkeypatch.setitem(sys.modules, "dxcam", fake_dxcam)
    monkeypatch.setattr("gametool.desktop.windows.sys.platform", "win32")

    source = DxcamSource(viewport)
    source.start()

    assert source.camera.output_idx == 1
    assert source.camera.started == ((80, 100, 480, 800), 60)
    source.stop()


def test_dxcam_explains_when_ldplayer_is_not_fully_on_one_monitor(monkeypatch):
    class Output:
        attached_to_desktop = True
        desc = SimpleNamespace(
            DesktopCoordinates=SimpleNamespace(left=0, top=0, right=1920, bottom=1080)
        )

        def update_desc(self):
            pass

    viewport = Viewport(2, "", 1600, 300, 400, 700)
    fake_dxcam = SimpleNamespace(create=lambda **kwargs: object())
    fake_dxcam.__factory = SimpleNamespace(outputs=[[Output()]])
    monkeypatch.setitem(sys.modules, "dxcam", fake_dxcam)
    monkeypatch.setattr("gametool.desktop.windows.sys.platform", "win32")

    with pytest.raises(ValueError, match="fully inside one display"):
        DxcamSource(viewport)


def test_dxcam_source_crops_selected_viewport_and_normalizes():
    class Camera:
        def __init__(self):
            self.region = None
            self.new_frame_only = None

        def grab(self, region, new_frame_only):
            self.region = region
            self.new_frame_only = new_frame_only
            return np.zeros((1920, 1080, 3), np.uint8)

    viewport = Viewport(2, "", 120, 130, 1080, 1920)
    camera = Camera()
    source = DxcamSource(viewport, camera)
    source.start()
    frame = source.latest()
    assert frame is not None and frame.image.shape == (960, 540, 3)
    assert camera.region == (120, 130, 1200, 2050)
    assert camera.new_frame_only is False


def test_dxcam_source_waits_for_fresh_frames_in_capture_mode():
    class Camera:
        def __init__(self):
            self.started = None
            self.stopped = False
            self.calls = 0

        def start(self, region, target_fps):
            self.started = (region, target_fps)

        def get_latest_frame(self):
            self.calls += 1
            return np.full((960, 540, 3), self.calls, np.uint8)

        def stop(self):
            self.stopped = True

    camera = Camera()
    source = DxcamSource(Viewport(2, "", 120, 130, 540, 960), camera)
    source.start()
    first = source.latest()
    second = source.latest()
    source.stop()

    assert camera.started == ((120, 130, 660, 1090), 60)
    assert first is not None and second is not None
    assert first.image[0, 0, 0] == 1
    assert second.image[0, 0, 0] == 2
    assert camera.stopped


def test_dxcam_source_stops_if_emulator_window_moves(monkeypatch):
    class Camera:
        def grab(self, region, new_frame_only):
            return np.zeros((960, 540, 3), np.uint8)

    viewport = Viewport(2, "", 120, 130, 540, 960)
    positions = iter([viewport, Viewport(2, "", 150, 130, 540, 960)])
    now = [0.0]
    monkeypatch.setattr("gametool.desktop.windows.time.monotonic", lambda: now[0])
    source = DxcamSource(viewport, Camera(), locator=lambda: next(positions))
    source.start()
    assert source.latest() is not None
    now[0] = 0.1
    assert source.latest() is not None
    now[0] = 0.6
    with pytest.raises(RuntimeError, match="viewport changed"):
        source.latest()


def test_wgc_captures_ldplayer_window_and_crops_game_client(monkeypatch):
    class Capture:
        def __init__(self, **kwargs):
            self.options = kwargs
            self.handlers = {}

        def event(self, handler):
            self.handlers[handler.__name__] = handler
            return handler

        def start_free_threaded(self):
            image = np.zeros((990, 570, 4), np.uint8)
            image[10:970, 10:550, :3] = (17, 34, 51)
            self.handlers["on_frame_arrived"](SimpleNamespace(frame_buffer=image), None)
            image[:] = 0
            return SimpleNamespace(stop=lambda: None, wait=lambda: None, is_finished=lambda: False)

    viewport = Viewport(2, "", 100, 100, 540, 960)
    captures = []

    def make_capture(**kwargs):
        capture = Capture(**kwargs)
        captures.append(capture)
        return capture

    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (90, 90, 660, 1080), (90, 90, 660, 1080)),
        raising=False,
    )
    monkeypatch.setitem(
        sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=make_capture)
    )

    source = windows.WgcSource(viewport)
    source.start()
    frame = source.latest()

    assert captures[0].options["window_hwnd"] == 1
    assert frame is not None and frame.image.shape == (960, 540, 3)
    assert tuple(frame.image[100, 100]) == (17, 34, 51)
    source.stop()
    source.start()
    assert source.latest().index == 2
    assert len(captures) == 2
    source.stop()


def test_wgc_rejects_frame_whose_geometry_cannot_locate_game(monkeypatch):
    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            image = np.zeros((900, 500, 4), np.uint8)
            self.handlers["on_frame_arrived"](SimpleNamespace(frame_buffer=image), None)
            return SimpleNamespace(stop=lambda: None, wait=lambda: None, is_finished=lambda: False)

    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (90, 90, 660, 1080), (90, 90, 660, 1080)),
        raising=False,
    )
    monkeypatch.setitem(sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=Capture))
    source = windows.WgcSource(Viewport(2, "", 100, 100, 540, 960))
    source.start()

    with pytest.raises(RuntimeError, match="capture size"):
        source.latest()
    source.stop()


def test_wgc_waits_through_missing_frames_until_window_updates(monkeypatch):
    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            return SimpleNamespace(stop=lambda: None, wait=lambda: None)

    capture = Capture()
    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (0, 0, 540, 960), (0, 0, 540, 960)),
    )
    monkeypatch.setitem(
        sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=lambda **kwargs: capture)
    )
    source = windows.WgcSource(Viewport(2, "", 0, 0, 540, 960))
    observed = []
    source.frame_observer = lambda image, timestamp: observed.append((image, timestamp))
    source.start()

    assert source.latest() is None
    assert source.running
    image = np.full((960, 540, 4), 17, np.uint8)
    capture.handlers["on_frame_arrived"](SimpleNamespace(frame_buffer=image), None)
    frame = source.latest()

    assert frame is not None and frame.index == 1
    assert frame.image[100, 100, 0] == 17
    assert len(observed) == 1
    assert observed[0][1] > 0
    source.last_frame_at = windows.time.monotonic() - windows.WGC_FRAME_STALL_TIMEOUT_S
    with pytest.raises(RuntimeError, match="stopped producing frames"):
        source.latest()
    source.stop()


def test_wgc_uses_adb_frames_while_window_capture_is_idle(monkeypatch):
    fallback_image = cv2.imread(
        str(Path(__file__).parent / "fixtures/campaign_34-21_frostluna_after.jpg")
    )
    drags = []

    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            return SimpleNamespace(stop=lambda: None, wait=lambda: None)

    class Fallback:
        def __init__(self):
            self.started = False
            self.stopped = False

        def start(self):
            self.started = True

        def latest(self):
            return Frame(fallback_image, 1.0, 1)

        def stop(self):
            self.stopped = True

    capture = Capture()
    fallback = Fallback()
    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (0, 0, 540, 960), (0, 0, 540, 960)),
    )
    monkeypatch.setitem(
        sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=lambda **kwargs: capture)
    )
    source = windows.WgcSource(Viewport(2, "", 0, 0, 540, 960), fallback=fallback)
    controller = windows.WindowOrAdbInput(
        source,
        SimpleNamespace(drag=lambda *_: drags.append("window")),
        SimpleNamespace(drag=lambda *_: drags.append("adb")),
    )
    source.start()

    started_at = windows.time.monotonic()
    first = source.latest()
    elapsed = windows.time.monotonic() - started_at
    assert first is not None and first.image is fallback_image
    assert elapsed < 0.5
    assert source.last_backend == "adb"
    assert source.last_capture_reason == "wgc_timeout"
    assert fallback.started
    assert source.window_valid
    controller.drag(Point(55, 645), Point(376, 490), 900)
    assert source.last_input_backend == "adb"

    capture.handlers["on_frame_arrived"](
        SimpleNamespace(frame_buffer=np.full((960, 540, 4), 17, np.uint8)), None
    )
    second = source.latest()
    assert second is not None and second.image[100, 100, 0] == 17
    assert second.index == 2
    assert source.last_backend == "wgc"
    assert source.last_capture_reason == "wgc_frame"
    controller.drag(Point(55, 645), Point(376, 490), 900)
    assert drags == ["adb", "window"]
    capture.handlers["on_frame_arrived"](
        SimpleNamespace(frame_buffer=np.zeros((1029, 598, 4), np.uint8)), None
    )
    third = source.latest()
    assert third is not None and third.image is fallback_image
    assert not source.window_valid
    assert source.last_capture_reason == "window_changed"
    assert source.latest().index == 4
    source.stop()
    assert fallback.stopped


def test_wgc_keeps_longer_frame_wait_when_adb_fallback_is_running(monkeypatch):
    source = windows.WgcSource(Viewport(2, "", 0, 0, 540, 960), frame_wait_s=0.5)
    source.running = source.fallback_running = True
    source.last_backend = "adb"
    source.last_capture_reason = "wgc_timeout"
    image = np.zeros((960, 540, 3), dtype=np.uint8)
    waits = []
    reasons = []
    source.capture_change_observer = lambda: reasons.append(source.last_capture_reason)

    def deliver_frame(timeout):
        waits.append(timeout)
        source.pending = image, monotonic()

    monkeypatch.setattr(source.condition, "wait", deliver_frame)
    assert source.latest() is not None
    assert len(waits) == 1 and 0.15 < waits[0] <= 0.5
    assert source.last_backend == "wgc"
    assert reasons == ["wgc_frame"]


def test_wgc_restarts_stalled_capture_before_returning_another_fallback_frame(monkeypatch):
    source = windows.WgcSource(
        Viewport(2, "", 0, 0, 540, 960), frame_wait_s=0, restart_after_s=2,
    )
    source.running = True
    source.last_frame_at = monotonic() - 3
    image = np.zeros((960, 540, 3), dtype=np.uint8)
    reasons = []
    source.capture_change_observer = lambda: reasons.append(source.last_capture_reason)

    def restart():
        assert not source.running
        source.running = True
        source.pending = image, monotonic()

    monkeypatch.setattr(source, "start", restart)
    assert source.latest() is None
    assert reasons == ["wgc_restart"]
    assert source.latest() is not None
    assert reasons == ["wgc_restart", "wgc_frame"]


def test_wgc_continues_fishing_with_adb_when_client_size_becomes_zero(monkeypatch):
    fixtures = Path(__file__).parent / "fixtures"
    before = cv2.imread(str(fixtures / "fishing_capture_before_viewport_error.png"))
    reward = cv2.imread(str(fixtures / "fishing_reward_before_viewport_error.png"))
    assert before is not None and reward is not None
    captures = []

    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}
            captures.append(self)

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            image = cv2.cvtColor(cv2.resize(before, (556, 988)), cv2.COLOR_BGR2BGRA)
            self.handlers["on_frame_arrived"](SimpleNamespace(frame_buffer=image), None)
            return SimpleNamespace(stop=lambda: None, wait=lambda: None)

    class Fallback:
        def __init__(self):
            self.starts = 0
            self.stops = 0

        def start(self):
            self.starts += 1

        def latest(self):
            return Frame(reward, 2.0, 1)

        def stop(self):
            self.stops += 1

    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(
            1, (682, 40, 1238, 1028), (682, 40, 1238, 1028)
        ),
    )
    monkeypatch.setitem(sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=Capture))
    viewport = Viewport(40306256, "LDPlayer", 682, 40, 556, 988)
    current = [viewport]
    fallback = Fallback()
    source = windows.WgcSource(viewport, locator=lambda: current[0], fallback=fallback)
    inputs = []
    controller = windows.WindowOrAdbInput(
        source,
        SimpleNamespace(tap=lambda point: inputs.append("window")),
        SimpleNamespace(tap=lambda point: inputs.append("adb")),
    )
    source.start()
    first = source.latest()
    assert first is not None and first.index == 1
    assert source.last_backend == "wgc"
    controller.tap(Point(270, 800))

    current[0] = Viewport(40306256, "LDPlayer", 682, 40, 0, 0)
    source.last_viewport_check_at = None
    second = source.latest()
    assert second is not None and second.index == 2
    assert np.array_equal(second.image, reward)
    assert source.last_capture_reason == "window_changed"
    controller.tap(Point(270, 800))
    assert (fallback.starts, fallback.stops) == (1, 0)

    current[0] = viewport
    source.last_viewport_check_at = None
    third = source.latest()
    assert third is not None and third.index == 3
    assert source.last_backend == "wgc"
    assert source.last_capture_reason == "wgc_frame"
    controller.tap(Point(270, 800))
    assert inputs == ["window", "adb", "window"]
    assert len(captures) == 2
    assert (fallback.starts, fallback.stops) == (1, 1)
    source.stop()
    assert fallback.stops == 1


def test_wgc_uses_adb_after_capture_start_fails_then_recovers(monkeypatch):
    attempts = []

    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}
            attempts.append(self)

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            if len(attempts) == 1:
                raise RuntimeError("capture unavailable while switching tabs")
            self.handlers["on_frame_arrived"](
                SimpleNamespace(frame_buffer=np.full((960, 540, 4), 17, np.uint8)), None
            )
            return SimpleNamespace(stop=lambda: None, wait=lambda: None)

    class Fallback:
        def start(self):
            pass

        def latest(self):
            return Frame(np.full((960, 540, 3), 42, np.uint8), 1.0, 1)

        def stop(self):
            pass

    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (0, 0, 540, 960), (0, 0, 540, 960)),
    )
    monkeypatch.setitem(sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=Capture))
    viewport = Viewport(2, "", 0, 0, 540, 960)
    source = windows.WgcSource(viewport, locator=lambda: viewport, fallback=Fallback())
    source.start()

    fallback_frame = source.latest()
    assert fallback_frame is not None and fallback_frame.image[100, 100, 0] == 42
    assert source.last_backend == "adb"
    source.last_viewport_check_at = None
    restored_frame = source.latest()
    assert restored_frame is not None and restored_frame.image[100, 100, 0] == 17
    assert source.last_backend == "wgc"
    assert len(attempts) == 2
    source.stop()


def test_wgc_uses_adb_when_window_viewport_resizes(monkeypatch):
    class Fallback:
        def start(self):
            pass

        def latest(self):
            return Frame(np.full((960, 540, 3), 42, np.uint8), 1.0, 1)

        def stop(self):
            pass

    monkeypatch.setitem(
        sys.modules,
        "windows_capture",
        SimpleNamespace(WindowsCapture=lambda **kwargs: pytest.fail("stale WGC capture started")),
    )
    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: pytest.fail("stale WGC geometry requested"),
    )
    original = Viewport(2, "", 0, 0, 540, 960)
    resized = Viewport(2, "", 0, 0, 530, 960)
    source = windows.WgcSource(original, locator=lambda: resized, fallback=Fallback())

    source.start()
    frame = source.latest()

    assert frame is not None and frame.image[100, 100, 0] == 42
    assert source.last_backend == "adb"
    assert source.last_capture_reason == "window_mismatch"
    source.stop()


def test_wgc_keeps_window_capture_if_viewport_moves_during_capture(monkeypatch):
    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            self.handlers["on_frame_arrived"](
                SimpleNamespace(frame_buffer=np.zeros((960, 540, 4), np.uint8)), None
            )
            return SimpleNamespace(stop=lambda: None, wait=lambda: None)

    class Fallback:
        def start(self):
            raise AssertionError("window move should not start ADB")

        def latest(self):
            raise AssertionError("window move should not capture through ADB")

        def stop(self):
            pass

    original = Viewport(2, "", 0, 0, 540, 960)
    current = [original]
    capture = Capture()
    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (0, 0, 540, 960), (0, 0, 540, 960)),
    )
    monkeypatch.setitem(
        sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=lambda **kwargs: capture)
    )
    source = windows.WgcSource(original, locator=lambda: current[0], fallback=Fallback())
    source.start()
    assert source.latest() is not None
    assert source.last_backend == "wgc"

    current[0] = Viewport(2, "", 40, 0, 540, 960)
    source.last_viewport_check_at = None
    capture.handlers["on_frame_arrived"](
        SimpleNamespace(frame_buffer=np.full((960, 540, 4), 17, np.uint8)), None
    )
    second = source.latest()

    assert second is not None and second.image[100, 100, 0] == 17
    assert source.last_backend == "wgc"
    source.stop()


def test_window_input_uses_fast_click_for_adb_frames_when_viewport_is_valid():
    source = SimpleNamespace(last_backend="wgc", window_valid=True, last_input_backend="window")
    taps = []

    class Input:
        def __init__(self, name):
            self.name = name

        def tap(self, point):
            taps.append(self.name)

        def swipe(self, start, end, duration_ms):
            raise AssertionError("unexpected swipe")

    control = windows.WindowOrAdbInput(source, Input("window"), Input("adb"))
    control.tap(Point(270, 500))
    source.last_backend = "adb"
    control.tap(Point(270, 500))
    assert source.last_input_backend == "window"
    source.window_valid = False
    control.tap(Point(270, 500))

    assert taps == ["window", "window", "adb"]
    assert source.last_input_backend == "adb"


def test_wgc_allows_window_title_to_change_without_moving_game(monkeypatch):
    class Capture:
        def __init__(self, **kwargs):
            self.handlers = {}

        def event(self, handler):
            self.handlers[handler.__name__] = handler

        def start_free_threaded(self):
            image = np.zeros((960, 540, 4), np.uint8)
            self.handlers["on_frame_arrived"](SimpleNamespace(frame_buffer=image), None)
            return SimpleNamespace(stop=lambda: None, wait=lambda: None)

    viewport = Viewport(2, "Game", 0, 0, 540, 960)
    monkeypatch.setattr(
        windows,
        "_window_capture_geometry",
        lambda selected: windows.WindowCaptureGeometry(1, (0, 0, 540, 960), (0, 0, 540, 960)),
    )
    monkeypatch.setitem(sys.modules, "windows_capture", SimpleNamespace(WindowsCapture=Capture))
    source = windows.WgcSource(
        viewport, locator=lambda: Viewport(2, "Another title", 0, 0, 540, 960)
    )
    source.start()

    assert source.latest() is not None
    source.stop()


def test_cli_window_capture_waits_for_first_frame(tmp_path: Path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    viewport = Viewport(2, "", 0, 0, 540, 960)

    class Source:
        def __init__(self, selected, locator, fallback=None):
            self.frames = iter([None, Frame(np.zeros((960, 540, 3), np.uint8), 1.0, 1)])
            self.stopped = False
            self.fallback = fallback

        def start(self):
            pass

        def latest(self):
            return next(self.frames)

        def stop(self):
            self.stopped = True

    sources = []

    def make_source(selected, locator, fallback=None):
        source = Source(selected, locator, fallback)
        sources.append(source)
        return source

    monkeypatch.setattr(
        "gametool.cli.discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer")
    )
    monkeypatch.setattr("gametool.cli.AdbClient", lambda path, serial: SimpleNamespace())
    monkeypatch.setattr("gametool.cli.locate_viewport", lambda title: viewport)
    monkeypatch.setattr("gametool.cli.WgcSource", make_source)
    output = tmp_path / "capture.png"

    result = main(
        [
            "capture",
            "--config",
            str(root / "config/fishing.yaml"),
            "--assets",
            str(root / "assets"),
            "--backend",
            "wgc",
            "--output",
            str(output),
        ]
    )

    assert result == 0
    assert output.exists()
    assert sources[0].stopped
    assert sources[0].fallback is None


@pytest.mark.parametrize("backend", ["wgc", "dxcam"])
def test_window_run_checks_android_display_before_capture(tmp_path, monkeypatch, capsys, backend):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.setattr(
        "gametool.cli.locate_viewport", lambda title: Viewport(2, "", 0, 0, 540, 960)
    )
    monkeypatch.setattr(
        "gametool.cli.AdbClient",
        lambda path, serial: SimpleNamespace(
            framebuffer_size=lambda: (720, 1280), display_density=lambda: 240
        ),
    )
    monkeypatch.setattr(
        "gametool.cli.DxcamSource", lambda *a, **kw: pytest.fail("started before display check")
    )
    result = main([
        "run", "--config", str(root / "config/fishing.yaml"), "--assets", str(root / "assets"),
        "--backend", backend, "--adb", "adb", "--serial", "one", "--output", str(tmp_path),
    ])
    assert result == 1
    assert "320 DPI" in capsys.readouterr().err


def test_cli_fishing_run_keeps_capture_diagnostics_out_of_module_output(
    tmp_path: Path, monkeypatch
):
    root = Path(__file__).resolve().parents[1]

    class Source:
        last_backend = "wgc"
        last_capture_reason = "wgc_frame"

        def __init__(self, selected, locator, fallback=None):
            self.fallback = fallback

        def start(self):
            pass

        def latest(self):
            return Frame(np.zeros((960, 540, 3), np.uint8), 1.0, 1)

        def stop(self):
            pass

    monkeypatch.setattr(
        "gametool.cli.AdbClient",
        lambda path, serial: SimpleNamespace(
            framebuffer_size=lambda: (720, 1280), display_density=lambda: 320
        ),
    )
    monkeypatch.setattr(
        "gametool.cli.locate_viewport", lambda title: Viewport(2, "", 0, 0, 540, 960)
    )
    sources = []

    def make_source(selected, locator, fallback=None):
        source = Source(selected, locator, fallback)
        sources.append(source)
        return source

    monkeypatch.setattr("gametool.cli.WgcSource", make_source)
    output = tmp_path / "fishing" / "output"

    result = main(
        [
            "run",
            "--config",
            str(root / "config/fishing.yaml"),
            "--assets",
            str(root / "assets"),
            "--backend",
            "wgc",
            "--adb",
            "adb",
            "--serial",
            "emulator-5554",
            "--max-frames",
            "1",
            "--output",
            str(output),
        ]
    )

    assert result == 0
    assert isinstance(sources[0].fallback, AdbFrameSource)
    assert not (output / "events.jsonl").exists()


def test_postmessage_maps_normalized_tap_to_child_client_coordinates():
    calls = []
    viewport = Viewport(2, "", 120, 130, 1080, 1920)
    controller = PostMessageInput(
        viewport,
        lambda hwnd, message, wparam, lparam: calls.append((hwnd, message, wparam, lparam)),
    )
    controller.tap(Point(270, 480))
    assert calls == [(2, 0x201, 1, (960 << 16) | 540), (2, 0x202, 0, (960 << 16) | 540)]


def test_postmessage_drag_holds_card_until_destination(monkeypatch):
    calls = []
    monkeypatch.setattr(windows.time, "sleep", lambda seconds: None)
    controller = PostMessageInput(
        Viewport(2, "", 0, 0, 540, 960),
        lambda hwnd, message, wparam, lparam: calls.append((message, wparam, lparam)),
    )

    controller.drag(Point(276, 645), Point(210, 360), 900)

    assert calls[0] == (0x201, 1, (645 << 16) | 276)
    assert any(message == 0x200 and wparam == 1 for message, wparam, _ in calls[1:-1])
    assert calls[-1] == (0x202, 0, (360 << 16) | 210)


def test_postmessage_drag_lifts_roster_card_before_moving_sideways(monkeypatch):
    calls = []
    waits = []
    monkeypatch.setattr(windows.time, "sleep", waits.append)
    controller = PostMessageInput(
        Viewport(2, "", 0, 0, 540, 960),
        lambda hwnd, message, wparam, lparam: calls.append((message, wparam, lparam)),
    )

    controller.drag(Point(98, 645), Point(376, 490), 100)
    assert waits == [0.14] + [0.01] * 10

    moves = [Point(lparam & 0xFFFF, lparam >> 16) for message, _, lparam in calls if message == 0x200]
    assert [point.x for point in moves[:4]] == [98, 98, 98, 98]
    assert [point.y for point in moves[:4]] == [630, 615, 600, 585]
    assert moves[-1] == Point(376, 490)


def test_postmessage_fast_roster_drag_only_waits_for_pickup(monkeypatch):
    waits = []
    calls = []
    monkeypatch.setattr(windows.time, "sleep", waits.append)
    controller = PostMessageInput(
        Viewport(2, "", 0, 0, 540, 960),
        lambda hwnd, message, wparam, lparam: calls.append((message, wparam, lparam)),
    )
    controller.drag(Point(98, 645), Point(376, 490), 0, hold_ms=80)
    assert waits == [0.08]
    assert [event[0] for event in calls] == [0x201] + [0x200] * 10 + [0x202]
    assert calls[-1] == (0x202, 0, (490 << 16) | 376)


def test_window_drag_uses_active_input_backend():
    source = SimpleNamespace(last_backend="wgc", window_valid=True, last_input_backend="window")
    drags = []

    class Input:
        def __init__(self, name):
            self.name = name

        def drag(self, start, end, duration_ms):
            drags.append((self.name, start, end, duration_ms))

    control = windows.WindowOrAdbInput(source, Input("window"), Input("adb"))
    control.drag(Point(276, 645), Point(210, 360), 900)
    source.window_valid = False
    control.drag(Point(276, 645), Point(210, 360), 900)

    assert [entry[0] for entry in drags] == ["window", "adb"]


def test_sendinput_fallback_uses_windows_sendinput_api():
    class User32:
        def __init__(self):
            self.moves = []
            self.sent = 0

        def SetCursorPos(self, x, y):
            self.moves.append((x, y))
            return 1

        def SendInput(self, count, pointer, size):
            self.sent += 1
            return 1

    user32 = User32()
    SendInputInput(Viewport(2, "", 120, 130, 1080, 1920), user32=user32, delay_s=0).tap(
        Point(270, 480)
    )
    assert user32.moves == [(660, 1090)]
    assert user32.sent == 2

def test_pinned_viewport_keeps_selected_handle_until_client_unavailable():
    selected = Viewport(42, "LDPlayer", 40, 50, 540, 960)
    clients = {42: (540, 960), 43: (540, 960)}
    locator = PinnedViewport(selected, clients.__getitem__)
    assert locator() == selected
    clients[42] = (0, 0)
    assert locator().w == 0
    assert locator().hwnd == 42
    clients[42] = (540, 960)
    assert locator() == selected
