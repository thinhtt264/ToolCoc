"""Background update actions initiated by the desktop UI."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import traceback
from tkinter import messagebox
from typing import TYPE_CHECKING, Any

from gametool import __version__
from gametool.desktop.session import data_root, write_log_event
from gametool.updater.service import MIGRATION_CHECK_INTERVAL_S
from gametool.updater.windows_installer import WindowsInstaller

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def schedule_migration_check(self: GameToolWindow) -> None:
    def check() -> None:
        if not self._update_in_progress and not self._restarting:
            threading.Thread(
                target=self.updates.check, kwargs={"migration_only": True}, daemon=True
            ).start()
        schedule_migration_check(self)

    self.root.after(MIGRATION_CHECK_INTERVAL_S * 1000, check)


def check_updates(self: GameToolWindow, manual: bool, public_keys: list[bytes]) -> None:
    if self._update_in_progress or self.update_button.instate(["disabled"]):
        return
    if self._assets_restart_pending:
        self._apply_update(retry_restart=True)
        return
    if not public_keys:
        if manual:
            messagebox.showinfo(
                "Cập nhật", "Chưa cấu hình khóa phát hành công khai.", parent=self.root
            )
        return

    def worker() -> None:
        try:
            self.updates.check(manual)
        finally:
            self.messages.put({"event": "update_check_done"})

    threading.Thread(target=worker, daemon=True).start()


def block_sessions(self: GameToolWindow) -> None:
    # Only a new GameTool process may start sessions again.
    if self._update_blocked:
        return
    self._update_blocked = True
    if self.worker is not None and self.worker.is_alive():
        self.stop()
    self._stop_treasure()
    self._refresh_start_buttons()


def _begin_download(self: GameToolWindow) -> None:
    self._update_in_progress = True
    block_sessions(self)
    self.update_button.configure(state="disabled", text="Đang tải cập nhật...")


def _download_update(self: GameToolWindow, kind: str) -> None:
    if self._update_in_progress:
        return
    _begin_download(self)

    def worker() -> None:
        try:
            self.updates.download_release(kind, data_root())
        except Exception as error:  # noqa: BLE001 - report background update failures to GUI
            self.messages.put(
                {
                    "event": "update_error",
                    "message": str(error),
                    "traceback": traceback.format_exc(),
                }
            )

    try:
        if self._update_lock is not None:
            self._update_lock.acquire()
        threading.Thread(target=worker, daemon=True).start()
    except (OSError, RuntimeError) as error:
        handle_event(self, {"event": "update_error", "message": str(error)})


def _apply_update(self: GameToolWindow, *, retry_restart: bool = False) -> None:
    pending = getattr(self, "_pending_update", None)
    if pending is None and not retry_restart:
        return
    workers = (self.worker, self._campaign_preload)
    if any(worker is not None and worker.is_alive() for worker in workers):
        return
    if not self._treasure_idle():
        return
    self._pending_update = None
    self.update_button.configure(state="disabled", text="Đang cài đặt...")
    try:
        if retry_restart and self._update_lock is not None:
            self._update_lock.acquire()
        if pending is not None:
            kind, path = pending
            if kind == "assets":
                self.updates.apply_assets(path, data_root())
                self._assets_restart_pending = True
                version = self.assets_installer.current_version()
                self.version_var.set(f"GameTool v{__version__} · Dữ liệu v{version}")
            elif kind == "app":
                WindowsInstaller(lock=self._update_lock).apply(path)
            else:
                return
        if self._assets_restart_pending:
            self.update_button.configure(text="Đang mở lại GameTool...")
            _launch_updated_app()
        self._restarting = True
        self.root.destroy()
    except Exception as error:  # noqa: BLE001 - keep current installation on update failure
        handle_event(self, {
            "event": "update_error", "message": str(error), "traceback": traceback.format_exc()
        })
    finally:
        if self._update_lock is not None:
            self._update_lock.release()


def _launch_updated_app() -> None:
    args = [sys.executable]
    env = None
    if getattr(sys, "frozen", False):
        env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    else:
        args.extend(["-m", "gametool.gui"])
    # The new window waits for the old window to close and release the update lock.
    subprocess.Popen([*args, "--after-update"], env=env)


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    match event["event"]:
        case "migration_required":
            self._migration = event["migration"]
            self._restarting = True
            block_sessions(self)
            self.close()
        case "update_checking":
            self.update_button.configure(state="disabled", text="Đang kiểm tra...")
        case "update_check_done":
            if not self._update_in_progress and self.update_button.cget("text") == "Đang kiểm tra...":
                self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
        case "update_available" | "update_mandatory":
            if self._update_in_progress:
                return True
            self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
            manifest = event["manifest"]
            notes = "\n".join(manifest.app.notes)
            mandatory = event["event"] == "update_mandatory"
            prompt = f"GameTool v{manifest.app.latest_version} đã có.\n{notes}\n\nCập nhật ngay?"
            accepted = mandatory or messagebox.askyesno(
                "Cập nhật GameTool", prompt, parent=self.root
            )
            if accepted:
                self._download_update("app")
            else:
                self.updates.dismissed.add(manifest.app.latest_version)
        case "assets_available":
            self._download_update("assets")
        case "update_downloading":
            _begin_download(self)
            self.cancel_update_button.configure(state="normal")
            self.append_log("Cập nhật", f"Đang tải {event['kind']}")
        case "update_progress":
            self.update_progress.configure(value=100 * event["done"] / event["total"])
        case "update_ready":
            _begin_download(self)
            self.update_button.configure(text="Đang chờ dừng tool...")
            self.cancel_update_button.configure(state="disabled")
            self._pending_update = (event["kind"], event["path"])
            self._apply_update()
        case "update_current":
            if self._update_in_progress:
                return True
            self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
            self._refresh_start_buttons()
            messagebox.showinfo(
                "Cập nhật",
                f"Bạn đang dùng bản mới nhất (v{event['version']})",
                parent=self.root,
            )
        case "update_blocked":
            block_sessions(self)
            messagebox.showerror("GameTool tạm dừng", event["message"], parent=self.root)
        case "update_error":
            if self._update_lock is not None:
                self._update_lock.release()
            self._update_in_progress = False
            self._pending_update = None
            write_log_event(
                data_root() / "output",
                {
                    "event": "update_error",
                    "reason": event["message"],
                    **({"traceback": event["traceback"]} if "traceback" in event else {}),
                },
            )
            retry_label = "Thử mở lại" if self._assets_restart_pending else "Thử lại"
            self.update_button.configure(state="normal", text=retry_label)
            self.cancel_update_button.configure(state="disabled")
            self.append_log("Cập nhật lỗi", event["message"])
            message = event["message"]
            if self._assets_restart_pending:
                message += "\nBấm Thử mở lại để dùng dữ liệu vừa cập nhật."
            elif self._update_blocked:
                message += "\nHãy thử lại hoặc đóng và mở lại GameTool để tiếp tục."
            messagebox.showerror("Cập nhật lỗi", message, parent=self.root)
        case "assets_applied":
            self.append_log("Dữ liệu", f"Đã cập nhật v{event['version']}")
        case "assets_rollback":
            self.version_var.set(f"GameTool v{__version__} · Dữ liệu v{event['version']}")
            self.append_log("Dữ liệu lỗi", f"Đã quay về v{event['version']}: {event['message']}")
        case _:
            return False
    return True
