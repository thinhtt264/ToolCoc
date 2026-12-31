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

        self.gift = TemplateMatcher.from_file(
            root / "txui_shop_selfselected_add.png",
            tuple(i / 100 for i in range(8, 33)),
            0.84,
        )
        close = _sprite(assets / "common/btn_close.png")
        close_mask = _sprite(assets / "common/btn_close_mask.png")
        self.close = TemplateMatcher(
            close[:, :, :3],
            (0.6, 0.7, 0.8, 0.9, 1, 1.1),
            0.79,
            mask=close_mask,
            roi=Rect(368, 32, 172, 284),
        )
        # Use the text only. The direct defeat button is white, the report one is yellow.
        retry = _sprite(assets / "campaign/retry_button.png")
        self.retry_text = TemplateMatcher(
            retry[12:57, 62:185, :3],
            (0.8, 0.9, 0.95, 1, 1.05, 1.1),
            0.76,
            roi=Rect(15, 660, 510, 295),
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

    def report_retry(self, image: np.ndarray) -> Point | None:
        # Skip the text pyramid when the lower screen has no yellow button.
        sample = image[660:955:4, 15:525:4]
        yellow = cv2.inRange(
            cv2.cvtColor(sample, cv2.COLOR_BGR2HSV), (12, 110, 165), (37, 255, 255)
        )
        if cv2.countNonZero(yellow) < 60:
            return None
        match = self.retry_text.match(image)
        if match is None:
            return None
        hsv = cv2.cvtColor(match.rect.crop(image), cv2.COLOR_BGR2HSV)
        if np.mean(cv2.inRange(hsv, (12, 110, 165), (37, 255, 255)) > 0) < 0.32:
            return None
        return match.rect.center

    def gift_popup(self, image: np.ndarray, hinted: bool) -> tuple[bool, Point | None]:
        # Cheap half-size search before masked matching. A log entry alone never authorizes a tap.
        area = cv2.resize(image[170:825, 40:500], (230, 328), interpolation=cv2.INTER_AREA)
        gift = self.gift.best(area)
        if gift is None or gift.score < (0.78 if hinted else self.gift.threshold):
            return False, None
        patch = gift.rect.crop(area)
        yellow = cv2.inRange(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV), (14, 120, 165), (36, 255, 255))
        if np.mean(yellow > 0) < 0.14:
            return False, None
        close = self.close.best(image)
        if close is None or close.score < (self.close.threshold if hinted else 0.85):
            return True, None
        rect = close.rect
        if rect.center.y >= 170 + 2 * gift.rect.center.y:
            return True, None
        return True, Point(rect.center.x + rect.w // 6, rect.center.y - rect.h // 6)
