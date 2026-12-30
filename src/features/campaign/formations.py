"""Normalize campaign formations from interchangeable sources."""

from __future__ import annotations

import json
import mmap
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from gametool.tatari_assets import TatariCatalog, TatariReference

STAGE_CODE_PATTERN = re.compile(r"^\s*(\d{1,3})\s*[-–]\s*(\d{1,2})\s*$")

CampaignMatrix = tuple[tuple[TatariReference | None, ...], ...]
EMPTY_CAMPAIGN_DEPLOYMENT_MATRIX: CampaignMatrix = (
    (None, None, None, None, None),
    (None, None, None, None, None),
    (None, None, None, None, None),
    (None, None, None, None, None),
    (None, None, None, None, None),
)


@dataclass(frozen=True, slots=True)
class CampaignFormation:
    chapter: int
    stages: tuple[int, ...]
    level: str
    source_url: str
    board: CampaignMatrix
    variants: int = 1


class CampaignFormationProvider(Protocol):
    def get(self, chapter: int, stage: int, variant: int = 0) -> CampaignFormation | None: ...


@dataclass(frozen=True, slots=True)
class CampaignPlacement:
    row: int
    column: int
    tatari: TatariReference

    @property
    def position(self) -> str:
        return f"{self.row}-{self.column}"


@dataclass(frozen=True, slots=True)
class CampaignFamilyGroup:
    family: str
    placements: tuple[CampaignPlacement, ...]


@dataclass(frozen=True, slots=True)
class CampaignElementGroup:
    element: str
    families: tuple[CampaignFamilyGroup, ...]


@dataclass(frozen=True, slots=True)
class FormationLookup:
    formation: CampaignFormation | None
    provider: str | None
    errors: tuple[str, ...]

    @property
    def variants(self) -> int:
        return self.formation.variants if self.formation else 0

    @property
    def positions(self) -> tuple[CampaignPlacement, ...]:
        if self.formation is None:
            return ()
        return tuple(
            CampaignPlacement(row, column, tatari)
            for row, cells in enumerate(self.formation.board, 1)
            for column, tatari in enumerate(cells, 1)
            if tatari is not None
        )

    @property
    def groups(self) -> tuple[CampaignElementGroup, ...]:
        """Group by element, then family, keeping first appearance on the board."""
        by_element: dict[str, dict[str, list[CampaignPlacement]]] = {}
        for placement in self.positions:
            by_element.setdefault(placement.tatari.element, {}).setdefault(
                placement.tatari.family, []
            ).append(placement)
        return tuple(
            CampaignElementGroup(
                element,
                tuple(
                    CampaignFamilyGroup(family, tuple(placements))
                    for family, placements in families.items()
                ),
            )
            for element, families in by_element.items()
        )


class CampaignFormationResolver:
    def __init__(self, *providers: CampaignFormationProvider):
        if not providers:
            raise ValueError("At least one campaign formation provider is required")
        self.providers = providers

    def resolve(self, chapter: int, stage: int, variant: int = 0) -> FormationLookup:
        errors: list[str] = []
        for provider in self.providers:
            try:
                formation = provider.get(chapter, stage, variant)
                if formation is None:
                    continue
                if formation.chapter != chapter or stage not in formation.stages:
                    raise ValueError("Provider returned a formation for another stage")
                return FormationLookup(formation, type(provider).__name__, tuple(errors))
            except Exception as error:  # noqa: BLE001 - a failed source must allow the next source
                errors.append(f"{type(provider).__name__}: {error}")
        return FormationLookup(None, None, tuple(errors))


