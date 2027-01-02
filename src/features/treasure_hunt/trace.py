"""Local, bounded Treasure Hunt diagnostics. Only the writer touches the filesystem."""

from __future__ import annotations

import json
import logging
import os
import traceback
from collections import Counter, defaultdict, deque
from collections.abc import Callable
from concurrent.futures import CancelledError
from dataclasses import dataclass
from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
from time import monotonic, time_ns
from typing import TYPE_CHECKING
from uuid import uuid4

import cv2
import numpy as np
from gametool import __version__
from gametool.desktop.ticket import SessionReport

from .yellow import tray_crop

if TYPE_CHECKING:
    from .solver import Result
    from .vision import BoardObservation


def elapsed(start: float) -> float:
    return round((monotonic() - start) * 1000, 3)


@dataclass(frozen=True)
class Stamp:
    frame: int
    captured: float
    published: float


@dataclass
class Snapshot:
    frame: int
    image: np.ndarray
    bounds: tuple[int, int, int, int]
    yellow: bool = False

    def crop(self) -> np.ndarray:
        x, y, w, h = self.bounds
        board = self.image[y : y + h, x : x + w]
        if self.yellow:
            tray = self.image[tray_crop(self.bounds)]
        else:
            tray = self.image[
                max(0, y - round(0.64 * h)) : max(0, y - round(0.28 * h)),
                x + round(0.267 * w) : x + round(0.733 * w),
            ]
        if not tray.size:
            return board
        pad = (board.shape[1] - tray.shape[1]) // 2
        parts = [
            cv2.copyMakeBorder(
                tray, 0, 0, pad, board.shape[1] - pad - tray.shape[1], cv2.BORDER_CONSTANT
            ),
            board,
        ]
        if self.yellow:
            from .vision import yellow_header

            rows, cols = yellow_header(self.bounds)
            header = self.image[rows, cols]
            if header.size:
                left = cols.start - x
                parts.insert(
                    0,
                    cv2.copyMakeBorder(
                        header, 0, 0, left, w - left - header.shape[1], cv2.BORDER_CONSTANT
                    ),
                )
        return np.vstack(parts)


