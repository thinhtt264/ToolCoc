from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, cast

import cv2
from gametool.core import Frame, InputController, Point, TextInputController, ZoomInputController
from gametool.desktop.adapters import AdbClient
from gametool.desktop.capture_diagnostics import CaptureMonitor, CaptureTrace
from gametool.desktop.ticket import SessionReport
from gametool.display_profiles import DISPLAY_PROFILES, DisplayProfile
from gametool.features.artifact_adventure.engine import Runner
from gametool.features.fishing.runner import FishingRunner


@dataclass(frozen=True)
class LdWindow:
    hwnd: int
    title: str
    pid: int
    executable: Path


@dataclass
class _LdPlayerRun:
    window: LdWindow | None
    framebuffer: tuple[int, int] | None = None


_ldplayer_run: ContextVar[_LdPlayerRun | None] = ContextVar("_ldplayer_run", default=None)


@contextmanager
def pin_ldplayer(window: LdWindow | None) -> Iterator[None]:
    """Keep preflight, capture and input on one window for the lifetime of a run."""
    token = _ldplayer_run.set(_LdPlayerRun(window))
    try:
        yield
    finally:
        _ldplayer_run.reset(token)


def select_ldplayer_window(windows: list[LdWindow]) -> LdWindow:
    run = _ldplayer_run.get()
    if run is not None and (selected := run.window) is not None:
        for window in windows:
            if (window.hwnd, window.pid, window.executable) == (
                selected.hwnd,
                selected.pid,
                selected.executable,
            ):
                return window
        raise ValueError("Cửa sổ LDPlayer đã chọn không còn mở. Hãy chọn lại trong menu LDPlayer.")
    if len(windows) != 1:
        if run is not None:
            if windows:
                raise ValueError("Có nhiều cửa sổ LDPlayer. Hãy chọn một cửa sổ trong menu LDPlayer.")
            raise ValueError("Không tìm thấy cửa sổ LDPlayer đang mở.")
        raise ValueError(f"Expected one running LDPlayer window, found {len(windows)}")
    window = windows[0]
    if run is not None:
        run.window = window
    return window


@dataclass(frozen=True)
class LdInstance:
    index: int
    title: str
    hwnd: int
    pid: int


class StopRequested(RuntimeError):
    pass


class StopAwareInput:
    def __init__(self, inner: InputController, stopped: threading.Event):
        self.inner, self.stopped = inner, stopped

    def tap(self, point: Point) -> None:
        if self.stopped.is_set():
            raise StopRequested("Stop requested before tap")
        self.inner.tap(point)

    def replace_text(self, point: Point, value: str) -> None:
        if self.stopped.is_set():
            raise StopRequested("Stop requested before text input")
        if not isinstance(self.inner, TextInputController):
            raise TypeError("Text input is unavailable")
        self.inner.replace_text(point, value)

    def zoom_out(self) -> None:
        if self.stopped.is_set():
            raise StopRequested("Stop requested before zoom")
        if not isinstance(self.inner, ZoomInputController):
            raise TypeError("Zoom input is unavailable")
        self.inner.zoom_out()

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        if self.stopped.is_set():
            raise StopRequested("Stop requested before swipe")
        self.inner.swipe(start, end, duration_ms)


def is_ldplayer_process(executable: Path) -> bool:
    return executable.name.lower() in {
        "dnplayer.exe",
        "ldplayer.exe",
        "ldplayer9.exe",
        "ldplayer14.exe",
    }


def parse_adb_devices(output: str) -> list[str]:
    return [
        fields[0]
        for line in output.splitlines()
        if len(fields := line.split()) >= 2 and fields[1] == "device"
    ]


def parse_ldconsole_list2(output: str) -> list[LdInstance]:
    instances = []
    for line in output.splitlines():
        fields = line.strip().split(",")
        if len(fields) < 6 or fields[4] != "1":
            continue
        try:
            instances.append(LdInstance(int(fields[0]), fields[1], int(fields[2]), int(fields[5])))
        except ValueError:
            continue
    return instances


