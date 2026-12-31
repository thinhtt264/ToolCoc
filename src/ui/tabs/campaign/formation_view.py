from __future__ import annotations

import tkinter as tk
import webbrowser
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import cv2
import numpy as np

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
                text="" if unit else "·",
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
