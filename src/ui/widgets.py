"""Shared Tk widgets and styling."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from math import sqrt
from tkinter import ttk
from tkinter.font import Font


def draw_rounded_rectangle(
    canvas: tk.Canvas,
    left: int,
    top: int,
    right: int,
    bottom: int,
    radius: int,
    fill: str,
    tag: str,
) -> None:
    for x, y in (
        (left, top),
        (right - radius * 2, top),
        (left, bottom - radius * 2),
        (right - radius * 2, bottom - radius * 2),
    ):
        canvas.create_oval(x, y, x + radius * 2, y + radius * 2, fill=fill, outline=fill, tags=tag)
    canvas.create_rectangle(
        left + radius, top, right - radius, bottom, fill=fill, outline=fill, tags=tag
    )
    canvas.create_rectangle(
        left, top + radius, right, bottom - radius, fill=fill, outline=fill, tags=tag
    )


def rounded_photo(
    parent: tk.Misc, width: int, height: int, radius: int, color: str, *, inset: int = 0
) -> tk.PhotoImage:
    image = tk.PhotoImage(master=parent, width=width, height=height)
    for y in range(inset, height - inset):
        edge = min(y - inset, height - inset - 1 - y)
        dy = max(0, radius - edge - 0.5)
        cut = int(radius - sqrt(radius * radius - dy * dy) + 0.5)
        image.put(color, to=(inset + cut, y, width - inset - cut, y + 1))
    return image


class RoundedButton(tk.Canvas):
    icon: tk.PhotoImage

    def __init__(
        self,
        parent: tk.Misc,
        *,
        text: str,
        command: Callable[[], None],
        width: int | None = None,
        height: int,
        radius: int,
        fill: str,
        hover_fill: str,
        foreground: str,
        background: str,
        font: tuple[str, int, str],
        text_offset_x: int = 0,
    ) -> None:
        if width is None:
            width = Font(root=parent, font=font).measure(text) + 24 + 2 * text_offset_x
        super().__init__(
            parent,
            width=width,
            height=height,
            background=background,
            borderwidth=0,
            highlightthickness=0,
            cursor="hand2",
            takefocus=True,
        )
        self._command = command
        draw_rounded_rectangle(self, 0, 0, width, height, radius, fill, "button")
        self.create_text(
            width // 2 + text_offset_x,
            height // 2,
            text=text,
            fill=foreground,
            font=font,
            tags="label",
        )
        self.bind("<Enter>", lambda _event: self._paint(hover_fill))
        self.bind("<Leave>", lambda _event: self._paint(fill))
        self.bind("<Button-1>", lambda _event: self.invoke())
        self.bind("<Return>", lambda _event: self.invoke())
        self.bind("<space>", lambda _event: self.invoke())

    def _paint(self, fill: str) -> None:
        self.itemconfigure("button", fill=fill, outline=fill)

    def invoke(self) -> None:
        self._command()


def configure_style(root: tk.Tk) -> None:
    root.configure(background="#f4f7fb")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TFrame", background="#f4f7fb")
    style.configure("TLabel", background="#f4f7fb", foreground="#213047", font=("Segoe UI", 10))
    style.configure(
        "Title.TLabel",
        background="#f4f7fb",
        foreground="#17263d",
        font=("Segoe UI", 21, "bold"),
    )
    style.configure(
        "Muted.TLabel", background="#f4f7fb", foreground="#65758b", font=("Segoe UI", 10)
    )
    style.configure(
        "Status.TLabel",
        background="#eaf2ff",
        foreground="#1c4a8d",
        padding=(10, 8),
        font=("Segoe UI", 10, "bold"),
    )
    style.configure(
        "TButton",
        background="#ffffff",
        foreground="#253650",
        bordercolor="#cbd7e5",
        padding=(10, 7),
        font=("Segoe UI", 10),
    )
    style.map(
        "TButton",
        background=[("pressed", "#e5edf8"), ("active", "#eef4fd")],
        foreground=[("disabled", "#9aa8b9")],
    )
    style.configure(
        "Accent.TButton",
        background="#2469d8",
        foreground="#ffffff",
        bordercolor="#2469d8",
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Accent.TButton",
        background=[("disabled", "#e5ebf2"), ("pressed", "#174ca7"), ("active", "#3479e8")],
        bordercolor=[("disabled", "#d4deea")],
        foreground=[("disabled", "#69798e")],
    )
    style.configure(
        "Stop.TButton",
        background="#fff3f2",
        foreground="#bd3c35",
        bordercolor="#eac3c0",
        font=("Segoe UI", 10, "bold"),
    )
    style.map(
        "Stop.TButton",
        background=[("disabled", "#e5ebf2"), ("pressed", "#f9dfdc"), ("active", "#fff0ee")],
        bordercolor=[("disabled", "#d4deea")],
        foreground=[("disabled", "#69798e")],
    )
    style.configure("TNotebook", background="#f4f7fb", borderwidth=0, padding=0)
    style.configure(
        "TNotebook.Tab",
        foreground="#52647d",
        padding=(17, 11),
        font=("Segoe UI", 10, "bold"),
        borderwidth=0,
    )
    style.map(
        "TNotebook.Tab",
        foreground=[("selected", "#1d5fc1"), ("active", "#294b7c")],
    )
    style.configure(
        "TLabelframe",
        background="#f4f7fb",
        bordercolor="#d4dfed",
        relief="solid",
        borderwidth=1,
    )
    style.configure(
        "TLabelframe.Label",
        background="#f4f7fb",
        foreground="#344b68",
        font=("Segoe UI", 10, "bold"),
    )
    style.configure(
        "Treeview",
        background="#ffffff",
        fieldbackground="#ffffff",
        foreground="#26374f",
        bordercolor="#dbe4ef",
        rowheight=28,
        font=("Segoe UI", 10),
    )
    style.map(
        "Treeview", background=[("selected", "#dbeaff")], foreground=[("selected", "#173d77")]
    )
    style.configure(
        "Treeview.Heading",
        background="#eaf0f7",
        foreground="#344b68",
        relief="flat",
        padding=(6, 7),
        font=("Segoe UI", 10, "bold"),
    )
    style.configure("TEntry", padding=(6, 5))
    style.configure("TCombobox", padding=(6, 5))
    style.configure("TCheckbutton", background="#f4f7fb", foreground="#253650")
    style.configure("Horizontal.TProgressbar", background="#2469d8", troughcolor="#e4ebf4")
