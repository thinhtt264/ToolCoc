from __future__ import annotations

import ctypes
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, cast

import numpy as np
from gametool.core import Frame, FrameSource, InputController, Point
from gametool.vision.templates import FrameNormalizer

WGC_FRAME_STALL_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class Viewport:
    hwnd: int
    title: str
    x: int
    y: int
    w: int
    h: int

    @property
    def region(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.x + self.w, self.y + self.h

    def client_point(self, point: Point) -> Point:
        return Point(round(point.x * self.w / 540), round(point.y * self.h / 960))

    def screen_point(self, point: Point) -> Point:
        client = self.client_point(point)
        return Point(self.x + client.x, self.y + client.y)


def select_viewport(candidates: list[Viewport]) -> Viewport:
    # The first candidate is the LDPlayer window, including its title bar and toolbar.
    portrait = [
        item
        for item in candidates[1:]
        if item.w >= 300 and item.h >= 500 and abs(item.w / item.h - 540 / 960) <= 0.03
    ]
    if not portrait:
        raise ValueError("No 9:16 game viewport found in emulator window")
    return max(portrait, key=lambda item: item.w * item.h)


def locate_viewport(title_regex: str = "LDPlayer", *, root_hwnd: int | None = None) -> Viewport:
    if sys.platform != "win32":
        raise RuntimeError("Window capture is available only on Windows")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.SetProcessDPIAware()
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    class _Rect(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    class _Point(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    user32.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user32.EnumChildWindows.argtypes = [wintypes.HWND, callback_type, wintypes.LPARAM]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(_Rect)]
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(_Point)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    roots: list[int] = []

    def _title(hwnd: int) -> str:
        size = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(size + 1)
        user32.GetWindowTextW(hwnd, buffer, size + 1)
        return buffer.value

    def _root(hwnd: int, _parameter: int) -> bool:
        matches = (
            hwnd == root_hwnd
            if root_hwnd is not None
            else re.search(title_regex, _title(hwnd), re.IGNORECASE)
        )
        if user32.IsWindowVisible(hwnd) and matches:
            roots.append(hwnd)
        return True

    user32.EnumWindows(callback_type(_root), 0)
    if len(roots) != 1:
        if root_hwnd is not None:
            raise ValueError(f"Expected emulator window handle {root_hwnd}, found {len(roots)}")
        raise ValueError(
            f"Expected one emulator window matching {title_regex!r}, found {len(roots)}"
        )
    candidates: list[Viewport] = []

    def _append(hwnd: int) -> None:
        rect, point = _Rect(), _Point(0, 0)
        if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
            return
        if not user32.ClientToScreen(hwnd, ctypes.byref(point)):
            return
        candidates.append(
            Viewport(
                hwnd, _title(hwnd), point.x, point.y, rect.right - rect.left, rect.bottom - rect.top
            )
        )

    _append(roots[0])

    def _child(hwnd: int, _parameter: int) -> bool:
        _append(hwnd)
        return True

    user32.EnumChildWindows(roots[0], callback_type(_child), 0)
    return select_viewport(candidates)


def _same_viewport(expected: Viewport, current: Viewport) -> bool:
    return current.hwnd == expected.hwnd and current.region == expected.region


def _same_window_client(expected: Viewport, current: Viewport) -> bool:
    return current.hwnd == expected.hwnd and current.w == expected.w and current.h == expected.h


def _verify_viewport(expected: Viewport, locator: Callable[[], Viewport]) -> None:
    current = locator()
    if not _same_viewport(expected, current):
        raise WindowGeometryError(
            "Emulator viewport changed during capture: "
            f"expected hwnd={expected.hwnd} region={expected.region}, "
            f"got hwnd={current.hwnd} region={current.region}"
        )


def _dxcam_output_for(
    viewport: Viewport, outputs: Any
) -> tuple[int, int, tuple[int, int, int, int]]:
    left, top, right, bottom = viewport.region
    for device_idx, device_outputs in enumerate(outputs):
        for output_idx, output in enumerate(device_outputs):
            output.update_desc()
            if not output.attached_to_desktop:
                continue
            bounds = output.desc.DesktopCoordinates
            if (
                bounds.left <= left < right <= bounds.right
                and bounds.top <= top < bottom <= bounds.bottom
            ):
                return (
                    device_idx,
                    output_idx,
                    (
                        left - bounds.left,
                        top - bounds.top,
                        right - bounds.left,
                        bottom - bounds.top,
                    ),
                )
    raise ValueError(
        f"LDPlayer viewport {viewport.region} must be fully inside one display; "
        "move the emulator window onto one monitor"
    )


class DxcamSource:
    def __init__(
        self,
        viewport: Viewport,
        camera: Any | None = None,
        locator: Callable[[], Viewport] | None = None,
    ):
        self.viewport = viewport
        self.last_backend = "dxcam"
        self.locator = locator
        self.capture_region = viewport.region
        if camera is None:
            if sys.platform != "win32":
                raise RuntimeError("dxcam is available only on Windows")
            import dxcam  # type: ignore[import-not-found]

            device_idx, output_idx, self.capture_region = _dxcam_output_for(
                viewport, getattr(dxcam, "__factory").outputs
            )
            camera = dxcam.create(device_idx=device_idx, output_idx=output_idx, output_color="BGR")
        self.camera = camera
        self.normalizer = FrameNormalizer()
        self.raw_width = viewport.w
        self.raw_height = viewport.h
        self.index = 0
        self.running = False
        self.streaming = hasattr(camera, "get_latest_frame")
        self.last_viewport_check_at: float | None = None

    def start(self) -> None:
        if self.streaming:
            self.camera.start(region=self.capture_region, target_fps=60)
        self.running = True

    def latest(self) -> Frame | None:
        if not self.running:
            return None
        now = time.monotonic()
        if self.locator is not None and (
            self.last_viewport_check_at is None or now - self.last_viewport_check_at >= 0.5
        ):
            _verify_viewport(self.viewport, self.locator)
            self.last_viewport_check_at = now
        image = (
            self.camera.get_latest_frame()
            if self.streaming
            else self.camera.grab(region=self.capture_region, new_frame_only=False)
        )
        if image is None:
            raise RuntimeError("dxcam could not capture the emulator window")
        self.index += 1
        return Frame(self.normalizer.normalize(np.asarray(image)), time.monotonic(), self.index)

    def stop(self) -> None:
        self.running = False
        if self.streaming:
            self.camera.stop()


@dataclass(frozen=True)
class WindowCaptureGeometry:
    hwnd: int
    frame_bounds: tuple[int, int, int, int]
    window_bounds: tuple[int, int, int, int]


def _window_capture_geometry(viewport: Viewport) -> WindowCaptureGeometry:
    if sys.platform != "win32":
        raise RuntimeError("Window capture is available only on Windows")
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    hwnd = user32.GetAncestor(viewport.hwnd, 2)
    if not hwnd:
        raise RuntimeError("Could not locate LDPlayer top-level window")
    window_rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(window_rect)):
        raise OSError(ctypes.get_last_error(), "GetWindowRect failed")
    window_bounds = (
        window_rect.left,
        window_rect.top,
        window_rect.right,
        window_rect.bottom,
    )
    frame_rect = wintypes.RECT()
    dwm = ctypes.WinDLL("dwmapi", use_last_error=True).DwmGetWindowAttribute
    dwm.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    dwm.restype = ctypes.c_long
    if dwm(hwnd, 9, ctypes.byref(frame_rect), ctypes.sizeof(frame_rect)) == 0:
        frame_bounds = (frame_rect.left, frame_rect.top, frame_rect.right, frame_rect.bottom)
    else:
        frame_bounds = window_bounds
    return WindowCaptureGeometry(int(hwnd), frame_bounds, window_bounds)


class WindowGeometryError(RuntimeError):
    """The captured frame cannot be mapped to the selected client."""


def _crop_wgc_game(
    image: np.ndarray, viewport: Viewport, geometry: WindowCaptureGeometry
) -> np.ndarray:
    if image.ndim != 3 or image.shape[2] != 4:
        raise RuntimeError("WGC expected a BGRA window frame")
    height, width = image.shape[:2]
    for left, top, right, bottom in (geometry.frame_bounds, geometry.window_bounds):
        if (width, height) != (right - left, bottom - top):
            continue
        x0, y0 = viewport.x - left, viewport.y - top
        x1, y1 = x0 + viewport.w, y0 + viewport.h
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height):
            raise WindowGeometryError("LDPlayer game viewport moved outside window capture")
        return np.ascontiguousarray(image[y0:y1, x0:x1, :3])
    raise WindowGeometryError(
        f"WGC capture size {width}x{height} does not match LDPlayer window bounds "
        f"{geometry.frame_bounds} or {geometry.window_bounds}"
    )


