"""Bounded frame evidence shared by capture backends and detector runners."""

from __future__ import annotations

import json
import math
import time
import uuid
from collections import deque
from dataclasses import asdict
from pathlib import Path
from typing import Any

import cv2
from gametool.core import Frame
from gametool.desktop.ticket import SessionReport

TRACE_DIRECTORY_DATE_FORMAT = "%Y%m%d_%H%M%S"


def explain_runner_frame(runner: Any, frame: Frame) -> dict[str, Any]:
    """Explain detector decisions on the exact normalized frame that failed."""
    screens: dict[str, list[dict[str, Any]]] = {}
    for name, entry in getattr(runner, "screens", {}).items():
        screens[name] = []
        for detector in entry.get("detectors", []):
            try:
                result = detector.explain(frame)
                match = result.match
                rect = match.rect if match is not None else None
                screens[name].append(
                    {
                        "found": result.found,
                        "score": round(match.score, 4) if match is not None else None,
                        "threshold": getattr(getattr(detector, "matcher", detector), "threshold", None),
                        "reason": result.reason,
                        "rect": [rect.x, rect.y, rect.w, rect.h] if rect is not None else None,
                    }
                )
            except Exception as error:  # noqa: BLE001 - retain evidence when a detector itself fails
                screens[name].append({"error": f"{type(error).__name__}: {error}"})
    interrupts: dict[str, list[dict[str, Any]]] = {}
    for entry in getattr(runner, "interrupts", []):
        name = entry.get("name", "unknown")
        interrupts[name] = []
        for detector in entry.get("detectors", []):
            try:
                result = detector.explain(frame)
                interrupts[name].append(
                    {
                        "found": result.found,
                        "score": round(result.match.score, 4) if result.match else None,
                        "reason": result.reason,
                    }
                )
            except Exception as error:  # noqa: BLE001 - retain evidence when a detector itself fails
                interrupts[name].append({"error": f"{type(error).__name__}: {error}"})
    report: dict[str, Any] = {
        "screens": screens,
        "interrupts": interrupts,
        "waiting_screen": getattr(runner, "waiting_screen", None),
        "preferred_screen": getattr(runner, "preferred_screen", None),
        "last_clicked_screen": getattr(runner, "last_clicked_screen", None),
    }
    progress = getattr(runner, "progress", None)
    result_detector = getattr(runner, "result", None)
    if progress is not None and result_detector is not None:
        try:
            observation = progress.observe(frame.image)
            bar = getattr(progress, "bar", None)
            cap = bar.best(frame.image) if bar is not None else None
            cap_threshold = getattr(bar, "threshold", None)
            cap_rect = cap.rect if cap is not None else None
            uncertainty = getattr(getattr(runner, "predictor", None), "uncertainty", None)
            report["fishing"] = {
                "progress": asdict(observation) if observation is not None else None,
                "progress_cap": {
                    "score": round(cap.score, 4) if cap is not None else None,
                    "threshold": cap_threshold,
                    "rect": [cap_rect.x, cap_rect.y, cap_rect.w, cap_rect.h]
                    if cap_rect is not None
                    else None,
                },
                "progress_reason": "observed"
                if observation is not None
                else "progress cap below threshold"
                if cap is None or cap_threshold is None or cap.score < cap_threshold
                else "progress colors missing",
                "claim_point": asdict(point)
                if (point := result_detector.claim_point(frame.image)) is not None
                else None,
                "dismiss_point": asdict(point)
                if (point := result_detector.dismiss_point(frame.image)) is not None
                else None,
                "timing_armed": getattr(runner, "timing_armed", None),
                "predictor_direction": getattr(
                    getattr(runner, "predictor", None), "direction", None
                ),
                "predictor_uncertainty": str(uncertainty)
                if uncertainty is not None and not math.isfinite(uncertainty)
                else uncertainty,
                "decision": getattr(runner, "fishing_diagnostic", None),
            }
        except Exception as error:  # noqa: BLE001 - keep generic detector results on fishing failure
            report["fishing"] = {"error": f"{type(error).__name__}: {error}"}
    return report


