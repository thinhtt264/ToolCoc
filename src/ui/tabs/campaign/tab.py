"""Build the campaign tab."""

from __future__ import annotations

import tkinter as tk
from functools import partial
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def build(self: GameToolWindow, campaign_tab: ttk.Frame) -> None:
    ttk.Label(
        campaign_tab,
        text="Mở màn triển khai Chiến dịch để thu hồi Tatari dư và thêm Tatari còn thiếu.",
        style="Muted.TLabel",
    ).pack(anchor="w", pady=(0, 10))
    campaign_options = ttk.LabelFrame(campaign_tab, text="Điều khiển", padding=10)
    campaign_options.pack(fill="x")
    self.campaign_start_button = ttk.Button(
        campaign_options, text="Start", command=self.start_campaign, style="Accent.TButton"
    )
    self.campaign_start_button.pack(side="left", padx=(0, 8))
    self.campaign_stop_button = ttk.Button(
        campaign_options, text="Stop", command=self.stop, state="disabled", style="Stop.TButton"
    )
    self.campaign_stop_button.pack(side="left", padx=(0, 8))
    self.campaign_customize_button = ttk.Button(
        campaign_options, text="Tùy chỉnh", command=self._toggle_campaign_manual
    )
    self.campaign_customize_button.pack(side="left")
    self.campaign_keep_winning = tk.BooleanVar(value=False)
    ttk.Checkbutton(
        campaign_options,
        text="Giữ đội thắng đến khi thua hoặc gặp trùm",
        variable=self.campaign_keep_winning,
    ).pack(side="left", padx=8)
    self.campaign_status_var = tk.StringVar(value="Sẵn sàng. Mở trang chủ Chiến dịch.")
    ttk.Label(campaign_tab, textvariable=self.campaign_status_var, style="Status.TLabel").pack(
        fill="x", pady=(12, 8)
    )
    self.campaign_stage_var = tk.StringVar(value="Đội hình đề xuất: chưa đọc mã màn")
    ttk.Label(campaign_tab, textvariable=self.campaign_stage_var).pack(anchor="w")
    self.campaign_source_var = tk.StringVar(value="")
    self._campaign_source_url = ""
    self.campaign_source_label = ttk.Label(
        campaign_tab,
        textvariable=self.campaign_source_var,
        foreground="#1463c5",
        cursor="hand2",
        font=("Segoe UI", 10, "underline"),
    )
    self.campaign_source_label.pack(anchor="w", pady=(4, 0))
    self.campaign_source_label.bind("<Button-1>", lambda _event: self._open_campaign_source())
    campaign_workspace = ttk.Frame(campaign_tab)
    campaign_workspace.pack(fill="both", expand=True, pady=(8, 0))
    board_column = ttk.Frame(campaign_workspace)
    board_column.pack(side="left", anchor="n", padx=(0, 10))
    campaign_board = ttk.LabelFrame(board_column, text="Vị trí đội hình 5 × 5", padding=4)
    campaign_board.pack()
    self.campaign_cells = []
    for row in range(5):
        cells = []
        for column in range(5):
            cell = ttk.Button(
                campaign_board,
                text="·",
                width=3,
                compound="top",
                command=partial(self._choose_campaign_cell, row, column),
            )
            cell.grid(row=row, column=column, sticky="ew", padx=1, pady=1)
            cell.bind("<Enter>", partial(self._show_campaign_cell, row, column))
            cells.append(cell)
        self.campaign_cells.append(cells)
    for column in range(5):
        campaign_board.grid_columnconfigure(column, weight=1)
    self.campaign_hover_var = tk.StringVar(value="Chọn ô để xem Tatari")
    ttk.Label(board_column, textvariable=self.campaign_hover_var).pack(anchor="w", pady=(4, 0))
    campaign_log_frame = ttk.LabelFrame(campaign_workspace, text="Log", padding=8)
    campaign_log_frame.pack(side="left", fill="both", expand=True)
    self.campaign_log = self._make_log(campaign_log_frame, height=12)
    self.campaign_log.column("time", width=65)
    self.campaign_log.column("event", width=90)
    self.campaign_log.column("details", width=250)


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    match event["event"]:
        case "campaign_monitor":
            return True
        case "campaign_runtime_ready":
            self.append_log("Chiến dịch", "Đã nạp dữ liệu vào bộ nhớ", module="campaign")
        case "campaign_runtime_error":
            self.append_log("Chiến dịch", event["reason"], module="campaign")
        case "campaign_game_home_entry":
            self.campaign_status_var.set("Đang mở Chiến dịch")
            self.append_log("Trang chính", "Đã bấm hai thanh kiếm", module="campaign")
        case "campaign_home":
            self.campaign_status_var.set("Đã nhận diện màn xếp đội hình Chiến dịch")
            self.append_log(
                "Màn xếp đội hình",
                f"Đã nhận diện · độ tin cậy {event['score']:.3f}",
                module="campaign",
            )
        case "campaign_stage_unknown":
            self.campaign_status_var.set("Chưa đọc được mã màn Chiến dịch")
            self.append_log("Mã màn", event["frame"], module="campaign")
            self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "campaign_deployment_timeout":
            self.campaign_status_var.set("Hết 1 phút chờ màn xếp đội")
            self.append_log("Chờ đội hình", event["frame"], module="campaign")
            self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "campaign_unlock_timeout":
            self.campaign_status_var.set("Chưa xác nhận được phần thưởng mở khóa")
            self.append_log("Chờ mở khóa", event["frame"], module="campaign")
            self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "campaign_battle_timeout":
            self.campaign_status_var.set("Trận đấu kéo dài quá 10 phút")
            self.append_log("Chờ trận đấu", event["frame"], module="campaign")
            self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "campaign_formation_missing":
            code = f"{event['chapter']}-{event['stage']}"
            self.campaign_status_var.set(f"Đã đọc màn {code}; chưa có đội hình đề xuất")
            self.campaign_stage_var.set(f"Màn {code}: chưa có đội hình lưu sẵn")
            self._campaign_source_url = ""
            self.campaign_source_var.set("")
            self._render_campaign_board()
            self.append_log(
                "Đội hình",
                f"Chưa có dữ liệu cho màn {code}"
                + (f" · {'; '.join(event['errors'])}" if event["errors"] else ""),
                module="campaign",
            )
            self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "campaign_existing_lineup":
            self.campaign_stage_var.set(f"Màn {event['stage']} · Đội hình hiện tại")
            self._campaign_source_url = ""
            self.campaign_source_var.set("")
            self._render_campaign_board()
            self.append_log(
                "Đội hình",
                f"Màn {event['stage']} chưa có đề xuất. Dùng 15 Tatari đã triển khai.",
                module="campaign",
            )
        case "campaign_formation":
            code = f"{event['chapter']}-{event['stage']}"
            self.campaign_status_var.set(f"Đã nạp đội hình đề xuất cho màn {code}")
            label = f"Màn {code} · Đội {event.get('variant', 1)}/{event.get('variants', 1)}"
            if event["level"]:
                label += f" · {event['level']}"
            self.campaign_stage_var.set(label)
            self._campaign_source_url = event["source_url"]
            self.campaign_source_var.set(
                f"Nguồn: {event['source_url']}" if event["source_url"] else ""
            )
            self._render_campaign_board()
            self.append_log("Đội hình", label, module="campaign")
            for error in event["errors"]:
                self.append_log("Nguồn lỗi", error, module="campaign")
        case "campaign_manual_ready":
            if self.campaign_control.stop_event.is_set() or getattr(self, "_update_blocked", False):
                return True
            self._campaign_waiting_for_edit = True
            self.campaign_start_button.configure(text="Tiếp tục", state="normal")
            self.campaign_customize_button.configure(state="normal")
            self.campaign_status_var.set("Chọn Tatari trên bảng rồi bấm Tiếp tục.")
        case "campaign_deploy_progress":
            self.campaign_status_var.set(event["message"])
            self.append_log("Triển khai", event["message"], module="campaign")
        case "campaign_missing_tatari":
            self.campaign_status_var.set(f"Dừng ải {event['stage']} · thiếu Tatari")
            self.append_log("Thiếu Tatari", event["reason"], module="campaign")
            messagebox.showerror(
                "Không đủ Tatari để triển khai đội hình", event["reason"], parent=self.root
            )
        case "campaign_worker_retry":
            self.campaign_status_var.set("Gặp lỗi; đang thử lại một lần")
            self.append_log("Thử lại", event["reason"], module="campaign")
            if event.get("diagnosis"):
                self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case "campaign_deploy":
            self.campaign_status_var.set(f"Đã kéo {len(event['deployed'])} Tatari vào đội hình")
            self.append_log(
                "Triển khai",
                f"Đã kéo: {', '.join(event['deployed'])}",
                module="campaign",
            )
        case "campaign_keep_winning":
            self.campaign_status_var.set("Giữ đội vừa thắng")
            self.append_log(
                "Đội hình", f"Giữ đội vừa thắng cho màn {event['stage']}", module="campaign"
            )
        case "campaign_formation_reused":
            self.campaign_status_var.set("Đội hình không đổi; đang thử lại")
            self.append_log(
                "Đội hình",
                f"Dùng lại đội hình cho màn {event['stage']}",
                module="campaign",
            )
        case "campaign_waiting_for_bar":
            self.campaign_status_var.set("Chưa nhận diện được thanh số lượng Tatari trên màn game.")
            if not getattr(self, "_campaign_wait_notice_logged", False):
                self.append_log(
                    "Chờ đội hình",
                    "Tool đang chờ nhận diện thanh số lượng Tatari trên LDPlayer",
                    module="campaign",
                )
                self._campaign_wait_notice_logged = True
        case "campaign_boss_entry":
            self.campaign_status_var.set("Đã mở Trùm; đang chờ thanh đội hình")
        case "campaign_chapter_battle_entry":
            self.campaign_status_var.set("Đã bấm Chiến Đấu; đang chờ màn kế tiếp")
            self.append_log(
                "Chiến Đấu",
                f"Đã gửi click trên bản đồ · lần {event['attempt']}/3 · {event['input']}",
                module="campaign",
            )
        case "campaign_continue":
            self.campaign_status_var.set(
                f"Đang bấm Tiếp Tục · lần {event['attempt']}; chờ màn chuyển"
            )
        case "campaign_continue_confirmed":
            self.campaign_status_var.set("Đã qua màn chiến thắng; đang chờ màn kế tiếp")
        case "campaign_retry":
            if event["reason"] == "retry_unverified":
                self.campaign_status_var.set("Đã dừng: chưa xác nhận được màn sau khi thử lại")
            elif event["reason"] == "retry":
                self.campaign_status_var.set(
                    f"Ải {event['stage']} thua {event['losses']}/3 · đang thử lại"
                )
            elif event["reason"] == "rotate":
                self.campaign_status_var.set(
                    f"Ải {event['stage']} · chuyển sang đội {event['variant']}/{event['variants']}"
                )
            elif event["reason"] == "formation_changed":
                self.campaign_status_var.set(
                    f"Ải {event['stage']} dùng đội hình mới · đang sắp xếp lại"
                )
            elif event["reason"] == "loss_limit" and event.get("variants", 0) > 1:
                summary = f"Ải {event['stage']} · Cả {event['variants']} đội đều đã thua 3 lần."
                self.campaign_status_var.set(summary)
                messagebox.showerror("Chiến dịch đã dừng", summary, parent=self.root)
            elif event["reason"] == "loss_limit":
                self.campaign_status_var.set(f"Dừng ải {event['stage']} · đã thua 3 lần")
                messagebox.showerror(
                    "Chiến dịch đã dừng",
                    f"Ải {event['stage']} đã thua 3 lần. Tool đã dừng.",
                    parent=self.root,
                )
            else:
                self.campaign_status_var.set(f"Dừng ải {event['stage']} · {event['reason']}")
            stage_label = event.get("stage") or event.get("last_known_stage")
            self.append_log(
                "Thử lại",
                f"Ải xác nhận cuối {stage_label} · thua {event['losses']}/3 · {event['reason']}"
                if event["reason"] == "retry_unverified"
                else f"Ải {event['stage']} · thua {event['losses']}/3 · {event['reason']}",
                module="campaign",
            )
        case "campaign_battle_progress":
            self.campaign_status_var.set("Đang mở Tự động chiến đấu...")
        case "campaign_battle":
            self.campaign_status_var.set(
                "Đã mở Tự động chiến đấu"
                if event["started"]
                else "Chưa xác minh được Tự động chiến đấu"
            )
            self.append_log(
                "Tự động chiến đấu",
                f"{'Đã mở' if event['started'] else 'Chưa xác minh'} · {event['frame']}",
                module="campaign",
            )
        case "campaign_unrecognized":
            self.campaign_status_var.set("Chưa nhận diện được trang chủ Chiến dịch")
            self.append_log("Chưa khớp", event["frame"], module="campaign")
            self.append_log("Chẩn đoán", event["diagnosis"], module="campaign")
        case _:
            return False
    return True
