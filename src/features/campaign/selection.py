"""Stage-scoped campaign team choices shared by the GUI and worker."""

from __future__ import annotations

from threading import RLock
from typing import TYPE_CHECKING

from gametool.features.campaign.deployment.direct import formation_signature
from gametool.features.campaign.formations import FormationLookup
from gametool.features.campaign.retry import Signature

if TYPE_CHECKING:
    from gametool.features.campaign.runtime import CampaignRuntime


def _matching_variant(
    runtime: CampaignRuntime, code: str, board: Signature, preferred: int
) -> tuple[int, FormationLookup] | None:
    first = runtime.formation(code)
    for index in sorted(range(first.variants), key=lambda i: i != preferred):
        lookup = runtime.formation(code, index) if index else first
        if lookup.formation is not None and formation_signature(lookup) == board:
            return index, lookup
    return None


def match_in_range(
    runtime: CampaignRuntime, previous: str, stage: str, board: Signature, variant: int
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
        self._stage: str | None = None
        self._recommended: FormationLookup | None = None
        self._variant = 0
        self._pending: tuple[int, FormationLookup] | None = None
        self._user_selected = False

    def reset(self) -> None:
        with self._lock:
            self._stage = None
            self._pending = None
            self._recommended = None
            self._variant = 0
            self._user_selected = False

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

    def begin_turn(
        self, stage: str, runtime: CampaignRuntime, *, rotate_after: int | None = None
    ) -> bool:
        """Freeze the next deployment and report whether a user choice takes priority."""
        with self._lock:
            queued = self._pending is not None
            self.apply_pending()
            previous = self._recommended.formation if self._recommended else None
            if (
                self._user_selected
                and self._stage
                and previous
                and (queued or rotate_after is None)
            ):
                match = match_in_range(
                    runtime,
                    self._stage,
                    stage,
                    formation_signature(self.active_lookup()),
                    self._variant,
                )
                if match is not None:
                    index, lookup = match
                    self.load(stage, lookup, index)
                    self._user_selected = True
                    return True
            variant = self._variant if stage == self._stage and not self._user_selected else 0
            if rotate_after is not None:
                variant = (rotate_after + 1) % max(1, runtime.formation(stage).variants)
            lookup = runtime.formation(stage, variant) if variant else runtime.formation(stage)
            self.load(stage, lookup, variant)
            return False

    def load(self, stage: str, lookup: FormationLookup, variant: int = 0) -> None:
        with self._lock:
            if stage != self._stage or lookup.formation is None:
                self._pending = None
            self._user_selected = False
            self._stage = stage
            self._variant = variant if lookup.formation is not None else 0
            self._recommended = lookup

    def preview_lookup(self) -> FormationLookup:
        with self._lock:
            if self._pending is None:
                return self.active_lookup()
            return self._pending[1]

    def active_lookup(self) -> FormationLookup:
        with self._lock:
            if self._recommended is None:
                raise RuntimeError("Campaign formation has not been loaded")
            return self._recommended
