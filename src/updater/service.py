from __future__ import annotations

import base64
import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from packaging.version import Version

from .assets import AssetsInstaller
from .channels import channel_root
from .http import download
from .manifest import Manifest, ManifestError, parse_manifest, verify_file
from .state import JsonStateStore

logger = logging.getLogger(__name__)
MIGRATION_CHECK_INTERVAL_S = 5 * 60


class UpdateService:
    def __init__(
        self,
        fetch: Callable[[], bytes],
        keys: list[bytes],
        state: JsonStateStore,
        version: str,
        emit: Callable[[dict[str, Any]], None],
    ):
        self.fetch, self.keys, self.state, self.version, self.emit = (
            fetch,
            keys,
            state,
            version,
            emit,
        )
        self.manifest: Manifest | None = None
        self._lock = threading.Lock()
        self.cancel = threading.Event()
        self.dismissed: set[str] = set()

    def check(self, manual: bool = False, *, migration_only: bool = False) -> None:
        if not self._lock.acquire(blocking=False):
            return
        try:
            if not migration_only:
                self.manifest = None
                self.emit({"event": "update_checking", "manual": manual})
            state = self.state.read()
            try:
                try:
                    raw = self.fetch()
                except (OSError, TimeoutError):
                    time.sleep(2)
                    raw = self.fetch()
                manifest = parse_manifest(
                    raw, self.keys, int(state.get("max_sequence", 0)), self.version
                )
                self.state.update(
                    max_sequence=manifest.sequence, cached_manifest=base64.b64encode(raw).decode()
                )
            except (OSError, TimeoutError) as error:
                logger.warning("Update check unavailable: %s", error)
                cached = state.get("cached_manifest")
                if not isinstance(cached, str):
                    raise ManifestError("Không thể xác minh phiên bản. Hãy kiểm tra kết nối và thử lại.") from error
                manifest = parse_manifest(
                    base64.b64decode(cached),
                    self.keys,
                    int(state.get("max_sequence", 0)),
                    self.version,
                )
            migration = manifest.migration
            if migration and Version(self.version) < Version(migration.target_version):
                self.emit({"event": "migration_required", "migration": migration})
                return
            if migration_only:
                return
            self.manifest = manifest
            if manifest.disabled:
                self.emit({"event": "update_blocked", "message": manifest.message})
            elif Version(self.version) < Version(manifest.app.min_supported_version):
                self.emit({"event": "update_mandatory", "manifest": manifest})
            else:
                self.emit({"event": "update_allowed"})
                if Version(self.version) < Version(manifest.app.latest_version):
                    if manual or manifest.app.latest_version not in self.dismissed:
                        self.emit({"event": "update_available", "manifest": manifest})
                elif manifest.assets.version > int(state.get("assets_version", 0)) and Version(
                    self.version
                ) >= Version(manifest.assets.requires_app):
                    self.emit({"event": "assets_available", "manifest": manifest})
                elif manual:
                    self.emit({"event": "update_current", "version": self.version})
        except Exception as error:
            logger.exception("Update check failed")
            if not migration_only:
                self.emit({"event": "update_error", "message": str(error)})
        finally:
            self._lock.release()

    def download_release(self, kind: str, root: Path) -> Path:
        if self.manifest is None:
            raise ManifestError("No verified manifest")
        release = self.manifest.app if kind == "app" else self.manifest.assets
        name = "GameToolUpdate.exe" if kind == "app" else f"assets-{self.manifest.assets.version}.zip"
        self.cancel.clear()
        self.emit({"event": "update_downloading", "kind": kind})
        path = root / "updates" / name
        try:
            download(
                release.url,
                path,
                release.size,
                lambda done, total: self.emit(
                    {"event": "update_progress", "done": done, "total": total}
                ),
                self.cancel,
            )
            verify_file(path, release.sha256, release.size)
            self.emit({"event": "update_ready", "kind": kind, "path": path})
            return path
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def apply_assets(self, archive: Path, root: Path) -> None:
        if self.manifest is None or Version(self.version) < Version(
            self.manifest.assets.requires_app
        ):
            raise ManifestError("App update required before assets")
        installer = AssetsInstaller(channel_root(root, self.version) / "assets")
        previous = installer.current_version()
        try:
            installer.apply(archive, self.manifest.assets.version)
            self.state.update(assets_version=self.manifest.assets.version)
            self.emit({"event": "assets_applied", "version": self.manifest.assets.version})
        except Exception:
            installer.rollback(previous)
            raise
