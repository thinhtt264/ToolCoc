"""Learn from a single observed collection, never from the solver's guesses."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .model import Baseline, Evidence, Round, Sample, thumbnail
from .vision import BoardObservation, same_round
from .yellow import Slot

__all__ = ["Journal", "Library", "Sample", "assess", "learn", "thumbnail"]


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
    # Exactly one item disappeared into soil. The final dig may have
    # skipped the reveal animation, so keep its image missing in that case.
    cleared = [
        i
        for i, (a, b) in enumerate(zip(previous.cells, current.cells))
        if a != b and b == "empty" and a in ("hit", "unknown")
    ]
    if (
        len(cleared) < 2
        or len(cleared) > 49
        or any(
            a != b and i not in cleared
            for i, (a, b) in enumerate(zip(previous.cells, current.cells))
        )
    ):
        return None, "ambiguous_changes"
    rows, cols = zip(*(divmod(i, 7) for i in cleared))
    w, h = max(cols) - min(cols) + 1, max(rows) - min(rows) + 1
    cells = tuple((r - min(rows)) * w + c - min(cols) for r, c in zip(rows, cols))
    # A lone uncovered tile far from the visible item may be a second dig.
    connected = {cleared[0]}
    for _ in cleared:
        connected.update(
            i
            for i in cleared
            if any(abs(i // 7 - j // 7) + abs(i % 7 - j % 7) == 1 for j in connected)
        )
    if len(connected) != len(cleared):
        return None, "disconnected"
    patches = dict(previous.patches)
    if sum(i not in patches for i in cleared) > 1:
        return None, "missing_fragments"
    return Sample(
        mask=shadow.mask.hex(),
        width=w,
        height=h,
        cells=cells if len(cells) != w * h else None,
        fragments={
            str(n): thumbnail(patches[i]).hex() for n, i in zip(cells, cleared) if i in patches
        },
        icon=thumbnail(icon.icon, 24).hex(),
    ), "accepted"


class Library:
    def __init__(self, path: Path, namespace: str):
        self.path = path
        self.namespace = namespace
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS samples(
             game TEXT, id TEXT, origin TEXT, payload TEXT, sent INTEGER DEFAULT 0,
             PRIMARY KEY(game,id,origin))""")
            db.execute("""CREATE TABLE IF NOT EXISTS rounds(
                game TEXT, id TEXT, payload TEXT, sent INTEGER, PRIMARY KEY(game,id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS evidence(
                game TEXT, id TEXT, count INTEGER, improvement REAL, PRIMARY KEY(game,id))""")
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='baselines'").fetchone():
                db.execute("""CREATE TABLE baselines(
                    game TEXT, id TEXT, payload TEXT, sent INTEGER, PRIMARY KEY(game,id))""")
                scores: dict[str, dict[str, tuple[int, float]]] = {}
                for game, key, count, delta in db.execute(
                    "SELECT game,id,count,improvement FROM evidence"
                ):
                    scores.setdefault(game, {})[key] = (count, delta)
                for game, values in scores.items():
                    entries = list(values.items())
                    for offset in range(0, len(entries), 2000):
                        baseline = Baseline(
                            id=uuid4().hex, scores=dict(entries[offset : offset + 2000])
                        )
                        db.execute(
                            "INSERT INTO baselines VALUES(?,?,?,0)",
                            (game, baseline.id, baseline.model_dump_json()),
                        )
            db.execute("""CREATE TABLE IF NOT EXISTS feed(
                game TEXT PRIMARY KEY, cursor INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS firestore_feed(
                game TEXT PRIMARY KEY, created TEXT, name TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS checkpoint(
                game TEXT PRIMARY KEY, id TEXT, board TEXT)""")

    def add(self, sample: Sample) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT OR IGNORE INTO samples(game,id,origin,payload,sent) VALUES(?,?,'local',?,?)",
                (self.namespace, sample.key, sample.model_dump_json(), 0),
            )
            return db.total_changes > 0

    def load(self, *, pending: bool = False) -> list[Sample]:
        with closing(sqlite3.connect(self.path)) as db:
            query = "SELECT payload FROM samples WHERE game=?"
            if pending:
                query += " AND origin='local' AND sent=0 ORDER BY rowid LIMIT 10"
            else:
                query += " ORDER BY rowid DESC"
            return [
                Sample.model_validate_json(row[0]) for row in db.execute(query, (self.namespace,))
            ]

    def mark_sent(self, key: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE samples SET sent=1 WHERE game=? AND id=? AND origin='local'",
                (self.namespace, key),
            )

    def replace_shared(self, samples: list[Sample], blocked: list[str] | None = None) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("DELETE FROM samples WHERE game=? AND origin='shared'", (self.namespace,))
            if blocked:
                db.executemany(
                    "DELETE FROM samples WHERE game=? AND origin='community' AND id=?",
                    ((self.namespace, key) for key in blocked),
                )
            db.executemany(
                "INSERT OR IGNORE INTO samples(game,id,origin,payload) VALUES(?,?,'shared',?)",
                ((self.namespace, s.key, s.model_dump_json()) for s in samples),
            )

    def save_round(
        self,
        batch: Round,
        *,
        complete: bool,
        sample: Sample | None = None,
        changes: dict[str, float] | None = None,
        board: BoardObservation | None = None,
    ) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            if board is not None:
                state = json.dumps(
                    {
                        "stage": board.stage,
                        "stage_estimated": board.stage_estimated,
                        "cells": board.cells,
                        "slots": [(s.x, s.y, s.shadow, s.mask.hex()) for s in board.slots],
                    }
                )
                db.execute(
                    "INSERT OR REPLACE INTO checkpoint VALUES(?,?,?)",
                    (self.namespace, batch.id, state),
                )
            if sample:
                db.execute(
                    "INSERT OR IGNORE INTO samples(game,id,origin,payload,sent) VALUES(?,?,'local',?,1)",
                    (self.namespace, sample.key, sample.model_dump_json()),
                )
            if changes:
                for key, delta in changes.items():
                    count, total = batch.scores.get(key, (0, 0.0))
                    batch.scores[key] = (count + 1, total + delta)
                db.executemany(
                    """INSERT INTO evidence VALUES(?,?,1,?)
                    ON CONFLICT(game,id) DO UPDATE SET count=count+1,
                    improvement=improvement+excluded.improvement""",
                    ((self.namespace, key, delta) for key, delta in changes.items()),
                )
            db.execute(
                """INSERT INTO rounds VALUES(?,?,?,?)
                ON CONFLICT(game,id) DO UPDATE SET payload=excluded.payload, sent=excluded.sent
                WHERE rounds.sent=-1""",
                (self.namespace, batch.id, batch.model_dump_json(), 0 if complete else -1),
            )

    def pending_baselines(self) -> list[Baseline]:
        with closing(sqlite3.connect(self.path)) as db:
            return [
                Baseline.model_validate_json(row[0])
                for row in db.execute(
                    "SELECT payload FROM baselines WHERE game=? AND sent=0", (self.namespace,)
                )
            ]

    def restore(self, batches: list[Round], baselines: list[Baseline]) -> int:
        """Apply each remote contribution once, even after a retry or an interrupted restore."""
        restored = 0
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            entries: list[Baseline | Round] = [*baselines, *batches]
            for item in entries:
                table = "rounds" if isinstance(item, Round) else "baselines"
                row = db.execute(
                    f"SELECT payload FROM {table} WHERE game=? AND id=?", (self.namespace, item.id)
                ).fetchone()
                if row is not None:
                    if type(item).model_validate_json(row[0]) != item:
                        raise ValueError("Conflicting history")
                    db.execute(
                        f"UPDATE {table} SET sent=1 WHERE game=? AND id=? AND sent=0",
                        (self.namespace, item.id),
                    )
                    continue
                db.execute(
                    f"INSERT INTO {table} VALUES(?,?,?,1)",
                    (self.namespace, item.id, item.model_dump_json()),
                )
                if isinstance(item, Round):
                    restored += 1
                    db.executemany(
                        "INSERT OR IGNORE INTO samples(game,id,origin,payload,sent) VALUES(?,?,'local',?,1)",
                        ((self.namespace, s.key, s.model_dump_json()) for s in item.samples),
                    )
                db.executemany(
                    """INSERT INTO evidence VALUES(?,?,?,?)
                    ON CONFLICT(game,id) DO UPDATE SET count=count+excluded.count,
                    improvement=improvement+excluded.improvement""",
                    (
                        (self.namespace, key, count, delta)
                        for key, (count, delta) in item.scores.items()
                    ),
                )
        return restored

    def resume(self) -> tuple[Round, BoardObservation, bool] | None:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT payload,board,sent FROM checkpoint JOIN rounds USING(game,id)
                              WHERE game=?""",
                (self.namespace,),
            ).fetchone()
        if row is None:
            return None
        batch = Round.model_validate_json(row[0])
        state = json.loads(row[1])
        board = BoardObservation(
            tuple(state["cells"]),
            state["stage"],
            None,
            stage_estimated=state.get("stage_estimated", False),
            slots=tuple(
                Slot(x, y, shadow, bytes.fromhex(mask), b"")
                for x, y, shadow, mask in state["slots"]
            ),
            patches=tuple(
                (int(i), b"P6\n28 28\n255\n" + bytes.fromhex(tile))
                for i, tile in batch.tiles.items()
                if state["cells"][int(i)] == "hit"
            ),
        )
        return batch, board, row[2] != -1

    def rounds(self, sent: int = 0) -> list[Round]:
        with closing(sqlite3.connect(self.path)) as db:
            return [
                Round.model_validate_json(row[0])
                for row in db.execute(
                    "SELECT payload FROM rounds WHERE game=? AND sent=? ORDER BY rowid",
                    (self.namespace, sent),
                )
            ]

    def has_pending(self) -> bool:
        with closing(sqlite3.connect(self.path)) as db:
            return (
                db.execute(
                    "SELECT 1 FROM rounds WHERE game=? AND sent=0 LIMIT 1", (self.namespace,)
                ).fetchone()
                is not None
            )

    def acknowledge(self, key: str) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "UPDATE rounds SET sent=1 WHERE game=? AND id=? AND sent=0", (self.namespace, key)
            )

    def evidence(self) -> dict[str, Evidence]:
        with closing(sqlite3.connect(self.path)) as db:
            result = {
                key: Evidence(n, total)
                for key, n, total in db.execute(
                    "SELECT id,count,improvement FROM evidence WHERE game=?", (self.namespace,)
                )
            }

            for (key,) in db.execute(
                """SELECT id FROM samples WHERE game=? AND origin='community'
                EXCEPT SELECT id FROM samples WHERE game=? AND origin IN ('local','shared')""",
                (self.namespace, self.namespace),
            ):
                score = result.get(key, Evidence())
                result[key] = Evidence(score.count, score.improvement, True)
            return result

    def cursor(self) -> int:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT cursor FROM feed WHERE game=?", (self.namespace,)).fetchone()
            return int(row[0]) if row else 0

    def apply_feed(self, cursor: int, samples: list[Sample], removed: list[str]) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT cursor FROM feed WHERE game=?", (self.namespace,)).fetchone()
            if row and row[0] >= cursor:
                return
            db.executemany(
                "DELETE FROM samples WHERE game=? AND id=? AND origin='community'",
                ((self.namespace, key) for key in removed),
            )
            db.executemany(
                "INSERT OR IGNORE INTO samples(game,id,origin,payload) VALUES(?,?,'community',?)",
                ((self.namespace, s.key, s.model_dump_json()) for s in samples),
            )
            db.execute("INSERT OR REPLACE INTO feed VALUES(?,?)", (self.namespace, cursor))

    def firestore_cursor(self) -> tuple[str, str] | None:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                "SELECT created,name FROM firestore_feed WHERE game=?", (self.namespace,)
            ).fetchone()
            return (str(row[0]), str(row[1])) if row else None

    def import_contributions(
        self, previous: tuple[str, str] | None, cursor: tuple[str, str], samples: list[Sample]
    ) -> None:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT created,name FROM firestore_feed WHERE game=?", (self.namespace,)
            ).fetchone()
            if row != previous:
                return
            db.executemany(
                "INSERT OR IGNORE INTO samples(game,id,origin,payload) VALUES(?,?,'community',?)",
                ((self.namespace, s.key, s.model_dump_json()) for s in samples),
            )
            db.execute(
                "INSERT OR REPLACE INTO firestore_feed VALUES(?,?,?)", (self.namespace, *cursor)
            )


@dataclass
class Journal:
    """Collect confirmed observations independently of inference and network jobs."""

    library: Library
    previous: BoardObservation | None = None
    batch: Round | None = None
    forecast: tuple[BoardObservation, tuple[float, ...], dict[str, tuple[float, ...]]] | None = None
    closed: BoardObservation | None = None

    def __post_init__(self) -> None:
        saved = self.library.resume()
        if saved:
            batch, board, complete = saved
            if complete:
                self.closed = board
            else:
                self.batch, self.previous = batch, board

    def finish(self, *, saved: bool = False) -> None:
        if self.batch and not saved:
            self.library.save_round(self.batch, complete=True, board=self.previous)
        self.closed = self.previous
        self.previous = None
        self.batch = None
        self.forecast = None

    def observe(self, board: BoardObservation) -> tuple[Sample | None, str]:
        old = self.previous
        if old and not same_round(old, board):
            # A capture gap or a changing tray alone is not proof of a new round.
            changed_stage = (
                old.stage is not None and board.stage is not None and old.stage != board.stage
            )
            reset = any(
                a in ("hit", "empty") and b == "unknown" for a, b in zip(old.cells, board.cells)
            )
            new_tray = len(board.shadows) == len(board.slots) and (
                len(old.slots) != len(board.slots)
                or any((a == "blocked") != (b == "blocked") for a, b in zip(old.cells, board.cells))
            )
            if changed_stage or (reset and len(board.shadows) >= len(old.shadows)) or new_tray:
                self.finish()
            else:
                self.forecast = None
            old = None
        if self.closed and not board.shadows and same_round(self.closed, board):
            return None, "finished"
        self.closed = None
        if not board.shadows and self.batch is None:
            return None, "finished"
        if self.batch is None:
            self.batch = Round(id=uuid4().hex, samples=[], tiles={}, outcomes={})
        batch = self.batch.model_copy(deep=True)
        for i, ppm in board.patches:
            batch.tiles[str(i)] = ppm.split(b"\n", 3)[3].hex()
        changes: dict[str, float] = {}
        if old and self.forecast and self.forecast[0] == old:
            _, predicted, candidates = self.forecast
            changed = [i for i, (a, b) in enumerate(zip(old.cells, board.cells)) if a != b]
            if len(changed) == 1 and len(old.shadows) == len(board.shadows):
                i = changed[0]
                if (
                    old.cells[i] == "unknown"
                    and board.cells[i] in ("hit", "empty")
                    and i not in old.aims
                ):
                    hit = board.cells[i] == "hit"
                    batch.outcomes[str(i)] = (predicted[i], hit)
                    changes = {
                        key: (predicted[i] - hit) ** 2 - (probs[i] - hit) ** 2
                        for key, probs in candidates.items()
                    }
        self.forecast = None
        sample, reason = assess(old, board)
        if sample:
            assert old is not None
            cells = [i for i, (a, b) in enumerate(zip(old.cells, board.cells)) if a != b]
            batch.origins.append(min(i // 7 for i in cells) * 7 + min(i % 7 for i in cells))
            batch.samples.append(sample)
        batch = Round.model_validate(batch.model_dump())
        self.library.save_round(
            batch, complete=not board.shadows, sample=sample, changes=changes, board=board
        )
        self.batch = batch
        self.previous = board
        if not board.shadows:
            self.finish(saved=True)
        return sample, reason
