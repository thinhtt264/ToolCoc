"""Learn from a single observed collection, never from the solver's guesses."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Self

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .vision import BoardObservation, same_round


def thumbnail(ppm: bytes, size: int = 12) -> bytes:
    rgb = np.frombuffer(ppm.split(b"\n", 3)[3], np.uint8).reshape(-1, 3)
    h = 24 if size == 24 else 28
    return cv2.resize(rgb.reshape(h, -1, 3), (size, size), interpolation=cv2.INTER_AREA).tobytes()


class Sample(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    mask: str = Field(pattern=r"^[0-9a-f]{256}$")
    width: int = Field(ge=1, le=7)
    height: int = Field(ge=1, le=7)
    fragments: dict[str, str]
    icon: str = Field(pattern=r"^[0-9a-f]{3456}$")

    @model_validator(mode="after")
    def check(self) -> Self:
        if not 30 < int(self.mask, 16).bit_count() < 950:
            raise ValueError("Invalid mask")
        area = self.width * self.height
        if not 2 <= area <= 16 or not area - 1 <= len(self.fragments) <= area:
            raise ValueError("Incomplete footprint")
        for k, v in self.fragments.items():
            if k not in map(str, range(area)) or len(v) != 864 or len(bytes.fromhex(v)) != 432:
                raise ValueError("Invalid tile")
        return self

    @property
    def key(self) -> str:
        return hashlib.sha256(
            json.dumps(self.model_dump(), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def learn(previous: BoardObservation | None, current: BoardObservation) -> Sample | None:
    return assess(previous, current)[0]


def assess(
    previous: BoardObservation | None, current: BoardObservation
) -> tuple[Sample | None, str]:
    if (
        previous is None
        or not same_round(previous, current)
        or len(previous.shadows) - len(current.shadows) != 1
    ):
        return None, "no_single_collection"
    recovered = [
        (a, b)
        for a in previous.shadows
        for b in current.slots
        if not b.shadow and abs(a.x - b.x) <= 6 and abs(a.y - b.y) <= 6
    ]
    if len(recovered) != 1:
        return None, "ambiguous_slot"
    shadow, icon = recovered[0]
    # Exactly one rectangle disappeared into soil. The final dig may have
    # skipped the reveal animation, so keep its image missing in that case.
    cleared = [
        i
        for i, (a, b) in enumerate(zip(previous.cells, current.cells))
        if a != b and b == "empty" and a in ("hit", "unknown")
    ]
    if (
        len(cleared) < 2
        or len(cleared) > 16
        or any(
            a != b and i not in cleared
            for i, (a, b) in enumerate(zip(previous.cells, current.cells))
        )
    ):
        return None, "ambiguous_changes"
    rows, cols = zip(*(divmod(i, 7) for i in cleared))
    w, h = max(cols) - min(cols) + 1, max(rows) - min(rows) + 1
    if w * h != len(cleared):
        return None, "non_rectangular"
    patches = dict(previous.patches)
    if sum(i not in patches for i in cleared) > 1:
        return None, "missing_fragments"
    return Sample(
        mask=shadow.mask.hex(),
        width=w,
        height=h,
        fragments={
            str(n): thumbnail(patches[i]).hex() for n, i in enumerate(cleared) if i in patches
        },
        icon=thumbnail(icon.icon, 24).hex(),
    ), "accepted"


class Library:
    def __init__(self, path: Path, namespace: str):
        self.path = path
        self.namespace = namespace
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS samples(
             game TEXT, id TEXT, origin TEXT, payload TEXT, sent INTEGER DEFAULT 0,
             PRIMARY KEY(game,id,origin))""")

    def add(self, sample: Sample) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO samples(game,id,origin,payload) VALUES(?,?,'local',?)",
                (self.namespace, sample.key, sample.model_dump_json()),
            )
            return db.total_changes > 0

    def load(self, *, pending: bool = False) -> list[Sample]:
        with closing(sqlite3.connect(self.path)) as db:
            query = "SELECT payload FROM samples WHERE game=?"
            if pending:
                query += " AND origin='local' AND sent=0 ORDER BY rowid LIMIT 10"
            else:
                query += " ORDER BY rowid DESC LIMIT 500"
            return [
                Sample.model_validate_json(row[0]) for row in db.execute(query, (self.namespace,))
            ]

    def mark_sent(self, key: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE samples SET sent=1 WHERE game=? AND id=? AND origin='local'",
                (self.namespace, key),
            )

    def replace_shared(self, samples: list[Sample]) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM samples WHERE game=? AND origin='shared'", (self.namespace,))
            db.executemany(
                "INSERT OR IGNORE INTO samples(game,id,origin,payload) VALUES(?,?,'shared',?)",
                ((self.namespace, s.key, s.model_dump_json()) for s in samples),
            )
