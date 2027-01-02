from __future__ import annotations

import faulthandler
import logging
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from functools import partial
from pathlib import Path
from tkinter import messagebox, ttk
from tkinter.font import Font
from typing import Any, Literal, cast

from gametool import __version__
from gametool.desktop.session import (
    CampaignSettings,
    DesktopControl,
    FishingSettings,
    LdWindow,
    clear_output,
    data_root,
    find_ldplayer_windows,
    load_settings,
    resource_root,
    save_settings,
    write_log_event,
)
from gametool.desktop.ticket import SessionReport
from gametool.features.artifact_adventure import session as artifact_adventure_session
from gametool.features.campaign.runner import run_campaign
from gametool.features.campaign.runtime import CampaignRuntimeCache
from gametool.features.campaign.selection import CampaignFormationSelection
from gametool.features.fishing import session as fishing_session
from gametool.features.rally import session as rally_session
from gametool.features.rally.runner import RallyProgress
from gametool.observability import finish_usage_session, start_usage_session
from gametool.ui import donate, event_pump, session, tickets, updates
from gametool.ui.migration import discord_button, open_discord, show_migration
from gametool.ui.tabs import artifact_adventure, fishing, rally, treasure_hunt
from gametool.ui.tabs.campaign import formation_view
from gametool.ui.tabs.campaign import tab as campaign
from gametool.ui.widgets import (
    RoundedButton,
    configure_style,
    rounded_photo,
)
from gametool.updater import AssetsInstaller, JsonStateStore
from gametool.updater.channels import channel_root, manifest_url
from gametool.updater.http import fetch_manifest
from gametool.updater.manifest import Migration
from gametool.updater.service import UpdateService
from gametool.updater.startup import MigrationRequired, UpdateInProgress, run_startup_gate
from gametool.updater.trusted_keys import PUBLIC_KEYS
from gametool.updater.windows_installer import UpdateLock
from packaging.version import Version


