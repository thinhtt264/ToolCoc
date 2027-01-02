"""Build the campaign tab."""

from __future__ import annotations

import sys
import tkinter as tk
from functools import partial
from threading import Thread
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING, Any

import cv2
from gametool.desktop.discord_draft import prepare_campaign_draft
from gametool.desktop.session import CampaignSettings, data_root, save_settings
from gametool.features.campaign.ticket import CampaignReport

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def _save_mode(self: GameToolWindow) -> None:
    settings = CampaignSettings(self.campaign_return_to_pinball.get())
    try:
        save_settings(self._campaign_settings_path, settings)
    except OSError as error:
        self.campaign_return_to_pinball.set(self._campaign_settings.return_to_pinball)
        messagebox.showerror("Không lưu được chế độ Chiến dịch", str(error), parent=self.root)
        return
    self._campaign_settings = settings


def build(self: GameToolWindow, campaign_tab: ttk.Frame) -> None:
    ttk.Label(
        campaign_tab,
        text="Mở màn triển khai Chiến dịch để thu hồi Tatari dư và thêm Tatari còn thiếu.",
        style="Muted.TLabel",
    ).pack(anchor="w", pady=(0, 4))
    campaign_options = ttk.LabelFrame(campaign_tab, text="Điều khiển", padding=(8, 4))
    campaign_options.pack(fill="x")
    self.campaign_start_button = ttk.Button(
        campaign_options, text="Start", command=self.start_campaign, style="Accent.TButton"
    )
    self.campaign_start_button.pack(side="left", padx=(0, 8))
    self.campaign_stop_button = ttk.Button(
        campaign_options, text="Stop", command=self.stop, state="disabled", style="Stop.TButton"
    )
    self.campaign_stop_button.pack(side="left", padx=(0, 8))
    style = ttk.Style(campaign_tab)
    style.configure("Campaign.TCheckbutton", font=("Segoe UI", 10), padding=(6, 2))
    style.map(
        "Campaign.TCheckbutton",
        foreground=[("disabled", "#68778e"), ("selected", "#2469d8"), ("active", "#2469d8")],
        indicatorbackground=[("selected", "#2469d8")],
    )
    self.campaign_return_to_pinball = tk.BooleanVar(
        master=campaign_tab, value=self._campaign_settings.return_to_pinball
    )
    self.campaign_pinball_button = ttk.Checkbutton(
        campaign_options,
        text="Tự động chiến đấu\nQuay lại trang Pinball để tối ưu thời gian",
        style="Campaign.TCheckbutton",
        variable=self.campaign_return_to_pinball,
        command=partial(_save_mode, self),
        takefocus=True,
    )
    self.campaign_pinball_button.pack(side="left", padx=4)
    if sys.platform == "win32":
        self.campaign_ticket_button = ttk.Button(
            campaign_options, text="Gửi báo lỗi", command=partial(_prepare_ticket, self)
        )
        self.campaign_ticket_button.pack(side="right", padx=(8, 0))
    self.campaign_status_var = tk.StringVar(value="Sẵn sàng. Mở trang chủ Chiến dịch.")
    ttk.Label(
        campaign_tab, textvariable=self.campaign_status_var, style="Status.TLabel", padding=(10, 4)
    ).pack(fill="x", pady=(6, 4))
    stage_row = ttk.Frame(campaign_tab)
    stage_row.pack(fill="x")
    self.campaign_variant_buttons = []
    for symbol, step in (("←", -1), ("→", 1)):
        button = ttk.Button(
            stage_row,
            text=symbol,
            width=3,
            padding=(2, 0),
            state="disabled",
            command=partial(_change_variant, self, step),
        )
        button.pack(side="left", padx=(0, 4))
        self.campaign_variant_buttons.append(button)
    self.campaign_stage_var = tk.StringVar(value="Bấm Start để đọc màn. Dùng ← → để chọn đội.")
    ttk.Label(stage_row, textvariable=self.campaign_stage_var).pack(side="left")
    self.campaign_hover_var = tk.StringVar(value="Di chuột để xem Tatari")
    ttk.Label(stage_row, textvariable=self.campaign_hover_var, style="Muted.TLabel").pack(
        side="right"
    )
    self.campaign_source_var = tk.StringVar(value="")
    self._campaign_source_url = ""
    self.campaign_source_label = ttk.Label(
        stage_row,
        textvariable=self.campaign_source_var,
        foreground="#1463c5",
        cursor="hand2",
        font=("Segoe UI", 10, "underline"),
    )
    self.campaign_source_label.pack(side="left", padx=10)
    self.campaign_source_label.bind("<Button-1>", lambda _event: self._open_campaign_source())
    campaign_workspace = ttk.Frame(campaign_tab)
    campaign_workspace.pack(fill="both", expand=True, pady=(4, 0))
    campaign_board = ttk.LabelFrame(campaign_workspace, text="Vị trí đội hình 5 × 5", padding=2)
    campaign_board.pack(side="left", fill="y", padx=(0, 10))
    for column in range(5):
        campaign_board.grid_columnconfigure(column, weight=1, minsize=54, uniform="columns")
    self.campaign_cells = []
    for row in range(5):
        campaign_board.grid_rowconfigure(row, weight=1, uniform="rows")
        cells = []
        for column in range(5):
            cell = ttk.Label(
                campaign_board,
                text="·",
                width=1,
                padding=0,
                anchor="center",
                takefocus=False,
                relief="solid",
                borderwidth=1,
            )
            cell.grid(row=row, column=column, sticky="nsew", padx=1, pady=1)
            cell.bind("<Enter>", partial(self._show_campaign_cell, row, column))
            cells.append(cell)
        self.campaign_cells.append(cells)

    def resize_portraits(event: tk.Event) -> None:
        # Leave room for the cell border and grid rounding.
        size = max(1, min(event.width, event.height) - 7)
        if size != self._campaign_portrait_size:
            self._campaign_portrait_size = size
            self._campaign_images.clear()
            self._render_campaign_board()

    self.campaign_cells[0][0].bind("<Configure>", resize_portraits)
    campaign_log_frame = ttk.LabelFrame(campaign_workspace, text="Log", padding=8)
    campaign_log_frame.pack(side="left", fill="both", expand=True)
    self.campaign_log = self._make_log(campaign_log_frame, height=12)
    self.campaign_log.column("time", width=65)
    self.campaign_log.column("event", width=90)
    self.campaign_log.column("details", width=250)


