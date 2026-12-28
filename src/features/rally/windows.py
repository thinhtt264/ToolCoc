from threading import Event

from gametool.core import InputController, Point
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import WgcSource
from gametool.features.rally.runner import RallyInput, RallyObservationChanged


class RallyWindowInput:
    def __init__(
        self, source: WgcSource, locator: PinnedViewport, window: InputController,
        adb: RallyInput, stop: Event,
    ):
        self.source, self.locator = source, locator
        self.window, self.adb, self.stop = window, adb, stop

    def _active(self) -> InputController:
        if self.stop.is_set():
            raise RallyObservationChanged("Worker stopped")
        if self.source.last_backend == "adb":
            self.source.last_input_backend = "adb"
            return self.adb
        if not self.source.window_valid or self.source.closed or self.locator() != self.source.viewport:
            raise RallyObservationChanged("Emulator viewport changed")
        self.source.last_input_backend = "window"
        return self.window

    def tap(self, point: Point) -> None:
        self._active().tap(point)

    def back(self) -> None:
        self._active()
        self.source.last_input_backend = "adb"
        self.adb.back()

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        self._active().swipe(start, end, duration_ms)
