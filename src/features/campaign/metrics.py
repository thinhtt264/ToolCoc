"""Buffer sanitized Campaign events in RAM until the worker and its retry exit."""

from __future__ import annotations

import json
import time
import uuid
from collections import Counter, deque
from contextvars import ContextVar
from pathlib import Path

from gametool.desktop.ticket import SessionReport


class CampaignMetrics:
    def __init__(self, output: Path, limit: int = 4 * 1024 * 1024):
        self.path = output / "performance.jsonl"
        self.limit = limit
        self.run = uuid.uuid4().hex[:12]
        self.stage: str | None = None
        self.turn = 0
        self.started = time.perf_counter()
        self._rows: deque[bytes] = deque()
        self._size = 0
        self._dropped = 0
        self._counts: Counter[str] = Counter()
        self._finished = False
        self.outcome = "completed"
        self.report: SessionReport | None = None

    def record(self, phase: str, **fields: object) -> None:
        if self._finished:
            return
        self._counts[phase] += 1
        row = dict(
            run=self.run,
            stage=self.stage,
            turn=self.turn,
            at_ms=round(time.time() * 1000),
            phase=phase,
            **fields,
        )
        try:
            data = (json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode()
        except (ValueError, TypeError):
            self._dropped += 1
            return
        if len(data) > self.limit:
            self._dropped += 1
            return
        while self._size + len(data) > self.limit:
            self._size -= len(self._rows.popleft())
            self._dropped += 1
        self._rows.append(data)
        self._size += len(data)
        if self.report is not None and phase in {
            "formation", "deployment", "recall", "drag", "confirmation", "retry",
            "filter_recovery", "wrong_family", "wrong_slot", "rescan", "capture_restart",
            "capture_window", "battle_start", "transition_recheck", "run_end",
        }:
            self.report.record({"event": "campaign_measure", **row})

    def finish(self) -> bool:
        """Publish the session once, even when it had no deployments or ended early."""
        if self._finished:
            return True
        self.record(
            "run_end",
            outcome=self.outcome,
            ms=round((time.perf_counter() - self.started) * 1000, 3),
            totals=dict(self._counts),
        )
        # Include evictions caused by the final record itself.
        if self._dropped:
            self.record("truncated", dropped_at_least=self._dropped)
        if self.report is not None and self.report.workdir != self.report.output:
            self._rows.clear()
            self._finished = True
            return True
        temporary = self.path.with_name(f".{self.run}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("wb") as stream:
                stream.writelines(self._rows)
            temporary.replace(self.path)
        except OSError:
            return False
        self._rows.clear()
        self._finished = True
        return True


active_metrics: ContextVar[CampaignMetrics | None] = ContextVar("campaign_metrics", default=None)


def measure(phase: str, started: float | None = None, **fields: object) -> None:
    metrics = active_metrics.get()
    if metrics is not None:
        if started is not None:
            fields["ms"] = round((time.perf_counter() - started) * 1000, 3)
        metrics.record(phase, **fields)
