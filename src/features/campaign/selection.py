"""Stage-scoped campaign formation edits shared by the GUI and worker."""

from __future__ import annotations

from dataclasses import replace
from threading import Lock

from gametool.features.campaign.formations import CampaignMatrix, FormationLookup
from gametool.tatari_assets import TatariReference


class CampaignFormationSelection:
    def __init__(self) -> None:
        self._lock = Lock()
        self._manual_enabled = False
        self.keep_winning = False
        self._stage: str | None = None
        self._recommended: FormationLookup | None = None
        self._variant = 0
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

    def load(self, stage: str, lookup: FormationLookup, variant: int = 0) -> None:
        with self._lock:
            if stage != self._stage or lookup.formation is None:
                self._boards.clear()
            self._stage = stage
            self._variant = variant if lookup.formation is not None else 0
            self._recommended = lookup

    def active_lookup(self) -> FormationLookup:
        with self._lock:
            if self._recommended is None:
                raise RuntimeError("Campaign formation has not been loaded")
            lookup = self._recommended
            board = self._boards.get(self._variant)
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
