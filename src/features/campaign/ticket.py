"""Keep a small Campaign incident and build a Discord attachment on demand."""

from __future__ import annotations

import json
import re
import time
import traceback
from collections import deque
from pathlib import Path
from threading import Lock
from typing import Any, cast
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import cv2
import numpy as np
from gametool import __version__
from gametool.observability import SECRET_PATTERN

REPORT_WINDOW_S = 60
REPORT_RETENTION_S = 7 * 24 * 60 * 60
REPORT_PRUNE_INTERVAL_S = 30
PRIVATE_TEXT_PATTERN = re.compile(
    r"https?://[^\s\"'<>]+|(?<!\w)(?:[A-Za-z]:[\\/]|\\\\|/)[^\r\n\"']+"
)
DIAGNOSIS_NAME_PATTERN = re.compile(r"diagnosis_\d{8}_\d{6}_[0-9a-f]{8}\.(?:json|png)")
FRAME_FOLDER_PATTERN = re.compile(r"\d{8}_\d{6}_\d{6}")

_prune_lock = Lock()


def _safe_text(value: str) -> str:
    return PRIVATE_TEXT_PATTERN.sub("[ẩn]", SECRET_PATTERN.sub(r"\1[ẩn]", value))[:256]


def _artifact(output: Path, value: object) -> Path | None:
    if not isinstance(value, str):
        return None
    path = Path(value).resolve()
    return path if path.is_relative_to(output) else None


def _report_frames(output: Path, event: dict[str, Any]) -> list[str]:
    paths: list[Path] = []
    diagnosis = _artifact(output, event.get("diagnosis"))
    if diagnosis is not None and DIAGNOSIS_NAME_PATTERN.fullmatch(diagnosis.name):
        paths.append(diagnosis.with_suffix(".png"))
    trace = _artifact(output, event.get("frame_log"))
    if trace is not None and trace.parent == output / "deployment_frames":
        frames = sorted(trace.glob("[0-9][0-9][0-9][0-9].jpg"))
        if frames:
            paths.extend(
                (frames[-1], frames[len(frames) // 2], frames[0], *reversed(frames[-4:-1]))
            )
    if (
        not paths
        and (frame := _artifact(output, event.get("frame"))) is not None
        and frame.parent == output
        and frame.suffix == ".png"
    ):
        paths.append(frame)
    return list(dict.fromkeys(str(path.relative_to(output)) for path in paths))[:6]


def _load_incident(output: Path) -> dict[str, Any]:
    try:
        with (output / "ticket.json").open("rb") as stream:
            report: object = json.loads(stream.read(1024 * 1024))
    except FileNotFoundError:
        raise ValueError("Chưa có log Chiến dịch để đính kèm.") from None
    if (
        not isinstance(report, dict)
        or not isinstance(report.get("at"), (int, float))
        or not isinstance(report.get("version"), str)
        or not isinstance(report.get("run"), str)
        or not isinstance(report.get("incident"), dict)
        or not isinstance(report["incident"].get("event"), str)
        or not isinstance(report.get("frames"), list)
        or not all(isinstance(frame, str) for frame in report["frames"])
    ):
        raise ValueError("Log Chiến dịch đã lưu có định dạng không hợp lệ.")
    if time.time() - report["at"] > REPORT_RETENTION_S:
        raise ValueError("Log Chiến dịch đã quá thời gian lưu.")
    return cast(dict[str, Any], report)


def _write_ticket(output: Path, report: dict[str, Any]) -> Path:
    folder = output / "tickets"
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise OSError("Thư mục gói báo lỗi phải nằm trong thư mục log Chiến dịch.")
    path = folder / f"ToolCoc-Chien-dich-{uuid4().hex[:10]}.zip"
    frames = report.pop("frames", [])[:6]
    try:
        with ZipFile(path, "x", compression=ZIP_DEFLATED) as archive:
            seen: set[bytes] = set()
            image_bytes = 0
            for index, name in enumerate(frames, 1):
                frame = _artifact(output, str(output / name))
                if frame is None or not frame.is_file() or frame.stat().st_size > 8 * 1024 * 1024:
                    continue
                data = frame.read_bytes()
                image = (
                    cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
                )
                if image is None:
                    continue
                thumb = cv2.resize(image, (64, 96), interpolation=cv2.INTER_AREA).tobytes()
                if thumb in seen:
                    continue
                seen.add(thumb)
                ok, encoded = cv2.imencode(".webp", image, [cv2.IMWRITE_WEBP_QUALITY, 80])
                if not ok:
                    continue
                if frame.suffix == ".jpg" and len(data) < encoded.nbytes:
                    suffix = ".jpg"
                else:
                    data = encoded.tobytes()
                    suffix = ".webp"
                # Keep room for the timeline and ZIP metadata.
                if image_bytes + len(data) < 7 * 1024 * 1024:
                    archive.writestr(f"Anh/{index:02d}{suffix}", data)
                    image_bytes += len(data)
            report["images_included"] = len(archive.namelist())
            archive.writestr("timeline.json", json.dumps(report, ensure_ascii=False, indent=2))
        if path.stat().st_size > 8 * 1024 * 1024:
            raise OSError("Gói báo lỗi vượt quá 8 MiB.")
    except (OSError, ValueError, cv2.error):
        path.unlink(missing_ok=True)
        raise
    return path


class CampaignReport:
    def __init__(self, output: Path):
        self.output = output.resolve()
        self.run = uuid4().hex[:12]
        self._lock = Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=256)
        self._incident: dict[str, Any] | None = None
        self._frames: list[str] = []

    def record(self, event: dict[str, Any], error: Exception | None = None) -> None:
        name = event["event"]
        now = time.time()
        row: dict[str, Any] = {"event": name, "at": now}
        for key in ("stage", "chapter", "reason", "message", "started", "attempts", "losses"):
            value = event.get(key)
            if isinstance(value, str):
                row[key] = _safe_text(value)
            elif isinstance(value, (bool, int)):
                row[key] = value
        drag = event.get("drag_diagnostics")
        if isinstance(drag, dict):
            row["deployment"] = {
                key: drag[key]
                for key in ("expected_count", "observed_count", "expected_filter_x", "reselected")
                if key in drag and (drag[key] is None or isinstance(drag[key], (bool, int)))
            }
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
        )
        with self._lock:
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
            if event.get("frame") or event.get("diagnosis") or event.get("frame_log"):
                self._frames = _report_frames(self.output, event)
            if incident:
                self._incident = self._snapshot(row, now)
                try:
                    self.output.mkdir(parents=True, exist_ok=True)
                    temporary = self.output / f".{self.run}.ticket.tmp"
                    temporary.write_text(json.dumps(self._incident, ensure_ascii=False), "utf-8")
                    temporary.replace(self.output / "ticket.json")
                except OSError:
                    pass  # The current incident is still available in memory.

    def _snapshot(self, incident: dict[str, Any] | None, now: float) -> dict[str, Any]:
        recent = [row for row in self._events if row["at"] >= now - REPORT_WINDOW_S]
        if not recent and self._events:
            recent = [self._events[-1]]
        return {
            "module": "Chiến dịch",
            "version": __version__,
            "run": self.run,
            "at": now,
            "incident": incident,
            "events": recent,
            "frames": list(self._frames),
        }

    def package(self) -> tuple[Path, str]:
        with self._lock:
            if (
                self._incident is not None
                and time.time() - self._incident["at"] <= REPORT_RETENTION_S
            ):
                report = self._incident.copy()
            else:
                report = (
                    self._snapshot(None, time.time())
                    if self._events
                    else _load_incident(self.output)
                )
        with _prune_lock:
            path = _write_ticket(self.output, report)
        event = report.get("incident") or report["events"][-1]
        summary = (
            f"**ToolCoc {report['version']} · Chiến dịch**\n"
            f"Lượt `{report['run']}` · `{event['event']}`"
        )
        if event.get("stage"):
            summary += f" · Ải {event['stage']}"
        self.prune(protect=path)
        return path, summary

    def prune(self, *, protect: Path | None = None) -> None:
        try:
            with _prune_lock:
                _prune(self.output, protect)
        except OSError:
            pass  # Log housekeeping must never stop the Campaign worker.


