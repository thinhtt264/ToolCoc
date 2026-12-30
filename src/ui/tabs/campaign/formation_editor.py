from __future__ import annotations

import tkinter as tk
import webbrowser
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from tkinter import messagebox, ttk
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import cv2
import numpy as np
from gametool.desktop.session import resource_root
from gametool.tatari_assets import TatariCatalog, TatariReference

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def _open_campaign_source(self: GameToolWindow) -> None:
    url = self._campaign_source_url
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc:
        webbrowser.open_new_tab(url)


@lru_cache(maxsize=25)
def _load_portrait(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f"Invalid Tatari portrait: {path}")
    return image


def _board_portrait(root: tk.Tk, path: Path, size: int) -> tk.PhotoImage:
    original = _load_portrait(path)
    height, width = original.shape[:2]
    scale = size / max(width, height)
    dimensions = (max(1, round(width * scale)), max(1, round(height * scale)))
    thumbnail = cv2.resize(original, dimensions, interpolation=cv2.INTER_AREA)
    _, png = cv2.imencode(".png", thumbnail)
    return tk.PhotoImage(master=root, data=png.tobytes(), format="png")


def _render_campaign_board(self: GameToolWindow) -> None:
    try:
        lookup = self._campaign_editor.preview_lookup()
    except RuntimeError:
        return
    if lookup.formation is None:
        for cell_row in self.campaign_cells:
            for cell in cell_row:
                cell.configure(image="", text="·")
        return
    for row, values in enumerate(lookup.formation.board):
        for column, unit in enumerate(values):
            image: tk.PhotoImage | str = ""
            if unit is not None:
                if unit.image_path not in self._campaign_images:
                    self._campaign_images[unit.image_path] = _board_portrait(
                        self.root, unit.image_path, self._campaign_portrait_size
                    )
                image = self._campaign_images[unit.image_path]
            self.campaign_cells[row][column].configure(
                image=image,
                text="" if unit else ("+" if self._campaign_editor.manual_enabled else "·"),
            )


def _show_campaign_cell(self: GameToolWindow, row: int, column: int, _event: tk.Event) -> None:
    try:
        lookup = self._campaign_editor.preview_lookup()
    except RuntimeError:
        return
    if lookup.formation is None:
        return
    unit = lookup.formation.board[row][column]
    self.campaign_hover_var.set(
        f"Ô {row + 1}-{column + 1}: {unit.name}" if unit else f"Ô {row + 1}-{column + 1}: trống"
    )


def _toggle_campaign_manual(self: GameToolWindow) -> None:
    enabled = not self._campaign_editor.manual_enabled
    self._campaign_editor.manual_enabled = enabled
    self.campaign_customize_button.configure(text="Dùng đề xuất" if enabled else "Tùy chỉnh")
    if self._campaign_editor.stage is None:
        self.campaign_status_var.set(
            "Tùy chỉnh đã bật. Bấm Start để nạp đội hình đề xuất."
            if enabled
            else "Sẵn sàng. Mở màn xếp đội hình Chiến dịch."
        )
    elif self._campaign_waiting_for_edit:
        self.campaign_status_var.set(
            "Chọn Tatari trên bảng rồi bấm Tiếp tục."
            if enabled
            else "Đã chọn đội hình đề xuất. Bấm Tiếp tục."
        )
    self._render_campaign_board()


