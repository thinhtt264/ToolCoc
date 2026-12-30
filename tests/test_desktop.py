import json
import subprocess
from pathlib import Path
from threading import Event

import numpy as np
import pytest
from gametool.core import Frame, Match, Point, Rect
from gametool.desktop import session
from gametool.desktop.session import (
    DesktopControl,
    DesktopSettings,
    DisplayConfigurationError,
    LdInstance,
    LdWindow,
    StopAwareInput,
    StopRequested,
    check_resolution,
    clear_output,
    data_root,
    is_ldplayer_process,
    load_settings,
    parse_adb_devices,
    parse_ldconsole_list2,
    pin_ldplayer,
    run_repeated_sessions,
    run_session,
    save_settings,
    select_ldplayer_serial,
    select_ldplayer_window,
    wait_for_start,
)


@pytest.mark.parametrize("during_wait", [False, True])
def test_repeated_sessions_never_retries_invalid_display(during_wait):
    control = DesktopControl(run_count=2)
    events = []
    calls = []

    def run_once():
        calls.append("run")
        if not during_wait:
            raise DisplayConfigurationError("wrong framebuffer")
        return "finished"

    def wait_until_ready():
        calls.append("wait")
        raise DisplayConfigurationError("wrong framebuffer")

    with pytest.raises(DisplayConfigurationError, match="wrong framebuffer"):
        run_repeated_sessions(run_once, wait_until_ready, control, events.append)

    assert calls == (["run", "wait"] if during_wait else ["run"])
    assert not any(event["event"] in {"error", "retry"} for event in events)


