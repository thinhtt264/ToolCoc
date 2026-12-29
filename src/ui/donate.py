from __future__ import annotations

import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from gametool.desktop.session import (
    resource_root,
)
from gametool.ui.widgets import (
    RoundedButton,
    draw_rounded_rectangle,
)

if TYPE_CHECKING:
    from gametool.ui.app import GameToolWindow


def _show_initial_donate_popup(self: GameToolWindow) -> None:
    if not self._donate_popup_seen:
        self.show_donate_popup()


def show_donate_popup(self: GameToolWindow) -> None:
    self._donate_popup_seen = True
    existing = getattr(self, "_donate_popup", None)
    if existing is not None and existing.winfo_exists():
        existing.lift()
        existing.focus_set()
        return

    popup = tk.Toplevel(self.root)
    self._donate_popup = popup
    popup.title("Ủng hộ GameTool")
    popup.configure(background="#f4f7fb")
    popup.resizable(False, False)
    popup.transient(self.root)

    def close_popup() -> None:
        popup.grab_release()
        popup.destroy()
        self._donate_popup = None

    popup.protocol("WM_DELETE_WINDOW", close_popup)
    popup.bind("<Escape>", lambda _event: close_popup())

    panel = tk.Frame(
        popup, background="#ffffff", highlightbackground="#d4dfed", highlightthickness=1
    )
    panel.pack(fill="both", expand=True, padx=14, pady=8)

    self._donate_cat_image = tk.PhotoImage(
        file=str(resource_root() / "assets" / "donate_cat.png")
    ).subsample(8)
    tk.Label(panel, image=self._donate_cat_image, background="#ffffff").pack(pady=(0, 4))
    tk.Label(
        panel,
        text="GameTool hoàn toàn MIỄN PHÍ",
        background="#ffffff",
        foreground="#17263d",
        font=("Segoe UI", 18, "bold"),
    ).pack(padx=12)
    tk.Label(
        panel,
        text="Nếu thấy tool hữu ích, bạn mời mình một ly trà sữa nha! 🧋",
        background="#ffffff",
        foreground="#17263d",
        font=("Segoe UI", 12, "bold"),
        wraplength=370,
        justify="center",
    ).pack(padx=18, pady=(4, 0))
    tk.Label(
        panel,
        text="Mình sẽ cố gắng cập nhật thường xuyên ạ 💗",
        background="#ffffff",
        foreground="#65758b",
        font=("Segoe UI", 10),
        wraplength=370,
        justify="center",
    ).pack(padx=18, pady=(6, 7))

    qr_frame = tk.Frame(
        panel, background="#ffffff", highlightbackground="#f0a6b9", highlightthickness=2
    )
    qr_frame.pack(padx=24)
    self._donate_qr_image = tk.PhotoImage(
        file=str(resource_root() / "assets" / "donate_qr.png")
    ).subsample(2)
    tk.Label(qr_frame, image=self._donate_qr_image, background="#ffffff").pack(padx=8, pady=4)

    bank_card = tk.Canvas(
        panel,
        width=370,
        height=88,
        background="#ffffff",
        borderwidth=0,
        highlightthickness=0,
        takefocus=True,
    )
    bank_card.pack(padx=20, pady=(8, 8))
    draw_rounded_rectangle(bank_card, 0, 0, 370, 88, 20, "#213047", "bank_card")
    bank_card.create_text(
        20, 17, text="Ngân hàng Vietcombank", anchor="w", fill="#ffffff", font=("Segoe UI", 10)
    )
    account_item = bank_card.create_text(
        20, 44, text="9347665645", anchor="w", fill="#ffffff", font=("Segoe UI", 14, "bold")
    )
    bank_card.create_text(
        20, 70, text="TRUONG TIEN THINH", anchor="w", fill="#ffffff", font=("Segoe UI", 10)
    )
    draw_rounded_rectangle(bank_card, 262, 24, 356, 64, 20, "#8bc5aa", "copy")
    copy_text = bank_card.create_text(
        309,
        44,
        text="Sao chép",
        fill="#21493b",
        font=("Segoe UI", 10, "bold"),
        tags="copy",
    )

    def copy_account(_event: tk.Event | None = None) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(bank_card.itemcget(account_item, "text"))  # type: ignore[no-untyped-call]
        bank_card.itemconfigure(copy_text, text="Đã chép")

    bank_card.tag_bind("copy", "<Button-1>", copy_account)
    bank_card.bind("<Return>", copy_account)
    bank_card.bind("<space>", copy_account)
    bank_card.tag_bind("copy", "<Enter>", lambda _event: bank_card.configure(cursor="hand2"))
    bank_card.tag_bind("copy", "<Leave>", lambda _event: bank_card.configure(cursor=""))

    def thank_donor() -> None:
        close_popup()
        messagebox.showinfo("Cảm ơn bạn!", "Cảm ơn bạn đã ủng hộ GameTool 💖", parent=self.root)

    RoundedButton(
        panel,
        text="Thôi được, cho nè 💖",
        command=thank_donor,
        width=250,
        height=48,
        radius=24,
        fill="#ec5f83",
        hover_fill="#f27696",
        foreground="#ffffff",
        background="#ffffff",
        font=("Segoe UI", 12, "bold"),
    ).pack()
    RoundedButton(
        panel,
        text="Để lần sau nhé",
        command=close_popup,
        width=170,
        height=32,
        radius=16,
        fill="#ffffff",
        hover_fill="#fff0f4",
        foreground="#65758b",
        background="#ffffff",
        font=("Segoe UI", 10, "bold"),
    ).pack(pady=(5, 6))

    popup.update_idletasks()
    width = popup.winfo_reqwidth()
    height = popup.winfo_reqheight()
    x = self.root.winfo_rootx() + (self.root.winfo_width() - width) // 2
    y = self.root.winfo_rooty() + (self.root.winfo_height() - height) // 2
    popup.geometry(f"+{max(0, x)}+{max(0, y)}")
    popup.grab_set()
    popup.focus_set()
