"""Portable input and output types for learning and resolving a board."""

import hashlib
import json
from dataclasses import dataclass
from typing import Protocol, Self

import cv2
import numpy as np
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)


def thumbnail(ppm: bytes, size: int = 12) -> bytes:
    rgb = np.frombuffer(ppm.split(b"\n", 3)[3], np.uint8).reshape(-1, 3)
    h = 24 if size == 24 else 28
    return cv2.resize(rgb.reshape(h, -1, 3), (size, size), interpolation=cv2.INTER_AREA).tobytes()


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    mask: str = Field(pattern=r"^[0-9a-f]{256}$")
    width: int = Field(ge=1, le=7)
    height: int = Field(ge=1, le=7)
    cells: tuple[int, ...] | None = None
    fragments: dict[str, str]
    icon: str = Field(pattern=r"^[0-9a-f]{3456}$")

    @model_serializer(mode="wrap")
    def serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data: dict[str, object] = handler(self)
        if self.cells is None:
            data.pop("cells", None)
        return data

    @model_validator(mode="after")
    def check(self) -> Self:
        if not 30 < int(self.mask, 16).bit_count() < 950:
            raise ValueError("Invalid mask")
        if self.cells == ():
            raise ValueError("Empty footprint")
        cells = self.footprint
        if not 2 <= len(cells) <= 49 or tuple(sorted(set(cells))) != cells:
            raise ValueError("Invalid footprint")
        if cells[0] < 0 or cells[-1] >= self.width * self.height:
            raise ValueError("Invalid cell")
        if not len(cells) - 1 <= len(self.fragments) <= len(cells):
            raise ValueError("Incomplete footprint")
        for k, v in self.fragments.items():
            if k not in map(str, cells) or len(v) != 864 or len(bytes.fromhex(v)) != 432:
                raise ValueError("Invalid tile")
        return self

    @property
    def footprint(self) -> tuple[int, ...]:
        return self.cells or tuple(range(self.width * self.height))

    @property
    def key(self) -> str:
        return hashlib.sha256(
            json.dumps(
                self.model_dump(exclude_none=True), sort_keys=True, separators=(",", ":")
            ).encode()
        ).hexdigest()


class Baseline(BaseModel):
    """One-time backup of scores from databases predating per-round evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    scores: dict[str, tuple[int, float]]


class Round(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    samples: list[Sample] = Field(max_length=49)
    tiles: dict[str, str]
    outcomes: dict[str, tuple[float, bool]]
    origins: list[int] = Field(default_factory=list)
    scores: dict[str, tuple[int, float]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_tiles(self) -> Self:
        if len(self.scores) > 5000 or any(
            len(key) != 64
            or any(c not in "0123456789abcdef" for c in key)
            or not 1 <= count <= 49
            or not -count <= delta <= count
            for key, (count, delta) in self.scores.items()
        ):
            raise ValueError("Invalid evidence")
        if self.origins and len(self.origins) != len(self.samples):
            raise ValueError("Invalid origins")
        for offset, sample in zip(self.origins, self.samples):
            if offset < 0 or offset // 7 + sample.height > 7 or offset % 7 + sample.width > 7:
                raise ValueError("Invalid origin")
        if not (self.tiles.keys() | self.outcomes.keys()) <= set(map(str, range(49))):
            raise ValueError("Invalid board index")
        for tile in self.tiles.values():
            if len(tile) != 4704 or len(bytes.fromhex(tile)) != 2352:
                raise ValueError("Invalid tile")
        if any(not 0 <= p <= 1 for p, _ in self.outcomes.values()):
            raise ValueError("Invalid forecast")
        return self

    def sprite(self, index: int) -> np.ndarray:
        """Assemble the observed 28px tiles in board orientation, with transparent gaps."""
        if not self.origins:
            raise ValueError("Missing sprite origins")
        sample = self.samples[index]
        row, col = divmod(self.origins[index], 7)
        image = np.zeros((sample.height * 28, sample.width * 28, 4), dtype=np.uint8)
        for cell in sample.footprint:
            y, x = divmod(cell, sample.width)
            tile = self.tiles.get(str((row + y) * 7 + col + x))
            if tile:
                target = image[28 * y : 28 * (y + 1), 28 * x : 28 * (x + 1)]
                target[:, :, :3] = np.frombuffer(bytes.fromhex(tile), np.uint8).reshape(28, 28, 3)
                target[:, :, 3] = 255
        return image


@dataclass(frozen=True)
class Evidence:
    count: int = 0
    improvement: float = 0.0
    provisional: bool = False

    @property
    def confidence(self) -> float:
        prior = 0.2 if self.provisional else 0.5
        return max(0.02, min(1.0, prior + 3 * self.improvement / (self.count + 5)))


class Shadow(Protocol):
    @property
    def mask(self) -> bytes: ...


class Board(Protocol):
    @property
    def cells(self) -> tuple[str, ...]: ...
    @property
    def aims(self) -> tuple[int, ...]: ...
    @property
    def patches(self) -> tuple[tuple[int, bytes], ...]: ...
    @property
    def shadows(self) -> tuple[Shadow, ...]: ...
