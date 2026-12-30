"""Build the fishing tab."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from gametool.desktop.session import FishingSettings
    from gametool.ui.app import GameToolWindow


def build(self: GameToolWindow, fishing_tab: ttk.Frame, fishing_settings: FishingSettings) -> None:
    ttk.Label(
        fishing_tab, text="Mở trang chủ Cuộc Thi Câu Cá rồi bấm Start.", style="Muted.TLabel"
    ).pack(anchor="w", pady=(0, 10))
    fishing_options = ttk.LabelFrame(fishing_tab, text="Điều khiển", padding=10)
    fishing_options.pack(fill="x")
    self.fishing_start_button = ttk.Button(
        fishing_options, text="Start", command=self.start_fishing, style="Accent.TButton"
    )
    self.fishing_start_button.pack(side="left", padx=(0, 8))
    self.fishing_stop_button = ttk.Button(
        fishing_options, text="Stop", command=self.stop, state="disabled", style="Stop.TButton"
    )
    self.fishing_stop_button.pack(side="left", padx=(0, 24))
    ttk.Label(fishing_options, text="Câu liên tục đến khi bấm Stop hoặc đạt ngưỡng mồi").pack(
        side="left"
    )
    fishing_bait_row = ttk.Frame(fishing_tab)
    fishing_bait_row.pack(fill="x", pady=(8, 0))
    ttk.Label(fishing_bait_row, text="Dừng khi còn").pack(side="left", padx=(0, 6))
    self.fishing_bait_limit_var = tk.StringVar(
        value="" if fishing_settings.bait_stop_at is None else str(fishing_settings.bait_stop_at)
    )
    ttk.Entry(fishing_bait_row, textvariable=self.fishing_bait_limit_var, width=10).pack(
        side="left", padx=(0, 6)
    )
    ttk.Label(fishing_bait_row, text="mồi câu (để trống nếu không giới hạn)").pack(side="left")
    ttk.Label(
        fishing_tab, textvariable=self.fishing_bait_count_var, font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(8, 0))
    ttk.Label(
        fishing_tab, textvariable=self.fishing_counts_var, font=("Segoe UI", 10, "bold")
    ).pack(anchor="w", pady=(10, 0))
    self.fishing_status_var = tk.StringVar(value="Sẵn sàng. Mở trang chủ Câu Cá.")
    ttk.Label(fishing_tab, textvariable=self.fishing_status_var, style="Status.TLabel").pack(
        fill="x", pady=(12, 8)
    )
    fishing_log_frame = ttk.LabelFrame(fishing_tab, text="Log", padding=8)
    fishing_log_frame.pack(fill="both", expand=True)
    self.fishing_log = self._make_log(fishing_log_frame)


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    match event["event"]:
        case "capture_diagnostic":
            if event["kind"] == "session_error":
                self.append_log(
                    "Ảnh lỗi", f"{event['reason']} · {event['trace']}", module="fishing"
                )
        case "bait_count":
            count_text = f"{event['count']:,}".replace(",", ".")
            self.fishing_bait_count_var.set(f"Mồi câu đã đọc: {count_text}")
            self.append_log("Mồi câu", f"Đã đọc {count_text}", module="fishing")
        case "bait_limit":
            self.fishing_status_var.set(
                f"Đã dừng: còn {event['count']} mồi câu (ngưỡng {event['limit']})"
            )
            self.append_log(
                "Giới hạn mồi câu",
                f"Còn {event['count']} ≤ {event['limit']}; không thả câu lượt mới",
                module="fishing",
            )
        case "fishing_multiplier":
            self.append_log("Mức câu", f"Đang dùng x{event['value']}", module="fishing")
        case "click" if getattr(self, "active_module", None) == "fishing":
            self.append_log("Click", f"{event['screen']} · score {event['score']:.3f}")
            if event["screen"] == "init":
                self.fishing_caught_this_round = False
                self.fishing_round_completed = False
                self.fishing_bait_count_var.set("Mồi câu: chờ đọc lại sau lượt câu")
                self.fishing_status_var.set("Đã thả câu · đang chờ kéo cần")
            elif event["screen"] == "bite":
                self.fishing_status_var.set("Đã kéo cần · đang căn mốc vàng")
            elif event["screen"] == "timing":
                self.fishing_timing_clicks += 1
                self.fishing_status_var.set(
                    f"Đã căn mốc vàng {self.fishing_timing_clicks} lần · đang chờ lượt tiếp"
                )
                self.append_log(
                    "Căn mốc vàng",
                    f"Mốc {event['marker']} · vàng {event['yellow']}",
                    module="fishing",
                )
            elif event["screen"] == "result":
                if not self.fishing_caught_this_round:
                    self.fishing_success_count += 1
                    self.fishing_caught_this_round = True
                    self._update_fishing_counts()
                self.fishing_status_var.set("Đã đóng kết quả · đang chờ trang chủ")
            elif event["screen"] == "reward":
                if not self.fishing_caught_this_round:
                    self.fishing_success_count += 1
                    self.fishing_caught_this_round = True
                    self._update_fishing_counts()
                self.fishing_status_var.set("Đã nhận thưởng · đang chờ trang chủ")
        case "session_failed" if getattr(self, "active_module", None) == "fishing":
            self.fishing_failed_count += 1
            self.fishing_caught_this_round = False
            self.fishing_round_completed = False
            self._update_fishing_counts()
            self.append_log(
                "Lượt lỗi",
                f"Liên tiếp {event['consecutive_failures']} · {event['reason']}",
                module="fishing",
            )
        case "session_end" if getattr(self, "active_module", None) == "fishing":
            if not self.fishing_round_completed:
                if not self.fishing_caught_this_round:
                    self.fishing_failed_count += 1
                    self._update_fishing_counts()
                self.fishing_round_completed = True
            self.fishing_status_var.set("Đã hoàn tất lượt câu")
            self.append_log("Hoàn tất", f"Lý do: {event.get('reason')}", module="fishing")
        case _:
            return False
    return True