class WgcSource:
    def __init__(
        self,
        viewport: Viewport,
        locator: Callable[[], Viewport] | None = None,
        fallback: FrameSource | None = None,
        *,
        frame_wait_s: float | None = None,
        restart_after_s: float | None = None,
    ) -> None:
        self.viewport = viewport
        self.locator = locator
        self.fallback = fallback
        self.frame_wait_s = frame_wait_s
        self.restart_after_s = restart_after_s
        self.fallback_running = False
        self.window_valid = True
        self.last_backend: Literal["wgc", "adb"] = "wgc"
        self.last_capture_reason: (
            Literal[
                "wgc_frame",
                "wgc_timeout",
                "wgc_restart",
                "wgc_stale",
                "wgc_blank",
                "window_mismatch",
                "window_changed",
            ]
            | None
        ) = None
        self.capture_change_observer: Callable[[], None] | None = None
        self.last_input_backend: Literal["window", "adb"] = "window"
        self.normalizer = FrameNormalizer()
        self.raw_width = viewport.w
        self.raw_height = viewport.h
        self.index = 0
        self.running = False
        self.last_viewport_check_at: float | None = None
        self.last_frame_at = time.monotonic()
        self.condition = threading.Condition()
        self.pending: tuple[np.ndarray, float] | None = None
        self.frame_observer: Callable[[np.ndarray, float], None] | None = None
        self.frame_observer_error: str | None = None
        self.error: Exception | None = None
        self.closed = False
        self.capture: Any | None = None
        self.capture_control: Any | None = None

    def start(self) -> None:
        self.window_valid = (
            self.locator is None
            or self.fallback is None
            or _same_window_client(self.viewport, self.locator())
        )
        capture: Any | None = None
        startup_error: Exception | None = None
        if self.window_valid:
            try:
                from windows_capture import WindowsCapture  # type: ignore[import-not-found]

                geometry = _window_capture_geometry(self.viewport)
                capture = WindowsCapture(
                    window_hwnd=geometry.hwnd,
                    cursor_capture=False,
                )
            except Exception as error:
                if self.fallback is None:
                    raise
                startup_error = error
                self.window_valid = False
        with self.condition:
            self.pending = None
            self.error = startup_error
            self.closed = False
            self.running = True
            self.last_backend = "wgc"
            self.last_capture_reason = None
            self.last_viewport_check_at = time.monotonic() if not self.window_valid else None
            self.last_frame_at = time.monotonic()
        if capture is None:
            return

        def on_frame_arrived(frame: Any, _control: Any) -> None:
            captured_at = time.monotonic()
            try:
                image = _crop_wgc_game(frame.frame_buffer, self.viewport, geometry)
            except Exception as error:  # noqa: BLE001 - report capture failure to worker
                with self.condition:
                    self.error = error
                    self.condition.notify_all()
                return
            with self.condition:
                self.pending = image, captured_at
                self.last_frame_at = captured_at
                self.condition.notify_all()
            observer = self.frame_observer
            if observer is not None:
                try:
                    observer(image, captured_at)
                except Exception as error:  # noqa: BLE001 - logging must not stop game capture
                    self.frame_observer_error = str(error)

        def on_closed() -> None:
            with self.condition:
                self.closed = True
                self.condition.notify_all()

        capture.event(on_frame_arrived)
        capture.event(on_closed)
        try:
            self.capture = capture
            self.capture_control = capture.start_free_threaded()
        except Exception as error:
            self.capture = None
            if self.fallback is None:
                self.running = False
                raise
            self.window_valid = False
            self.error = error
            self.last_viewport_check_at = time.monotonic()

    def latest(self) -> Frame | None:
        if not self.running:
            return None
        if not self.window_valid:
            now = time.monotonic()
            if self.locator is not None and (
                self.last_viewport_check_at is None or now - self.last_viewport_check_at >= 0.5
            ):
                self.last_viewport_check_at = now
                if _same_window_client(self.viewport, self.locator()):
                    self.stop()
                    self.start()
                    self.last_viewport_check_at = now
            if not self.window_valid:
                return self._fallback_latest("window_mismatch")
        now = time.monotonic()
        if self.locator is not None and (
            self.last_viewport_check_at is None or now - self.last_viewport_check_at >= 0.5
        ):
            current = self.locator()
            if not _same_window_client(self.viewport, current):
                if self.fallback is None:
                    _verify_viewport(self.viewport, lambda: current)
                self.window_valid = False
                return self._fallback_latest("window_changed")
            self.last_viewport_check_at = now
        frame_wait_s = self.frame_wait_s
        if frame_wait_s is None:
            frame_wait_s = 0.03 if self.fallback_running else 0.15
        deadline = now + frame_wait_s
        with self.condition:
            while self.pending is None and self.error is None and not self.closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.condition.wait(remaining)
            if self.error is not None:
                if self.fallback is None:
                    if isinstance(self.error, WindowGeometryError):
                        raise self.error
                    raise RuntimeError(str(self.error)) from self.error
                self.window_valid = False
            if self.closed and self.fallback is None:
                raise RuntimeError("LDPlayer window capture closed")
            captured = self.pending
            self.pending = None
        if not self.window_valid or self.closed:
            self.window_valid = False
            return self._fallback_latest("window_changed")
        if captured is None:
            frame_age_s = time.monotonic() - self.last_frame_at
            if self.restart_after_s is not None and frame_age_s >= self.restart_after_s:
                self.last_capture_reason = "wgc_restart"
                if self.capture_change_observer is not None:
                    self.capture_change_observer()
                self.stop()
                self.start()
                self.last_capture_reason = "wgc_restart"
                return None
            if self.fallback is None and frame_age_s >= WGC_FRAME_STALL_TIMEOUT_S:
                raise RuntimeError("LDPlayer window capture stopped producing frames")
            return self._fallback_latest("wgc_timeout")
        image, timestamp = captured
        self.index += 1
        self.last_backend = "wgc"
        changed = self.last_capture_reason not in (None, "wgc_frame")
        self.last_capture_reason = "wgc_frame"
        if changed and self.capture_change_observer is not None:
            self.capture_change_observer()
        normalized, viewport = self.normalizer.normalize_with_viewport(image)
        return Frame(
            normalized, timestamp, self.index, self.normalizer.roster_strip(image, viewport)
        )

    def _fallback_latest(
        self,
        reason: Literal[
            "wgc_timeout", "wgc_stale", "wgc_blank", "window_mismatch", "window_changed"
        ],
    ) -> Frame | None:
        changed = self.last_capture_reason != reason
        self.last_capture_reason = reason
        if changed and self.capture_change_observer is not None:
            self.capture_change_observer()
        fallback = self.fallback
        if fallback is None:
            return None
        if not self.fallback_running:
            fallback.start()
            self.fallback_running = True
        frame = fallback.latest()
        if frame is None:
            return None
        self.index += 1
        self.last_backend = "adb"
        return Frame(frame.image, frame.timestamp, self.index, frame.roster_strip)

    def stop(self) -> None:
        control = self.capture_control
        self.capture_control = None
        if control is not None:
            control.stop()
            control.wait()
        if self.fallback_running:
            assert self.fallback is not None
            self.fallback.stop()
            self.fallback_running = False
        self.capture = None
        with self.condition:
            self.running = False
            self.condition.notify_all()


