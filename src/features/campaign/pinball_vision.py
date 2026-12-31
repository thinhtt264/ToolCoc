"""Visual evidence for the Pinball overlay, in normalized 540 × 960 coordinates."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from gametool.core import Point, Rect
from gametool.vision.templates import TemplateMatcher

TVState = Literal["battle", "boss", "gold", "defeat", "unknown"]


def _sprite(path: Path) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise FileNotFoundError(path)
    return image


class PinballDetector:
    def __init__(self, assets: Path):
        root = assets / "campaign/pinball"
        # Only the doorway is shared by the return icon and the version with an arrow.
        icon = _sprite(root / "txui_battle_fight_icon02.png")
        self.door = TemplateMatcher(
            icon[10:58, 12:53, :3],
            (0.56, 0.59, 0.62, 0.66, 0.7),
            0.73,
            roi=Rect(155, 860, 110, 96),
        )
        self.stats = TemplateMatcher.from_file(
            root / "txui_battle_button_statistics.png",
            (0.45, 0.5, 0.53, 0.6, 0.69, 0.74),
            0.72,
            roi=Rect(480, 390, 60, 180),
        )
        tv = _sprite(root / "txui_battle_tv_bg_01.png")
        self.tv = TemplateMatcher(
            tv[:, :, :3],
            (0.69, 0.70, 0.71, 0.72, 0.73),
            0.65,
            mask=tv[:, :, 3],
            roi=Rect(0, 722, 170, 160),
        )
        boss = _sprite(root / "txui_battle_tv_bosswarning.png")
        mask = boss[:, :, 3].copy()
        mask[46:97, 30:180] = 0  # localized banner text
        self.boss = TemplateMatcher(
            boss[:, :, :3],
            (0.64, 0.66, 0.68, 0.70, 0.72),
            0.68,
            mask=mask,
            roi=Rect(0, 740, 168, 128),
        )
        self.during = TemplateMatcher.from_file(
            root / "txui_battle_tv_during_05.png",
            (0.65, 0.69, 0.72),
            0.55,
            roi=Rect(0, 738, 169, 130),
        )
        # A TV shows only a moving slice of either gold layer, with monsters on top.
        clouds = np.vstack(
            [_sprite(root / f"txui_battle_tv_gold_0{i}.png")[:, :460, :3] for i in (1, 2)]
        )
        hsv = cv2.cvtColor(clouds, cv2.COLOR_BGR2HSV)
        hues = hsv[:, :, 0][hsv[:, :, 2] > 180]
        self.gold_hue = int(hues.min()) - 3, int(hues.max()) + 4

        close = _sprite(assets / "common/btn_close.png")
        close_mask = _sprite(assets / "common/btn_close_mask.png")
        self.close = TemplateMatcher(
            close[:, :, :3],
            (0.6, 0.7, 0.8, 0.9, 1, 1.1),
            0.79,
            mask=close_mask,
            roi=Rect(423, 24, 117, 125),
        )

    def return_button(self, image: np.ndarray) -> Point | None:
        door = self.door.best(image)
        if door is None or door.score < self.door.threshold or not self.stats.match(image):
            return None
        return Point(door.rect.center.x + 55, door.rect.center.y)

    def television(self, image: np.ndarray) -> tuple[TVState, Point] | None:
        tv = self.tv.best(image)
        if tv is None or tv.score < self.tv.threshold:
            return None
        center = tv.rect.center
        boss = self.boss.best(image)
        if boss is not None and boss.score >= self.boss.threshold:
            return "boss", center
        area = tv.rect.crop(image)[15:94, 15:139]
        hsv = cv2.cvtColor(area, cv2.COLOR_BGR2HSV)
        gold = cv2.inRange(hsv, (self.gold_hue[0], 110, 175), (self.gold_hue[1], 255, 255))
        if np.mean(gold > 0) > 0.5:
            return "gold", center
        if self.during.match(image):
            return "battle", center
        # Loss lettering fades from violet to cyan on the darkened TV.
        letters = hsv[18:65]
        violet = cv2.inRange(letters, (118, 50, 155), (155, 210, 255))
        cyan = cv2.inRange(letters, (80, 50, 155), (108, 210, 255))
        if (
            np.mean(letters[:, :, 2] < 125) > 0.45
            and np.count_nonzero(violet) > 65
            and np.count_nonzero(cyan) > 65
        ):
            return "defeat", center
        return "unknown", center

    def popup_close(self, image: np.ndarray) -> Point | None:
        """Find the close button of a popup already identified by logcat."""
        close = self.close.best(image)
        if close is None or close.score < self.close.threshold:
            return None
        rect = close.rect
        return Point(rect.center.x + rect.w // 6, rect.center.y - rect.h // 6)
