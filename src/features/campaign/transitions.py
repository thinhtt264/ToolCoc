"""Read short-lived transitions and pair Tatari popup events across logcat windows."""

from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass

from gametool.desktop.adapters import AdbClient
from gametool.features.campaign.metrics import measure

BUILD_PATTERN = re.compile(rb"\bversionCode=(\d+)\b")
VIEW_PATTERN = re.compile(
    rb"^(\d+\.\d+)\s+(\d+)\s+\d+\s+\w\s+\[?[ip]game\]?\s*:\s*"
    rb'\[ed\.ViewManager\]\s+(push|pop) view:\s*"(?:ed\.)?(\w+)"'
)

INSTANCE_PATTERN = re.compile(rb"""instanceId["\s:=]+["']?(-?\d+)""")


@dataclass
class TransitionTap:
    attempts: int = 0
    checked_at: float | None = None

    def ready(self, now: float) -> bool:
        return self.attempts < 3 and (self.checked_at is None or now - self.checked_at >= 2)


def game_build(adb: AdbClient) -> str | None:
    try:
        data = adb._run(["shell", "dumpsys", "package", "com.farlightgames.pgame.gp.vn"], timeout=2)
        found = BUILD_PATTERN.search(data)
        return found[1].decode("ascii") if found else None
    except (AttributeError, RuntimeError, OSError, subprocess.SubprocessError):
        return None


class TransitionHints:
    def __init__(self, adb: AdbClient):
        self.adb = adb
        self.seen: tuple[bytes, float] | None = None
        self.next_poll = 0.0
        self.gift: tuple[str, bytes, bytes] | None = None
        self._gift_time = 0.0
        self._gift_events: set[tuple[bytes, bytes]] = set()
        self._clear_frame: tuple[float, int] | None = None
        self._process: tuple[str, bytes] | None = None
        self._logcat_available = False
        self._top_view: tuple[bytes, bytes] | None = None
        self._recent_views: list[dict[str, str | int]] = []

    @property
    def gift_on_top(self) -> bool:
        return (
            self._logcat_available
            and self.gift is not None
            and self._top_view == (b"PetSelectGiftMainView", self.gift[2])
        )

    def popup_diagnostics(self) -> dict[str, object]:
        top = self._top_view
        return {
            "available": self._logcat_available,
            "last_unmatched_push": (
                {"view": f"ed.{top[0].decode('ascii')}", "instanceId": int(top[1])} if top else None
            ),
            "recent_views": self._recent_views,
        }

    def observe_gift(self, present: bool, frame: tuple[float, int]) -> bool:
        """Wait for two distinct clear frames when logcat misses the matching pop."""
        if present or self.gift is None:
            self._clear_frame = None
            return present
        if self._clear_frame is None:
            self._clear_frame = frame
        if self._clear_frame == frame:
            return True
        self.gift = None
        self._clear_frame = None
        return False

    def _gift_event(
        self, timestamp: float, now: float, action: bytes, key: tuple[str, bytes, bytes]
    ) -> None:
        # logcat -t windows overlap. Replaying a push after visual dismissal must
        # not reopen it. A push and its matching pop can share one millisecond.
        if timestamp < self._gift_time or timestamp > now:
            return
        if action == b"push" and now - timestamp > 2.5:
            return
        if timestamp > self._gift_time:
            self._gift_events.clear()
            self._gift_time = timestamp
        event = (action, key[2])
        if event in self._gift_events:
            return
        self._gift_events.add(event)
        if action == b"push":
            self.gift = key
            self._clear_frame = None
        elif self.gift == key:
            self.gift = None
            self._clear_frame = None

    def parse(self, output: bytes) -> str | None:
        self._logcat_available = False
        lines = output.splitlines()
        if len(lines) < 3 or not lines[0].isdigit() or lines[0] != lines[-2]:
            self.gift = None
            return None
        pid = lines[0]
        serial = getattr(self.adb, "serial", "") or ""
        if (serial, pid) != self._process:
            self.gift = None
            self._gift_time = 0
            self._gift_events.clear()
            self._clear_frame = None
            self.seen = None
            self._recent_views = []
            self._top_view = None
            self._process = (serial, pid)
        try:
            now = float(lines[-1])
        except ValueError:
            self.gift = None
            return None
        self._logcat_available = True
        latest = None
        open_views: dict[tuple[bytes, bytes], None] = {}
        recent_views: list[dict[str, str | int]] = []
        for line in lines[1:-2]:
            match = VIEW_PATTERN.match(line)
            if not match or match[2] != pid:
                continue
            timestamp = float(match[1])
            if timestamp > now:
                continue
            action, view = match[3], match[4]
            if instance := INSTANCE_PATTERN.search(line):
                key = (view, instance[1])
                open_views.pop(key, None)
                if action == b"push":
                    open_views[key] = None
                recent_views.append(
                    {
                        "action": action.decode("ascii"),
                        "view": f"ed.{view.decode('ascii')}",
                        "instanceId": int(instance[1]),
                        "age_ms": round((now - timestamp) * 1000),
                    }
                )
                if view == b"PetSelectGiftMainView":
                    self._gift_event(timestamp, now, action, (serial, pid, instance[1]))
            if match[3] == b"push" and 0 <= now - timestamp <= 1.25:
                latest = timestamp, match[4]
        self._top_view = next(reversed(open_views), None)
        self._recent_views = recent_views[-12:]
        if latest is None or self.seen == (pid, latest[0]):
            return None
        self.seen = (pid, latest[0])
        if latest[1] in (b"CityMainView", b"WorldMapView", b"StageBattlePrepareView"):
            return latest[1].decode("ascii")
        return None

    def poll(self, *, force: bool = False) -> bool:
        if not force and time.monotonic() < self.next_poll:
            return False
        started = time.perf_counter()
        self.next_poll = time.monotonic() + 2
        try:
            data = self.adb._run(
                [
                    "shell",
                    (
                        'p=$(pidof com.farlightgames.pgame.gp.vn); echo "$p"; '
                        'test -n "$p" && logcat -b main -v epoch -d -t 2048 --pid="$p" '
                        "-s '[igame]:V' '[pgame]:V' igame:V pgame:V || exit 1; "
                        "pidof com.farlightgames.pgame.gp.vn; date +%s.%3N"
                    ),
                ],
                timeout=0.4,
            )
            hint = self.parse(data)
        except (AttributeError, RuntimeError, OSError, subprocess.SubprocessError):
            self.gift = None
            self._logcat_available = False
            self.next_poll = time.monotonic() + 30
            hint = None
        measure("transition_hint", started, view=hint)
        return hint is not None
