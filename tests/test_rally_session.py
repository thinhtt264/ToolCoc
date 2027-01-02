import json
from pathlib import Path
from subprocess import CompletedProcess
from threading import Event
from time import monotonic
from types import SimpleNamespace

import cv2
import pytest
from gametool.desktop import adapters
from gametool.desktop.windows import Viewport, WgcSource
from gametool.features.rally import runner as rally_runner
from gametool.features.rally import session

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("adb_recovers", [True, False])
def test_worker_replays_rally_popup_after_wgc_timeout_and_adb_offline(monkeypatch, tmp_path, adb_recovers):
    fixtures = ROOT / "tests/fixtures/rally"
    popup = (fixtures / "attack_complete.png").read_bytes()
    viewport = Viewport(2, "", 0, 0, 557, 988)
    stop = Event()
    published = []
    adb_commands = []
    taps = []

    class ReplayCapture(WgcSource):
        def start(self):
            self.running = True
            self.pending = cv2.imread(str(fixtures / "map.png")), monotonic()

    def run_adb(command, **kwargs):
        args = command[3:]
        adb_commands.append(args)
        if args == ["get-state"]:
            return CompletedProcess(command, 0, b"device", b"")
        if args[:2] == ["exec-out", "screencap"]:
            capture_count = adb_commands.count(args)
            assert capture_count <= 7, "Popup was not confirmed"
            if capture_count == 1:
                return CompletedProcess(command, 1, b"", b"error: device offline")
            return CompletedProcess(command, 0, popup, b"")
        if args[:3] == ["shell", "input", "tap"]:
            if not adb_recovers or adb_commands.count(args) == 1:
                return CompletedProcess(command, 1, b"", b"adb: device offline")
            taps.append(tuple(map(int, args[3:])))
            stop.set()
            return CompletedProcess(command, 0, b"", b"")
        raise AssertionError(args)

    monkeypatch.setattr(session, "data_root", lambda: tmp_path)
    monkeypatch.setattr(session, "resource_root", lambda: ROOT)
    monkeypatch.setattr(session, "discover_ldplayer", lambda: (Path("adb"), "test-device", "LDPlayer"))
    monkeypatch.setattr(session, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=1)])
    monkeypatch.setattr(session, "locate_viewport", lambda **_: viewport)
    monkeypatch.setattr(session, "PinnedViewport", lambda expected: lambda: expected)
    monkeypatch.setattr(session, "WgcSource", ReplayCapture)
    monkeypatch.setattr(session, "WGC_RESTART_AFTER_S", 60)
    monkeypatch.setattr(adapters.subprocess, "run", run_adb)
    monkeypatch.setattr(rally_runner, "ADB_RETRY_DELAY_S", 0)
    monkeypatch.setattr("gametool.observability.report_failure", lambda *_: None)

    def publish(event):
        published.append(event)
        if not adb_recovers and event["event"] == "error":
            stop.set()

    session.run_session_worker(SimpleNamespace(stop_event=stop), publish)

    events_path = tmp_path / "rally/output/events.jsonl"
    events = [json.loads(line) for line in events_path.read_text().splitlines()]
    assert [event["event"] for event in events[:3]] == [
        "rally_capture_change", "rally_adb_retry", "rally_adb_retry",
    ]
    assert events[0]["capture_reason"] == "wgc_timeout"
    assert [event["operation"] for event in events[1:3]] == ["exec-out", "tap"]
    assert [event["attempt"] for event in events[1:3]] == [1, 2]
    assert len({event["run_id"] for event in events}) == 1
    assert all(event["at"] for event in events)
    assert all("capture_reason" not in event and "run_id" not in event for event in published)
    if adb_recovers:
        assert len(taps) == 1
        x, y = taps[0]
        assert 265 <= x <= 290 and 805 <= y <= 850
        assert events[3]["capture_backend"] == events[3]["input_backend"] == "adb"
        assert events[3]["input"]["point"] == [269, 802]
        assert events[3]["input"]["frame_index"] == events[3]["frame_index"]
        assert events[3]["input"]["age_ms"] >= 0
        assert [event["event"] for event in published] == [
            "device", "rally_update", "rally_update", "worker_done",
        ]
        assert published[1]["message"] == "Đang xác nhận popup"
        assert not (events_path.parent / "traces").exists()
    else:
        assert not taps
        assert published[1] == {"event": "error", "reason": "adb: device offline"}
        error = json.loads((events_path.parent / "errors.jsonl").read_text())
        assert error["operation"] == "tap"
        trace_dir = events_path.parent / error["trace"]
        frames = json.loads((trace_dir / "trace.json").read_text())["frames"]
        assert len(frames) == 3
        assert frames[-1]["confirm_point"] == [269, 802]
        assert frames[-1]["backend"] == "adb"
        assert all((trace_dir / frame["image"]).is_file() for frame in frames)