class WindowOrAdbInput:
    def __init__(
        self, source: WgcSource, window_input: InputController, adb_input: InputController
    ) -> None:
        self.source = source
        self.window_input = window_input
        self.adb_input = adb_input

    def _active(self) -> InputController:
        self.source.last_input_backend = "window" if self.source.window_valid else "adb"
        return self.window_input if self.source.window_valid else self.adb_input

    def tap(self, point: Point) -> None:
        self._active().tap(point)

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        self._active().swipe(start, end, duration_ms)

    def drag(
        self, start: Point, end: Point, duration_ms: int, *, hold_ms: int | None = None
    ) -> None:
        # A capture timeout can leave the HWND valid while the game is only
        # responsive through ADB. Use the backend that supplied the drag frame.
        use_window = self.source.window_valid and self.source.last_backend == "wgc"
        self.source.last_input_backend = "window" if use_window else "adb"
        drag = getattr(self.window_input if use_window else self.adb_input, "drag", None)
        if not callable(drag):
            raise TypeError("Direct drag input is unavailable")
        if use_window and hold_ms is not None:
            drag(start, end, duration_ms, hold_ms=hold_ms)
        else:
            drag(start, end, duration_ms)


def _post_message(hwnd: int, message: int, wparam: int, lparam: int) -> None:
    if sys.platform != "win32":
        raise RuntimeError("PostMessage is available only on Windows")
    from ctypes import wintypes

    function = ctypes.WinDLL("user32", use_last_error=True).PostMessageW
    function.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    function.restype = wintypes.BOOL
    if not function(hwnd, message, wparam, lparam):
        raise OSError(ctypes.get_last_error(), "PostMessageW failed")