class CaptureTrace:
    """Keep recent normalized frames in memory and persist them only on failure."""

    def __init__(self, output: Path, max_frames: int = 8, report: SessionReport | None = None):
        self.output = output
        self.report = report
        self.frames: deque[tuple[Frame, dict[str, Any]]] = deque(maxlen=max_frames)

    def record(
        self,
        frame: Frame,
        source: Any,
        capture_ms: float,
        *,
        captured_at: float | None = None,
        click_at: float | None = None,
    ) -> dict[str, Any]:
        now = time.monotonic() if captured_at is None else captured_at
        backend = getattr(source, "last_backend", None)
        if backend is None:
            name = type(source).__name__.lower()
            backend = "dxcam" if "dxcam" in name else "mac" if "mac" in name else "adb"
        metadata: dict[str, Any] = {
            "index": frame.index,
            "timestamp": frame.timestamp,
            "backend": backend,
            "capture_reason": getattr(source, "last_capture_reason", None),
            "input_backend": getattr(source, "last_input_backend", None),
            "capture_ms": round(capture_ms, 1),
            "age_ms": round((now - frame.timestamp) * 1000, 1),
            "post_click_ms": round((frame.timestamp - click_at) * 1000, 1)
            if click_at is not None
            else None,
            "raw_size": [getattr(source, "raw_width", None), getattr(source, "raw_height", None)],
            "events": [],
        }
        self.frames.append((Frame(frame.image.copy(), frame.timestamp, frame.index), metadata))
        if self.report is not None:
            self.report.observe(
                self.frames[-1][0].image, backend, frame_index=frame.index,
                capture_ms=metadata["capture_ms"], age_ms=metadata["age_ms"],
                capture_reason=metadata["capture_reason"], input_backend=metadata["input_backend"],
                raw_size=metadata["raw_size"], post_click_ms=metadata["post_click_ms"],
            )
        return metadata

    def add_event(self, event: dict[str, Any]) -> None:
        if self.frames:
            self.frames[-1][1]["events"].append(dict(event))

    def save(self, reason: str, runner: Any | None = None) -> Path:
        last_index = self.frames[-1][0].index if self.frames else 0
        directory = (
            self.output
            / "traces"
            / f"trace_{time.strftime(TRACE_DIRECTORY_DATE_FORMAT)}_{last_index}_{uuid.uuid4().hex[:8]}"
        )
        directory.mkdir(parents=True, exist_ok=True)
        frames = []
        for frame, metadata in self.frames:
            image_name = f"frame_{frame.index:05d}.png"
            if not cv2.imwrite(str(directory / image_name), frame.image):
                raise OSError(f"Could not save capture trace image: {directory / image_name}")
            frame_report = {**metadata, "image": image_name}
            if runner is not None and getattr(runner, "progress", None) is not None:
                fishing = explain_runner_frame(runner, frame).get("fishing")
                if fishing is not None:
                    frame_report["fishing"] = {key: value for key, value in fishing.items() if key != "decision"}
            frames.append(frame_report)
        report = {
            "reason": reason,
            "frames": frames,
            "detection": explain_runner_frame(runner, self.frames[-1][0])
            if runner is not None and self.frames
            else None,
        }
        (directory / "trace.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
        return directory


class CaptureMonitor:
    """Describe source changes and post-click frame freshness for every backend."""

    def __init__(self, trace: CaptureTrace):
        self.trace = trace
        self.last_backend: str | None = None
        self.last_click_at: float | None = None

    def observe(
        self, frame: Frame, source: Any, capture_ms: float
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        details = self.trace.record(frame, source, capture_ms, click_at=self.last_click_at)
        events: list[dict[str, Any]] = []
        if hasattr(source, "last_backend") and details["backend"] != self.last_backend:
            events.append(
                {
                    "event": "capture_diagnostic",
                    "kind": "backend_changed",
                    "previous": self.last_backend,
                    "backend": details["backend"],
                    "reason": details["capture_reason"],
                    "frame_index": frame.index,
                    "capture_ms": details["capture_ms"],
                }
            )
            self.last_backend = details["backend"]
        if self.last_click_at is not None and hasattr(source, "last_backend"):
            fresh = details["post_click_ms"] is not None and details["post_click_ms"] > 0
            events.append(
                {
                    "event": "capture_diagnostic",
                    "kind": "post_click_fresh" if fresh else "post_click_stale",
                    "backend": details["backend"],
                    "reason": details["capture_reason"],
                    "frame_index": frame.index,
                    "post_click_ms": details["post_click_ms"],
                    "age_ms": details["age_ms"],
                    "capture_ms": details["capture_ms"],
                }
            )
            if fresh:
                self.last_click_at = None
        for event in events:
            self.trace.add_event(event)
        return details, events

    def record_event(self, event: dict[str, Any]) -> None:
        self.trace.add_event(event)
        if event["event"] == "click":
            self.last_click_at = time.monotonic()