class GameToolWindow:
    _migration: Migration | None = None
    _update_blocked = False
    _update_in_progress = False
    _update_lock: UpdateLock | None = None
    _donate_cat_image: tk.PhotoImage
    _donate_qr_image: tk.PhotoImage
    ticket_button: ttk.Button

    _start_checked_worker = session.start_checked_worker
    _starts_blocked = session.starts_blocked
    _show_initial_donate_popup = donate._show_initial_donate_popup
    show_donate_popup = donate.show_donate_popup
    poll = event_pump.poll
    _open_campaign_source = formation_view._open_campaign_source
    _render_campaign_board = formation_view._render_campaign_board
    _show_campaign_cell = formation_view._show_campaign_cell
    _active_control = session.active_control
    _active_status = session.active_status
    _set_start_buttons = session.set_start_buttons
    stop = session.stop
    _apply_update = updates._apply_update
    _download_update = updates._download_update
    _configure_style = staticmethod(configure_style)

    start_button: ttk.Button
    stop_button: ttk.Button
    timeout_var: tk.StringVar
    timeout_entry: ttk.Entry
    interval_var: tk.StringVar
    run_count_var: tk.StringVar
    run_count_entry: ttk.Entry
    forever_var: tk.BooleanVar
    retreat_var: tk.StringVar
    status_var: tk.StringVar
    log: ttk.Treeview
    fishing_start_button: ttk.Button
    fishing_stop_button: ttk.Button
    fishing_bait_limit_var: tk.StringVar
    fishing_status_var: tk.StringVar
    fishing_log: ttk.Treeview
    rally_start_button: ttk.Button
    rally_stop_button: ttk.Button
    rally_count_var: tk.StringVar
    rally_status_var: tk.StringVar
    rally_log: ttk.Treeview
    campaign_start_button: ttk.Button
    campaign_stop_button: ttk.Button
    treasure_button: ttk.Button
    campaign_pinball_button: ttk.Checkbutton
    campaign_variant_buttons: list[ttk.Button]
    campaign_return_to_pinball: tk.BooleanVar
    campaign_status_var: tk.StringVar
    campaign_stage_var: tk.StringVar
    campaign_source_var: tk.StringVar
    _campaign_source_url: str
    campaign_source_label: ttk.Label
    campaign_cells: list[list[ttk.Label]]
    campaign_hover_var: tk.StringVar
    campaign_log: ttk.Treeview

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("GameTool")
        self.root.geometry(
            f"{min(940, root.winfo_screenwidth() - 40)}x{min(760, root.winfo_screenheight() - 80)}"
        )
        self.root.minsize(800, 580)
        self.root.resizable(True, True)
        self._configure_style(root)
        settings = load_settings(data_root() / "settings.json")
        self.control = DesktopControl(
            settings.click_timeout_ms,
            session_interval_ms=settings.session_interval_ms,
            run_count=settings.run_count,
            run_forever=settings.run_forever,
            retreat_at=settings.retreat_at,
        )
        self.campaign_control = DesktopControl()
        self.campaign_runtime_cache = CampaignRuntimeCache(resource_root() / "assets")
        self._campaign_preload: threading.Thread | None = None
        self._campaign_editor = CampaignFormationSelection()
        self._campaign_settings_path = data_root() / "campaign/settings.json"
        self._campaign_settings = CampaignSettings.load(self._campaign_settings_path)
        self._campaign_pinball_run = False
        self._campaign_wait_notice_logged = False
        self._campaign_portrait_size = 36
        self._campaign_images: dict[Path, tk.PhotoImage] = {}
        fishing_settings = FishingSettings.load(data_root() / "fishing/settings.json")
        self.fishing_control = DesktopControl(
            session_interval_ms=0,
            run_forever=True,
            bait_stop_at=fishing_settings.bait_stop_at,
        )
        self.fishing_timing_clicks = 0
        self.fishing_success_count = 0
        self.fishing_failed_count = 0
        self.fishing_caught_this_round = False
        self.fishing_round_completed = False
        self.fishing_counts_var = tk.StringVar(value="Thành công: 0 · Thất bại: 0")
        self.fishing_bait_count_var = tk.StringVar(value="Mồi câu: chưa đọc")
        self.rally_control = DesktopControl(run_forever=True)
        self.rally_progress = RallyProgress()
        self.active_module: Literal["artifact_adventure", "fishing", "campaign", "rally"] = (
            "artifact_adventure"
        )
        self.messages: queue.Queue[dict[str, Any]] = queue.Queue()
        self._reports: dict[str, SessionReport] = {}
        self.worker: threading.Thread | None = None
        self.ldplayer_target: LdWindow | None = None
        self._clear_after_stop = False
        update_root = channel_root(data_root(), __version__)
        self.update_state = JsonStateStore(update_root / "state.json")
        self._update_lock = UpdateLock(data_root())
        self.assets_installer = AssetsInstaller(update_root / "assets")
        self.update_state.update(assets_version=self.assets_installer.current_version())
        self.updates = UpdateService(
            lambda: fetch_manifest(manifest_url(Version(__version__).major)),
            PUBLIC_KEYS,
            self.update_state,
            __version__,
            self.messages.put,
        )
        self._pending_update: tuple[str, Any] | None = None
        self._assets_restart_pending = False
        self._restarting = False
        self._donate_popup: tk.Toplevel | None = None
        self._donate_popup_seen = False

        content = ttk.Frame(root, padding=20)
        content.pack(fill="both", expand=True)
        title_row = ttk.Frame(content)
        title_row.pack(fill="x")
        ttk.Label(title_row, text="GameTool", style="Title.TLabel").pack(side="left")
        open_community = partial(open_discord, root)
        self.free_badge = RoundedButton(
            title_row,
            text="Tool miễn phí",
            command=open_community,
            height=28,
            radius=14,
            fill="#d6f5e5",
            hover_fill="#bcecd4",
            foreground="#116744",
            background="#f4f7fb",
            font=("Segoe UI", 10, "bold"),
        )
        self.free_badge.pack(side="left", padx=(8, 0))
        self.discord_button = discord_button(
            title_row, "Lấy tool trên Discord", open_community, "#f4f7fb"
        )
        self.discord_button.pack(side="left", padx=(8, 0))
        self.donate_button = RoundedButton(
            title_row,
            text="💗 Donate",
            command=self.show_donate_popup,
            width=110,
            height=36,
            radius=18,
            fill="#ec5f83",
            hover_fill="#f27696",
            foreground="#ffffff",
            background="#f4f7fb",
            font=("Segoe UI", 10, "bold"),
        )
        self.donate_button.pack(side="left", padx=(14, 0))
        info_row = ttk.Frame(content)
        info_row.pack(fill="x", pady=(0, 10))
        self.standard_label = ttk.Label(
            info_row, text="LDPlayer · Tự nhận diện màn hình dọc", style="Muted.TLabel"
        )
        self.standard_label.pack(side="left")
        self.support_button = RoundedButton(
            info_row,
            text="Hỗ trợ qua Discord",
            command=open_community,
            height=28,
            radius=14,
            fill="#e2edff",
            hover_fill="#cfe1ff",
            foreground="#1556ad",
            background="#f4f7fb",
            font=("Segoe UI", 10, "bold"),
        )
        self.support_button.pack(side="right")
        ttk.Label(info_row, text="© thinhpro264", style="Muted.TLabel").pack(side="right", padx=10)
        self._style_module_tabs()
        self.notebook = ttk.Notebook(content, style="Module.TNotebook")
        adventure_tab = ttk.Frame(self.notebook, padding=8)
        fishing_tab = ttk.Frame(self.notebook, padding=8)
        campaign_tab = ttk.Frame(self.notebook, padding=8)
        rally_tab = ttk.Frame(self.notebook, padding=8)
        treasure_tab = ttk.Frame(self.notebook, padding=8)
        self._log_modules = {
            str(adventure_tab): "artifact_adventure",
            str(fishing_tab): "fishing",
            str(campaign_tab): "campaign",
            str(rally_tab): "rally",
            str(treasure_tab): "treasure_hunt",
        }
        self.notebook.add(adventure_tab, text="Phiêu Lưu Cổ Vật")
        self.notebook.add(fishing_tab, text="Câu Cá")
        self.notebook.add(campaign_tab, text="Chiến dịch")
        self.notebook.add(rally_tab, text="Săn vàng")
        self._new_module_badge_font = Font(
            root=self.notebook, family="Segoe UI", size=9, weight="bold"
        )
        badge_width = max(38, self._new_module_badge_font.measure("Mới") + 14)
        badge_height = max(20, self._new_module_badge_font.metrics("linespace") + 5)
        self._new_module_badge_space = tk.PhotoImage(
            master=self.notebook, width=badge_width - 5, height=1
        )
        self._new_module_badge_image = rounded_photo(
            self.notebook, badge_width, badge_height, badge_height // 2, "#cf2033"
        )
        self.notebook.add(
            treasure_tab, text="Treasure Hunt", image=self._new_module_badge_space, compound="right"
        )
        self._place_new_module_badge(treasure_tab)
        (
            self._treasure_tracking, self.treasure_button, self._stop_treasure, self._treasure_idle,
        ) = treasure_hunt.build(
            treasure_tab, lambda: self.ldplayer_target, self._refresh_start_buttons,
            lambda: not self._starts_blocked() and self.worker is None,
            lambda report: self._reports.update(treasure_hunt=report),
        )
        if sys.platform == "win32":
            self._build_ldplayer_menu()
        self.notebook.bind("<<NotebookTabChanged>>", lambda _: self._on_campaign_tab(campaign_tab), add="+")
        artifact_adventure.build(self, adventure_tab, settings)
        fishing.build(self, fishing_tab, fishing_settings)
        rally.build(self, rally_tab)
        campaign.build(self, campaign_tab)

        update_row = ttk.Frame(content)
        self.version_var = tk.StringVar(
            value=f"GameTool v{__version__} · Dữ liệu v{self.assets_installer.current_version()}"
        )
        ttk.Label(update_row, textvariable=self.version_var).pack(side="left")
        self.open_logs_button = ttk.Button(
            update_row, text="Mở thư mục log", command=self.open_log_directory
        )
        self.open_logs_button.pack(side="left", padx=(12, 0))
        if sys.platform == "win32":
            self.ticket_button = ttk.Button(
                update_row, text="Gửi báo lỗi", command=partial(tickets.prepare, self)
            )
            self.ticket_button.pack(side="left", padx=(8, 0))
        self.update_button = ttk.Button(
            update_row, text="Kiểm tra cập nhật", command=self.check_updates
        )
        self.update_button.pack(side="right")
        self.cancel_update_button = ttk.Button(
            update_row, text="Hủy tải", command=self.updates.cancel.set, state="disabled"
        )
        self.cancel_update_button.pack(side="right", padx=(0, 8))
        self.update_progress = ttk.Progressbar(content, mode="determinate", maximum=100)
        self.update_progress.pack(side="bottom", fill="x")
        update_row.pack(side="bottom", fill="x", pady=(0, 8))
        self.notebook.pack(fill="both", expand=True, pady=(8, 0))
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.after(100, self.poll)
        if PUBLIC_KEYS:
            self.root.after(0, lambda: self.check_updates(manual=False))
            updates.schedule_migration_check(self)
        self.root.after(700, self._show_initial_donate_popup)

    @staticmethod
    def _make_log(parent: ttk.LabelFrame, height: int = 14) -> ttk.Treeview:
        log = ttk.Treeview(
            parent, columns=("time", "event", "details"), show="headings", height=height
        )
        for key, title, width in (
            ("time", "Thời gian", 90),
            ("event", "Sự kiện", 145),
            ("details", "Chi tiết", 510),
        ):
            log.heading(key, text=title)
            log.column(key, width=width, anchor="w", stretch=key == "details")
        scroll = ttk.Scrollbar(parent, orient="vertical", command=log.yview)
        horizontal = ttk.Scrollbar(parent, orient="horizontal", command=log.xview)
        log.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        log.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        return log

    def _style_module_tabs(self) -> None:
        style = ttk.Style(self.root)
        images: tuple[tk.PhotoImage, ...] = getattr(self.root, "_toolcoc_module_tab_images", ())
        if not images:
            images = tuple(
                rounded_photo(self.root, 24, 24, 9, color, inset=2)
                for color in ("#e8eef6", "#ffffff", "#f1f5fb")
            )
            idle, selected, hover = images
            style.element_create(
                "Module.tab.shape",
                "image",
                idle,
                ("selected", selected),
                ("active", hover),
                border=11,
                sticky="nsew",
            )
            self.root._toolcoc_module_tab_images = images  # type: ignore[attr-defined]
        self._module_tab_images = images
        layout = style.layout("TNotebook.Tab")
        style.layout("Module.TNotebook.Tab", [("Module.tab.shape", layout[0][1])])

    def _place_new_module_badge(self, tab: ttk.Frame) -> None:
        badge = tk.Label(
            self.notebook,
            text="Mới",
            image=self._new_module_badge_image,
            compound="center",
            bg="#e8eef6",
            fg="#ffffff",
            font=self._new_module_badge_font,
            padx=0,
            pady=0,
            bd=0,
            highlightthickness=0,
            cursor="hand2",
        )

        def update_backdrop(_: tk.Event[tk.Misc] | None = None) -> None:
            if self.notebook.select() == str(tab):  # type: ignore[no-untyped-call]
                badge.configure(background="#ffffff")
                return
            x, y = self.notebook.winfo_pointerxy()
            try:
                hovering = self.notebook.index(  # type: ignore[no-untyped-call]
                    f"@{x - self.notebook.winfo_rootx()},{y - self.notebook.winfo_rooty()}"
                ) == self.notebook.index(tab)  # type: ignore[no-untyped-call]
            except tk.TclError:
                hovering = False
            badge.configure(background="#f1f5fb" if hovering else "#e8eef6")

        def place() -> None:
            tab_index = self.notebook.index(tab)  # type: ignore[no-untyped-call]
            for x in range(self.notebook.winfo_width() - 1, 0, -1):
                try:
                    if self.notebook.index(f"@{x},16") != tab_index:  # type: ignore[no-untyped-call]
                        continue
                except tk.TclError:
                    continue
                badge.place(x=x - 5, y=5, anchor="ne")
                update_backdrop()
                return
            badge.place_forget()

        def select_tab(_: tk.Event[tk.Misc]) -> None:
            self.notebook.select(tab)  # type: ignore[no-untyped-call]

        badge.bind("<Button-1>", select_tab)
        self.notebook.bind("<Configure>", lambda _: place(), add="+")
        self.notebook.bind("<<NotebookTabChanged>>", update_backdrop, add="+")
        self.notebook.bind("<Motion>", update_backdrop, add="+")
        self.notebook.bind("<Leave>", update_backdrop, add="+")
        badge.bind("<Enter>", update_backdrop)
        self.notebook.after_idle(place)

    def append_log(
        self,
        event: str,
        details: str,
        module: Literal["artifact_adventure", "fishing", "campaign", "rally"] | None = None,
    ) -> None:
        now = datetime.now().strftime("%H:%M:%S")
        selected = module or getattr(self, "active_module", "artifact_adventure")
        if selected == "fishing":
            log = self.fishing_log
        elif selected == "campaign":
            log = self.campaign_log
        elif selected == "rally":
            log = self.rally_log
        else:
            log = self.log
        item = log.insert("", "end", values=(now, event, details))
        log.see(item)

    def _toggle_run_count(self) -> None:
        self.run_count_entry.configure(state="disabled" if self.forever_var.get() else "normal")

    def _update_fishing_counts(self) -> None:
        self.fishing_counts_var.set(
            f"Thành công: {self.fishing_success_count} · Thất bại: {self.fishing_failed_count}"
        )

    def open_log_directory(self) -> None:
        try:
            selected = self.notebook.select()  # type: ignore[no-untyped-call]
            module = self._log_modules.get(selected)
            if module is None:
                return
            output = SessionReport.for_module(data_root(), module).output
            output.mkdir(parents=True, exist_ok=True)
            command = (
                "explorer"
                if sys.platform == "win32"
                else "open"
                if sys.platform == "darwin"
                else "xdg-open"
            )
            subprocess.Popen([command, str(output)])
        except (OSError, tk.TclError) as error:
            messagebox.showerror("Không mở được thư mục log", str(error), parent=self.root)

    def apply(self) -> bool:
        try:
            settings = self.control.apply_options(
                self.timeout_var.get(),
                self.interval_var.get(),
                self.run_count_var.get(),
                self.forever_var.get(),
                {"Vàng": "yellow", "Đỏ": "red", "Khô máu": "never"}.get(self.retreat_var.get(), ""),
            )
            save_settings(data_root() / "settings.json", settings)
        except (ValueError, OSError) as error:
            messagebox.showerror("Cấu hình không hợp lệ", str(error), parent=self.root)
            return False
        self.timeout_var.set(str(settings.click_timeout_ms))
        self.interval_var.set(str(settings.session_interval_ms))
        self.run_count_var.set(str(settings.run_count))
        mode = "vô hạn" if settings.run_forever else f"{settings.run_count} lượt"
        retreat = {"yellow": "Vàng", "red": "Đỏ", "never": "Khô máu"}[settings.retreat_at]
        self.append_log(
            "Cấu hình",
            f"Chờ màn hình đổi {settings.click_timeout_ms} ms · nghỉ {settings.session_interval_ms} ms · {mode} · Rút lui: {retreat}",
            module="artifact_adventure",
        )
        return True

    def _refresh_start_buttons(self) -> None:
        blocked = self._starts_blocked() or self.worker is not None
        self._set_start_buttons("disabled" if blocked else "normal")

    def start(self) -> None:
        if self._starts_blocked() or self.start_button.instate(["disabled"]):
            return
        if not self.apply():
            return
        self.active_module = "artifact_adventure"
        self.control.stop_event.clear()
        self._set_start_buttons("disabled")
        self.stop_button.configure(state="normal")
        self.status_var.set("Đang tìm LDPlayer...")
        self.append_log("Start", "Đang tìm LDPlayer và kiểm tra độ phân giải, DPI")
        self._start_checked_worker(self.run_worker, "GameToolWorker", self.control.stop_event)

    def start_fishing(self) -> None:
        if self._starts_blocked() or self.fishing_start_button.instate(["disabled"]):
            return
        try:
            settings = FishingSettings.parse(self.fishing_bait_limit_var.get())
            save_settings(data_root() / "fishing/settings.json", settings)
        except (ValueError, OSError) as error:
            messagebox.showerror("Cấu hình Câu Cá không hợp lệ", str(error), parent=self.root)
            return
        self.fishing_control.bait_stop_at = settings.bait_stop_at
        self.active_module = "fishing"
        self.fishing_timing_clicks = 0
        self.fishing_caught_this_round = False
        self.fishing_round_completed = False
        self.fishing_bait_count_var.set("Mồi câu: chưa đọc")
        self.fishing_control.stop_event.clear()
        self._set_start_buttons("disabled")
        self.fishing_stop_button.configure(state="normal")
        self.fishing_status_var.set("Đang tìm LDPlayer...")
        self.append_log("Start", "Đang tìm nút câu cá · chạy liên tục", module="fishing")
        self._start_checked_worker(
            self.run_fishing_worker, "FishingWorker", self.fishing_control.stop_event
        )

    def start_campaign(self) -> None:
        if self._starts_blocked() or self.campaign_start_button.instate(["disabled"]):
            return
        if self.worker is not None:
            return
        self._campaign_pinball_run = self.campaign_return_to_pinball.get()
        self.active_module = "campaign"
        self.campaign_control.stop_event.clear()
        self._campaign_wait_notice_logged = False
        self._set_start_buttons("disabled")
        self.campaign_pinball_button.configure(state="disabled")
        self.campaign_stop_button.configure(state="normal")
        self.campaign_status_var.set("Đang tìm LDPlayer...")
        self.append_log("Kiểm tra", "Đang nhận diện màn xếp đội hình Chiến dịch")
        self._start_checked_worker(
            self.run_campaign_worker, "CampaignWorker", self.campaign_control.stop_event
        )

    @property
    def _campaign_warm_started(self) -> bool:
        return self._campaign_preload is not None

    def _on_campaign_tab(self, tab: ttk.Frame) -> None:
        if self._starts_blocked() or self._campaign_warm_started:
            return
        if self.notebook.select() != str(tab):  # type: ignore[no-untyped-call]
            return
        self._campaign_preload = threading.Thread(
            target=self._warm_campaign_runtime,
            args=(self.campaign_runtime_cache, self.messages),
            name="CampaignPreload",
            daemon=True,
        )
        self._campaign_preload.start()

    @staticmethod
    def _warm_campaign_runtime(
        cache: CampaignRuntimeCache, messages: queue.Queue[dict[str, Any]]
    ) -> None:
        try:
            cache.get()
            messages.put({"event": "campaign_runtime_ready"})
        except Exception as error:  # noqa: BLE001 - report background preload failures
            write_log_event(
                data_root() / "logs",
                {"event": "campaign_runtime_error", "reason": str(error)},
                error,
            )
            messages.put({"event": "campaign_runtime_error", "reason": str(error)})

    def _build_ldplayer_menu(self) -> None:
        menu_bar = tk.Menu(self.root)
        menu = tk.Menu(menu_bar, tearoff=False)
        choice = tk.StringVar(master=self.root)

        def select(window: LdWindow | None) -> None:
            self.ldplayer_target = window

        def refresh() -> None:
            menu.delete(0, "end")
            selected = self.ldplayer_target
            choice.set(f"{selected.hwnd}:{selected.pid}" if selected else "auto")
            busy = (self.worker is not None and self.worker.is_alive()) or self._treasure_tracking()
            state: Literal["disabled", "normal"] = "disabled" if busy else "normal"
            menu.add_radiobutton(
                label="Tự động khi chỉ mở một cửa sổ",
                variable=choice,
                value="auto",
                state=state,
                command=lambda: select(None),
            )
            menu.add_separator()
            windows = find_ldplayer_windows()
            for window in sorted(windows, key=lambda item: (item.title.casefold(), item.pid)):
                menu.add_radiobutton(
                    label=f"{window.title} (PID {window.pid})",
                    variable=choice,
                    value=f"{window.hwnd}:{window.pid}",
                    state=state,
                    command=partial(select, window),
                )
            if not windows:
                menu.add_command(label="Không tìm thấy cửa sổ LDPlayer", state="disabled")

        menu.configure(postcommand=refresh)
        menu_bar.add_cascade(label="LDPlayer", menu=menu)
        self.root.configure(menu=menu_bar)

    def start_rally(self) -> None:
        if self._starts_blocked() or self.rally_start_button.instate(["disabled"]):
            return
        if sys.platform != "win32":
            self.rally_status_var.set("Săn vàng cần Windows và LDPlayer.")
            return
        self.active_module = "rally"
        self.rally_status_var.set("Đang tìm LDPlayer...")
        self.rally_control.stop_event.clear()
        self._set_start_buttons("disabled")
        self.rally_stop_button.configure(state="normal")
        self._start_checked_worker(
            self.run_rally_worker, "RallyWorker", self.rally_control.stop_event
        )

    def check_updates(self, manual: bool = True) -> None:
        updates.check_updates(self, manual, PUBLIC_KEYS)

    def clear_logs(self) -> None:
        if (
            self.worker is not None
            and self.worker.is_alive()
            and getattr(self, "active_module", "artifact_adventure") == "artifact_adventure"
        ):
            self._clear_after_stop = True
            if not self._active_control().stop_event.is_set():
                self.stop()
            self._active_status().set("Đang dừng để xóa log và ảnh chụp...")
            return
        self._clear_logs_now()

    def _clear_logs_now(self) -> None:
        try:
            clear_output(data_root() / "output")
        except OSError as error:
            messagebox.showerror("Không xóa được log", str(error), parent=self.root)
            return
        for row in self.log.get_children():
            self.log.delete(row)
        getattr(self, "_reports", {}).pop("artifact_adventure", None)
        self.status_var.set("Đã xóa log và ảnh chụp")

    def run_worker(self) -> None:
        artifact_adventure_session.run_session_worker(
            self.control, self.messages.put, self.assets_installer, self.update_state,
            report=getattr(self, "_reports", {}).get("artifact_adventure"),
        )

    def run_rally_worker(self) -> None:
        rally_session.run_session_worker(
            self.rally_control, self.messages.put, progress=self.rally_progress,
            report=getattr(self, "_reports", {}).get("rally"),
        )

    def run_fishing_worker(self) -> None:
        fishing_session.run_session_worker(
            self.fishing_control, self.messages.put,
            report=getattr(self, "_reports", {}).get("fishing"),
        )

    def run_campaign_worker(
        self,
        *,
        device: tuple[Path, str, str] | None = None,
        output: Path | None = None,
    ) -> None:
        run_campaign(
            self.campaign_control,
            self.messages.put,
            cache=getattr(self, "campaign_runtime_cache", None),
            editor=getattr(self, "_campaign_editor", None),
            return_to_pinball=getattr(self, "_campaign_pinball_run", False),
            device=device,
            output=output,
            report=getattr(self, "_reports", {}).get("campaign") if output is None else None,
        )

    def close(self) -> None:
        self.control.stop_event.set()
        self.fishing_control.stop_event.set()
        if hasattr(self, "rally_control"):
            self.rally_control.stop_event.set()
        self.campaign_control.stop_event.set()
        self.root.destroy()