def _choose_campaign_cell(self: GameToolWindow, row: int, column: int) -> None:
    if not self._campaign_editor.manual_enabled:
        messagebox.showinfo(
            "Chưa có đội hình",
            "Bấm Tùy chỉnh để chọn Tatari cho từng ô.",
            parent=self.root,
        )
        return
    if self._campaign_editor.stage is None:
        messagebox.showinfo(
            "Chưa có đội hình",
            "Bấm Start để đọc mã màn và nạp đội hình, sau đó chọn ô này.",
            parent=self.root,
        )
        return
    if self.worker is not None and self.worker.is_alive() and not self._campaign_waiting_for_edit:
        messagebox.showinfo(
            "Đội hình đang chạy",
            "Bấm Stop và chờ tool dừng trước khi chỉnh đội hình.",
            parent=self.root,
        )
        return
    if self._campaign_catalog is None:
        self._campaign_catalog = TatariCatalog(resource_root() / "assets")
    catalog = self._campaign_catalog
    lookup = self._campaign_editor.active_lookup()
    if lookup.formation is None:
        return
    dialog = tk.Toplevel(self.root)
    dialog.title(f"Tatari · ô {row + 1}-{column + 1}")
    dialog.geometry("680x600")
    dialog.minsize(640, 480)
    dialog.transient(self.root)
    dialog.grab_set()
    content = ttk.Frame(dialog, padding=14)
    content.pack(fill="both", expand=True)
    ttk.Label(content, text="Chọn Tatari", style="Title.TLabel").pack(anchor="w")
    ttk.Label(
        content, text=f"Ô {row + 1}-{column + 1} · bấm vào hình để chọn", style="Muted.TLabel"
    ).pack(anchor="w", pady=(0, 10))
    ttk.Label(content, text="Tìm tên Tatari", style="Muted.TLabel").pack(anchor="w", pady=(0, 4))
    search = tk.StringVar()
    search_entry = ttk.Entry(content, textvariable=search)
    search_entry.pack(fill="x", pady=(0, 10))
    filters = tk.Frame(content, background="#f4f7fb")
    filters.pack(fill="x", pady=(0, 10))
    selected_element = tk.StringVar(value="all")
    filter_buttons: dict[str, tk.Button] = {}

    def filter_command(value: str) -> Callable[[], None]:
        def choose() -> None:
            select_element(value)

        return choose

    for key, label, color in (
        ("all", "Tất cả", "#30264f"),
        ("water", "Nước", "#1684df"),
        ("fire", "Lửa", "#e83d58"),
        ("grass", "Lá", "#49ad38"),
        ("rock", "Đá", "#956637"),
        ("lightning", "Điện", "#d49a0b"),
    ):
        button = tk.Button(
            filters,
            text=label,
            background=color,
            foreground="white",
            activebackground=color,
            activeforeground="white",
            borderwidth=1,
            relief="flat",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=5,
            command=filter_command(key),
        )
        button.pack(side="left", padx=(0, 6))
        filter_buttons[key] = button

    gallery = ttk.Frame(content)
    gallery.pack(fill="both", expand=True)
    canvas = tk.Canvas(gallery, background="#f4f7fb", highlightthickness=0)
    canvas.pack(side="left", fill="both", expand=True)
    scrollbar = ttk.Scrollbar(gallery, orient="vertical", command=canvas.yview)
    scrollbar.pack(side="right", fill="y")
    canvas.configure(yscrollcommand=scrollbar.set)
    cards = tk.Frame(canvas, background="#f4f7fb")
    canvas_window = canvas.create_window((0, 0), window=cards, anchor="nw")
    cards.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda event: canvas.itemconfigure(canvas_window, width=event.width))
    for index in range(4):
        cards.grid_columnconfigure(index, weight=1)
    photos: dict[Path, tk.PhotoImage] = {}
    placed = {unit.tatari.family.casefold(): unit.tatari for unit in lookup.positions}
    current = lookup.formation.board[row][column]

    def scroll_cards(event: tk.Event) -> None:
        canvas.yview_scroll(-3 if event.delta > 0 else 3, "units")

    canvas.bind("<MouseWheel>", scroll_cards)

    def apply_selection(unit: TatariReference | None) -> None:
        try:
            self._campaign_editor.set_cell(row + 1, column + 1, unit)
        except (RuntimeError, ValueError) as error:
            messagebox.showerror("Đội hình không hợp lệ", str(error), parent=dialog)
            return
        self._render_campaign_board()
        dialog.destroy()

    def selection_click(choice: TatariReference) -> Callable[[tk.Event], None]:
        def choose(_event: tk.Event) -> None:
            apply_selection(choice)

        return choose

    def refresh(*_: object) -> None:
        for widget in cards.winfo_children():
            widget.destroy()
        choices = catalog.family_representatives(
            query=search.get(),
            element=None if selected_element.get() == "all" else selected_element.get(),
        )
        for index, representative in enumerate(choices):
            unit = placed.get(representative.family.casefold(), representative)
            active = current is not None and unit.family.casefold() == current.family.casefold()
            background = {
                "water": "#e9f5ff",
                "fire": "#fff0f2",
                "grass": "#edf9e9",
                "rock": "#f7f0e8",
                "lightning": "#fff8df",
            }[unit.element]
            card = tk.Frame(
                cards,
                width=136,
                height=122,
                background=background,
                highlightthickness=2,
                highlightbackground="#2469d8" if active else "#d9e3ef",
            )
            card.grid(row=index // 4, column=index % 4, padx=5, pady=5, sticky="nsew")
            card.pack_propagate(False)
            if unit.image_path not in photos:
                original = tk.PhotoImage(master=dialog, file=str(unit.image_path))
                factor = max(1, (max(original.width(), original.height()) + 71) // 72)
                photos[unit.image_path] = original.subsample(factor)
            portrait = tk.Label(card, image=photos[unit.image_path], background=background)
            portrait.pack(expand=True, pady=(3, 0))
            name = tk.Label(
                card,
                text=unit.name,
                background=background,
                foreground="#26374f",
                font=("Segoe UI", 9, "bold"),
                wraplength=120,
            )
            name.pack(pady=(0, 4))
            choose_card = selection_click(unit)
            for widget in (card, portrait, name):
                widget.bind("<Button-1>", choose_card)
                widget.bind("<MouseWheel>", scroll_cards)
            if unit.family.casefold() in placed:
                check = tk.Label(
                    card,
                    text="✓",
                    background="#2da66f",
                    foreground="white",
                    font=("Segoe UI", 9, "bold"),
                    padx=3,
                )
                check.place(relx=1, x=-4, y=4, anchor="ne")
                check.bind("<Button-1>", choose_card)
        if not choices:
            tk.Label(
                cards,
                text="Không tìm thấy Tatari",
                background="#f4f7fb",
                foreground="#65758b",
                font=("Segoe UI", 10),
            ).grid(row=0, column=0, columnspan=4, pady=32)
        canvas.yview_moveto(0)

    def select_element(value: str) -> None:
        selected_element.set(value)
        for key, button in filter_buttons.items():
            button.configure(relief="sunken" if key == value else "flat")
        refresh()

    actions = ttk.Frame(content)
    actions.pack(fill="x", pady=(8, 0))
    ttk.Button(actions, text="Bỏ trống", command=lambda: apply_selection(None)).pack(side="left")
    ttk.Button(actions, text="Đóng", command=dialog.destroy).pack(side="right")
    search_trace = search.trace_add("write", refresh)

    def release_search(event: tk.Event) -> None:
        if event.widget is dialog:
            search.trace_remove("write", search_trace)
            photos.clear()

    dialog.bind("<Destroy>", release_search, add="+")
    refresh()
    search_entry.focus_set()