def _prune(output: Path, protect: Path | None) -> None:
    # Only known diagnostic files are eligible. Campaign settings and caches are separate.
    items: list[tuple[float, int, list[Path], Path | None]] = []
    for path in output.glob("*"):
        if path.is_symlink():
            continue
        if path.is_file() and (
            path.name
            in (
                "events.jsonl",
                "errors.jsonl",
                "performance.jsonl",
                "performance.1.jsonl",
                "ticket.json",
                "unlock_timeout.png",
                "battle_timeout.png",
                "deployment_timeout.png",
                "unknown_stage.png",
                "deployment_after.png",
                "battle_after.png",
                "unrecognized_home.png",
                "retry_unverified.png",
            )
            or DIAGNOSIS_NAME_PATTERN.fullmatch(path.name)
        ):
            stat = path.stat()
            items.append((stat.st_mtime, stat.st_size, [path], None))
        if path.is_dir() and path.name == "tickets":
            for archive in path.glob("ToolCoc-Chien-dich-*.zip"):
                if archive.is_file() and not archive.is_symlink() and archive != protect:
                    stat = archive.stat()
                    items.append((stat.st_mtime, stat.st_size, [archive], None))
        if path.is_dir() and path.name == "deployment_frames":
            for folder in path.iterdir():
                if folder.is_symlink() or not folder.is_dir():
                    continue
                if not FRAME_FOLDER_PATTERN.fullmatch(folder.name):
                    continue
                files = [
                    file
                    for file in (
                        *folder.glob("[0-9][0-9][0-9][0-9].jpg"),
                        folder / "timeline.jsonl",
                    )
                    if file.is_file() and not file.is_symlink()
                ]
                size = sum(file.stat().st_size for file in files)
                items.append((folder.stat().st_mtime, size, files, folder))
    size = sum(item[1] for item in items) + (protect.stat().st_size if protect is not None else 0)
    cutoff = time.time() - REPORT_RETENTION_S
    for modified, item_size, paths, directory in sorted(items, key=lambda item: item[0]):
        if modified >= cutoff and size <= 64 * 1024 * 1024:
            break
        for path in paths:
            path.unlink(missing_ok=True)
        if directory is not None and not any(directory.iterdir()):
            directory.rmdir()
        size -= item_size