class Trace:
    def __init__(self, output: Path | None = None, *, transient: bool = False, **context: object):
        self.started = monotonic()
        self.run = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:10]
        self.folder = (output or Path()) / self.run
        self.closed = Event()
        self.failed = Event()
        self.lock = Lock()
        self.pending: Queue[tuple[dict[str, object], dict[str, Snapshot]]] = Queue(maxsize=256)
        self.dropped = 0
        self.outcome = "running"
        self.images = os.getenv("TOOLCOC_TREASURE_IMAGES", "1") != "0"
        self.worker = Thread(target=self._write, daemon=not transient, name="treasure-log")
        self.report: SessionReport | None = None
        if output is None:
            self.closed.set()
            return
        self.report = SessionReport(output, "Treasure Hunt")
        self.report.begin(transient=transient, images_enabled=self.images, **context)
        self.folder = self.report.workdir / self.run
        self.worker.start()
        self.emit("start", version=__version__, images_enabled=self.images, **context)

    def emit(self, event: str, **fields: object) -> None:
        self.enqueue(event, None, **fields)

    def enqueue(self, event: str, shots: dict[str, Snapshot] | None, /, **fields: object) -> None:
        if self.closed.is_set() or self.failed.is_set():
            return
        with self.lock:
            if self.closed.is_set():
                return
            row = dict(
                event=event,
                run=self.run,
                at_ms=time_ns() // 1_000_000,
                elapsed_ms=elapsed(self.started),
                **fields,
            )
            try:
                if shots and self.pending.qsize() > 12:
                    shots = None
                    row["images_skipped"] = True
                self.pending.put_nowait((row, shots if self.images and shots else {}))
            except Full:
                self.dropped += 1

    def error(self, phase: str, error: BaseException, **fields: object) -> None:
        # Exception text can contain a URL, credentials, window title or local username.
        stack = [
            f"{Path(f.filename).name}:{f.lineno}:{f.name}"
            for f in traceback.extract_tb(error.__traceback__)[-8:]
        ]
        self.emit("error", phase=phase, kind=type(error).__name__, stack=stack, **fields)

    def close(self, outcome: str) -> None:
        with self.lock:
            if self.closed.is_set():
                return
            self.outcome = outcome
            self.closed.set()

    def _write(self) -> None:
        try:
            self._drain()
        except (OSError, ValueError, TypeError, cv2.error) as error:
            self.failed.set()
            logging.getLogger(__name__).warning("Treasure diagnostics: %s", type(error).__name__)

    def _drain(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        events = self.folder / "events.jsonl"
        counts: Counter[str] = Counter()
        timings: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=2048))
        images: deque[Path] = deque()
        last = monotonic()
        persist = self.report is None or self.report.workdir == self.report.output

        def summary() -> None:
            metrics = {}
            for name, samples in timings.items():
                values = sorted(samples)
                metrics[name] = {
                    "n": len(values),
                    "p50": values[ceil(len(values) * 0.5) - 1],
                    "p95": values[ceil(len(values) * 0.95) - 1],
                    "max": values[-1],
                }
            report = {
                "run": self.run,
                "outcome": self.outcome,
                "counts": dict(counts),
                "dropped": self.dropped,
                "metrics_ms": metrics,
            }
            if self.report is not None:
                self.report.record({"event": "capture_summary", **report})
            if persist:
                tmp = self.folder / "summary.tmp"
                tmp.write_text(json.dumps(report, indent=2), encoding="utf-8")
                tmp.replace(self.folder / "summary.json")

        while True:
            try:
                row, shots = self.pending.get(timeout=0.05)
            except Empty:
                if not self.closed.is_set() or not self.pending.empty():
                    continue
                row = {
                    "event": "stop",
                    "run": self.run,
                    "at_ms": time_ns() // 1_000_000,
                    "elapsed_ms": elapsed(self.started),
                    "outcome": self.outcome,
                    "dropped": self.dropped,
                }
                shots = {}
            event = str(row["event"])
            counts[event] += 1
            rejection = row.get("rejection")
            if event == "frame" and isinstance(rejection, dict):
                counts["rejected." + str(rejection.get("reason"))] += 1
            for key, value in row.items():
                if (
                    key.endswith("_ms")
                    and key not in ("at_ms", "elapsed_ms")
                    and isinstance(value, (float, int))
                ):
                    timings[f"{event}.{key[:-3]}"].append(value)
            files: dict[str, str] = {}
            if shots:
                saved: dict[int, str] = {}
                for label, snapshot in shots.items():
                    if snapshot.frame in saved:
                        files[label] = saved[snapshot.frame]
                        continue
                    path = self.folder / f"{row['frame']}-{label}-{snapshot.frame}.png"
                    try:
                        ok, buf = cv2.imencode(
                            ".png", snapshot.crop(), [cv2.IMWRITE_PNG_COMPRESSION, 1]
                        )
                        if ok:
                            path.write_bytes(buf.tobytes())
                            images.append(path)
                            files[label] = path.name
                            saved[snapshot.frame] = path.name
                            if len(images) > 48:
                                images.popleft().unlink(missing_ok=True)
                    except (OSError, ValueError, cv2.error):
                        counts["image_errors"] += 1
                row["images"] = files
            due = monotonic() - last >= 5
            if event not in {"frame", "no_frame"} or due:
                if self.report is not None:
                    ticket_row = {**row, "images": {
                        label: str(self.folder / name)
                        for label, name in files.items()
                    }}
                    self.report.record(ticket_row)
                if persist:
                    if events.exists() and events.stat().st_size > 4 * 1024 * 1024:
                        events.replace(self.folder / "events.1.jsonl")
                    with events.open("a", encoding="utf-8") as stream:
                        stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            if due or event in {"start", "stop", "error"}:
                summary()
                last = monotonic()
            if event == "stop":
                if self.report is not None:
                    self.report.finish()
                return


