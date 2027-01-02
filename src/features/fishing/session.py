from __future__ import annotations

import sys
import traceback
from collections.abc import Callable
from typing import Any

from gametool.core import InputController
from gametool.desktop.adapters import AdbClient, AdbFrameSource, AdbInput
from gametool.desktop.session import (
    DesktopControl,
    DisplayConfigurationError,
    checked_framebuffer,
    data_root,
    discover_ldplayer,
    find_ldplayer_windows,
    publish_worker_event,
    resource_root,
    run_repeated_sessions,
    run_session,
    select_ldplayer_window,
    wait_for_start,
)
from gametool.desktop.ticket import SessionReport
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import (
    PostMessageInput,
    WgcSource,
    WindowOrAdbInput,
    locate_viewport,
)
from gametool.features.artifact_adventure.compile import compile_runner
from gametool.features.fishing.runner import FishingBaitBudget, FishingBaitReader, FishingRunner


def run_session_worker(
    control: DesktopControl, publish: Callable[[dict[str, Any]], None],
    report: SessionReport | None = None,
) -> None:
    if report is None:
        report = SessionReport.for_module(data_root(), "fishing")
        report.begin()
    output = report.workdir
    persist = output == report.output
    home_confirmed = False

    def emit(event: dict[str, Any]) -> None:
        nonlocal home_confirmed
        if event["event"] == "session_end":
            home_confirmed = event.get("reason") == "returned_to_home"
        report.record(event)
        publish_worker_event(publish, output, event, persist=persist)

    try:
        adb_path, serial, title = discover_ldplayer()
        settings = control.settings()
        bait_budget = FishingBaitBudget(FishingBaitReader(), settings.bait_stop_at)
        emit({"event": "device", "title": title, "serial": serial, "bait_stop_at": settings.bait_stop_at})
        adb = AdbClient(str(adb_path), serial)
        density = adb.display_density()
        fast_capture = sys.platform == "win32"
        source: AdbFrameSource | WgcSource
        controller: InputController
        framebuffer_size = checked_framebuffer(adb, density) if fast_capture else None
        if fast_capture:
            window = select_ldplayer_window(find_ldplayer_windows())
            viewport = locate_viewport(root_hwnd=window.hwnd)
            fallback = AdbFrameSource(adb)
            source = WgcSource(viewport, locator=PinnedViewport(viewport), fallback=fallback)
            controller = WindowOrAdbInput(
                source, PostMessageInput(viewport, delay_s=0.01), AdbInput(adb, fallback)
            )
        else:
            source = AdbFrameSource(adb)
            controller = AdbInput(adb, source)
        base = resource_root()
        runner = compile_runner(
            base / "config/fishing.yaml",
            base / "assets",
            adb,
            source,
            control,
            controller=controller,
        )
        if not isinstance(runner, FishingRunner):
            raise TypeError("Expected a fishing flow")
        runner.bait_budget = bait_budget
        make_runner = runner.new_round

        def run_once() -> str:
            nonlocal home_confirmed
            home_confirmed = False
            try:
                return run_session(
                    source,
                    make_runner,
                    control,
                    emit,
                    output,
                    density,
                    framebuffer_size=framebuffer_size,
                    manage_source=False,
                    report=report,
                )
            except Exception:
                source.stop()
                source.start()
                raise

        def wait_until_ready() -> bool:
            nonlocal home_confirmed
            if home_confirmed:
                home_confirmed = False
                return True
            try:
                return wait_for_start(
                    source,
                    make_runner,
                    control,
                    verify_resolution=not fast_capture,
                    density=density,
                    output=output,
                    emit=emit,
                    manage_source=False,
                    report=report,
                )
            except Exception:
                source.stop()
                source.start()
                raise

        source.start()
        try:
            run_repeated_sessions(
                run_once,
                wait_until_ready,
                control,
                emit,
                max_consecutive_failures=2,
            )
        finally:
            source.stop()
    except DisplayConfigurationError as error:
        report.record(error.event(), error)
        publish(error.event())
    except Exception as error:  # noqa: BLE001 - surface worker failures in the GUI
        report.record({"event": "error", "reason": str(error)}, error)
        publish_worker_event(
            publish,
            output,
            {"event": "error", "reason": str(error), "traceback": traceback.format_exc()},
            error,
            persist=persist,
        )
    finally:
        report.finish()
        publish({"event": "worker_done"})
