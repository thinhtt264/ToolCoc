"""Enforce capture ordering and a single input per observation."""

from collections.abc import Callable

from gametool.core import Frame, FrameSource


class FrameGuard:
    def __init__(
        self, source: FrameSource, clock: Callable[[], float], invalidate: Callable[[], None],
        *, max_age_s: float, adb_max_age_s: float, max_gap_s: float,
    ):
        self.source = source
        self.clock = clock
        self.invalidate = invalidate
        self.max_age_s = max_age_s
        self.adb_max_age_s = adb_max_age_s
        self.max_gap_s = max_gap_s
        self.last_index = -1
        self.last_capture = float("-inf")
        self.sent_at = float("-inf")
        self.backend: str | None = None

    def _recent(self, frame: Frame) -> bool:
        limit = self.adb_max_age_s if self.backend == "adb" else self.max_age_s
        return 0 <= self.clock() - frame.timestamp <= limit

    def observe(self, frame: Frame) -> bool:
        if frame.index <= self.last_index:
            return False
        self.last_index = frame.index
        backend = getattr(self.source, "last_backend", None)
        if backend != self.backend or frame.timestamp - self.last_capture > self.max_gap_s:
            self.invalidate()
        self.backend = backend
        if frame.timestamp <= max(self.sent_at, self.last_capture) or not self._recent(frame):
            self.invalidate()
            return False
        self.last_capture = frame.timestamp
        return True

    def can_send(self, frame: Frame) -> bool:
        # Recheck after recognition. In particular, a backend switch invalidates
        # coordinates even if the old screenshot still meets the age limit.
        return (
            frame.index == self.last_index and frame.timestamp == self.last_capture
            and frame.timestamp > self.sent_at and self._recent(frame)
            and self.backend == getattr(self.source, "last_backend", None)
        )

    def sent(self) -> None:
        self.sent_at = self.clock()
        self.invalidate()
