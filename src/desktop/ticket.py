"""Collect one session per module and package its evidence for Discord."""

from __future__ import annotations

import json
import math
import platform
import re
import shutil
import time
import traceback
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from threading import Lock
from typing import Any, cast
from uuid import uuid4
from zipfile import ZIP_DEFLATED, BadZipFile, ZipFile

import cv2
import numpy as np
from gametool import __version__
from gametool.observability import SECRET_PATTERN

REPORT_WINDOW_S = 120
REPORT_RETENTION_S = 7 * 24 * 60 * 60
REPORT_PRUNE_INTERVAL_S = 30
PRIVATE_TEXT_PATTERN = re.compile(
    r"https?://[^\s\"'<>]+|(?<!\w)(?:[A-Za-z]:[\\/]|\\\\|/)[^\r\n\"']+"
)
DIAGNOSIS_NAME_PATTERN = re.compile(r"diagnosis_\d{8}_\d{6}_[0-9a-f]{8}\.(?:json|png)")
FRAME_FOLDER_PATTERN = re.compile(r"\d{8}_\d{6}_\d{6}")
TRACE_FOLDER_PATTERN = re.compile(r"trace_\d{8}_\d{6}_\d+_[0-9a-f]{8}")
TREASURE_FOLDER_PATTERN = re.compile(r"\d{8}-\d{6}-[0-9a-f]{10}")
SCREENSHOT_PATTERN = re.compile(
    r"(?:paused|start_timeout)_\d{8}_\d{6}\.png|ticket_[0-9a-f]{32}\.png"
)
TICKET_PATTERN = re.compile(r"ToolCoc-(?:Chien-dich-)?[0-9a-f]{10,12}\.zip")
WORK_DIRECTORY_PATTERN = re.compile(r"\.session-[0-9a-f]{12}")
TEMP_ARCHIVE_PATTERN = re.compile(r"\.ticket-[0-9a-f]{32}\.tmp")

_prune_lock = Lock()


def _safe_text(value: str) -> str:
    return PRIVATE_TEXT_PATTERN.sub("[ẩn]", SECRET_PATTERN.sub(r"\1[ẩn]", value))[:256]


def _sanitize(value: Any) -> Any:
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, dict):
        return {
            key: _sanitize(item)
            for key, item in value.items()
            if key not in {
                "title", "serial", "pid", "hwnd", "source_url", "traceback",
                "trace", "frame_log", "diagnosis", "path", "image", "images", "drag_diagnostics",
            }
            and not SECRET_PATTERN.search(f"{key}=value")
            and not (key == "frame" and isinstance(item, str))
        }
    if isinstance(value, (tuple, list)):
        return [_sanitize(item) for item in value[:64]]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if isinstance(value, (int, float, bool)) else None


def _diagnostics(output: Path) -> Iterator[Path]:
    """Remove generated diagnostics only, including files from older releases."""
    for path in output.glob("*"):
        if path.is_symlink():
            continue
        if path.is_file() and (
            path.name in {
                "events.jsonl", "errors.jsonl", "performance.jsonl", "performance.1.jsonl",
                "ticket.json", "unlock_timeout.png", "battle_timeout.png",
                "deployment_timeout.png", "unknown_stage.png", "deployment_after.png",
                "battle_after.png", "unrecognized_home.png", "retry_unverified.png",
            }
            or DIAGNOSIS_NAME_PATTERN.fullmatch(path.name)
            or SCREENSHOT_PATTERN.fullmatch(path.name)
            or TEMP_ARCHIVE_PATTERN.fullmatch(path.name)
        ) or (path.is_dir() and (
            TREASURE_FOLDER_PATTERN.fullmatch(path.name) or WORK_DIRECTORY_PATTERN.fullmatch(path.name)
        )):
            yield path
        elif path.is_dir() and path.name in {"traces", "deployment_frames", "tickets"}:
            for child in path.iterdir():
                if child.is_symlink():
                    continue
                if (
                    (path.name == "tickets" and child.is_file() and TICKET_PATTERN.fullmatch(child.name))
                    or (path.name == "traces" and child.is_dir() and TRACE_FOLDER_PATTERN.fullmatch(child.name))
                    or (
                        path.name == "deployment_frames" and child.is_dir()
                        and FRAME_FOLDER_PATTERN.fullmatch(child.name)
                    )
                ):
                    yield child


