from __future__ import annotations

import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import cv2
import numpy as np
from gametool.core import Frame, Point, Rect
from gametool.vision.templates import FrameNormalizer


class AdbDeviceOffline(RuntimeError):
    def __init__(self, message: str, operation: str):
        super().__init__(message)
        self.operation = operation


class AdbClient:
    def __init__(self, executable: str | None = None, serial: str | None = None):
        bundled = Path(sys.executable).resolve().parent / "adb.exe"
        selected = executable or (str(bundled) if bundled.exists() else shutil.which("adb"))
        if selected is None:
            raise FileNotFoundError("adb was not found; set --adb or add it to PATH")
        self.executable = selected
        self.serial = serial

    def _run(self, args: Sequence[str], timeout: float = 15) -> bytes:
        command = [self.executable]
        if self.serial:
            command += ["-s", self.serial]
        result = subprocess.run(
            command + list(args),
            capture_output=True,
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            message = result.stderr.decode(errors="replace").strip() or "adb command failed"
            if message.removeprefix("adb: ").removeprefix("error: ") == "device offline":
                operation = args[2] if args[:2] == ["shell", "input"] and len(args) > 2 else args[0]
                raise AdbDeviceOffline(message, operation)
            raise RuntimeError(message)
        return result.stdout

    def device_state(self) -> str:
        return self._run(["get-state"]).decode(errors="replace").strip()

    def display_density(self) -> int:
        output = self._run(["shell", "wm", "density"]).decode(errors="replace")
        for kind in ("Override", "Physical"):
            match = re.search(rf"(?m)^{kind} density:\s*(\d+)\s*$", output)
            if match:
                return int(match.group(1))
        raise ValueError(f"Could not read Android display density: {output.strip()}")

    def screencap(self) -> bytes:
        return self._run(["exec-out", "screencap", "-p"])

    def framebuffer_size(self) -> tuple[int, int]:
        image = cv2.imdecode(np.frombuffer(self.screencap(), np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("ADB returned an invalid screenshot")
        height, width = image.shape[:2]
        return width, height

    def tap(self, x: int, y: int) -> None:
        self._run(["shell", "input", "tap", str(x), str(y)])

    def back(self) -> None:
        self._run(["shell", "input", "keyevent", "KEYCODE_BACK"])

    def replace_text(self, x: int, y: int, value: str) -> None:
        if not value or not value.isascii() or not value.isdigit() or len(value) > 32:
            raise ValueError("UID must contain 1-32 ASCII digits")
        self.tap(x, y)
        self._run(["shell", "input", "keyevent", "KEYCODE_MOVE_END", *(["KEYCODE_DEL"] * 32)])
        self._run(["shell", "input", "text", value])
        self._run(["shell", "input", "keyevent", "KEYCODE_ENTER"])

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        self._run(["shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms)])

    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> None:
        self._run(
            ["shell", "input", "touchscreen", "draganddrop", str(x1), str(y1), str(x2), str(y2), str(duration_ms)]
        )

    def zoom_out(self) -> None:
        self._run(["shell", "input", "keyevent", "KEYCODE_ZOOM_OUT"])


class AdbFrameSource:
    def __init__(self, adb: AdbClient, normalizer: FrameNormalizer | None = None):
        self.adb = adb
        self.last_backend = "adb"
        self.normalizer = normalizer or FrameNormalizer()
        self.raw_width = 0
        self.raw_height = 0
        self.viewport: Rect | None = None
        self.normalized_height = 0
        self.index = 0
        self.running = False

    def start(self) -> None:
        if self.adb.device_state() != "device":
            raise RuntimeError("ADB device is not ready")
        self.running = True

    def latest(self) -> Frame | None:
        if not self.running:
            return None
        capture_started_at = time.monotonic()
        payload = np.frombuffer(self.adb.screencap(), np.uint8)
        image = cv2.imdecode(payload, cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("ADB returned an invalid screenshot")
        raw_height, raw_width = image.shape[:2]
        if self.raw_width and (raw_width, raw_height) != (self.raw_width, self.raw_height):
            raise RuntimeError("Android framebuffer size changed during capture")
        self.raw_height, self.raw_width = raw_height, raw_width
        normalized, self.viewport = self.normalizer.normalize_with_viewport(image, self.viewport)
        self.normalized_height = normalized.shape[0]
        self.index += 1
        return Frame(
            normalized,
            capture_started_at,
            self.index,
            self.normalizer.roster_strip(image, self.viewport),
        )

    def stop(self) -> None:
        self.running = False


class AdbInput:
    def back(self) -> None:
        self.adb.back()

    def __init__(
        self, adb: AdbClient, source: AdbFrameSource, zoom_out: Callable[[], None] | None = None
    ):
        self.adb, self.source = adb, source
        self._zoom_out = zoom_out

    def _map(self, point: Point) -> Point:
        if self.source.viewport is None:
            raise RuntimeError("Capture a frame before sending input")
        viewport = self.source.viewport
        return Point(
            viewport.x + round(point.x * viewport.w / self.source.normalizer.width),
            viewport.y + round(point.y * viewport.h / self.source.normalized_height),
        )

    def tap(self, point: Point) -> None:
        mapped = self._map(point)
        self.adb.tap(mapped.x, mapped.y)

    def replace_text(self, point: Point, value: str) -> None:
        mapped = self._map(point)
        self.adb.replace_text(mapped.x, mapped.y, value)

    def zoom_out(self) -> None:
        if self._zoom_out is None:
            raise RuntimeError("LDPlayer zoom control is unavailable")
        self._zoom_out()

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        a, b = self._map(start), self._map(end)
        self.adb.swipe(a.x, a.y, b.x, b.y, duration_ms)

    def drag(self, start: Point, end: Point, duration_ms: int) -> None:
        a, b = self._map(start), self._map(end)
        self.adb.drag(a.x, a.y, b.x, b.y, duration_ms)


class FileSource:
    def __init__(self, paths: Sequence[Path], normalizer: FrameNormalizer | None = None):
        self.paths = list(paths)
        self.normalizer = normalizer or FrameNormalizer()
        self.index = 0
        self.running = False

    def start(self) -> None:
        self.running = True

    def latest(self) -> Frame | None:
        if not self.running or self.index >= len(self.paths):
            return None
        path = self.paths[self.index]
        image = cv2.imread(str(path))
        if image is None:
            raise FileNotFoundError(path)
        self.index += 1
        return Frame(self.normalizer.normalize(image), time.monotonic(), self.index)

    def stop(self) -> None:
        self.running = False
