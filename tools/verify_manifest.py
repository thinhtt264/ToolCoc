"""Verify Firebase manifest and both R2 release objects before rollout."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from urllib.error import HTTPError

from gametool import __version__
from gametool.updater.channels import manifest_url
from gametool.updater.http import download, fetch_manifest
from gametool.updater.manifest import Manifest, ManifestError, parse_manifest, verify_file
from gametool.updater.trusted_keys import PUBLIC_KEYS
from packaging.version import Version


def wait_for_published_manifest(expected_version: str) -> Manifest:
    expected = Version(expected_version)
    for attempt in range(30):
        try:
            raw = fetch_manifest(manifest_url(expected.major))
        except HTTPError as error:
            if error.code != 404 or attempt == 29:
                raise
            time.sleep(3)
            continue
        manifest = parse_manifest(raw, PUBLIC_KEYS, 0, "0.0.0")
        published = Version(manifest.app.latest_version)
        if published == expected:
            if Version(manifest.assets.requires_app) != expected:
                raise ManifestError("Published assets require a different app version")
            return manifest
        if published > expected:
            raise ManifestError(
                f"Published manifest is newer than this release: {published} > {expected}"
            )
        if attempt < 29:
            print(f"Waiting for Firebase manifest {expected}; currently {published}", flush=True)
            time.sleep(3)
    raise ManifestError(
        f"Published manifest still at {published}; expected {expected} after 30 checks"
    )


def main() -> None:
    import tempfile
    import threading

    manifest = wait_for_published_manifest(__version__)
    with tempfile.TemporaryDirectory() as directory:
        for release in (manifest.app, manifest.assets):
            path = Path(directory) / "download"
            download(release.url, path, release.size, lambda _done, _total: None, threading.Event())
            verify_file(path, release.sha256, release.size)
    print(f"Manifest sequence {manifest.sequence} and both R2 objects verified")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    main()
