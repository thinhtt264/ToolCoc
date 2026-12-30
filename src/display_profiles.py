"""Portrait Android displays and their calibration on normalized 540×960 frames."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RosterLayout:
    top_rows: tuple[int, *tuple[int, ...]] = (594,)
    bottom_row: int = 694


@dataclass(frozen=True, slots=True)
class DisplayProfile:
    dpi: int
    roster: RosterLayout = RosterLayout()


DISPLAY_PROFILES = {
    (1080, 1920): DisplayProfile(480),
    (900, 1600): DisplayProfile(400),
    (720, 1280): DisplayProfile(320, RosterLayout(top_rows=(595, 594))),
    (540, 960): DisplayProfile(240),
}
