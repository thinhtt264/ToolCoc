"""Read a bounded, filtered view hint only while waiting for a screen change."""

from __future__ import annotations

import re
import subprocess
import time

from gametool.desktop.adapters import AdbClient
from gametool.features.campaign.metrics import measure

BUILD_PATTERN = re.compile(rb"\bversionCode=(\d+)\b")
PUSH_PATTERN = re.compile(
    rb"^(\d+\.\d+)\s+(\d+)\s+\d+\s+\w\s+\[?[ip]game\]?\s*:\s*"
    rb'\[ed\.ViewManager\]\s+push view:\s*"ed\.(\w+)"'
)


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

    def parse(self, output: bytes) -> str | None:
        lines = output.splitlines()
        if len(lines) < 4 or not lines[0].isdigit() or lines[0] != lines[-2]:
            return None
        try:
            now = float(lines[-1])
        except ValueError:
            return None
        for line in reversed(lines[1:-2]):
            match = PUSH_PATTERN.match(line)
            if not match or match[2] != lines[0]:
                continue
            timestamp = float(match[1])
            if not 0 <= now - timestamp <= 1.25 or self.seen == (lines[0], timestamp):
                return None
            self.seen = (lines[0], timestamp)
            if match[3] in (b"CityMainView", b"WorldMapView", b"StageBattlePrepareView"):
                return match[3].decode("ascii")
            return None
        return None

    def poll(self) -> bool:
        if time.monotonic() < self.next_poll:
            return False
        started = time.perf_counter()
        self.next_poll = time.monotonic() + 2
        try:
            data = self.adb._run(
                [
                    "shell",
                    (
                        'p=$(pidof com.farlightgames.pgame.gp.vn); echo "$p"; '
                        'test -n "$p" && logcat -b main -v epoch -d -t 128 --pid="$p" '
                        "-s '[igame]:V' '[pgame]:V' igame:V pgame:V; "
                        "pidof com.farlightgames.pgame.gp.vn; date +%s.%3N"
                    ),
                ],
                timeout=0.4,
            )
            hint = self.parse(data)
        except (AttributeError, RuntimeError, OSError, subprocess.SubprocessError):
            self.next_poll = time.monotonic() + 30
            hint = None
        measure("transition_hint", started, view=hint)
        return hint is not None