def _set_arrows(self: GameToolWindow, enabled: bool) -> None:
    for button in getattr(self, "campaign_variant_buttons", ()):
        button.configure(state="normal" if enabled else "disabled")


def finish_session(self: GameToolWindow) -> None:
    self.campaign_pinball_button.configure(state="normal")
    editor = self._campaign_editor
    if editor.pending_variant is not None:
        editor.apply_pending()
        _show_preview(self)
    _set_arrows(self, editor.stage is not None and editor.active_lookup().variants > 1)


def _show_variant(
    self: GameToolWindow,
    code: str,
    number: int,
    total: int,
    level: str,
    source_url: str,
    *,
    pending: bool = False,
) -> str:
    prefix = "Lượt sau · " if pending else ""
    label = f"Màn {code} · {prefix}Đội {number}/{total}"
    if level:
        label += f" · {level}"
    self.campaign_stage_var.set(label)
    self._campaign_source_url = source_url
    self.campaign_source_var.set(f"Nguồn: {source_url}" if source_url else "")
    self._render_campaign_board()
    return label


def _show_preview(self: GameToolWindow) -> None:
    editor = self._campaign_editor
    code = editor.stage
    if code is None:
        return
    lookup = editor.preview_lookup()
    formation = lookup.formation
    if formation is None:
        return
    pending = editor.pending_variant
    variant = pending if pending is not None else editor.variant_for(code)
    _show_variant(
        self,
        code,
        variant + 1,
        lookup.variants,
        formation.level,
        formation.source_url,
        pending=pending is not None,
    )
    self.campaign_hover_var.set("Di chuột để xem Tatari")


