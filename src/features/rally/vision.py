from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from gametool.core import Frame, Point, Rect
from gametool.vision.templates import TemplateMatcher

RallyScreen = Literal["chat", "detail", "list", "map", "arena", "player_profile", "unknown"]
RallyOutcome = Literal["joined", "unavailable", "still_available", "unknown"]
RallyPopup = Literal["confirm", "map_tile"]
RallyNavigation = Literal["back", "close_list", "open_chat"]


@dataclass(frozen=True)
class RallyTarget:
    bounds: Rect
    anchor: bytes
    slots: tuple[int, int] | None = None

    @property
    def point(self) -> Point:
        return self.bounds.center

    @property
    def full(self) -> bool:
        return self.slots is not None and self.slots[0] >= self.slots[1]


def same_rally_anchor(left: bytes, right: bytes) -> bool:
    if not left or len(left) != len(right):
        return False
    a = np.frombuffer(left, dtype=np.uint8).astype(np.int16)
    b = np.frombuffer(right, dtype=np.uint8).astype(np.int16)
    return bool(np.mean(np.abs(a - b)) < 8)


def _green(image: np.ndarray) -> np.ndarray:
    return cv2.inRange(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), (28, 105, 100), (65, 255, 255))


def _glyphs(mask: np.ndarray) -> list[np.ndarray]:
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8))
    parts = []
    for index in range(1, count):
        x, y, width, height, area = (int(value) for value in stats[index])
        if width >= 2 and height >= 7 and area >= 8:
            parts.append((x, labels[y : y + height, x : x + width] == index))
    return [part for _, part in sorted(parts, key=lambda item: item[0])]


def _normal_glyph(mask: np.ndarray) -> np.ndarray:
    return cv2.resize(mask.astype(np.float32), (16, 24), interpolation=cv2.INTER_AREA)


class RallySlotReader:
    def __init__(self, asset_dir: Path):
        self.people = TemplateMatcher.from_file(asset_dir / "slot_people.png", (0.85, 0.96, 1.06), 0.8)
        self.templates: dict[str, list[np.ndarray]] = {label: [] for label in "0123456789/"}
        for label, templates in self.templates.items():
            for font in (cv2.FONT_HERSHEY_SIMPLEX, cv2.FONT_HERSHEY_DUPLEX):
                for thickness in (1, 2, 3):
                    mask = np.zeros((36, 32), np.uint8)
                    cv2.putText(mask, label, (3, 27), font, 0.8, 1, thickness)
                    glyphs = _glyphs(mask)
                    if len(glyphs) == 1:
                        templates.append(_normal_glyph(glyphs[0]))
        observed = cv2.imread(str(asset_dir / "full_slots_label.png"), cv2.IMREAD_GRAYSCALE)
        if observed is not None:
            glyphs = _glyphs(observed < 115)
            if len(glyphs) == 3:
                for label, glyph in zip("4/4", glyphs, strict=True):
                    self.templates[label].append(_normal_glyph(glyph))

    def read_text(self, crop: np.ndarray) -> tuple[int, int] | None:
        if not crop.size:
            return None
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
        glyphs = _glyphs(gray < 115)
        if not 3 <= len(glyphs) <= 7:
            return None
        labels = []
        for part in glyphs:
            glyph = _normal_glyph(part)
            scores = sorted(
                (min(float(np.abs(glyph - sample).mean()) for sample in templates), label)
                for label, templates in self.templates.items() if templates
            )
            distance, label = scores[0]
            if distance > 0.31 or scores[1][0] - distance < 0.025:
                return None
            labels.append(label)
        parts = "".join(labels).split("/")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            return None
        occupied, capacity = (int(part) for part in parts)
        return (occupied, capacity) if 0 <= occupied <= 999 and 0 < capacity <= 999 else None

    def read(self, crop: np.ndarray) -> tuple[int, int] | None:
        match = self.people.match(crop)
        if match is None:
            return None
        icon = match.rect
        area = Rect(icon.x + icon.w + 1, icon.y - 1, 63, icon.h + 2).crop(crop)
        return self.read_text(area)


