"""Prepare the selected module's Discord draft outside the Tk event loop."""

from __future__ import annotations

from threading import Thread
from tkinter import messagebox
from typing import TYPE_CHECKING, Any

import cv2
from gametool.desktop.discord_draft import prepare_draft
from gametool.desktop.session import data_root
from gametool.desktop.ticket import SessionReport

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def prepare(self: GameToolWindow) -> None:
    tab = self.notebook.select()  # type: ignore[no-untyped-call]
    module = self._log_modules[tab]
    report = self._reports.get(module)
    if report is None:
        report = SessionReport.for_module(data_root(), module)
    self.ticket_button.configure(state="disabled", text="Đang chuẩn bị…")

    def build_draft() -> None:
        archive = None
        try:
            archive, body = report.package()
            prepare_draft(archive, body)
        except (OSError, ValueError, cv2.error) as error:
            self.messages.put({"event": "ticket_failed", "reason": str(error), "archive": archive})
        else:
            self.messages.put({"event": "ticket_ready", "module": report.module})

    Thread(target=build_draft, name="discord-ticket", daemon=True).start()


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    if event["event"] not in {"ticket_ready", "ticket_failed"}:
        return False
    self.ticket_button.configure(state="normal", text="Gửi báo lỗi")
    if event["event"] == "ticket_ready":
        messagebox.showinfo(
            "Bản nháp Discord",
            f"Đã gắn ZIP của {event['module']}. Nhập tiêu đề và bấm Đăng trong Discord.",
            parent=self.root,
        )
    else:
        detail = event["reason"]
        if event["archive"] is not None:
            detail += f"\n\nGói ZIP đã được lưu ở {event['archive']}"
        messagebox.showwarning("Chưa chuẩn bị được bài nháp Discord", detail, parent=self.root)
    return True