def test_windows_data_root_uses_roaming_appdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("gametool.desktop.session.sys.platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert data_root() == tmp_path / "roaming" / "GameTool"


def test_ldplayer_serial_uses_matching_instance_when_other_emulator_is_connected():
    windows = [LdWindow(111, "LDPlayer", 1234, Path("C:/LDPlayer/dnplayer.exe"))]
    instances = [LdInstance(0, "LDPlayer", 111, 1234)]
    devices = parse_adb_devices(
        "List of devices attached\nemulator-5554\tdevice\nemulator-5556\tdevice\n"
    )

    assert select_ldplayer_serial(windows, devices, instances) == "emulator-5554"


def test_ldplayer_serial_prefers_registered_device_when_tcp_alias_is_also_connected():
    windows = [LdWindow(111, "LDPlayer", 1234, Path("C:/LDPlayer/dnplayer.exe"))]
    instances = [LdInstance(0, "LDPlayer", 111, 1234)]

    assert (
        select_ldplayer_serial(windows, ["127.0.0.1:5555", "emulator-5554"], instances)
        == "emulator-5554"
    )


def test_ldplayer_serial_refuses_unmapped_window():
    windows = [LdWindow(111, "LDPlayer", 1234, Path("C:/LDPlayer/dnplayer.exe"))]
    devices = ["emulator-5554", "emulator-5556"]

    with pytest.raises(ValueError, match="ldconsole list2"):
        select_ldplayer_serial(windows, devices, [])


def test_ldplayer_serial_requires_running_window():
    with pytest.raises(ValueError, match="LDPlayer window"):
        select_ldplayer_serial([], ["emulator-5554"], [])


def test_selected_ldplayer_uses_matching_adb_device_and_capture_window(tmp_path, monkeypatch):
    executable = tmp_path / "dnplayer.exe"
    (tmp_path / "ldconsole.exe").touch()
    adb = tmp_path / "adb.exe"
    first = LdWindow(111, "LDPlayer", 1234, executable)
    second = LdWindow(222, "LDPlayer", 2345, executable)
    windows = [first, second]
    monkeypatch.setattr(session, "find_ldplayer_windows", lambda: windows)
    monkeypatch.setattr(session, "find_adb", lambda: adb)

    def run(args, **kwargs):
        output = (
            "0,LDPlayer,111,0,1,1234\n1,LDPlayer,222,0,1,2345\n"
            if args[-1] == "list2"
            else "emulator-5554\tdevice\nemulator-5556\tdevice\n"
        )
        return subprocess.CompletedProcess(args, 0, output, "")

    monkeypatch.setattr(session.subprocess, "run", run)
    with pin_ldplayer(second):
        assert session.discover_ldplayer() == (adb, "emulator-5556", second.title)
        assert select_ldplayer_window(list(reversed(windows))).hwnd == second.hwnd
        windows.remove(second)
        with pytest.raises(ValueError, match="đã chọn không còn mở"):
            session.discover_ldplayer()
    assert session.discover_ldplayer() == (adb, "emulator-5554", first.title)


def test_automatic_ldplayer_stays_pinned_and_requires_a_choice_for_multiple_windows():
    executable = Path("dnplayer.exe")
    first = LdWindow(111, "LDPlayer", 1234, executable)
    second = LdWindow(222, "LDPlayer", 2345, executable)
    with pin_ldplayer(None):
        with pytest.raises(ValueError, match="menu LDPlayer"):
            select_ldplayer_window([first, second])
        assert select_ldplayer_window([first]) == first
        assert select_ldplayer_window([second, first]) == first
        replacement = LdWindow(first.hwnd, first.title, second.pid, first.executable)
        with pytest.raises(ValueError, match="đã chọn không còn mở"):
            select_ldplayer_window([replacement])


def test_browser_title_does_not_count_as_ldplayer_process():
    assert is_ldplayer_process(Path("C:/Google/Chrome/chrome.exe")) is False
    assert is_ldplayer_process(Path("C:/LDPlayer/dnplayer.exe")) is True


def test_ldconsole_parser_keeps_running_instances():
    output = "0,LDPlayer,111,222,1,1234,4444,1080,1920,480\n1,LDPlayer-1,333,444,0,2345,5555\n"

    assert parse_ldconsole_list2(output) == [LdInstance(0, "LDPlayer", 111, 1234)]


def test_resolution_guard_checks_actual_framebuffer():
    check_resolution(1080, 1920)
    with pytest.raises(ValueError, match="1080×2400"):
        check_resolution(1080, 2400)


def test_apply_timeout_changes_running_runner():
    class Runner:
        change_timeout_s = 5.0

    runner = Runner()
    control = DesktopControl(5000)
    control.attach(runner)

    control.apply_timeout_ms("2500")

    assert control.timeout_ms == 2500
    assert runner.change_timeout_s == 2.5
    with pytest.raises(ValueError, match="timeout"):
        control.apply_timeout_ms("0")


def test_apply_options_updates_running_timeout_and_keeps_values_on_invalid_input():
    class Runner:
        change_timeout_s = 5.0
        retreat_at = "red"

    runner = Runner()
    control = DesktopControl()
    control.attach(runner)

    assert control.apply_options("2500", "7500", "3", True, "yellow") == DesktopSettings(
        2500, 7500, 3, True, "yellow"
    )
    assert runner.change_timeout_s == 2.5
    assert runner.retreat_at == "yellow"

    with pytest.raises(ValueError, match="Session interval"):
        control.apply_options("3000", "-1", "2", False)
    with pytest.raises(ValueError, match="Retreat"):
        control.apply_options("3000", "7500", "2", False, "blue")
    assert control.settings() == DesktopSettings(2500, 7500, 3, True, "yellow")


def test_fishing_settings_discard_legacy_multiplier(tmp_path: Path):
    path = tmp_path / "fishing" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"bait_stop_at": 12, "fishing_multiplier": 50}))

    settings = load_settings(path)

    assert settings.bait_stop_at == 12
    assert not hasattr(settings, "fishing_multiplier")
    save_settings(path, settings)
    assert "fishing_multiplier" not in json.loads(path.read_text())


