from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from gametool.ui import app as gui
from gametool.ui import session


def test_gui_tracks_module_only_after_preflight(tmp_path: Path, monkeypatch: Any) -> None:
    recorded: list[tuple[str, bool] | str] = []
    window = gui.GameToolWindow.__new__(gui.GameToolWindow)
    window.active_module = "campaign"
    window.messages = queue.Queue()
    monkeypatch.setattr(gui, "data_root", lambda: tmp_path)
    monkeypatch.setattr(session, "data_root", lambda: tmp_path)
    monkeypatch.setattr(
        session,
        "track_module_started",
        lambda module, *, scheduled=False: recorded.append((module, scheduled)),
    )

    def unavailable() -> None:
        raise RuntimeError("LDPlayer unavailable")

    monkeypatch.setattr(session, "discover_ldplayer", unavailable)
    window._start_checked_worker(lambda: recorded.append("worker"), "test", threading.Event())
    window.worker.join(timeout=2)
    assert recorded == []
    assert window.messages.get_nowait()["event"] == "preflight_error"
    (archive,) = (tmp_path / "campaign/output").iterdir()
    assert archive.name == "ToolCoc-latest.zip"
    with ZipFile(archive) as log:
        assert json.loads(log.read("timeline.json"))["incident"]["event"] == "preflight_error"

    class Adb:
        def __init__(self, path: str, serial: str) -> None:
            pass

        def framebuffer_size(self) -> tuple[int, int]:
            return 1080, 1920

        def display_density(self) -> int:
            return 480

    monkeypatch.setattr(session, "discover_ldplayer", lambda: (Path("adb"), "serial", "title"))
    monkeypatch.setattr(session, "AdbClient", Adb)
    window._start_checked_worker(lambda: recorded.append("worker"), "test", threading.Event())
    window.worker.join(timeout=2)
    assert recorded == [("campaign", False), "worker"]