class PostMessageInput:
    def __init__(
        self,
        viewport: Viewport,
        post: Callable[[int, int, int, int], None] = _post_message,
        delay_s: float = 0,
    ):
        self.viewport, self.post, self.delay_s = viewport, post, delay_s

    def _send(self, message: int, wparam: int, point: Point) -> None:
        client = self.viewport.client_point(point)
        self.post(self.viewport.hwnd, message, wparam, (client.y << 16) | client.x)

    def tap(self, point: Point) -> None:
        self._send(0x201, 1, point)
        if self.delay_s:
            time.sleep(self.delay_s)
        self._send(0x202, 0, point)

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        self._send(0x201, 1, start)
        for step in range(1, 11):
            point = Point(
                round(start.x + (end.x - start.x) * step / 10),
                round(start.y + (end.y - start.y) * step / 10),
            )
            self._send(0x200, 1, point)
            time.sleep(duration_ms / 10000)
        self._send(0x202, 0, end)

    def drag(
        self, start: Point, end: Point, duration_ms: int, *, hold_ms: int | None = None
    ) -> None:
        self._send(0x201, 1, start)
        roster_drag = start.y >= 595 and end.y < 595
        if roster_drag and hold_ms is not None:
            time.sleep(hold_ms / 1000)
        else:
            time.sleep(min(0.2, max(0.14, duration_ms / 4500)) if roster_drag else 0.2)
        if roster_drag:
            lift = Point(start.x, 585)
            points = [
                Point(start.x, round(start.y + (lift.y - start.y) * step / 4))
                for step in range(1, 5)
            ] + [
                Point(
                    round(lift.x + (end.x - lift.x) * step / 6),
                    round(lift.y + (end.y - lift.y) * step / 6),
                )
                for step in range(1, 7)
            ]
        else:
            points = [
                Point(
                    round(start.x + (end.x - start.x) * step / 10),
                    round(start.y + (end.y - start.y) * step / 10),
                )
                for step in range(1, 11)
            ]
        for point in points:
            self._send(0x200, 1, point)
            if duration_ms:
                time.sleep(duration_ms / 10000)
        self._send(0x202, 0, end)


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [("mouse", _MouseInput), ("keyboard", _KeyboardInput)]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("data", _InputUnion)]