def select_ldplayer_serial(
    windows: list[LdWindow], devices: list[str], instances: list[LdInstance]
) -> str:
    if len(windows) != 1:
        raise ValueError(f"Expected one running LDPlayer window, found {len(windows)}")
    window = windows[0]
    matches = [item for item in instances if item.hwnd == window.hwnd]
    if not matches:
        matches = [item for item in instances if item.pid == window.pid]
    if len(matches) != 1:
        raise ValueError("Could not identify the LDPlayer instance from ldconsole list2")
    index = matches[0].index
    for serial in (f"emulator-{5554 + 2 * index}", f"127.0.0.1:{5555 + 2 * index}"):
        if serial in devices:
            return serial
    raise ValueError("LDPlayer ADB device is not connected")


def find_ldplayer_windows() -> list[LdWindow]:
    if sys.platform != "win32":
        raise RuntimeError("LDPlayer discovery requires Windows")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    found: dict[int, LdWindow] = {}

    def visit(hwnd: int, _parameter: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if not length:
            return True
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, length + 1)
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        process = kernel32.OpenProcess(0x1000, False, pid.value)
        if not process:
            return True
        try:
            path_buffer = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(path_buffer))
            if not kernel32.QueryFullProcessImageNameW(process, 0, path_buffer, ctypes.byref(size)):
                return True
            executable = Path(path_buffer.value)
        finally:
            kernel32.CloseHandle(process)
        if is_ldplayer_process(executable):
            found[pid.value] = LdWindow(hwnd, title_buffer.value, pid.value, executable)
        return True

    user32.EnumWindows(callback_type(visit), 0)
    return list(found.values())


def resource_root() -> Path:
    frozen_root = getattr(sys, "_MEIPASS", None)
    return Path(frozen_root) if frozen_root else Path(__file__).resolve().parents[2]


def data_root() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "GameTool"
    base = os.environ.get("LOCALAPPDATA")
    return (Path(base) if base else Path.home() / ".local" / "share") / "GameTool"


def clear_output(output: Path) -> None:
    if output.exists():
        shutil.rmtree(output)


def write_log_event(
    output: Path, event: dict[str, Any], exception: Exception | None = None, *, persist: bool = True
) -> None:
    kind = event["event"]
    if persist:
        output.mkdir(parents=True, exist_ok=True)
        filename = (
            "errors.jsonl"
            if kind in ("error", "pause", "retry", "retry_exhausted", "assets_rollback")
            else "events.jsonl"
        )
        with (output / filename).open("a", encoding="utf-8") as log:
            log.write(json.dumps(event, ensure_ascii=False) + "\n")
    if kind in (
        "error",
        "pause",
        "retry_exhausted",
        "assets_rollback",
        "campaign_worker_retry",
        "update_error",
        "campaign_runtime_error",
    ) or kind.endswith("_timeout"):
        from gametool.observability import report_failure

        report_failure(output, event, data_root(), exception)


def publish_worker_event(
    publish: Callable[[dict[str, Any]], None],
    output: Path,
    event: dict[str, Any],
    exception: Exception | None = None,
    *,
    persist: bool = True,
) -> None:
    if event["event"] in ("error", "retry", "retry_exhausted", "assets_rollback"):
        try:
            write_log_event(output, event, exception, persist=persist)
        except OSError as error:
            publish({"event": "error", "reason": f"Could not save log: {error}"})
    publish(event)


def find_adb() -> Path:
    candidates = [
        resource_root() / "adb.exe",
        Path(sys.executable).resolve().parent / "adb.exe",
    ]
    configured = os.environ.get("ADB_PATH")
    if configured:
        candidates.append(Path(configured))
    discovered = shutil.which("adb")
    if discovered:
        candidates.append(Path(discovered))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("adb.exe not found in the bundle or ADB_PATH")


