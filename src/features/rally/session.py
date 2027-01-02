from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from time import monotonic
from typing import Any
from uuid import uuid4

from gametool.core import Frame
from gametool.desktop.adapters import AdbClient, AdbDeviceOffline, AdbFrameSource, AdbInput
from gametool.desktop.capture_diagnostics import CaptureTrace
from gametool.desktop.session import (
    DesktopControl,
    data_root,
    discover_ldplayer,
    find_ldplayer_windows,
    publish_worker_event,
    resource_root,
    select_ldplayer_window,
    write_log_event,
)
from gametool.desktop.ticket import SessionReport
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import (
    PostMessageInput,
    WgcSource,
    locate_viewport,
)
from gametool.features.rally.runner import RallyEvent, RallyProgress, RallyRunner
from gametool.features.rally.vision import RallyVision
from gametool.features.rally.windows import RallyWindowInput

WGC_FRAME_WAIT_S = 0.5
WGC_RESTART_AFTER_S = 2.0
WINDOW_TAP_HOLD_S = 0.05
SESSION_RETRY_DELAY_MS = 1000


def run_session_worker(
    control: DesktopControl, publish: Callable[[dict[str, Any]], None], *, progress: RallyProgress | None = None,
    report: SessionReport | None = None,
) -> None:
    if report is None:
        report = SessionReport.for_module(data_root(), "rally")
        report.begin()
    output = report.workdir
    stop = control.stop_event
    if progress is None:
        progress = RallyProgress()
    # Only an explicit Start creates a new recovery budget.
    progress.recovery = None
    retries = 0
    try:
        while not stop.is_set():
            joined_before = progress.joined
            failure = _run_session(control, publish, output, progress, report)
            if failure is None or stop.is_set():
                break
            if progress.joined > joined_before:
                retries = 0
            if retries >= 2:
                break
            retries += 1
            event = {
                "event": "retry", "attempt": retries, "max": 2,
                "delay_ms": SESSION_RETRY_DELAY_MS, "reason": failure,
            }
            report.record(event)
            publish_worker_event(publish, output, event, persist=output == report.output)
            if stop.wait(SESSION_RETRY_DELAY_MS / 1000):
                publish({"event": "stopped"})
                break
    finally:
        report.finish()
        publish({"event": "worker_done"})


def _run_session(
    control: DesktopControl,
    publish: Callable[[dict[str, Any]], None],
    output: Path,
    progress: RallyProgress,
    report: SessionReport,
) -> str | None:
    stop = control.stop_event
    run_id = uuid4().hex
    persist = output == report.output
    trace = CaptureTrace(output, max_frames=3, report=report)
    source: WgcSource | None = None
    vision: RallyVision | None = None

    def log_context() -> dict[str, Any]:
        context: dict[str, Any] = {"at": datetime.now().astimezone().isoformat(), "run_id": run_id}
        if source is not None:
            context.update(
                capture_backend=source.last_backend,
                capture_reason=source.last_capture_reason,
                frame_index=source.index,
                last_wgc_frame_age_ms=round((monotonic() - source.last_frame_at) * 1000),
                wgc_window_valid=source.window_valid,
                wgc_closed=source.closed,
                wgc_error=str(source.error) if source.error is not None else None,
                input_backend=source.last_input_backend,
            )
        return context

    def capture_changed() -> None:
        event = {"event": "rally_capture_change", **log_context()}
        report.record(event)
        write_log_event(output, event, persist=persist)

    def adb_retry(error: AdbDeviceOffline, attempt: int) -> None:
        event = {
            "event": "rally_adb_retry", "reason": str(error), "operation": error.operation,
            "attempt": attempt, **log_context(),
        }
        report.record(event)
        write_log_event(output, event, persist=persist)

    def record_frame(frame: Frame, capture_ms: float) -> None:
        trace.record(frame, source, capture_ms)

    def failure_trace(reason: str) -> dict[str, str]:
        if not trace.frames:
            return {}
        try:
            if vision is not None:
                for frame, metadata in trace.frames:
                    button = vision.confirm_point(frame)
                    metadata["confirm_point"] = [button.x, button.y] if button else None
                    metadata["rally_screen"] = vision.screen(frame)
            return {"trace": str(trace.save(reason).relative_to(output))}
        except Exception as error:  # noqa: BLE001 - trace failure must not replace the worker error
            return {"trace_error": str(error)}

    def emit(event: RallyEvent) -> None:
        assert source is not None
        payload: dict[str, Any] = {
            "event": "rally_update",
            "kind": event.kind,
            "message": event.message,
            "joined": event.joined,
            "last_join_at": event.last_join_at.isoformat() if event.last_join_at else None,
            "capture_backend": source.last_backend,
        }
        if event.input is not None:
            payload["input"] = event.input
        trace.add_event(payload)
        evidence = {}
        if event.kind in ("paused", "join_failed", "unconfirmed"):
            evidence = failure_trace(event.message)
        event_data = {**payload, **log_context(), **evidence}
        report.record(event_data)
        write_log_event(output, event_data, persist=persist)
        publish(payload)

    try:
        adb_path, serial, title = discover_ldplayer()
        window = select_ldplayer_window(find_ldplayer_windows())
        viewport = locate_viewport(root_hwnd=window.hwnd)
        locator = PinnedViewport(viewport)
        adb = AdbClient(str(adb_path), serial)
        fallback = AdbFrameSource(adb)
        source = WgcSource(
            viewport, locator=locator, fallback=fallback,
            frame_wait_s=WGC_FRAME_WAIT_S, restart_after_s=WGC_RESTART_AFTER_S,
        )
        source.capture_change_observer = capture_changed
        controller = RallyWindowInput(
            source,
            locator,
            PostMessageInput(viewport, delay_s=WINDOW_TAP_HOLD_S),
            AdbInput(adb, fallback),
            stop,
        )
        vision = RallyVision(resource_root() / "assets")
        report.record({"event": "device", **log_context()})
        publish({"event": "device", "title": title, "serial": serial})
        try:
            source.start()
            RallyRunner(
                source, controller, vision, stop=stop, emit=emit,
                on_adb_retry=adb_retry, on_frame=record_frame, progress=progress,
            ).run()
        finally:
            source.stop()
    except Exception as error:  # noqa: BLE001 - forward worker errors to Tk
        payload = {"event": "error", "reason": str(error)}
        details = {**log_context(), **failure_trace(str(error))}
        if isinstance(error, AdbDeviceOffline):
            details["operation"] = error.operation
        report.record({**payload, **details}, error)
        publish_worker_event(
            lambda event: publish(payload if event.get("run_id") == run_id else event),
            output, {**payload, **details}, error,
            persist=persist,
        )
        return str(error)
    # A deliberate pause must not replay input by launching another runner.
    return None
