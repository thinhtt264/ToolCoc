from __future__ import annotations

import traceback
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from gametool.desktop.adapters import AdbClient, AdbFrameSource
from gametool.desktop.session import (
    DesktopControl,
    DisplayConfigurationError,
    data_root,
    discover_ldplayer,
    publish_worker_event,
    resource_root,
    run_repeated_sessions,
    run_session,
    wait_for_start,
)
from gametool.desktop.ticket import SessionReport
from gametool.features.artifact_adventure.compile import compile_runner
from gametool.features.artifact_adventure.engine import Runner
from gametool.updater import AssetsInstaller, JsonStateStore


def run_session_worker(
    control: DesktopControl,
    publish: Callable[[dict[str, Any]], None],
    assets_installer: AssetsInstaller,
    update_state: JsonStateStore,
    report: SessionReport | None = None,
) -> None:
    if report is None:
        report = SessionReport.for_module(data_root(), "artifact_adventure")
        report.begin()
    output = report.workdir
    persist = output == report.output

    def emit(event: dict[str, Any]) -> None:
        report.record(event)
        publish_worker_event(publish, output, event, persist=persist)

    try:
        adb_path, serial, title = discover_ldplayer()
        emit({"event": "device", "title": title, "serial": serial})
        report.record({"event": "settings", **asdict(control.settings())})
        adb = AdbClient(str(adb_path), serial)
        density = adb.display_density()
        source = AdbFrameSource(adb)

        def make_runner() -> Runner:
            base = resource_root()
            current = assets_installer.current_paths()

            flow_path, template_root = current or (
                base / "config/artifact_adventure.yaml",
                base / "assets",
            )
            try:
                return compile_runner(flow_path, template_root, adb, source, control)
            except Exception as error:
                if current is None:
                    raise
                previous = assets_installer.rollback_previous()
                update_state.update(assets_version=previous)
                emit({"event": "assets_rollback", "message": str(error), "version": previous})
                flow_path, template_root = assets_installer.current_paths() or (
                    base / "config/artifact_adventure.yaml",
                    base / "assets",
                )
                return compile_runner(flow_path, template_root, adb, source, control)

        run_repeated_sessions(
            lambda: run_session(
                source,
                make_runner,
                control,
                emit,
                output,
                density,
                report=report,
            ),
            lambda: wait_for_start(
                source, make_runner, control, density=density, output=output, report=report
            ),
            control,
            emit,
        )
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