def discover_ldplayer() -> tuple[Path, str, str]:
    window = select_ldplayer_window(find_ldplayer_windows())
    console = next(
        (
            path
            for directory in (window.executable.parent, window.executable.parent.parent)
            for name in ("ldconsole.exe", "dnconsole.exe")
            if (path := directory / name).is_file()
        ),
        None,
    )
    if console is None:
        raise FileNotFoundError("ldconsole.exe or dnconsole.exe not found beside LDPlayer")
    adb = find_adb()
    listed = subprocess.run(
        [str(console), "list2"],
        cwd=console.parent,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if listed.returncode:
        raise RuntimeError(listed.stderr.strip() or "ldconsole list2 failed")
    devices = subprocess.run(
        [str(adb), "devices"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=10,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if devices.returncode:
        raise RuntimeError(devices.stderr.strip() or "adb devices failed")
    serial = select_ldplayer_serial(
        [window], parse_adb_devices(devices.stdout), parse_ldconsole_list2(listed.stdout)
    )
    return adb, serial, window.title


class DisplayConfigurationError(ValueError):
    def event(self) -> dict[str, str]:
        return {
            "event": "preflight_error",
            "reason": str(self).split("\n", 1)[0],
            "alert": str(self),
        }


def check_resolution(width: int, height: int, density: int | None = None) -> DisplayProfile:
    profile = DISPLAY_PROFILES.get((width, height))
    if profile is not None and (density is None or density == profile.dpi):
        return profile
    actual = f"{width}×{height}"
    if density is not None:
        actual += f" · {density} DPI"
    supported = "\n".join(
        f"• {w}×{h} · {item.dpi} DPI" for (w, h), item in DISPLAY_PROFILES.items()
    )
    raise DisplayConfigurationError(
        f"GameTool không hỗ trợ cấu hình {actual}.\n\n"
        f"Chỉ hỗ trợ màn hình dọc với các cấu hình sau\n{supported}\n\n"
        "Chọn đúng độ phân giải và DPI trong cài đặt LDPlayer, "
        "khởi động lại giả lập rồi bấm Start."
    )


def checked_framebuffer(adb: AdbClient, density: int) -> tuple[int, int]:
    """Reuse the Android size from preflight when Windows captures a scaled window."""
    run = _ldplayer_run.get()
    size = run.framebuffer if run and run.framebuffer else adb.framebuffer_size()
    check_resolution(*size, density)
    if run is not None:
        run.framebuffer = size
    return size


@dataclass(frozen=True)
class DesktopSettings:
    click_timeout_ms: int = 5000
    session_interval_ms: int = 5000
    run_count: int = 1
    run_forever: bool = False
    retreat_at: Literal["yellow", "red", "never"] = "red"
    bait_stop_at: int | None = None


@dataclass(frozen=True)
class CampaignSettings:
    return_to_pinball: bool = False

    @classmethod
    def load(cls, path: Path) -> CampaignSettings:
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        return cls(isinstance(values, dict) and values.get("return_to_pinball") is True)


@dataclass(frozen=True)
class FishingSettings:
    bait_stop_at: int | None = None

    @classmethod
    def parse(cls, value: str) -> FishingSettings:
        try:
            limit = int(value) if value.strip() else None
        except ValueError as error:
            raise ValueError("Bait limit must be a nonnegative integer") from error
        if limit is not None and limit < 0:
            raise ValueError("Bait limit must be a nonnegative integer")
        return cls(limit)

    @classmethod
    def load(cls, path: Path) -> FishingSettings:
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(values, dict) and values.get("bait_stop_at") is not None:
                return cls.parse(str(values["bait_stop_at"]))
        except (OSError, ValueError):
            pass
        return cls()


class DesktopControl:
    def __init__(
        self,
        timeout_ms: int = 5000,
        stop_event: threading.Event | None = None,
        session_interval_ms: int = 5000,
        run_count: int = 1,
        run_forever: bool = False,
        retreat_at: Literal["yellow", "red", "never"] = "red",
        bait_stop_at: int | None = None,
    ):
        self.timeout_ms = timeout_ms
        self.session_interval_ms = session_interval_ms
        self.run_count = run_count
        self.run_forever = run_forever
        self.retreat_at = retreat_at
        self.bait_stop_at = bait_stop_at
        self.stop_event = stop_event or threading.Event()
        self._runner: Runner | None = None
        self._lock = threading.Lock()

    def apply_timeout_ms(self, value: str) -> int:
        try:
            parsed = int(value.strip())
        except ValueError as error:
            raise ValueError("Click timeout must be an integer in ms") from error
        if not 100 <= parsed <= 120000:
            raise ValueError("Click timeout must be between 100 and 120000 ms")
        with self._lock:
            self.timeout_ms = parsed
            if self._runner is not None:
                self._runner.change_timeout_s = parsed / 1000
        return parsed

    def apply_options(
        self,
        timeout: str,
        interval: str,
        count: str,
        forever: bool,
        retreat_at: str | None = None,
        bait_stop_at: str | None = None,
    ) -> DesktopSettings:
        try:
            timeout_ms = int(timeout.strip())
        except ValueError as error:
            raise ValueError("Click timeout must be an integer in ms") from error
        if not 100 <= timeout_ms <= 120000:
            raise ValueError("Click timeout must be between 100 and 120000 ms")
        try:
            interval_ms = int(interval.strip())
        except ValueError as error:
            raise ValueError("Session interval must be an integer in ms") from error
        if not 0 <= interval_ms <= 3600000:
            raise ValueError("Session interval must be between 0 and 3600000 ms")
        try:
            run_count = int(count.strip())
        except ValueError as error:
            raise ValueError("Run count must be an integer") from error
        if not 1 <= run_count <= 10000:
            raise ValueError("Run count must be between 1 and 10000")
        if not isinstance(forever, bool):
            raise TypeError("Run forever must be a checkbox value")
        retreat = self.retreat_at if retreat_at is None else retreat_at
        if retreat not in ("yellow", "red", "never"):
            raise ValueError("Retreat mode must be yellow, red or never")
        bait_limit = FishingSettings.parse(bait_stop_at or "").bait_stop_at
        with self._lock:
            self.timeout_ms = timeout_ms
            self.session_interval_ms = interval_ms
            self.run_count = run_count
            self.run_forever = forever
            self.retreat_at = cast(Literal["yellow", "red", "never"], retreat)
            self.bait_stop_at = bait_limit
            if self._runner is not None:
                self._runner.change_timeout_s = timeout_ms / 1000
                self._runner.retreat_at = self.retreat_at
            return DesktopSettings(
                timeout_ms, interval_ms, run_count, forever, self.retreat_at, bait_limit
            )

    def settings(self) -> DesktopSettings:
        with self._lock:
            return DesktopSettings(
                self.timeout_ms,
                self.session_interval_ms,
                self.run_count,
                self.run_forever,
                self.retreat_at,
                self.bait_stop_at,
            )

    def attach(self, runner: Runner) -> None:
        with self._lock:
            self._runner = runner
            runner.change_timeout_s = self.timeout_ms / 1000
            runner.retreat_at = self.retreat_at

    def detach(self) -> None:
        with self._lock:
            self._runner = None


def load_settings(path: Path, default_interval_ms: int = 5000) -> DesktopSettings:
    try:
        values = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(values, dict):
            raise TypeError("Invalid settings file")
        control = DesktopControl()
        return control.apply_options(
            str(values.get("click_timeout_ms", 5000)),
            str(values.get("session_interval_ms", default_interval_ms)),
            str(values.get("run_count", 1)),
            values.get("run_forever", False),
            values.get("retreat_at", "red"),
            str(values["bait_stop_at"]) if values.get("bait_stop_at") is not None else None,
        )
    except (OSError, TypeError, ValueError, json.JSONDecodeError):
        return DesktopSettings(session_interval_ms=default_interval_ms)


def save_settings(path: Path, settings: DesktopSettings | FishingSettings | CampaignSettings) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(asdict(settings)), encoding="utf-8")
    temporary.replace(path)


class DesktopSource(Protocol):
    raw_width: int
    raw_height: int

    def start(self) -> None: ...

    def latest(self) -> Frame | None: ...

    def stop(self) -> None: ...


def run_session(
    source: DesktopSource,
    make_runner: Callable[[], Runner],
    control: DesktopControl,
    emit: Callable[[dict[str, Any]], None],
    output: Path,
    density: int,
    framebuffer_size: tuple[int, int] | None = None,
    manage_source: bool = True,
    report: SessionReport | None = None,
) -> str:
    trace = CaptureTrace(output, report=report)
    monitor = CaptureMonitor(trace)
    persist = report is None or report.workdir == report.output
    runner: Runner | None = None

    def next_frame() -> Frame | None:
        started = time.monotonic()
        captured = source.latest()
        if captured is None:
            return None
        monitor.observe(captured, source, (time.monotonic() - started) * 1000)
        return captured

    if manage_source:
        source.start()
    try:
        frame = next_frame()
        while frame is None and not control.stop_event.is_set():
            control.stop_event.wait(0.01)
            frame = next_frame()
        if control.stop_event.is_set():
            emit({"event": "stopped"})
            return "stopped"
        assert frame is not None
        width, height = framebuffer_size or (source.raw_width, source.raw_height)
        check_resolution(width, height, density)
        runner = make_runner()
        control.attach(runner)
        emit(
            {
                "event": "ready",
                "resolution": f"{width}x{height}",
                "density": density,
                "timeout_ms": control.timeout_ms,
            }
        )
        output.mkdir(parents=True, exist_ok=True)
        while not control.stop_event.is_set():
            try:
                runner.process(frame)
            except StopRequested:
                emit({"event": "stopped"})
                return "stopped"
            while runner.events:
                event = runner.events.pop(0)
                monitor.record_event(event)
                if event["event"] == "pause":
                    continue
                write_log_event(output, event, persist=persist)
                emit(event)
            if runner.paused_reason:
                screenshot = output / time.strftime("paused_%Y%m%d_%H%M%S.png")
                cv2.imwrite(str(screenshot), frame.image)
                trace_path = trace.save(runner.paused_reason, runner)
                event = {
                    "event": "pause",
                    "reason": runner.paused_reason,
                    "frame": str(screenshot),
                    "trace": str(trace_path),
                }
                write_log_event(output, event, persist=persist)
                emit(event)
                if isinstance(runner, FishingRunner) and runner.paused_reason.startswith("fishing "):
                    return "fishing_error"
                return "paused"
            if runner.finished:
                if isinstance(runner, FishingRunner) and runner.finished_reason == "bait_limit":
                    return "bait_limit"
                emit({"event": "session_end", "reason": runner.finished_reason})
                return "finished"
            frame = next_frame()
            while frame is None and not control.stop_event.is_set():
                control.stop_event.wait(0.01)
                frame = next_frame()
            if control.stop_event.is_set():
                break
            assert frame is not None
            if framebuffer_size is None:
                check_resolution(source.raw_width, source.raw_height, density)
        emit({"event": "stopped"})
        return "stopped"
    except Exception as error:
        if trace.frames:
            try:
                trace_path = trace.save(f"{type(error).__name__}: {error}", runner)
                event = {
                    "event": "capture_diagnostic",
                    "kind": "session_error",
                    "reason": str(error),
                    "trace": str(trace_path),
                }
                write_log_event(output, event, persist=persist)
                emit(event)
            except OSError:
                pass
        raise
    finally:
        control.detach()
        if manage_source:
            source.stop()


def wait_for_start(
    source: DesktopSource,
    make_runner: Callable[[], Runner],
    control: DesktopControl,
    verify_resolution: bool = True,
    output: Path | None = None,
    emit: Callable[[dict[str, Any]], None] | None = None,
    manage_source: bool = True,
    density: int | None = None,
    report: SessionReport | None = None,
) -> bool:
    trace = CaptureTrace(output, report=report) if output is not None else None
    persist = report is None or report.workdir == report.output
    if manage_source:
        source.start()
    try:
        runner = make_runner()
        detector = runner.screens["init"]["detectors"][0]
        deadline = time.monotonic() + 30
        while not control.stop_event.is_set():
            capture_started = time.monotonic()
            frame = source.latest()
            if frame is not None and trace is not None:
                captured_at = time.monotonic()
                trace.record(
                    frame, source, (captured_at - capture_started) * 1000, captured_at=captured_at
                )
            if frame is None:
                deadline = time.monotonic() + 30
                control.stop_event.wait(0.01)
                continue
            if verify_resolution:
                check_resolution(source.raw_width, source.raw_height, density)
            if detector.detect(frame) is not None:
                if isinstance(runner, FishingRunner) and runner.result_overlay_since is not None:
                    runner.returned_to_home()
                return True
            if isinstance(runner, FishingRunner) and (
                runner.result.claim_point(frame.image) is not None
                or runner.result.dismiss_point(frame.image) is not None
            ):
                runner.process(frame)
                while runner.events:
                    event = runner.events.pop(0)
                    if trace is not None:
                        trace.add_event(event)
                    if output is not None:
                        write_log_event(output, event, persist=persist)
                    if emit is not None:
                        emit(event)
            if time.monotonic() >= deadline:
                if output is not None:
                    output.mkdir(parents=True, exist_ok=True)
                    screenshot = output / time.strftime("start_timeout_%Y%m%d_%H%M%S.png")
                    if not cv2.imwrite(str(screenshot), frame.image):
                        raise OSError(f"Could not save screenshot: {screenshot}")
                    trace_path = trace.save("start timeout", runner) if trace is not None else None
                    if report is not None:
                        report.record({
                            "event": "start_timeout", "frame": str(screenshot), "trace": str(trace_path)
                        })
                    raise RuntimeError(
                        f"LDPlayer did not return to module start; start timeout frame: {screenshot}; "
                        f"trace: {trace_path}"
                    )
                raise RuntimeError("LDPlayer did not return to module start")
        return False
    finally:
        if manage_source:
            source.stop()


def run_repeated_sessions(
    run_once: Callable[[], str],
    wait_until_ready: Callable[[], bool],
    control: DesktopControl,
    emit: Callable[[dict[str, Any]], None],
    max_consecutive_failures: int | None = None,
) -> str:
    if max_consecutive_failures is not None and max_consecutive_failures < 1:
        raise ValueError("Consecutive failure limit must be positive")
    completed = 0
    retries = 0
    needs_ready = False

    def retry_after_failure(reason: str) -> bool:
        nonlocal retries
        if control.stop_event.is_set():
            emit({"event": "stopped"})
            return False
        if max_consecutive_failures is None:
            if retries >= 5:
                emit({"event": "retry_exhausted", "reason": reason, "attempts": retries})
                return False
            retries += 1
            limit = 5
        else:
            retries += 1
            emit(
                {
                    "event": "session_failed",
                    "reason": reason,
                    "consecutive_failures": retries,
                }
            )
            if retries >= max_consecutive_failures:
                emit(
                    {
                        "event": "retry_exhausted",
                        "reason": reason,
                        "attempts": retries,
                        "consecutive_failures": retries,
                    }
                )
                return False
            limit = max_consecutive_failures
        emit({"event": "retry", "reason": reason, "attempt": retries, "max": limit, "delay_ms": 3000})
        if control.stop_event.wait(3):
            emit({"event": "stopped"})
            return False
        return True

    def await_ready() -> str:
        nonlocal retries
        while not control.stop_event.is_set():
            try:
                ready = wait_until_ready()
            except DisplayConfigurationError:
                raise
            except Exception as error:  # noqa: BLE001 - retry unexpected capture failures
                emit({"event": "error", "reason": str(error)})
                if retry_after_failure(str(error)):
                    continue
                return "stopped" if control.stop_event.is_set() else "error"
            if not ready:
                emit({"event": "stopped"})
                return "stopped"
            if max_consecutive_failures is None:
                retries = 0
            return "ready"
        emit({"event": "stopped"})
        return "stopped"

    while not control.stop_event.is_set():
        if needs_ready:
            ready_result = await_ready()
            if ready_result != "ready":
                return ready_result
            needs_ready = False
        try:
            result = run_once()
        except DisplayConfigurationError:
            raise
        except Exception as error:  # noqa: BLE001 - retry unexpected session failures
            emit({"event": "error", "reason": str(error)})
            if retry_after_failure(str(error)):
                needs_ready = max_consecutive_failures is not None
                continue
            return "stopped" if control.stop_event.is_set() else "error"
        if result == "paused" or (max_consecutive_failures is not None and result == "fishing_error"):
            reason = "session paused" if result == "paused" else "fishing session error"
            if retry_after_failure(reason):
                needs_ready = max_consecutive_failures is not None
                continue
            return "stopped" if control.stop_event.is_set() else result
        if result != "finished":
            return result
        retries = 0
        completed += 1
        settings = control.settings()
        emit(
            {
                "event": "run_progress",
                "completed": completed,
                "total": None if settings.run_forever else settings.run_count,
            }
        )
        if not settings.run_forever and completed >= settings.run_count:
            return "finished"
        if settings.session_interval_ms:
            emit({"event": "interval", "interval_ms": settings.session_interval_ms})
            if control.stop_event.wait(settings.session_interval_ms / 1000):
                emit({"event": "stopped"})
                return "stopped"
        needs_ready = True
    emit({"event": "stopped"})
    return "stopped"
