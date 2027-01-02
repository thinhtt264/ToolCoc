"""Assemble both signed manifests before replacing the Firebase Hosting site."""

from collections.abc import Callable
from pathlib import Path

from gametool.updater.channels import channel_prefix, manifest_url
from gametool.updater.http import fetch_manifest
from gametool.updater.manifest import ManifestError, parse_manifest
from packaging.version import Version


def stage_manifests(
    public: Path, major: int, updated: bytes, keys: list[bytes],
    fetch: Callable[[str], bytes] = fetch_manifest,
) -> None:
    channel_prefix(major)
    other = 2 if major == 1 else 1
    documents = {major: updated, other: fetch(manifest_url(other))}
    for channel, raw in documents.items():
        manifest = parse_manifest(raw, keys, 0, "0.0.0")
        if Version(manifest.app.latest_version).major != channel:
            raise ManifestError(f"Expected a signed {channel}.x release")
    for channel, raw in documents.items():
        path = public / channel_prefix(channel) / "version.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