def _change_variant(self: GameToolWindow, step: int) -> None:
    editor = self._campaign_editor
    code = editor.stage
    running = self.worker is not None
    if code is None or (running and self.active_module != "campaign"):
        return
    total = editor.active_lookup().variants
    if total < 2:
        return
    pending = editor.pending_variant
    current = pending if pending is not None else editor.variant_for(code)
    variant = (current + step) % total
    lookup = self.campaign_runtime_cache.get().formation(code, variant)
    if lookup.formation is None:
        self.campaign_status_var.set(f"Không tải được đội {variant + 1} cho màn {code}")
        return
    if not editor.select(code, lookup, variant, defer=running):
        return
    _show_preview(self)
    if running:
        message = (
            f"Lượt sau sẽ dùng đội {variant + 1} nếu đội này vẫn được đề xuất."
            if editor.pending_variant is not None
            else "Đã hủy đổi đội cho lượt sau."
        )
        self.campaign_status_var.set(message)
        self.append_log("Chọn đội", message, module="campaign")
        return
    self.campaign_status_var.set(f"Đã chọn đội {variant + 1} cho màn {code}. Bấm Start để dùng.")


def _prepare_ticket(self: GameToolWindow) -> None:
    self.campaign_ticket_button.configure(state="disabled", text="Đang chuẩn bị…")
    report = self._campaign_report or CampaignReport(data_root() / "campaign/output")

    def prepare() -> None:
        archive = None
        try:
            archive, body = report.package()
            prepare_campaign_draft(archive, body)
        except (OSError, ValueError, cv2.error) as error:
            self.messages.put(
                {"event": "campaign_ticket_failed", "reason": str(error), "archive": archive}
            )
        else:
            self.messages.put({"event": "campaign_ticket_ready"})

    Thread(target=prepare, name="campaign-ticket", daemon=True).start()


def handle_event(self: GameToolWindow, event: dict[str, Any]) -> bool:
    match event["event"]:
        case "campaign_ticket_ready":
            self.campaign_ticket_button.configure(state="normal", text="Gửi báo lỗi")
            self.append_log(
                "Báo lỗi", "Đã gắn ZIP. Nhập tiêu đề và bấm Đăng trong Discord.", module="campaign"
            )
        case "campaign_ticket_failed":
            self.campaign_ticket_button.configure(state="normal", text="Gửi báo lỗi")
            detail = event["reason"]
            if event["archive"] is not None:
                detail += f"\n\nGói ZIP đã được lưu ở {event['archive']}"
            messagebox.showwarning("Chưa chuẩn bị được bài nháp Discord", detail, parent=self.root)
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
            _set_arrows(self, False)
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
            _set_arrows(self, False)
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
            _set_arrows(self, event.get("variants", 1) > 1)
            code = f"{event['chapter']}-{event['stage']}"
            self.campaign_status_var.set(f"Đã nạp đội hình đề xuất cho màn {code}")
            label = _show_variant(
                self,
                code,
                event.get("variant", 1),
                event.get("variants", 1),
                event["level"],
                event["source_url"],
            )
            self.append_log("Đội hình", label, module="campaign")
            # A click can arrive between the worker's selection and this queued event.
            editor = getattr(self, "_campaign_editor", None)
            if editor is not None and editor.pending_variant is not None:
                _show_preview(self)
            for error in event["errors"]:
                self.append_log("Nguồn lỗi", error, module="campaign")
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
        case "campaign_pinball":
            self.campaign_status_var.set(event["message"])
            self.append_log("Pinball", event["message"], module="campaign")
        case "campaign_formation_reused":
            self.campaign_status_var.set("Đội hình không đổi; đang thử lại")
            self.append_log(
                "Đội hình",
                f"Dùng lại đội hình cho màn {event['stage']}",
                module="campaign",
            )
        case "campaign_waiting_for_bar":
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
            self.campaign_status_var.set("Đã xác nhận màn triển khai sau Tiếp Tục")
        case "campaign_retry":
            if event["reason"] == "retry_unverified":
                self.campaign_status_var.set(
                    event.get("detail") or "Đã dừng: chưa xác nhận được màn sau khi thử lại"
                )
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
                f"Ải xác nhận cuối {stage_label} · thua {event['losses']}/3 · "
                f"{event.get('detail') or event['reason']}"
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
