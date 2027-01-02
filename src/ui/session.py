"""Controls shared by the active desktop session."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

from gametool.desktop.adapters import AdbClient
from gametool.desktop.session import (
    DisplayConfigurationError,
    checked_framebuffer,
    data_root,
    discover_ldplayer,
    pin_ldplayer,
)
from gametool.desktop.ticket import SessionReport
from gametool.features.campaign.metrics import CampaignMetrics
from gametool.observability import track_module_started

if TYPE_CHECKING:
    import tkinter as tk

    from gametool.desktop.session import DesktopControl
    from gametool.ui.app import GameToolWindow


def active_control(self: GameToolWindow) -> DesktopControl:
    module = getattr(self, "active_module", "artifact_adventure")
    if module == "fishing":
        return self.fishing_control
    if module == "campaign":
        return self.campaign_control
    if module == "rally":
        return self.rally_control
    return self.control


def active_status(self: GameToolWindow) -> tk.StringVar:
    module = getattr(self, "active_module", "artifact_adventure")
    if module == "fishing":
        return self.fishing_status_var
    if module == "campaign":
        return self.campaign_status_var
    if module == "rally":
        return self.rally_status_var
    return self.status_var


def starts_blocked(self: GameToolWindow) -> bool:
    lock = getattr(self, "_update_lock", None)
    return bool(getattr(self, "_update_blocked", False) or (lock is not None and lock.active()))


def set_start_buttons(self: GameToolWindow, state: str) -> None:
    if starts_blocked(self):
        state = "disabled"
    if hasattr(self, "treasure_button"):
        if self._treasure_tracking():
            state = "disabled"
        else:
            self.treasure_button.configure(state=state)
    self.start_button.configure(state=state)
    if hasattr(self, "fishing_start_button"):
        self.fishing_start_button.configure(state=state)
    if hasattr(self, "rally_start_button"):
        self.rally_start_button.configure(state=state)
    if hasattr(self, "campaign_start_button"):
        self.campaign_start_button.configure(state=state)


def stop(self: GameToolWindow) -> None:
    self._active_control().stop_event.set()
    module = getattr(self, "active_module", "artifact_adventure")
    if module == "fishing":
        stop_button = self.fishing_stop_button
    elif module == "rally":
        stop_button = self.rally_stop_button
    elif module == "campaign":
        stop_button = self.campaign_stop_button
        self.campaign_pinball_button.configure(state="normal")
    else:
        stop_button = self.stop_button
    stop_button.configure(state="disabled")
    self._active_status().set("Đang dừng...")
    self.append_log("Stop", "Đang chờ thao tác hiện tại kết thúc")


def start_checked_worker(
    self: GameToolWindow, target: Callable[[], None], name: str, stop_event: threading.Event
) -> None:
    if starts_blocked(self):
        return
    module = getattr(self, "active_module", None)
    selected = getattr(self, "ldplayer_target", None)
    report = None
    if module is not None:
        report = SessionReport.for_module(data_root(), module)
        if not hasattr(self, "_reports"):
            self._reports = {}
        self._reports[module] = report
        log = getattr(self, "log" if module == "artifact_adventure" else f"{module}_log", None)
        if log is not None:
            log.delete(*log.get_children())

    def finish_preflight(outcome: str) -> None:
        if module == "campaign":
            metrics = CampaignMetrics(report.workdir if report is not None else data_root() / "campaign/output")
            if report is not None:
                metrics.run = report.run
                metrics.report = report
            metrics.outcome = outcome
            self.messages.put(
                {"event": "campaign_monitor", "saved": metrics.finish(), "run": metrics.run}
            )
        if report is not None:
            report.finish()
        self.messages.put({"event": "worker_done"})

    def run() -> None:
        if report is not None:
            report.begin(transient=True)
        try:
            adb_path, serial, _title = discover_ldplayer()
            adb = AdbClient(str(adb_path), serial)
            density = adb.display_density()
            size = checked_framebuffer(adb, density)
            if report is not None:
                report.record({"event": "preflight", "raw_size": size, "density": density})
        except Exception as error:  # noqa: BLE001 - show failed preflight in the GUI
            event = (
                error.event()
                if isinstance(error, DisplayConfigurationError)
                else {"event": "preflight_error", "reason": str(error)}
            )
            if report is not None:
                report.record(event, error)
            self.messages.put(event)
            finish_preflight("preflight_error")
            return
        if stop_event.is_set() or starts_blocked(self):
            if report is not None:
                report.record({"event": "stopped"})
            self.messages.put({"event": "stopped"})
            finish_preflight("stopped")
            return
        if module is not None:
            track_module_started(module, scheduled=False)
        target()

    def run_on_target() -> None:
        with pin_ldplayer(selected):
            run()

    self.worker = threading.Thread(target=run_on_target, name=name, daemon=False)
    self.worker.start()