def test_repeated_sessions_obey_count_and_interval():
    class InstantEvent(Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return False

    stopped = InstantEvent()
    control = DesktopControl(stop_event=stopped)
    control.apply_options("5000", "2500", "3", False)
    runs = []
    ready = []
    events = []

    result = run_repeated_sessions(
        lambda: runs.append(True) or "finished",
        lambda: ready.append(True) or True,
        control,
        events.append,
    )

    assert result == "finished"
    assert len(runs) == 3
    assert len(ready) == 2
    assert stopped.waits == [2.5, 2.5]
    assert [event["event"] for event in events] == [
        "run_progress",
        "interval",
        "run_progress",
        "interval",
        "run_progress",
    ]


def test_repeated_sessions_start_next_run_without_delay_when_interval_is_zero():
    class RecordingEvent(Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return False

    stopped = RecordingEvent()
    control = DesktopControl(stop_event=stopped)
    control.apply_options("5000", "0", "2", False)
    runs = []
    events = []

    result = run_repeated_sessions(
        lambda: runs.append(True) or "finished", lambda: True, control, events.append
    )

    assert result == "finished"
    assert len(runs) == 2
    assert stopped.waits == []
    assert [event["event"] for event in events] == ["run_progress", "run_progress"]


def test_fishing_settings_can_default_to_no_interval_without_changing_other_modules(tmp_path):
    assert (
        load_settings(tmp_path / "fishing.json", default_interval_ms=0).session_interval_ms == 0
    )
    assert load_settings(tmp_path / "adventure.json").session_interval_ms == 5000


def test_infinite_sessions_stop_during_interval():
    class StopAfterTwo(Event):
        def __init__(self):
            super().__init__()
            self.waits = 0

        def wait(self, timeout=None):
            self.waits += 1
            if self.waits == 2:
                self.set()
                return True
            return False

    stopped = StopAfterTwo()
    control = DesktopControl(stop_event=stopped)
    control.apply_options("5000", "1000", "1", True)
    runs = []
    events = []

    result = run_repeated_sessions(
        lambda: runs.append(True) or "finished", lambda: True, control, events.append
    )

    assert result == "stopped"
    assert len(runs) == 2
    assert events[-1]["event"] == "stopped"


def test_paused_session_retries_after_three_seconds_and_resets_after_success():
    class InstantEvent(Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return False

    stopped = InstantEvent()
    control = DesktopControl(stop_event=stopped)
    control.apply_options("5000", "2000", "2", False)
    outcomes = iter(["paused", "finished", "paused", "finished"])
    events = []

    result = run_repeated_sessions(lambda: next(outcomes), lambda: True, control, events.append)

    assert result == "finished"
    assert stopped.waits == [3.0, 2.0, 3.0]
    assert [event["delay_ms"] for event in events if event["event"] == "retry"] == [3000, 3000]
    assert [event["attempt"] for event in events if event["event"] == "retry"] == [1, 1]
    assert [event["completed"] for event in events if event["event"] == "run_progress"] == [
        1,
        2,
    ]


def test_paused_session_stops_after_five_retries():
    class InstantEvent(Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return False

    stopped = InstantEvent()
    control = DesktopControl(stop_event=stopped)
    runs = []
    events = []

    result = run_repeated_sessions(
        lambda: runs.append(True) or "paused", lambda: True, control, events.append
    )

    assert result == "paused"
    assert len(runs) == 6
    assert stopped.waits == [3.0] * 5
    assert [event["attempt"] for event in events if event["event"] == "retry"] == [
        1,
        2,
        3,
        4,
        5,
    ]
    assert events[-1]["event"] == "retry_exhausted"


def test_fishing_stops_after_two_consecutive_failed_sessions():
    class InstantEvent(Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return False

    stopped = InstantEvent()
    control = DesktopControl(stop_event=stopped, session_interval_ms=0)
    runs = []
    ready = []
    events = []

    def run_once():
        runs.append(True)
        return "fishing_error"

    result = run_repeated_sessions(
        run_once,
        lambda: ready.append(True) or True,
        control,
        events.append,
        max_consecutive_failures=2,
    )

    assert result == "fishing_error"
    assert len(runs) == 2
    assert len(ready) == 1
    assert stopped.waits == [3.0]
    assert [event["consecutive_failures"] for event in events if event["event"] == "session_failed"] == [1, 2]
    assert [event["attempt"] for event in events if event["event"] == "retry"] == [1]
    assert events[-1]["event"] == "retry_exhausted"


def test_fishing_success_resets_consecutive_failure_count():
    class InstantEvent(Event):
        def wait(self, timeout=None):
            return False

    control = DesktopControl(stop_event=InstantEvent(), session_interval_ms=0, run_count=2)
    outcomes = iter(["fishing_error", "finished", "fishing_error", "finished"])
    ready = []
    events = []

    result = run_repeated_sessions(
        lambda: next(outcomes),
        lambda: ready.append(True) or True,
        control,
        events.append,
        max_consecutive_failures=2,
    )

    assert result == "finished"
    assert len(ready) == 3
    assert [event["consecutive_failures"] for event in events if event["event"] == "session_failed"] == [1, 1]
    assert [event["completed"] for event in events if event["event"] == "run_progress"] == [1, 2]


def test_fishing_capture_exception_counts_toward_consecutive_failures():
    class InstantEvent(Event):
        def wait(self, timeout=None):
            return False

    control = DesktopControl(stop_event=InstantEvent(), session_interval_ms=0)
    outcomes = iter([RuntimeError("capture lost"), "fishing_error"])
    events = []

    def run_once():
        result = next(outcomes)
        if isinstance(result, Exception):
            raise result
        return result

    result = run_repeated_sessions(
        run_once,
        lambda: True,
        control,
        events.append,
        max_consecutive_failures=2,
    )

    assert result == "fishing_error"
    assert [event["consecutive_failures"] for event in events if event["event"] == "session_failed"] == [1, 2]


def test_fishing_recovery_capture_failure_is_second_consecutive_failure():
    class InstantEvent(Event):
        def wait(self, timeout=None):
            return False

    control = DesktopControl(stop_event=InstantEvent(), session_interval_ms=0)
    runs = []
    events = []

    def wait_until_ready():
        raise RuntimeError("home capture lost")

    result = run_repeated_sessions(
        lambda: runs.append(True) or "fishing_error",
        wait_until_ready,
        control,
        events.append,
        max_consecutive_failures=2,
    )

    assert result == "error"
    assert len(runs) == 1
    assert [event["consecutive_failures"] for event in events if event["event"] == "session_failed"] == [1, 2]


def test_retry_handles_run_and_ready_exceptions():
    class InstantEvent(Event):
        def __init__(self):
            super().__init__()
            self.waits = []

        def wait(self, timeout=None):
            self.waits.append(timeout)
            return False

    stopped = InstantEvent()
    control = DesktopControl(stop_event=stopped)
    control.apply_options("5000", "1000", "2", False)
    runs = iter([RuntimeError("capture failed"), "finished", "finished"])
    ready = iter([RuntimeError("start missing"), True])
    events = []

    def run_once():
        result = next(runs)
        if isinstance(result, Exception):
            raise result
        return result

    def wait_until_ready():
        result = next(ready)
        if isinstance(result, Exception):
            raise result
        return result

    result = run_repeated_sessions(run_once, wait_until_ready, control, events.append)

    assert result == "finished"
    assert stopped.waits == [3.0, 1.0, 3.0]
    assert [event["reason"] for event in events if event["event"] == "error"] == [
        "capture failed",
        "start missing",
    ]


def test_wait_for_start_checks_init_without_clicking():
    class Source:
        raw_width = 1080
        raw_height = 1920
        started = False
        stopped = False
        index = 0

        def start(self):
            self.started = True

        def latest(self):
            self.index += 1
            if self.index == 1:
                return None
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, self.index)

        def stop(self):
            self.stopped = True

    class Detector:
        calls = 0

        def detect(self, frame):
            self.calls += 1
            return Match(1.0, Rect(100, 200, 40, 20)) if self.calls == 2 else None

    detector = Detector()
    source = Source()

    assert (
        wait_for_start(
            source,
            lambda: type("Runner", (), {"screens": {"init": {"detectors": [detector]}}})(),
            DesktopControl(),
        )
        is True
    )
    assert source.started and source.stopped
    assert detector.calls == 2


def test_wait_for_start_saves_frame_when_home_never_appears(tmp_path: Path, monkeypatch):
    class Source:
        raw_width = 540
        raw_height = 960

        def __init__(self):
            self.index = 0

        def start(self):
            pass

        def latest(self):
            self.index += 1
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, self.index)

        def stop(self):
            pass

    class Detector:
        def detect(self, frame):
            return None

    class Runner:
        def __init__(self):
            self.screens = {"init": {"detectors": [Detector()]}}

    ticks = iter([0.0, 31.0, 31.0, 31.0])
    monkeypatch.setattr("gametool.desktop.session.time.monotonic", lambda: next(ticks))

    with pytest.raises(RuntimeError, match="start timeout frame"):
        wait_for_start(Source(), Runner, DesktopControl(), verify_resolution=False, output=tmp_path)

    assert len(list(tmp_path.glob("start_timeout_*.png"))) == 1
    traces = list((tmp_path / "traces").glob("*/trace.json"))
    assert len(traces) == 1
    report = json.loads(traces[0].read_text(encoding="utf-8"))
    assert report["detection"]["screens"]["init"][0]["error"] == (
        "AttributeError: 'Detector' object has no attribute 'explain'"
    )


def test_run_session_waits_for_fresh_frame_without_replaying_old_one(tmp_path: Path):
    class Source:
        raw_width = 1080
        raw_height = 1920
        stopped = False

        def __init__(self):
            self.frames = iter(
                [
                    None,
                    Frame(np.zeros((960, 540, 3), np.uint8), 1.0, 1),
                    None,
                    Frame(np.zeros((960, 540, 3), np.uint8), 2.0, 2),
                ]
            )

        def start(self):
            pass

        def latest(self):
            return next(self.frames)

        def stop(self):
            self.stopped = True

    class Runner:
        def __init__(self):
            self.events = []
            self.paused_reason = None
            self.finished = False
            self.finished_reason = "captured"
            self.seen = []

        def process(self, frame):
            self.seen.append(frame.index)
            self.finished = len(self.seen) == 2

    source = Source()
    runner = Runner()
    emitted = []

    result = run_session(source, lambda: runner, DesktopControl(), emitted.append, tmp_path, 480)

    assert result == "finished"
    assert runner.seen == [1, 2]
    assert source.stopped


def test_run_session_keeps_capture_diagnostics_out_of_user_log(tmp_path: Path):
    class Source:
        raw_width = 1080
        raw_height = 1920
        last_backend = "wgc"
        last_capture_reason = "wgc_frame"

        def __init__(self):
            self.calls = 0

        def start(self):
            pass

        def latest(self):
            self.calls += 1
            if self.calls == 2:
                self.last_backend = "adb"
                self.last_capture_reason = "wgc_timeout"
            return Frame(np.zeros((960, 540, 3), np.uint8), 1.0, self.calls)

        def stop(self):
            pass

    class Runner:
        def __init__(self):
            self.events = []
            self.paused_reason = None
            self.finished = False
            self.finished_reason = "done"

        def process(self, frame):
            if frame.index == 1:
                self.events.append({"event": "click", "screen": "init"})
            else:
                self.finished = True

    emitted = []
    assert (
        run_session(Source(), Runner, DesktopControl(), emitted.append, tmp_path, 480) == "finished"
    )

    assert not any(event["event"] == "capture_diagnostic" for event in emitted)
    assert "capture_diagnostic" not in (tmp_path / "events.jsonl").read_text()
    assert all("capture_backend" not in event and "input_backend" not in event for event in emitted)


def test_wrong_resolution_stops_before_runner_is_created(tmp_path: Path):
    class Source:
        raw_width = 1080
        raw_height = 2400
        stopped = False

        def start(self):
            pass

        def latest(self):
            return Frame(np.zeros((1200, 540, 3), np.uint8), 0.0, 1)

        def stop(self):
            self.stopped = True

    source = Source()
    created = []

    with pytest.raises(ValueError, match="1080×2400"):
        run_session(
            source,
            lambda: created.append(True),
            DesktopControl(5000),
            lambda event: None,
            tmp_path,
            480,
        )

    assert created == []
    assert source.stopped is True


def test_wrong_density_stops_before_runner_is_created(tmp_path: Path):
    class Source:
        raw_width = 1080
        raw_height = 1920
        stopped = False

        def start(self):
            pass

        def latest(self):
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, 1)

        def stop(self):
            self.stopped = True

    source = Source()
    created = []

    with pytest.raises(ValueError, match="480 DPI"):
        run_session(
            source,
            lambda: created.append(True),
            DesktopControl(5000),
            lambda event: None,
            tmp_path,
            320,
        )

    assert created == []
    assert source.stopped is True


def test_stop_after_capture_sends_no_click(tmp_path: Path):
    stop = Event()

    class Source:
        raw_width = 1080
        raw_height = 1920
        stopped = False

        def start(self):
            pass

        def latest(self):
            stop.set()
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, 1)

        def stop(self):
            self.stopped = True

    source = Source()
    created = []
    control = DesktopControl(5000, stop_event=stop)

    result = run_session(
        source, lambda: created.append(True), control, lambda event: None, tmp_path, 480
    )

    assert result == "stopped"
    assert created == []
    assert source.stopped is True


def test_stop_during_matching_blocks_new_input():
    stopped = Event()
    taps: list[Point] = []

    class Input:
        def tap(self, point: Point):
            taps.append(point)

        def swipe(self, start: Point, end: Point, duration_ms: int):
            raise AssertionError("unexpected swipe")

    guarded = StopAwareInput(Input(), stopped)
    stopped.set()

    with pytest.raises(StopRequested):
        guarded.tap(Point(270, 500))

    assert taps == []


def test_stop_blocks_uid_replacement_before_text_is_sent():
    stopped = Event()
    replacements = []

    class Input:
        def replace_text(self, point: Point, value: str):
            replacements.append((point, value))

    guarded = StopAwareInput(Input(), stopped)
    stopped.set()

    with pytest.raises(StopRequested):
        guarded.replace_text(Point(230, 510), "33212285")

    assert replacements == []


def test_stop_during_process_reports_stopped_instead_of_error(tmp_path: Path):
    stopped = Event()

    class Source:
        raw_width = 1080
        raw_height = 1920

        def start(self):
            pass

        def latest(self):
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, 1)

        def stop(self):
            pass

    class Input:
        def tap(self, point: Point):
            raise AssertionError("tap after stop")

        def swipe(self, start: Point, end: Point, duration_ms: int):
            raise AssertionError("swipe after stop")

    class Runner:
        change_timeout_s = 5.0

        def process(self, frame):
            stopped.set()
            StopAwareInput(Input(), stopped).tap(Point(270, 500))

    events = []
    result = run_session(
        Source(), lambda: Runner(), DesktopControl(5000, stopped), events.append, tmp_path, 480
    )

    assert result == "stopped"
    assert events[-1]["event"] == "stopped"