class LdPlayerZoom:
    def __init__(self, hwnd: int, user32: Any | None = None):
        if user32 is None and sys.platform != "win32":
            raise RuntimeError("LDPlayer zoom is available only on Windows")
        self.user32 = user32 or cast(Any, ctypes).WinDLL("user32", use_last_error=True)
        if user32 is None:
            from ctypes import wintypes

            self.user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            self.user32.GetAncestor.restype = wintypes.HWND
            self.user32.GetForegroundWindow.restype = wintypes.HWND
            self.user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            self.user32.SetForegroundWindow.restype = wintypes.BOOL
            self.user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
            self.user32.SendInput.restype = ctypes.c_uint
        self.hwnd = self.user32.GetAncestor(hwnd, 2)
        if not self.hwnd:
            raise RuntimeError("Could not locate LDPlayer top-level window")

    def zoom_out(self) -> None:
        if self.user32.GetForegroundWindow() != self.hwnd:
            self.user32.SetForegroundWindow(self.hwnd)
        if self.user32.GetForegroundWindow() != self.hwnd:
            raise RuntimeError("Could not focus LDPlayer for zoom")
        events = (_Input * 2)(
            _Input(1, _InputUnion(keyboard=_KeyboardInput(0x74, 0, 0, 0, None))),
            _Input(1, _InputUnion(keyboard=_KeyboardInput(0x74, 0, 0x0002, 0, None))),
        )
        if self.user32.SendInput(2, events, ctypes.sizeof(_Input)) != 2:
            raise OSError(getattr(ctypes, "get_last_error", lambda: 0)(), "SendInput F5 failed")


