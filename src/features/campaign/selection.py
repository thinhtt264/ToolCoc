"""Stage-scoped campaign formation edits shared by the GUI and worker."""

from __future__ import annotations

from dataclasses import replace
from threading import RLock
from typing import TYPE_CHECKING

from gametool.features.campaign.formations import CampaignMatrix, FormationLookup
from gametool.tatari_assets import TatariReference

if TYPE_CHECKING:
    from gametool.features.campaign.runtime import CampaignRuntime


def _matching_variant(
    runtime: CampaignRuntime, code: str, board: CampaignMatrix, preferred: int
) -> tuple[int, FormationLookup] | None:
    first = runtime.formation(code)
    for index in sorted(range(first.variants), key=lambda i: i != preferred):
        lookup = runtime.formation(code, index) if index else first
        if lookup.formation is not None and lookup.formation.board == board:
            return index, lookup
    return None


def _match_in_range(
    runtime: CampaignRuntime, previous: str, stage: str, board: CampaignMatrix, variant: int
) -> tuple[int, FormationLookup] | None:
    chapter, start = map(int, previous.split("-"))
    next_chapter, end = map(int, stage.split("-"))
    if chapter != next_chapter or end < start:
        return None
    # A skipped stage must not bridge two disjoint ranges with the same board.
    for number in range(start + 1, end):
        if _matching_variant(runtime, f"{chapter}-{number}", board, variant) is None:
            return None
    return _matching_variant(runtime, stage, board, variant)


class CampaignFormationSelection:
    def __init__(self) -> None:
        self._lock = RLock()
        self._manual_enabled = False
        self.keep_winning = False
        self._stage: str | None = None
        self._recommended: FormationLookup | None = None
        self._variant = 0
        self._pending: tuple[int, FormationLookup] | None = None
        self._user_selected = False
        self._boards: dict[int, CampaignMatrix] = {}

    @property
    def manual_enabled(self) -> bool:
        with self._lock:
            return self._manual_enabled

    @manual_enabled.setter
    def manual_enabled(self, enabled: bool) -> None:
        with self._lock:
            self._manual_enabled = enabled

    def can_keep_winning(
        self, previous: str | None, chapter: int, stage: int, *, defeat: bool, boss: bool
    ) -> bool:
        return (
            self.keep_winning
            and not self.manual_enabled
            and not defeat
            and not boss
            and stage > 1
            and previous == f"{chapter}-{stage - 1}"
        )

    @property
    def stage(self) -> str | None:
        with self._lock:
            return self._stage

    def variant_for(self, stage: str) -> int:
        with self._lock:
            return self._variant if self._stage == stage else 0

    @property
    def pending_variant(self) -> int | None:
        with self._lock:
            return self._pending[0] if self._pending else None

    def select(self, stage: str, lookup: FormationLookup, variant: int, *, defer: bool) -> bool:
        with self._lock:
            if stage != self._stage or lookup.formation is None:
                return False
            if defer:
                self._pending = (variant, lookup) if variant != self._variant else None
            else:
                self._pending = None
                self.load(stage, lookup, variant)
                self._user_selected = True
            return True

    def apply_pending(self) -> None:
        with self._lock:
            if self._pending and self._stage is not None:
                variant, lookup = self._pending
                self.select(self._stage, lookup, variant, defer=False)

    def begin_turn(self, stage: str, runtime: CampaignRuntime) -> bool:
        """Freeze the next deployment and report whether a user choice takes priority."""
        with self._lock:
            self.apply_pending()
            previous = self._recommended.formation if self._recommended else None
            if self._user_selected and self._stage and previous:
                match = _match_in_range(runtime, self._stage, stage, previous.board, self._variant)
                if match is not None:
                    index, lookup = match
                    self.load(stage, lookup, index)
                    self._user_selected = True
                    return True
            variant = self._variant if stage == self._stage and not self._user_selected else 0
            lookup = runtime.formation(stage, variant) if variant else runtime.formation(stage)
            self.load(stage, lookup, variant)
            return False

    def load(self, stage: str, lookup: FormationLookup, variant: int = 0) -> None:
        with self._lock:
            if stage != self._stage or lookup.formation is None:
                self._boards.clear()
                self._pending = None
            self._user_selected = False
            self._stage = stage
            self._variant = variant if lookup.formation is not None else 0
            self._recommended = lookup

    def preview_lookup(self) -> FormationLookup:
        with self._lock:
            if self._pending is None:
                return self.active_lookup()
            variant, lookup = self._pending
            return self._edited_lookup(variant, lookup)

    def active_lookup(self) -> FormationLookup:
        with self._lock:
            if self._recommended is None:
                raise RuntimeError("Campaign formation has not been loaded")
            return self._edited_lookup(self._variant, self._recommended)

    def _edited_lookup(self, variant: int, lookup: FormationLookup) -> FormationLookup:
        board = self._boards.get(variant)
        if not self._manual_enabled or board is None or lookup.formation is None:
            return lookup
        return replace(lookup, formation=replace(lookup.formation, board=board))

    def set_cell(self, row: int, column: int, tatari: TatariReference | None) -> None:
        with self._lock:
            if not self._manual_enabled:
                raise RuntimeError("Enable manual mode before editing the formation")
            if self._recommended is None or self._recommended.formation is None:
                raise RuntimeError("Campaign formation has not been loaded")
            if not 1 <= row <= 5 or not 1 <= column <= 5:
                raise ValueError("Campaign cell is outside the 5 × 5 board")
            current_board = self._boards.get(self._variant, self._recommended.formation.board)
            board = [list(cells) for cells in current_board]
            if tatari is not None:
                for current in board:
                    for index, existing in enumerate(current):
                        if (
                            existing is not None
                            and existing.family.casefold() == tatari.family.casefold()
                        ):
                            current[index] = None
            board[row - 1][column - 1] = tatari
            if sum(unit is not None for cells in board for unit in cells) > 15:
                raise ValueError("Campaign formation cannot contain more than 15 Tatari")
            self._boards[self._variant] = tuple(tuple(cells) for cells in board)