@pytest.mark.parametrize(
    ("width", "height", "density"),
    [(1080, 1920, 480), (900, 1600, 400), (720, 1280, 320), (540, 960, 240)],
)
def test_finished_session_emits_log_and_stops_source(tmp_path: Path, width, height, density):
    class Source:
        raw_width = width
        raw_height = height
        stopped = False

        def start(self):
            pass

        def latest(self):
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, 1)

        def stop(self):
            self.stopped = True

    class Runner:
        def __init__(self):
            self.change_timeout_s = 5.0
            self.events = []
            self.paused_reason = None
            self.finished = False
            self.finished_reason = "accept"

        def process(self, frame):
            self.events.append({"event": "click", "screen": "accept"})
            self.finished = True

    source = Source()
    runner = Runner()
    emitted = []

    result = run_session(
        source, lambda: runner, DesktopControl(2500), emitted.append, tmp_path, density
    )

    assert result == "finished"
    assert runner.change_timeout_s == 2.5
    assert source.stopped is True
    assert [event["event"] for event in emitted] == ["ready", "click", "session_end"]
    assert emitted[-1]["reason"] == "accept"
    assert emitted[0]["density"] == density
    assert emitted[0]["resolution"] == f"{width}x{height}"
    assert '"screen": "accept"' in (tmp_path / "events.jsonl").read_text(encoding="utf-8")