class SendInputInput:
    def __init__(self, viewport: Viewport, user32: Any | None = None, delay_s: float = 0.02):
        if user32 is None and sys.platform != "win32":
            raise RuntimeError("SendInput is available only on Windows")
        self.viewport: Viewport = viewport
        self.user32: Any = user32 or cast(Any, ctypes).WinDLL("user32", use_last_error=True)
        if user32 is None:
            self.user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
            self.user32.SendInput.restype = ctypes.c_uint
            self.user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
            self.user32.SetCursorPos.restype = ctypes.c_bool
        self.delay_s = delay_s

    def _button(self, flags: int) -> None:
        payload = _Input(0, _InputUnion(mouse=_MouseInput(0, 0, 0, flags, 0, None)))
        if self.user32.SendInput(1, ctypes.byref(payload), ctypes.sizeof(payload)) != 1:
            raise OSError(getattr(ctypes, "get_last_error", lambda: 0)(), "SendInput failed")

    def tap(self, point: Point) -> None:
        screen = self.viewport.screen_point(point)
        if not self.user32.SetCursorPos(screen.x, screen.y):
            raise OSError(getattr(ctypes, "get_last_error", lambda: 0)(), "SetCursorPos failed")
        self._button(0x0002)
        if self.delay_s:
            time.sleep(self.delay_s)
        self._button(0x0004)

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        first = self.viewport.screen_point(start)
        if not self.user32.SetCursorPos(first.x, first.y):
            raise OSError(getattr(ctypes, "get_last_error", lambda: 0)(), "SetCursorPos failed")
        self._button(0x0002)
        for step in range(1, 11):
            point = Point(
                round(start.x + (end.x - start.x) * step / 10),
                round(start.y + (end.y - start.y) * step / 10),
            )
            screen = self.viewport.screen_point(point)
            self.user32.SetCursorPos(screen.x, screen.y)
            time.sleep(duration_ms / 10000)
        self._button(0x0004)
