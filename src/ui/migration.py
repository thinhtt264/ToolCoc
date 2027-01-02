"""Standalone Discord handoff. No GameTool session is created by this window."""

from __future__ import annotations

import tkinter as tk
import webbrowser
from collections.abc import Callable
from tkinter import messagebox, ttk

from gametool.desktop.session import resource_root
from gametool.ui.widgets import RoundedButton
from gametool.updater.manifest import Migration


def open_discord(parent: tk.Misc, url: str = "https://discord.gg/JvdbQy6zz") -> None:
    try:
        if webbrowser.open_new_tab(url):
            return
    except (OSError, webbrowser.Error):
        pass
    messagebox.showerror("Không mở được Discord", url, parent=parent)


def discord_button(
    parent: tk.Misc, text: str, command: Callable[[], None], background: str
) -> RoundedButton:
    button = RoundedButton(
        parent, text=text, command=command, height=36, radius=18,
        fill="#5865f2", hover_fill="#4752c4", foreground="#ffffff",
        background=background, font=("Segoe UI", 10, "bold"), text_offset_x=14,
    )
    try:
        icon = tk.PhotoImage(master=parent, file=str(resource_root() / "assets" / "discord.png"))
        button.icon = icon.subsample(24)
        button.create_image(22, 18, image=button.icon, tags="discord")
    except tk.TclError:
        # Keep the handoff usable even if an old installation lacks the icon.
        pass
    return button


def build_migration(root: tk.Tk, migration: Migration) -> None:
    root.title("Cập nhật GameTool")
    root.configure(background="#ffffff", padx=32, pady=24)
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.bind("<Escape>", lambda _event: root.destroy())
    tk.Label(
        root, text="Cần cập nhật GameTool", background="#ffffff", foreground="#17263d",
        font=("Segoe UI", 17, "bold"),
    ).pack()
    tk.Label(
        root, text=migration.message, background="#ffffff", foreground="#394b66",
        font=("Segoe UI", 11), wraplength=380, justify="center",
    ).pack(pady=(10, 18))
    primary = discord_button(
        root, "Mở Discord", lambda: open_discord(root, migration.discord_url), "#ffffff"
    )
    primary.pack()
    primary.focus_set()

    def copy_invite() -> None:
        root.clipboard_clear()
        root.clipboard_append(migration.discord_url)
        copy.configure(text="Đã sao chép")

    actions = tk.Frame(root, background="#ffffff")
    actions.pack(pady=(16, 0))
    copy = ttk.Button(actions, text="Sao chép liên kết", command=copy_invite)
    copy.pack(side="left", padx=4)
    ttk.Button(actions, text="Thoát", command=root.destroy).pack(side="left", padx=4)


def show_migration(migration: Migration) -> None:
    root = tk.Tk()
    build_migration(root, migration)
    root.mainloop()
