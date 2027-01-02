"""Dispatch worker messages on the Tk event loop."""

from __future__ import annotations

import queue
from tkinter import messagebox
from typing import TYPE_CHECKING, Any

from gametool.ui import tickets, updates
from gametool.ui.tabs import fishing, rally
from gametool.ui.tabs.campaign import tab as campaign

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def poll(self: GameToolWindow) -> None:
    if not self._update_blocked and self._starts_blocked():
        updates.block_sessions(self)
        self.update_button.configure(state="disabled", text="Cần mở lại GameTool")
    try:
        while True:
            event = self.messages.get_nowait()
            report = getattr(self, "_reports", {}).get(getattr(self, "active_module", None))
            if report is not None and report.workdir != report.output:
                event = {
                    **event,
                    **{
                        key: str(report.archive)
                        for key in ("frame", "diagnosis", "trace")
                        if isinstance(event.get(key), str) and event[key]
                    },
                }
            for handle in (
                tickets.handle_event,
                campaign.handle_event,
                fishing.handle_event,
                rally.handle_event,
                updates.handle_event,
                handle_event,
            ):
                if handle(self, event):
                    break
            if getattr(self, "_restarting", False):
                return
    except queue.Empty:
        pass
    self._apply_update()
    if not getattr(self, "_restarting", False):
        self.root.after(100, self.poll)


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    match event["event"]:
        case "device":
            self._active_status().set(f"{event['title']} · {event['serial']}")
            self.append_log("LDPlayer", f"{event['title']} · ADB {event['serial']}")
        case "ready":
            resolution = event["resolution"].replace("x", " × ")
            display = f"{resolution} · {event['density']} DPI"
            self._active_status().set(f"Đang chạy · {display}")
            self.append_log(
                "Đã kết nối",
                f"{display} · timeout {event['timeout_ms']} ms",
            )
        case "click":
            self.append_log("Click", f"{event['screen']} · score {event['score']:.3f}")
        case "interrupt":
            self.append_log("Ngoại lệ", event["name"])
        case "pause":
            self._active_status().set("Tạm dừng: " + event["reason"])
            self.append_log(
                "Tạm dừng",
                f"{event['reason']} · {event['frame']}"
                + (f" · trace {event['trace']}" if event.get("trace") and event["trace"] != event["frame"] else ""),
            )
        case "session_end":
            self.status_var.set("Hoàn tất session")
            if getattr(self, "_pending_update", None) is not None:
                self._active_control().stop_event.set()
            detail = (
                "Game đã quay về Bắt Đầu Phiêu Lưu"
                if event.get("reason") == "returned_to_start"
                else "Đã bấm Chấp Nhận và kết thúc session"
            )
            self.append_log("Hoàn tất", detail)
        case "run_progress":
            total = "∞" if event["total"] is None else str(event["total"])
            self._active_status().set(f"Đã hoàn tất {event['completed']}/{total} lượt")
            self.append_log("Tiến độ", f"{event['completed']}/{total} lượt")
        case "interval":
            self._active_status().set(f"Nghỉ {event['interval_ms']} ms trước lượt tiếp theo")
            self.append_log("Nghỉ", f"{event['interval_ms']} ms")
        case "retry":
            detail = f"Thử lại {event['attempt']}/{event['max']} sau {event['delay_ms']} ms"
            self._active_status().set(detail)
            self.append_log("Thử lại", f"{detail} · {event['reason']}")
        case "retry_exhausted":
            detail = (
                f"Câu Cá lỗi {event['consecutive_failures']} lượt liên tiếp; dừng"
                if event.get("consecutive_failures")
                else f"Đã thử lại {event['attempts']} lần; dừng"
            )
            self._active_status().set(detail)
            self.append_log("Hết lượt thử", f"{detail} · {event['reason']}")
        case "stopped":
            self._active_status().set("Đã dừng")
            self.append_log("Đã dừng", "Không gửi thêm click")
        case "error":
            self._active_status().set("Lỗi: " + event["reason"])
            self.append_log("Lỗi", event["reason"])
            if event.get("diagnosis"):
                self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "preflight_error":
            self._active_status().set("Không thể bắt đầu: " + event["reason"])
            self.append_log("Kiểm tra LDPlayer", event["reason"])
            if event.get("alert"):
                messagebox.showerror(
                    "Cấu hình LDPlayer không được hỗ trợ", event["alert"], parent=self.root
                )
        case "worker_done":
            self.worker = None
            self._refresh_start_buttons()
            self.stop_button.configure(state="disabled")
            if hasattr(self, "fishing_stop_button"):
                self.fishing_stop_button.configure(state="disabled")
            if hasattr(self, "rally_stop_button"):
                self.rally_stop_button.configure(state="disabled")
            if hasattr(self, "campaign_stop_button"):
                self.campaign_stop_button.configure(state="disabled")
            if hasattr(self, "campaign_pinball_button"):
                campaign.finish_session(self)
            if self._clear_after_stop:
                self._clear_after_stop = False
                self._clear_logs_now()
            self._apply_update()
        case _:
            return False
    return True