def main() -> None:
    (data_root() / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=data_root() / "logs" / "update.log", level=logging.INFO)
    while True:
        try:
            if not run_startup_gate():
                return
            break
        except MigrationRequired as error:
            show_migration(error.migration)
            return
        except UpdateInProgress as error:
            messagebox.showinfo("Đang cập nhật", str(error))
            return
        except Exception as error:
            logging.getLogger(__name__).exception("Startup update gate failed")
            if not messagebox.askretrycancel(
                "Không thể mở GameTool",
                f"Chưa xác minh được phiên bản hoặc cập nhật thất bại: {error}\n\nBấm Thử lại khi đã có kết nối.",
            ):
                return
    root = tk.Tk()
    if sys.platform == "win32":
        cast(Any, root).iconbitmap(default=str(resource_root() / "assets" / "logo.ico"))
    style = ttk.Style(root)
    if root.tk.call("tk", "windowingsystem") == "win32" and "vista" in style.theme_names():
        style.theme_use("vista")
    window = GameToolWindow(root)
    start_usage_session(data_root(), "gui")
    crash_log = None
    if sys.platform == "win32" and not faulthandler.is_enabled():
        try:
            crash_log = (data_root() / "logs" / "crash.log").open("wb")
            faulthandler.enable(file=crash_log, all_threads=True)
        except (OSError, RuntimeError):
            logging.getLogger(__name__).exception("Cannot enable native crash diagnostics")
    try:
        root.mainloop()
    finally:
        if crash_log is not None:
            faulthandler.disable()
            crash_log.close()
        finish_usage_session()
    if window._migration is not None:
        show_migration(window._migration)


if __name__ == "__main__":
    main()