class BundledFormationProvider:
    """Read only one indexed board at a time. All offsets are little-endian."""

    header = struct.Struct("<4s6I")
    link = struct.Struct("<IH")
    board = struct.Struct("<25H")

    def __init__(self, asset_root: Path, tatari: TatariCatalog | None = None):
        self.asset_root = asset_root
        self.tatari = tatari
        self._data: mmap.mmap | None = None

    def preload(self) -> None:
        if self._data is not None:
            return
        with (self.asset_root / "campaign/formations.bin").open("rb") as source:
            data = mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            magic, version, chapters, width, size, links, boards = self.header.unpack_from(data)
            self._index = self.header.size + size
            self._links = self._index + (chapters * width + 1) * 4
            self._boards = self._links + links * self.link.size
            if (
                magic != b"TCFM"
                or version != 1
                or not chapters
                or not width
                or self._boards + boards * self.board.size != len(data)
                or struct.unpack_from("<I", data, self._index)[0] != 0
                or struct.unpack_from("<I", data, self._links - 4)[0] != links
            ):
                raise ValueError("Invalid campaign catalog")
            self.chapters, self.width = chapters, width
            self._link_count, self._board_count = links, boards
            self.tatari = self.tatari or TatariCatalog(self.asset_root)
            self._units: list[TatariReference | None] = [None]
            for family, tier in json.loads(data[self.header.size : self._index]):
                unit = self.tatari.get(family, tier)
                if unit is None:
                    raise ValueError(f"Unknown campaign Tatari: {family} T{tier}")
                self._units.append(unit)
            self._data = data
        except Exception:
            data.close()
            raise

    def close(self) -> None:
        if self._data is not None:
            self._data.close()
            self._data = None

    def get(self, chapter: int, stage: int, variant: int = 0) -> CampaignFormation | None:
        self.preload()
        data = self._data
        assert data is not None
        if not (1 <= chapter <= self.chapters and 1 <= stage <= self.width):
            return None
        slot = (chapter - 1) * self.width + stage - 1
        start, end = struct.unpack_from("<II", data, self._index + slot * 4)
        if not start <= end <= self._link_count:
            raise ValueError("Invalid campaign stage offsets")
        if start == end:
            return None
        if not 0 <= variant < end - start:
            raise IndexError("Invalid campaign variant")
        number, level = self.link.unpack_from(
            data, self._links + (start + variant) * self.link.size
        )
        if number >= self._board_count:
            raise ValueError("Invalid campaign board index")
        cells = self.board.unpack_from(data, self._boards + number * self.board.size)
        units = tuple(self._units[cell] for cell in cells)
        families = [unit.family for unit in units if unit]
        if not 1 <= len(families) <= 15 or len(set(families)) != len(families):
            raise ValueError("Invalid campaign board")
        matrix = tuple(units[i : i + 5] for i in range(0, 25, 5))
        return CampaignFormation(
            chapter, (stage,), f"Lv.{level}" if level else "", "", matrix, end - start
        )


def resolve_campaign_positions(
    stage_code: str,
    asset_root: Path,
    resolver: CampaignFormationResolver | None = None,
    variant: int = 0,
) -> FormationLookup:
    """Resolve a chapter-stage code to 1-based Tatari positions and source details."""
    match = STAGE_CODE_PATTERN.fullmatch(stage_code)
    if match is None:
        raise ValueError("Stage code must look like 35-35")
    chapter, stage = (int(value) for value in match.groups())
    if chapter < 1 or stage < 1:
        raise ValueError("Chapter and stage must be positive")
    if resolver is not None:
        return resolver.resolve(chapter, stage, variant)
    provider = BundledFormationProvider(asset_root)
    try:
        return CampaignFormationResolver(provider).resolve(chapter, stage, variant)
    finally:
        provider.close()


def get_campaign_deployment_groups(
    stage_code: str,
    asset_root: Path,
    resolver: CampaignFormationResolver | None = None,
) -> tuple[CampaignElementGroup, ...]:
    """Return typed element/family groups for the deployment runtime."""
    lookup = resolve_campaign_positions(stage_code, asset_root, resolver)
    if lookup.formation is None:
        details = "; ".join(lookup.errors)
        raise LookupError(f"No campaign formation for {stage_code}: {details}")
    return lookup.groups
