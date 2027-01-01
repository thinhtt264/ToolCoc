"""Per-capture learning lifetime, independent of cancelled inference jobs."""

import logging
import os
import re
import sqlite3
from pathlib import Path
from threading import Event, Thread
from time import monotonic

from .inference import estimate
from .library import Journal, Library, Sample
from .solver import Result
from .sync import Exchange
from .trace import Trace, elapsed
from .vision import BoardObservation


class Assistant:
    def __init__(self, folder: Path, trace: Trace | None = None):
        self.trace = trace or Trace()
        self.folder = folder
        self.journal: Journal | None = None
        self.library: Library | None = None
        self.exchange = Exchange.configured()
        self.stop = Event()
        self.wake = Event()
        self.error = False
        self.samples = 0
        self.version = 0
        self.cached: tuple[tuple[int, str], list[Sample]] | None = None

    def observe(self, board: BoardObservation | None) -> None:
        if not board or not board.yellow:
            return
        frame = board.stamp.frame if board.stamp else None
        start = monotonic()
        try:
            if self.library is None:
                game = os.getenv("TOOLCOC_TREASURE_BUILD", "yellow-v1")
                if not re.fullmatch("[A-Za-z0-9_-]{1,48}", game):
                    self.error = True
                    self.trace.emit("invalid_build", frame=frame)
                    return
                project = self.exchange.project if self.exchange else "local"
                self.library = Library(self.folder / f"treasure-{project}.sqlite3", game)
                self.journal = Journal(self.library)
                self.trace.emit("library", frame=frame, game=game, sharing=bool(self.exchange))
                if self.exchange:
                    self.exchange.trace = self.trace
                    Thread(
                        target=self.exchange.run,
                        args=(self.library, self.stop, self.wake),
                        name="treasure-sync",
                        daemon=True,
                    ).start()
            assert self.journal is not None
            sample, reason = self.journal.observe(board)
            if sample is not None:
                self.version += 1
            if self.journal.closed or self.library.has_pending():
                self.wake.set()
            self.trace.emit(
                "learning",
                frame=frame,
                reason=reason,
                learning_ms=elapsed(start),
                key=sample.key[:16] if sample else None,
                shape=(sample.width, sample.height) if sample else None,
                fragments=list(sample.fragments) if sample else [],
            )
        except (OSError, sqlite3.Error, ValueError) as exc:
            self.trace.error("learning", exc, frame=frame)
            logging.getLogger(__name__).warning("Treasure learning: %s", type(exc).__name__)
            self.error = True

    def close(self) -> None:
        self.stop.set()
        self.wake.set()

    def models(self) -> list[Sample]:
        if self.library:
            try:
                key = (self.version, self.exchange.revision if self.exchange else "")
                if self.cached and self.cached[0] == key:
                    return self.cached[1]
                samples = {s.key: s for s in self.library.load()}
                self.samples = len(samples)
                self.cached = (key, list(samples.values()))
                return self.cached[1]
            except (OSError, sqlite3.Error, ValueError) as exc:
                self.trace.error("library_read", exc)
                self.error = True
        return []

    def predict(
        self, board: BoardObservation, cancel: Event, stats: dict[str, object] | None = None
    ) -> Result:
        start = monotonic()
        models = self.models()
        if stats is not None:
            stats.update(
                models=len(models),
                load_ms=elapsed(start),
                revision=self.exchange.revision if self.exchange else None,
            )
        started = monotonic()
        forecasts: dict[str, tuple[float, ...]] = {}
        evidence = self.library.evidence() if self.library else {}
        result = estimate(
            board, models, cancel, stats=stats, evidence=evidence, forecasts=forecasts
        )
        if self.journal and self.journal.previous == board and result.total and not cancel.is_set():
            self.journal.forecast = (board, result.probabilities, forecasts)
        if stats is not None:
            stats["inference_ms"] = elapsed(started)
        return result

    def status(self) -> str:
        if self.error:
            return "Không đọc hoặc lưu được mẫu"
        mode = self.exchange.status if self.exchange else "Trên máy"
        return f"{self.samples} mẫu · {mode}"
