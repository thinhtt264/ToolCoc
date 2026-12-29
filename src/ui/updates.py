"""Background update actions initiated by the desktop UI."""

from __future__ import annotations

import threading
import traceback
from tkinter import messagebox
from typing import TYPE_CHECKING, Any

from gametool import __version__
from gametool.desktop.session import data_root, write_log_event
from gametool.updater.windows_installer import WindowsInstaller

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def check_updates(self: GameToolWindow, manual: bool, public_keys: list[bytes]) -> None:
    if self.update_button.instate(["disabled"]):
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


def _download_update(self: GameToolWindow, kind: str) -> None:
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

    threading.Thread(target=worker, daemon=True).start()


def _apply_update(self: GameToolWindow) -> None:
    if getattr(self, "_pending_update", None) is None:
        return
    pending = self._pending_update
    assert pending is not None
    kind, path = pending
    if self.worker is not None and self.worker.is_alive():
        return
    self._pending_update = None
    try:
        if kind == "assets":
            self.updates.apply_assets(path, data_root())
            self.version_var.set(
                f"GameTool v{__version__} · Dữ liệu v{self.assets_installer.current_version()}"
            )
        elif kind == "app":
            WindowsInstaller().apply(path)
            self._restarting = True
            self.root.destroy()
            return
    except Exception as error:  # noqa: BLE001 - keep current installation on update failure
        write_log_event(
            data_root() / "output", {"event": "update_error", "reason": str(error)}, error
        )
        self.append_log("Cập nhật lỗi", str(error))
        messagebox.showerror("Cập nhật lỗi", str(error), parent=self.root)


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    match event["event"]:
        case "update_checking":
            self.update_button.configure(state="disabled", text="Đang kiểm tra...")
        case "update_check_done":
            if self.update_button.cget("text") == "Đang kiểm tra...":
                self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
        case "update_available" | "update_mandatory":
            self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
            manifest = event["manifest"]
            notes = "\n".join(manifest.app.notes)
            mandatory = event["event"] == "update_mandatory"
            if mandatory:
                self._update_blocked = True
                self._set_start_buttons("disabled")
            else:
                self._update_blocked = False
                self._refresh_start_buttons()
            prompt = f"GameTool v{manifest.app.latest_version} đã có.\n{notes}\n\nCập nhật ngay?"
            accepted = mandatory or messagebox.askyesno(
                "Cập nhật GameTool", prompt, parent=self.root
            )
            if accepted:
                if mandatory and self.worker is not None and self.worker.is_alive():
                    self.stop()
                self._download_update("app")
            else:
                self.updates.dismissed.add(manifest.app.latest_version)
        case "assets_available":
            self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
            self._download_update("assets")
        case "update_downloading":
            self.update_button.configure(state="disabled")
            self.cancel_update_button.configure(state="normal")
            self.append_log("Cập nhật", f"Đang tải {event['kind']}")
        case "update_progress":
            self.update_progress.configure(value=100 * event["done"] / event["total"])
        case "update_ready":
            self.update_button.configure(state="normal")
            self.cancel_update_button.configure(state="disabled")
            self._pending_update = (event["kind"], event["path"])
            self._apply_update()
        case "update_current":
            self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
            self._update_blocked = False
            self._refresh_start_buttons()
            messagebox.showinfo(
                "Cập nhật",
                f"Bạn đang dùng bản mới nhất (v{event['version']})",
                parent=self.root,
            )
        case "update_blocked":
            self.update_button.configure(state="normal", text="Kiểm tra cập nhật")
            self._update_blocked = True
            if self.worker is not None:
                self.stop()
            self._set_start_buttons("disabled")
            messagebox.showerror("GameTool tạm dừng", event["message"], parent=self.root)
        case "update_error":
            write_log_event(
                data_root() / "output",
                {
                    "event": "update_error",
                    "reason": event["message"],
                    **({"traceback": event["traceback"]} if "traceback" in event else {}),
                },
            )
            self.update_button.configure(state="normal", text="Thử lại")
            self.cancel_update_button.configure(state="disabled")
            self.append_log("Cập nhật lỗi", event["message"])
            messagebox.showerror("Cập nhật lỗi", event["message"], parent=self.root)
        case "assets_applied":
            self.append_log("Dữ liệu", f"Đã cập nhật v{event['version']}")
        case "assets_rollback":
            self.version_var.set(f"GameTool v{__version__} · Dữ liệu v{event['version']}")
            self.append_log("Dữ liệu lỗi", f"Đã quay về v{event['version']}: {event['message']}")
        case _:
            return False
    return True