@pytest.mark.parametrize("stop_on_retry", [True, False])
def test_worker_restarts_failed_sessions_with_shared_progress(monkeypatch, tmp_path, stop_on_retry):
    stop = Event()
    progress = rally_runner.RallyProgress()
    attempts = []
    published = []

    def run_attempt(control, publish, output, attempt_progress, report):
        assert attempt_progress is progress
        attempts.append(progress.joined)
        if len(attempts) == 2:
            progress.joined += 1
        return "Capture unavailable"

    def publish(event):
        published.append(event)
        if stop_on_retry and event["event"] == "retry":
            stop.set()

    monkeypatch.setattr(session, "data_root", lambda: tmp_path)
    monkeypatch.setattr(session, "_run_session", run_attempt)
    monkeypatch.setattr(session, "SESSION_RETRY_DELAY_MS", 0)
    session.run_session_worker(SimpleNamespace(stop_event=stop), publish, progress=progress)

    retries = [event["attempt"] for event in published if event["event"] == "retry"]
    if stop_on_retry:
        assert attempts == [0]
        assert retries == [1]
        assert published[-2] == {"event": "stopped"}
    else:
        assert attempts == [0, 0, 1, 1]
        assert retries == [1, 1, 2]
    assert [event["event"] for event in published].count("worker_done") == 1
    assert published[-1] == {"event": "worker_done"}


def test_pause_does_not_restart_the_same_recovery(monkeypatch, tmp_path):
    published = []
    attempts = []
    viewport = Viewport(2, "", 0, 0, 557, 988)
    class StalledRunner:
        def __init__(self, *args, **kwargs):
            self.emit = kwargs["emit"]

        def run(self):
            attempts.append(1)
            self.emit(rally_runner.RallyEvent("paused", "Recovery timed out", 0, None))

    monkeypatch.setattr(session, "data_root", lambda: tmp_path)
    monkeypatch.setattr(session, "resource_root", lambda: ROOT)
    monkeypatch.setattr(session, "discover_ldplayer", lambda: (Path("adb"), "test-device", "LDPlayer"))
    monkeypatch.setattr(session, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=1)])
    monkeypatch.setattr(session, "locate_viewport", lambda **_: viewport)
    monkeypatch.setattr(session, "WgcSource", lambda *args, **kwargs: SimpleNamespace(
        start=lambda: None, stop=lambda: None, last_backend="wgc", last_capture_reason=None,
        index=1, last_frame_at=monotonic(), window_valid=True, closed=False, error=None,
        last_input_backend="window",
    ))
    monkeypatch.setattr(session, "SESSION_RETRY_DELAY_MS", 0)
    monkeypatch.setattr(session, "RallyRunner", StalledRunner)
    session.run_session_worker(SimpleNamespace(stop_event=Event()), published.append)
    assert any(event.get("kind") == "paused" for event in published)
    assert len(attempts) == 1