class CaptureLog:
    """Keep the last confirmed board, the first candidate and its confirmation."""

    def __init__(self, trace: Trace):
        self.trace = trace
        self.index = 0
        self.captured = 0.0
        self.first_index = 0
        self.source_index = 0
        self.metrics: dict[str, object] = {}
        self.before: Snapshot | None = None
        self.first: Snapshot | None = None
        self.latest: Snapshot | None = None
        self.raw: tuple[int, ...] = ()
        self.detected: bool | None = None

    def frame(
        self,
        image: np.ndarray,
        board: BoardObservation | None,
        *,
        candidate: bool,
        captured: float,
        source_index: int,
        raw: tuple[int, ...],
        **metrics: object,
    ) -> None:
        self.index += 1
        visible = board is not None
        if self.detected != visible:
            self.trace.emit(
                "visibility",
                frame=self.index,
                visible=visible,
                shape=image.shape,
                rejection=metrics.get("rejection"),
                source_index=source_index,
            )
            self.detected = visible
        self.trace.emit(
            "frame", frame=self.index, source_index=source_index, visible=visible, **metrics
        )
        if board is None:
            return
        if candidate:
            self.trace.emit(
                "candidate",
                frame=self.index,
                stage=board.stage,
                stage_estimated=board.stage_estimated,
                raw_stage=metrics.get("raw_stage", board.stage),
                raw_aims=raw,
                aims=board.aims,
                cells=board.cells,
                source_index=source_index,
            )
            self.first_index = self.index
            self.source_index = source_index
            self.metrics = metrics
            self.captured = captured
            self.raw = raw
        if self.trace.images and board.bounds:
            self.latest = Snapshot(self.index, image, board.bounds, board.yellow)
            if candidate:
                self.first = self.latest

    def publish(
        self, board: BoardObservation | None, previous: BoardObservation | None
    ) -> Stamp | None:
        if board is None:
            self.trace.emit("board_lost", frame=self.index)
            self.before = self.first = self.latest = None
            self.detected = None
            return None
        stamp = Stamp(self.first_index, self.captured, monotonic())
        prior = previous.cells if previous else ()
        changed = [i for i, c in enumerate(board.cells) if i >= len(prior) or prior[i] != c]
        shots = {
            k: v
            for k, v in (("before", self.before), ("first", self.first), ("stable", self.latest))
            if v is not None
        }
        self.trace.enqueue(
            "board",
            shots,
            frame=stamp.frame,
            source_index=self.source_index,
            observation=self.metrics,
            stable_frame=self.index,
            stable_ms=elapsed(stamp.captured),
            mode="yellow" if board.yellow else "legacy",
            stage=board.stage,
            stage_estimated=board.stage_estimated,
            item_set=board.item_set,
            remaining=board.remaining,
            cells=board.cells,
            changed=changed,
            joined=board.joined,
            bounds=board.bounds,
            raw_stage=self.metrics.get("raw_stage", board.stage),
            raw_aims=self.raw,
            aims=board.aims,
            patches=[i for i, _ in board.patches],
            slots=[(s.x, s.y, s.shadow) for s in board.slots],
        )
        self.before = self.latest
        self.first = None
        return stamp


@dataclass
class Calculation:
    trace: Trace
    number: int
    stamp: Stamp | None
    queued: float
    refresh: bool
    finished: float | None = None

    def emit(self, event: str, **fields: object) -> None:
        self.trace.emit(
            event, job=self.number, frame=self.stamp.frame if self.stamp else None, **fields
        )

    def run(self, solve: Callable[[dict[str, object]], Result]) -> Result:
        started = monotonic()
        stats: dict[str, object] = {}
        try:
            result = solve(stats)
        except CancelledError:
            self.emit("cancelled", work_ms=elapsed(started))
            raise
        except Exception as exc:
            self.trace.error(
                "solver", exc, job=self.number, frame=self.stamp.frame if self.stamp else None
            )
            raise
        self.finished = monotonic()
        self.emit(
            "solve",
            queue_ms=round(1000 * (started - self.queued), 3),
            solve_ms=round(1000 * (self.finished - started), 3),
            **stats,
            probabilities=[round(p, 5) for p in result.probabilities] if result.total else None,
        )
        return result

    def drawn(
        self,
        started: float,
        *,
        pending: bool,
        radar: bool = False,
        recommended: tuple[int, ...] = (),
    ) -> None:
        fields: dict[str, object] = {"draw_ms": elapsed(started), "recommended": recommended}
        if self.stamp and not self.refresh:
            if pending:
                fields["publish_to_preview_ms"] = elapsed(self.stamp.published)
                if radar:
                    fields["radar_ms"] = elapsed(self.stamp.captured)
            else:
                fields["end_to_end_ms"] = elapsed(self.stamp.captured)
        if not pending and self.finished:
            fields["result_wait_ms"] = round(1000 * (started - self.finished), 3)
        self.emit("preview" if pending else "render", **fields)
