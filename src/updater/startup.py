"""Verify the signed release policy before starting any GameTool module."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gametool import __version__
from gametool.desktop.session import data_root

from .http import fetch_manifest
from .service import UpdateService
from .state import JsonStateStore
from .trusted_keys import PUBLIC_KEYS
from .windows_installer import UpdateLock, WindowsInstaller

INSTALLER_EXIT_TIMEOUT_S = 15
INSTALLER_POLL_INTERVAL_S = 0.1


class UpdateGateError(RuntimeError):
    pass


class UpdateInProgress(UpdateGateError):
    def __init__(self) -> None:
        super().__init__("GameTool đang cập nhật. Hãy mở lại sau khi cài đặt hoàn tất.")


def check_startup(
    fetch: Callable[[], bytes],
    keys: list[bytes],
    state: JsonStateStore,
    version: str,
    update_root: Path,
    install: Callable[[Path], None] | None = None,
) -> bool:
    lock = UpdateLock(update_root)
    if lock.active():
        raise UpdateInProgress()
    events: list[dict[str, Any]] = []
    service = UpdateService(fetch, keys, state, version, events.append)
    service.check()
    for event in events:
        if event["event"] == "update_mandatory":
            lock.acquire()
            try:
                (install or WindowsInstaller(lock=lock).apply)(
                    service.download_release("app", update_root)
                )
            finally:
                lock.release()
            return False
        if event["event"] == "update_blocked":
            raise UpdateGateError(event["message"] or "GameTool tạm dừng.")
        if event["event"] == "update_error":
            raise UpdateGateError(event["message"])
        if event["event"] == "update_allowed":
            if lock.active():
                raise UpdateInProgress()
            return True
    raise UpdateGateError("Không thể xác minh phiên bản GameTool.")


def run_startup_gate() -> bool:
    if "--after-update" in sys.argv:
        # The installer or the updating app may still be holding the lock.
        lock = UpdateLock(data_root())
        deadline = time.monotonic() + INSTALLER_EXIT_TIMEOUT_S
        while lock.active() and time.monotonic() < deadline:
            time.sleep(INSTALLER_POLL_INTERVAL_S)
    return check_startup(
        lambda: fetch_manifest("https://toolcoc.firebaseapp.com/version.json"),
        PUBLIC_KEYS,
        JsonStateStore(data_root() / "state.json"),
        __version__,
        data_root(),
    )
