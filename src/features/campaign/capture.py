"""Campaign-only capture policy. The accepted backend also drives drag routing."""

from __future__ import annotations

import time
from typing import Literal

import numpy as np
from gametool.core import Frame
from gametool.desktop.adapters import AdbFrameSource
from gametool.desktop.windows import WgcSource
from gametool.features.campaign.metrics import measure


class CampaignCapture:
    def __init__(self, source: WgcSource | AdbFrameSource):
        self.source = source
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

    def _reject(self, frame: Frame) -> Literal["stale", "blank"] | None:
        if not hasattr(self.source, "last_backend"):
            return None
        limit = 0.35 if self.last_backend == "wgc" else 1.5
        if (
            frame.timestamp <= self.last_timestamp
            or not 0 <= time.monotonic() - frame.timestamp <= limit
        ):
            return "stale"
        if frame.image.shape[:2] != (960, 540) or np.std(frame.image[::16, ::16]) < 3:
            return "blank"
        return None

    def latest(self) -> Frame | None:
        source = self.source
        if isinstance(source, WgcSource) and source.fallback is not None:
            # Probe every call, but spend little time waiting on a stalled stream
            # unless the measured cost of ADB is itself high.
            source.frame_wait_s = min(
                0.2, max(0.02, self.adb_seconds * (0.1 if self.misses >= 2 else 0.4))
            )
        started = time.perf_counter()
        frame = source.latest()
        bad = self._reject(frame) if frame else None
        if isinstance(source, WgcSource):
            if bad and source.last_backend == "wgc":
                frame = source._fallback_latest("wgc_stale" if bad == "stale" else "wgc_blank")
                bad = self._reject(frame) if frame else None
            self.misses = self.misses + 1 if source.last_backend == "adb" or bad else 0
        age = time.monotonic() - frame.timestamp if frame else None
        if age is not None and not bad and self.last_backend == "adb":
            self.adb_seconds = 0.7 * self.adb_seconds + 0.3 * age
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
            age_ms=round(age * 1000, 2) if age is not None else None,
            native=frame is not None and frame.roster_strip is not None,
        )
        if bad or frame is None:
            return None
        self.last_timestamp = frame.timestamp
        return frame