def test_paused_session_saves_failure_only_in_errors_log(tmp_path: Path):
    class Source:
        raw_width = 1080
        raw_height = 1920

        def start(self):
            pass

        def latest(self):
            return Frame(np.zeros((960, 540, 3), np.uint8), 0.0, 1)

        def stop(self):
            pass

    class Runner:
        def __init__(self):
            self.events = []
            self.paused_reason = None
            self.finished = False
            self.change_timeout_s = 5.0
            self.retreat_at = "red"

        def process(self, frame):
            self.events.append({"event": "pause", "reason": "stuck", "frame": frame.index})
            self.paused_reason = "stuck"

    emitted = []

    result = run_session(Source(), Runner, DesktopControl(), emitted.append, tmp_path, 480)

    assert result == "paused"
    errors = [json.loads(line) for line in (tmp_path / "errors.jsonl").read_text().splitlines()]
    assert len(errors) == 1
    assert errors[0]["event"] == "pause"
    assert errors[0]["reason"] == "stuck"
    assert Path(errors[0]["frame"]).exists()
    trace = Path(errors[0]["trace"])
    assert trace.parent == tmp_path / "traces"
    report = json.loads((trace / "trace.json").read_text(encoding="utf-8"))
    assert report["reason"] == "stuck"
    assert report["frames"][0]["index"] == 1
    assert (trace / report["frames"][0]["image"]).exists()
    assert not (tmp_path / "events.jsonl").exists()


def test_clear_output_removes_logs_and_captures_but_keeps_settings(tmp_path: Path):
    output = tmp_path / "output"
    output.mkdir()
    (output / "events.jsonl").write_text("event", encoding="utf-8")
    (output / "paused_20261114_120000.png").write_bytes(b"image")
    (tmp_path / "settings.json").write_text("settings", encoding="utf-8")

    clear_output(output)
    clear_output(output)

    assert not output.exists()
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == "settings"


def test_session_settings_are_saved_and_loaded(tmp_path: Path):
    settings = tmp_path / "GameTool" / "settings.json"

    save_settings(settings, DesktopSettings(2750, 7500, 3, True, "never"))

    assert load_settings(settings) == DesktopSettings(2750, 7500, 3, True, "never")
    settings.write_text("broken", encoding="utf-8")
    assert load_settings(settings) == DesktopSettings()
    assert DesktopSettings().retreat_at == "red"
    settings.write_text('{"click_timeout_ms": 2750}', encoding="utf-8")
    assert load_settings(settings) == DesktopSettings(2750, 5000, 1, False, "red")
