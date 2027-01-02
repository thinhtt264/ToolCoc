"""Keep deployment screenshots in memory until a failure needs investigation."""

from __future__ import annotations

import json
from collections import deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from threading import Lock

import cv2
import numpy as np

FRAME_LOG_INTERVAL_S = 0.18
FRAME_LOG_TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S_%f"


class CampaignFrameLog:
    def __init__(self) -> None:
        self.frames: deque[tuple[float, np.ndarray]] = deque()
        self._bytes = 0
        self._lock = Lock()
        self.last_capture_at: float | None = None

    def capture(
        self,
        image: np.ndarray,
        timestamp: float,
        normalize: Callable[[np.ndarray], np.ndarray] | None = None,
        *,
        force: bool = False,
    ) -> None:
        with self._lock:
            if (
                not force
                and self.last_capture_at is not None
                and timestamp - self.last_capture_at < FRAME_LOG_INTERVAL_S
            ):
                return
            frame = normalize(image) if normalize is not None else image
            if frame.nbytes > 12 * 1024 * 1024:
                return
            while len(self.frames) >= 8 or self._bytes + frame.nbytes > 12 * 1024 * 1024:
                self._bytes -= self.frames.popleft()[1].nbytes
            self.frames.append((timestamp, frame.copy()))
            self._bytes += frame.nbytes
            self.last_capture_at = timestamp

    def save(self, output: Path) -> Path | None:
        with self._lock:
            frames = tuple(self.frames)
        if not frames:
            return None
        folder = output / "deployment_frames" / datetime.now().strftime(FRAME_LOG_TIMESTAMP_FORMAT)
        folder.mkdir(parents=True)
        first = frames[0][0]
        with (folder / "timeline.jsonl").open("w", encoding="utf-8") as timeline:
            for index, (timestamp, frame) in enumerate(frames, start=1):
                filename = f"{index:04d}.jpg"
                ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
                if not ok:
                    continue
                (folder / filename).write_bytes(encoded.tobytes())
                timeline.write(
                    json.dumps({"frame": filename, "elapsed_s": round(timestamp - first, 3)}) + "\n"
                )
        return folder