def _artifact(output: Path, value: object) -> Path | None:
    if not isinstance(value, str):
        return None
    path = Path(value)
    if not path.is_absolute() and not path.resolve().is_relative_to(output):
        path = output / path
    path = path.resolve()
    return path if path.is_relative_to(output) else None


def _report_frames(
    output: Path, event: dict[str, Any], row: dict[str, Any]
) -> list[tuple[str, dict[str, Any]]]:
    paths: dict[Path, dict[str, Any]] = {}
    diagnosis = _artifact(output, event.get("diagnosis"))
    if diagnosis is not None and DIAGNOSIS_NAME_PATTERN.fullmatch(diagnosis.name):
        paths[diagnosis.with_suffix(".png")] = {"role": "diagnosis"}
        if diagnosis.is_file() and diagnosis.stat().st_size <= 256 * 1024:
            details = json.loads(diagnosis.read_text("utf-8"))
            if isinstance(details, dict):
                details.pop("frame", None)
                row["detection"] = _sanitize(details)
    capture = _artifact(output, event.get("trace"))
    if capture is not None and capture.parent == output / "traces":
        trace_file = capture / "trace.json"
        if trace_file.is_file() and trace_file.stat().st_size <= 256 * 1024:
            details = json.loads(trace_file.read_text("utf-8"))
            row["capture"] = _sanitize(details)
            for frame in sorted(capture.glob("frame_*.png"), reverse=True)[:6]:
                if frame.stem[6:].isdigit():
                    paths[frame] = {"frame_index": int(frame.stem[6:]), "role": "capture"}
    if isinstance(event.get("images"), dict):
        for label, value in event["images"].items():
            image = _artifact(output, value)
            if image is not None and image.suffix == ".png" and TREASURE_FOLDER_PATTERN.fullmatch(
                image.parent.name
            ):
                paths[image] = {"role": _safe_text(label), "frame_index": row.get("frame")}
    trace = _artifact(output, event.get("frame_log"))
    if trace is not None and trace.parent == output / "deployment_frames":
        frames = sorted(trace.glob("[0-9][0-9][0-9][0-9].jpg"))
        timeline = trace / "timeline.jsonl"
        elapsed: dict[str, float] = {}
        if timeline.is_file() and timeline.stat().st_size < 64 * 1024:
            for line in timeline.read_text("utf-8").splitlines():
                item = json.loads(line)
                if isinstance(item, dict) and isinstance(item.get("elapsed_s"), (int, float)):
                    elapsed[item["frame"]] = item["elapsed_s"]
        if frames:
            for frame in (frames[-1], frames[len(frames) // 2], frames[0], *reversed(frames[-4:-1])):
                paths[frame] = {
                    "role": "deployment", "frame_index": int(frame.stem),
                    "elapsed_s": elapsed.get(frame.name),
                }
    if (
        not paths
        and (screenshot := _artifact(output, event.get("frame"))) is not None
        and screenshot.parent == output
        and screenshot.suffix == ".png"
    ):
        if screenshot.is_file() and screenshot.name in {"deployment_after.png", "battle_after.png"}:
            saved = output / f"ticket_{uuid4().hex}.png"
            shutil.copyfile(screenshot, saved)
            screenshot = saved
        paths[screenshot] = {}
    context = {key: row[key] for key in ("event", "at", "stage", "frame_index", "turn") if key in row}
    return [
        (str(path.relative_to(output)), {**context, **metadata})
        for path, metadata in paths.items()
    ][:6]


def _load_session(path: Path, module: str) -> dict[str, Any]:
    try:
        if path.suffix == ".zip":
            with ZipFile(path) as archive, archive.open("timeline.json") as stream:
                report: object = json.loads(stream.read(8 * 1024 * 1024))
        else:
            with path.open("rb") as stream:
                report = json.loads(stream.read(4 * 1024 * 1024))
    except FileNotFoundError:
        raise ValueError(f"Chưa có log {module} để đính kèm.") from None
    except (BadZipFile, KeyError) as error:
        raise ValueError("Không đọc được gói log.") from error
    if (
        not isinstance(report, dict)
        or not isinstance(report.get("at"), (int, float))
        or not isinstance(report.get("version"), str)
        or not isinstance(report.get("run"), str)
        or report.get("module") != module
        or not isinstance(report.get("events"), list)
        or not report["events"]
        or not all(isinstance(row, dict) and isinstance(row.get("event"), str)
                   for row in report["events"])
        or (report.get("incident") is not None and (
            not isinstance(report["incident"], dict) or not isinstance(report["incident"].get("event"), str)
        ))
        or not isinstance(report.get("frame_context", []), list)
        or not all(isinstance(item, dict) for item in report.get("frame_context", []))
        or not isinstance(report.get("frames", []), list)
        or not all(isinstance(frame, str) for frame in report.get("frames", []))
    ):
        raise ValueError("Log đã lưu có định dạng không hợp lệ.")
    if path.suffix != ".zip" and time.time() - report["at"] > REPORT_RETENTION_S:
        raise ValueError("Log đã quá thời gian lưu.")
    return cast(dict[str, Any], report)


def _write_ticket(
    destination: Path, output: Path, report: dict[str, Any],
    observations: list[tuple[dict[str, Any], np.ndarray]],
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    path = destination.with_name(f".ticket-{uuid4().hex}.tmp")
    frames: list[str | np.ndarray] = report.pop("frames", [])[:6]
    contexts = report.pop("frame_context", [])
    images: list[dict[str, Any]] = []
    for context, image in observations:
        frames.insert(0, image)
        contexts.insert(0, context)
    try:
        with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
            seen: dict[bytes, str] = {}
            image_bytes = 0
            for index, source in enumerate(frames):
                context = contexts[index] if index < len(contexts) else {}
                data = b""
                if isinstance(source, np.ndarray):
                    image = source
                else:
                    frame = _artifact(output, source)
                    if frame is None or not frame.is_file() or frame.stat().st_size > 8 * 1024 * 1024:
                        continue
                    data = frame.read_bytes()
                    if not data:
                        continue
                    decoded = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                    if decoded is None:
                        continue
                    image = decoded
                thumb = cv2.resize(image, (64, 96), interpolation=cv2.INTER_AREA).tobytes()
                if thumb in seen:
                    images.append({**context, "file": seen[thumb]})
                    continue
                if len(seen) >= 6:
                    break
                ok, encoded = cv2.imencode(".webp", image, [cv2.IMWRITE_WEBP_QUALITY, 80])
                if not ok:
                    continue
                if isinstance(source, str) and source.endswith(".jpg") and len(data) < encoded.nbytes:
                    suffix = ".jpg"
                else:
                    data = encoded.tobytes()
                    suffix = ".webp"
                # Keep room for the timeline and ZIP metadata.
                if image_bytes + len(data) < 7 * 1024 * 1024:
                    file = f"Anh/{len(seen) + 1:02d}{suffix}"
                    archive.writestr(file, data)
                    seen[thumb] = file
                    images.append({**context, "file": file})
                    image_bytes += len(data)
            report["images"] = images
            report["images_included"] = len(archive.namelist())
            archive.writestr("timeline.json", json.dumps(report, ensure_ascii=False, indent=2))
        if path.stat().st_size > 8 * 1024 * 1024:
            raise OSError("Gói báo lỗi vượt quá 8 MiB.")
        path.replace(destination)
    finally:
        path.unlink(missing_ok=True)


class SessionReport:
    def __init__(self, output: Path, module: str):
        self.output = output.resolve()
        self.archive = self.output / "ToolCoc-latest.zip"
        self.workdir = self.output
        self.module = module
        self.run = uuid4().hex[:12]
        self._lock = Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=512)
        self._incident: dict[str, Any] | None = None
        self._incident_events: list[dict[str, Any]] = []
        self._incident_frames: list[tuple[str, dict[str, Any]]] = []
        self._frames: deque[tuple[str, dict[str, Any]]] = deque(maxlen=6)
        self._latest: tuple[dict[str, Any], np.ndarray] | None = None
        self._action: tuple[dict[str, Any], np.ndarray] | None = None
        self._started = time.time()
        self._context: dict[str, Any] = {}
        self._finished = False
        self._checkpoint_at = 0.0

    @classmethod
    def for_module(cls, root: Path, module: str) -> SessionReport:
        directory, label = {
            "artifact_adventure": ("output", "Phiêu Lưu Cổ Vật"),
            "fishing": ("fishing/output", "Câu Cá"),
            "campaign": ("campaign/output", "Chiến dịch"),
            "rally": ("rally/output", "Săn vàng"),
            "treasure_hunt": ("treasure_hunt/output", "Treasure Hunt"),
        }[module]
        return cls(root / directory, label)

    def begin(self, *, transient: bool = False, **settings: Any) -> None:
        with self._lock, _prune_lock:
            try:
                for path in _diagnostics(self.output):
                    if path.is_dir():
                        shutil.rmtree(path)
                    else:
                        path.unlink(missing_ok=True)
            except OSError:
                settings["cleanup_failed"] = True
            if transient:
                self.workdir = self.output / f".session-{self.run}"
            self._events.append({"event": "start", "at": self._started, **_sanitize(settings)})
            self._context["start"] = self._events[0]
            self._checkpoint(time.time())

    def observe(self, image: np.ndarray, backend: str, **metadata: Any) -> None:
        with self._lock:
            self._latest = (
                {"event": "latest_observation", "at": time.time(), "backend": backend,
                 **_sanitize(metadata)},
                image,
            )

    def _checkpoint(self, now: float) -> None:
        try:
            self._write_current(now)
        except (OSError, ValueError, cv2.error):
            pass
        self._checkpoint_at = time.monotonic() + REPORT_PRUNE_INTERVAL_S

    def _write_current(self, now: float) -> dict[str, Any]:
        report = self._snapshot(self._incident, now)
        observations = [item for item in (self._action, self._latest) if item is not None]
        _write_ticket(self.archive, self.workdir, report, observations)
        return report

    def finish(self) -> None:
        with self._lock, _prune_lock:
            if self._finished or not self._events:
                return
            try:
                self._write_current(time.time())
            except (OSError, ValueError, cv2.error):
                return
            self._finished = True
            self._action = self._latest = None
            if self.workdir != self.output:
                shutil.rmtree(self.workdir, ignore_errors=True)

    def record(self, event: dict[str, Any], error: Exception | None = None) -> None:
        name = event["event"]
        now = time.time()
        row = _sanitize(event)
        row.update(event=name, at=now)
        drag = event.get("drag_diagnostics")
        if isinstance(drag, dict):
            row["deployment"] = _sanitize(drag)
        if error is not None:
            row["error_type"] = type(error).__name__
            row["stack"] = [
                f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
                for frame in traceback.extract_tb(error.__traceback__)[-8:]
            ]
        incident = (
            error is not None
            or name.endswith("_timeout")
            or name
            in (
                "preflight_error",
                "campaign_unrecognized",
                "campaign_stage_unknown",
                "campaign_formation_missing",
            )
            or (name == "campaign_battle" and event.get("started") is False)
            or name in {"error", "pause", "retry_exhausted", "campaign_runtime_error"}
            or (name == "rally_update" and event.get("kind") in {"paused", "join_failed", "unconfirmed"})
        )
        with self._lock:
            if self._finished:
                return
            if self._latest is not None and (name == "click" or (
                name == "rally_update" and event.get("input") is not None
            )):
                metadata, image = self._latest
                self._action = ({**metadata, "event": name, "action_at": now}, image)
            if name in {
                "start", "preflight", "settings", "ready", "device", "campaign_session",
                "campaign_formation", "campaign_deploy",
            }:
                self._context[name] = row
            if name == "campaign_formation":
                self._context.pop("campaign_deploy", None)
            if any(event.get(key) for key in ("frame", "diagnosis", "frame_log", "trace", "images")):
                try:
                    frames = _report_frames(self.workdir, event, row)
                except (OSError, ValueError, TypeError, KeyError):
                    row["evidence_error"] = True
                else:
                    self._frames.extendleft(reversed(frames))
            while self._events and self._events[0]["at"] < now - REPORT_WINDOW_S:
                self._events.popleft()
            last = self._events[-1] if self._events else {}
            details = {
                key: value for key, value in last.items() if key not in ("at", "first_at", "count")
            }
            if details == {key: value for key, value in row.items() if key != "at"}:
                self._events[-1] = {
                    **row,
                    "first_at": last.get("first_at", last["at"]),
                    "count": last.get("count", 1) + 1,
                }
            else:
                self._events.append(row)
            if incident:
                self._incident = row
                self._incident_events = list(self._events)[-64:]
                self._incident_frames = list(self._frames)
            if incident or (self.workdir != self.output and time.monotonic() >= self._checkpoint_at):
                with _prune_lock:
                    self._checkpoint(now)

    def _snapshot(self, incident: dict[str, Any] | None, now: float) -> dict[str, Any]:
        recent = [row for row in self._events if row["at"] >= now - REPORT_WINDOW_S]
        if not recent and self._events:
            recent = [self._events[-1]]
        # Keep the original failure and the board that led to it across retries.
        frames = dict([*self._incident_frames[:3], *self._frames])
        return {
            "module": self.module,
            "version": __version__,
            "platform": platform.system(),
            "started_at": self._started,
            "run": self.run,
            "at": now,
            "incident": incident,
            "incident_events": self._incident_events,
            "events": recent,
            "context": self._context.copy(),
            "frames": list(frames)[:6],
            "frame_context": list(frames.values())[:6],
        }

    def package(self) -> tuple[Path, str]:
        with self._lock, _prune_lock:
            if self._events and not self._finished:
                report = self._write_current(time.time())
            elif self.archive.is_file() or self._finished:
                report = _load_session(self.archive, self.module)
            else:
                report = _load_session(self.output / "ticket.json", self.module)
                _write_ticket(self.archive, self.output, report, [])
        event = report.get("incident") or report["events"][-1]
        summary = (
            f"**ToolCoc {report['version']} · {self.module}**\n"
            f"Lượt `{report['run']}` · `{event['event']}`"
        )
        if event.get("stage"):
            summary += f" · Ải {event['stage']}"
        return self.archive, summary

    def prune(self, *, protect: Path | None = None) -> None:
        try:
            with _prune_lock:
                _prune(self.workdir, protect)
        except OSError:
            pass  # Log housekeeping must never stop the Campaign worker.


def _prune(output: Path, protect: Path | None) -> None:
    items: list[tuple[float, int, list[Path], Path | None]] = []
    for path in _diagnostics(output):
        if path == protect:
            continue
        if path.is_dir():
            if path.parent.name != "deployment_frames":
                continue
            files = [
                file for file in (*path.glob("[0-9][0-9][0-9][0-9].jpg"), path / "timeline.jsonl")
                if file.is_file() and not file.is_symlink()
            ]
            size = sum(file.stat().st_size for file in files)
            items.append((path.stat().st_mtime, size, files, path))
        else:
            stat = path.stat()
            items.append((stat.st_mtime, stat.st_size, [path], None))
    size = sum(item[1] for item in items) + (protect.stat().st_size if protect is not None else 0)
    cutoff = time.time() - REPORT_RETENTION_S
    for modified, item_size, files, directory in sorted(items, key=lambda item: item[0]):
        if modified >= cutoff and size <= 64 * 1024 * 1024:
            break
        for path in files:
            path.unlink(missing_ok=True)
        if directory is not None and not any(directory.iterdir()):
            directory.rmdir()
        size -= item_size
