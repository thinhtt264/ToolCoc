"""Verify the signed release policy before starting any GameTool module."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from gametool import __version__
from gametool.desktop.session import data_root
from packaging.version import Version

from .channels import channel_root, manifest_url
from .http import fetch_manifest
from .manifest import Migration
from .service import MIGRATION_CHECK_INTERVAL_S, UpdateService
from .state import JsonStateStore
from .trusted_keys import PUBLIC_KEYS
from .windows_installer import UpdateLock, WindowsInstaller

INSTALLER_EXIT_TIMEOUT_S = 15
INSTALLER_POLL_INTERVAL_S = 0.1


class UpdateGateError(RuntimeError):
    pass


class MigrationRequired(UpdateGateError):
    def __init__(self, migration: Migration) -> None:
        self.migration = migration
        super().__init__(f"{migration.message} {migration.discord_url}")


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
        if event["event"] == "migration_required":
            raise MigrationRequired(event["migration"])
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


def cli_migration_check() -> Callable[[], str | None]:
    """Poll from long-running Windows commands without blocking frame processing."""
    due = time.monotonic() + MIGRATION_CHECK_INTERVAL_S
    reason: str | None = None

    def receive(event: dict[str, Any]) -> None:
        nonlocal reason
        if event["event"] == "migration_required":
            reason = str(MigrationRequired(event["migration"]))

    service = UpdateService(
        lambda: fetch_manifest(manifest_url(Version(__version__).major)),
        PUBLIC_KEYS, JsonStateStore(channel_root(data_root(), __version__) / "state.json"),
        __version__, receive,
    )

    def check() -> str | None:
        nonlocal due
        now = time.monotonic()
        if now >= due:
            due = now + MIGRATION_CHECK_INTERVAL_S
            threading.Thread(
                target=service.check, kwargs={"migration_only": True}, daemon=True
            ).start()
        return reason

    return check


def run_startup_gate() -> bool:
    if "--after-update" in sys.argv:
        # The installer or the updating app may still be holding the lock.
        lock = UpdateLock(data_root())
        deadline = time.monotonic() + INSTALLER_EXIT_TIMEOUT_S
        while lock.active() and time.monotonic() < deadline:
            time.sleep(INSTALLER_POLL_INTERVAL_S)
    return check_startup(
        lambda: fetch_manifest(manifest_url(Version(__version__).major)),
        PUBLIC_KEYS,
        JsonStateStore(channel_root(data_root(), __version__) / "state.json"),
        __version__,
        data_root(),
    )
