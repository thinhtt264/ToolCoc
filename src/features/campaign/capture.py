"""Campaign-only capture policy. The accepted backend also drives drag routing."""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from gametool.core import Frame
from gametool.desktop.adapters import AdbDeviceOffline, AdbFrameSource
from gametool.desktop.ticket import SessionReport
from gametool.desktop.windows import WgcSource
from gametool.features.campaign.metrics import measure


class CampaignCaptureTimeout(RuntimeError):
    """Campaign capture did not recover in the current session."""


@dataclass(frozen=True, slots=True)
class CaptureObservation:
    frame: Frame
    input_ready: bool


class CampaignCapture:
    def __init__(self, source: WgcSource | AdbFrameSource, report: SessionReport | None = None):
        self.source = source
        self.report = report
        self.misses = 0
        self.adb_seconds = 0.4
        self.last_timestamp = 0.0

    @property
    def last_backend(self) -> str:
        return getattr(self.source, "last_backend", "adb")

    def start(self) -> None:
        self.source.start()

    def stop(self) -> None:
        self.source.stop()

    def restart(self, rebind: Callable[[], None] | None = None) -> None:
        self.stop()
        if rebind is not None:
            rebind()
        try:
            self.start()
        except (AdbDeviceOffline, subprocess.TimeoutExpired) as error:
            measure("capture_restart", error=type(error).__name__)
        else:
            measure("capture_restart")

    def _reject(self, frame: Frame) -> Literal["stale", "blank"] | None:
        if not hasattr(self.source, "last_backend"):
            return None
        age = time.monotonic() - frame.timestamp
        if frame.timestamp <= self.last_timestamp or age < 0 or (
            self.last_backend == "wgc" and age > 0.35
        ):
            return "stale"
        if frame.image.shape[:2] != (960, 540) or np.std(frame.image[::16, ::16]) < 3:
            return "blank"
        return None

    def latest(self) -> Frame | None:
        observation = self.observe()
        return observation.frame if observation is not None and observation.input_ready else None

    def observe(self) -> CaptureObservation | None:
        source = self.source
        if isinstance(source, WgcSource) and source.fallback is not None:
            # Probe every call, but spend little time waiting on a stalled stream
            # unless the measured cost of ADB is itself high.
            source.frame_wait_s = min(
                0.2, max(0.02, self.adb_seconds * (0.1 if self.misses >= 2 else 0.4))
            )
        started = time.perf_counter()
        capture_error = None
        try:
            frame = source.latest()
            bad = self._reject(frame) if frame else None
            if isinstance(source, WgcSource) and bad and source.last_backend == "wgc":
                frame = source._fallback_latest("wgc_stale" if bad == "stale" else "wgc_blank")
                bad = self._reject(frame) if frame else None
        except (AdbDeviceOffline, subprocess.TimeoutExpired) as error:
            frame, bad = None, None
            capture_error = type(error).__name__
        if isinstance(source, WgcSource):
            self.misses = self.misses + 1 if source.last_backend == "adb" or not frame or bad else 0
        age = time.monotonic() - frame.timestamp if frame else None
        adb = self.last_backend == "adb"
        if age is not None and not bad and adb:
            self.adb_seconds = 0.7 * self.adb_seconds + 0.3 * age
        # ADB timestamps the start of screencap. A slow transfer can still show
        # current progress, but its coordinates are too old to act on.
        input_ready = frame is not None and not bad and (
            not adb or not hasattr(source, "last_backend") or (age is not None and age <= 1.5)
        )
        elapsed = time.perf_counter() - started
        adb_ms = min(elapsed, age) * 1000 if self.last_backend == "adb" and age is not None else 0
        measure(
            "capture",
            started,
            backend=self.last_backend,
            adb_ms=round(adb_ms, 2) if self.last_backend == "adb" else None,
            wgc_ms=round(elapsed * 1000 - adb_ms, 2) if isinstance(source, WgcSource) else None,
            reason=getattr(source, "last_capture_reason", "adb"),
            rejected=bad,
            capture_error=capture_error,
            input_ready=input_ready,
            age_ms=round(age * 1000, 2) if age is not None else None,
            native=frame is not None and frame.roster_strip is not None,
        )
        if bad or frame is None:
            return None
        self.last_timestamp = frame.timestamp
        if self.report is not None:
            self.report.observe(
                frame.image, self.last_backend, frame_index=frame.index, input_ready=input_ready,
                capture_ms=round(elapsed * 1000, 2), age_ms=round(age * 1000, 2) if age else None,
                raw_size=[source.raw_width, source.raw_height],
            )
        return CaptureObservation(frame, input_ready)