class RallyVision:
    def __init__(self, asset_dir: Path):
        common = asset_dir / "common"
        rally = asset_dir / "rally"
        scales = (0.55, 0.60, 0.65)
        self.alliance = TemplateMatcher.from_file(
            rally / "map_alliance_label.png", (0.90, 0.96, 0.97, 1.0), 0.80, roi=Rect(415, 790, 125, 116)
        )
        self.open_chat = TemplateMatcher.from_file(
            common / "btn_open_chat.png", scales, 0.78, roi=Rect(445, 690, 95, 120)
        )
        self.send = TemplateMatcher.from_file(
            common / "btn_send_chat.png", scales, 0.78, roi=Rect(420, 780, 120, 120)
        )
        self.back = TemplateMatcher.from_file(
            common / "btn_back.png", scales, 0.8, roi=Rect(0, 845, 95, 115)
        )
        self.close = TemplateMatcher.from_file(
            common / "btn_close.png", (0.85, 1.0, 1.15), 0.82,
            mask_path=common / "btn_close_mask.png", roi=Rect(195, 860, 150, 100)
        )
        self.map_tile_label = TemplateMatcher.from_file(
            rally / "map_best_achievement_label.png",
            (0.9, 0.95, 1.0, 1.05, 1.1), 0.86, roi=Rect(130, 655, 280, 163),
        )
        self.map_tile_close = TemplateMatcher.from_file(
            common / "btn_close.png", (0.75, 0.85, 0.95, 1.05, 1.15), 0.8,
            mask_path=common / "btn_close_mask.png", roi=Rect(225, 890, 90, 70),
        )
        self.list_header = TemplateMatcher.from_file(
            rally / "list_header.png", scales, 0.78, roi=Rect(0, 90, 235, 105)
        )
        self.join = TemplateMatcher.from_file(
            common / "btn_join.png", (0.55, 0.60, 0.65, 0.75, 0.80), 0.77
        )
        self.confirm = TemplateMatcher.from_file(
            common / "btn_confirm.png", (0.48, 0.55, 0.60, 0.66, 0.73), 0.80
        )
        self.already_joined = TemplateMatcher.from_file(
            rally / "already_joined_label.png", (0.85, 0.95, 0.97, 1.0, 1.1, 1.2), 0.82
        )
        self.pending_approval = TemplateMatcher.from_file(
            rally / "pending_approval_label.png", (0.55, 0.65, 0.8, 0.9, 1.0, 1.1), 0.82
        )
        self.slots = RallySlotReader(rally)
        self.arena_title = TemplateMatcher.from_file(
            rally / "arena_title.png", (0.95, 1.0, 1.05), 0.82, roi=Rect(100, 0, 340, 95)
        )
        self.members = TemplateMatcher.from_file(
            rally / "detail_members.png", (0.94, 1.0, 1.06), 0.78, roi=Rect(0, 400, 300, 240)
        )
        self.profile_visit = TemplateMatcher.from_file(
            rally / "profile_visit.png", (0.9, 0.95, 1.0, 1.05, 1.1), 0.79
        )
        self.profile_more = TemplateMatcher.from_file(
            rally / "profile_more.png", (0.9, 1.0, 1.1), 0.8
        )
        self.result_titles = (
            TemplateMatcher.from_file(
                rally / "rally_complete.png", (0.95, 1.0, 1.05), 0.76, roi=Rect(55, 25, 430, 230)
            ),
            TemplateMatcher.from_file(
                rally / "rally_unavailable.png", (0.95, 1.0, 1.05), 0.8, roi=Rect(50, 180, 440, 310)
            ),
        )

    def chat_ready(self, frame: Frame) -> bool:
        return self.screen(frame) == "chat"

    def screen(self, frame: Frame) -> RallyScreen:
        # Chat can remain fully visible behind a floating profile. Require the
        # adjacent menu before authorizing Back, even if the card moved.
        visits = self._green_buttons(frame.image, Rect(0, 350, 540, 610), self.profile_visit)
        if visits:
            for visit in visits:
                menu = Rect(visit.center.x + 105, visit.center.y - 42, 110, 84)
                if self.profile_more.match(menu.crop(frame.image)):
                    return "player_profile"
            return "unknown"
        if self.send.match(frame.image):
            return "chat"
        if self.list_header.match(frame.image):
            return "list"
        if self.back.match(frame.image):
            if self.arena_title.match(frame.image):
                return "arena"
            return "detail" if self.members.match(frame.image) else "unknown"
        if self.alliance.match(frame.image):
            return "map"
        return "unknown"

    @staticmethod
    def _green_buttons(image: np.ndarray, area: Rect, matcher: TemplateMatcher) -> tuple[Rect, ...]:
        crop = area.crop(image)
        if crop.size == 0:
            return ()
        green = _green(crop)
        if cv2.countNonZero(green) < 40:
            return ()
        connected = cv2.morphologyEx(green, cv2.MORPH_CLOSE, np.ones((5, 21), dtype=np.uint8))
        count, _, components, _ = cv2.connectedComponentsWithStats(connected)
        min_height, min_width = min(template.shape for template, _, _ in matcher.variants)
        regions: list[Rect] = []
        height, width = green.shape
        for x, y, w, h, pixels in components[1:count]:
            if w < min_width * 0.65 or h < min_height * 0.6 or pixels < 80:
                continue
            left, top = max(0, int(x) - 8), max(0, int(y) - 6)
            right, bottom = min(width, int(x + w) + 8), min(height, int(y + h) + 6)
            regions.append(Rect(left, top, right - left, bottom - top))
        candidates: list[tuple[float, Rect]] = []
        for region in regions:
            gray = cv2.cvtColor(region.crop(crop), cv2.COLOR_BGR2GRAY)
            for template, mask, _ in matcher.variants:
                height, width = template.shape
                if height > gray.shape[0] or width > gray.shape[1]:
                    continue
                scores = cv2.matchTemplate(gray, template, cv2.TM_CCOEFF_NORMED, mask=mask)
                local = cv2.dilate(scores, np.ones((9, 9), dtype=np.uint8))
                for y, x in zip(*np.where((scores >= matcher.threshold) & (scores == local)), strict=True):
                    ix, iy = int(x) + region.x, int(y) + region.y
                    sample = green[iy : iy + height, ix : ix + width]
                    if cv2.countNonZero(sample) < sample.size * 0.24:
                        continue
                    candidates.append(
                        (float(scores[y, x]), Rect(ix + area.x, iy + area.y, width, height))
                    )
        kept: list[Rect] = []
        for _, rect in sorted(candidates, key=lambda candidate: candidate[0], reverse=True):
            if all(
                abs(rect.center.x - other.center.x) > min(rect.w, other.w) // 2
                or abs(rect.center.y - other.center.y) > min(rect.h, other.h) // 2
                for other in kept
            ):
                kept.append(rect)
        return tuple(sorted(kept, key=lambda rect: (rect.y, rect.x)))

    def confirm_point(self, frame: Frame) -> Point | None:
        buttons = self._green_buttons(frame.image, Rect(22, 72, 496, 810), self.confirm)
        return buttons[0].center if len(buttons) == 1 else None

    def popup(self, frame: Frame) -> tuple[RallyPopup, Point | None] | None:
        if self.map_tile_label.match(frame.image):
            close = self.map_tile_close.match(frame.image)
            return "map_tile", close.rect.center if close else None
        confirm = self.confirm_point(frame)
        if confirm is None:
            return None
        if any(title.match(frame.image) for title in self.result_titles):
            return "confirm", confirm
        return "confirm", None

    @staticmethod
    def _anchor(image: np.ndarray, bounds: Rect, screen: RallyScreen) -> bytes:
        if screen == "detail":
            # The title moves with the panel. Exclude the countdown and the
            # member portraits, which can change while a join is pending.
            title_area = Rect(80, 395, 350, 43).crop(image)
            if title_area.size == 0:
                return b""
            return cv2.resize(cv2.cvtColor(title_area, cv2.COLOR_BGR2GRAY), (48, 10)).tobytes()
        # Chat/list labels have a stable title and thumbnail above the button.
        offset = 78 if screen == "chat" else 65
        region = Rect(bounds.center.x - 71, bounds.y - offset, 142, 27).crop(image)
        if region.size == 0:
            return b""
        title = cv2.resize(cv2.cvtColor(region, cv2.COLOR_BGR2GRAY), (24, 10)).tobytes()
        if screen != "chat":
            return title
        # Include a small sender-area image only for a candidate button. Two
        # different people can target the same map tile at the same time.
        sender = Rect(110, bounds.y - 155, 105, 43).crop(image)
        if sender.size == 0:
            return title
        return title + cv2.resize(cv2.cvtColor(sender, cv2.COLOR_BGR2GRAY), (24, 10)).tobytes()

    def joins(self, frame: Frame, screen: RallyScreen) -> tuple[RallyTarget, ...]:
        area = {
            "chat": Rect(105, 121, 414, 663),
            "list": Rect(24, 174, 486, 726),
            "detail": Rect(84, 857, 450, 80),
        }.get(screen)
        if area is None:
            return ()
        targets: list[RallyTarget] = []
        for bounds in self._green_buttons(frame.image, area, self.join):
            slot_area = Rect(bounds.center.x - 78, bounds.y - 62, 158, 55).crop(frame.image)
            slots = self.slots.read(slot_area)
            targets.append(RallyTarget(bounds, self._anchor(frame.image, bounds, screen), slots))
        return tuple(targets)

    def result(self, frame: Frame, screen: RallyScreen, target: RallyTarget) -> RallyOutcome:
        if not same_rally_anchor(target.anchor, self._anchor(frame.image, target.bounds, screen)):
            return "unknown"
        if screen == "detail":
            candidates = self.joins(frame, screen)
            if len(candidates) > 1:
                return "unknown"
            candidate = candidates[0] if candidates else None
            status_area = Rect(84, 857, 450, 80)
        else:
            candidate = self.matching_join(frame, screen, target)
            status_area = Rect(target.point.x - 117, target.bounds.y - 16, 234, target.bounds.h + 32)
        if candidate is not None:
            return "unavailable" if candidate.full else "still_available"
        status = status_area.crop(frame.image)
        if self.already_joined.match(status) or self.pending_approval.match(status):
            return "joined"
        return "unknown"

    def matching_join(self, frame: Frame, screen: RallyScreen, target: RallyTarget) -> RallyTarget | None:
        candidates = self.joins(frame, screen)
        if screen == "detail":
            if len(candidates) == 1 and same_rally_anchor(candidates[0].anchor, target.anchor):
                return candidates[0]
            return None
        return next((
            candidate for candidate in candidates
            if abs(candidate.point.x - target.point.x) < 12
            and abs(candidate.point.y - target.point.y) < 12
            and same_rally_anchor(candidate.anchor, target.anchor)
        ), None)

    def nav_point(self, frame: Frame, action: RallyNavigation) -> Point | None:
        if action == "open_chat" and not self.alliance.match(frame.image):
            return None
        matcher = {"back": self.back, "close_list": self.close, "open_chat": self.open_chat}[action]
        match = matcher.match(frame.image)
        return match.rect.center if match else None

    def list_signature(self, frame: Frame) -> bytes:
        # Thumbnails at the left edge exclude the changing timers and Join labels.
        region = Rect(34, 188, 86, 680).crop(frame.image)
        return cv2.resize(cv2.cvtColor(region, cv2.COLOR_BGR2GRAY), (12, 72)).tobytes()
