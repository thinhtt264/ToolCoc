"""Toggle the signed Discord handoff without rebuilding or replacing installers."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from gametool.updater.channels import manifest_url
from gametool.updater.http import fetch_manifest
from gametool.updater.manifest import ManifestError, parse_manifest
from gametool.updater.trusted_keys import PUBLIC_KEYS
from hosting import stage_manifests
from packaging.version import Version


def change_policy(
    raw: bytes, keys: list[bytes], key: Ed25519PrivateKey, target: str | None, invite: str,
    *, major: int = 1,
) -> bytes:
    current = parse_manifest(raw, keys, 0, "0.0.0")
    latest = Version(current.app.latest_version)
    if latest.major != major or latest < Version("1.4.0") or current.disabled:
        raise ManifestError(f"Expected an active {major}.x release with migration support")
    body = json.loads(raw)
    del body["signature"]
    body["sequence"] = max(current.sequence + 1, int(time.time()))
    previous = body.pop("migration", None)
    if previous:
        body["app"]["min_supported_version"] = previous["previous_minimum"]
    if target is not None:
        if Version(target) <= latest:
            raise ManifestError("Migration target must be newer than the published Python app")
        body["migration"] = {
            "target_version": target,
            "discord_url": invite,
            "previous_minimum": body["app"]["min_supported_version"],
        }
        # Clients predating migration ignore the new field and install the bridge first.
        body["app"]["min_supported_version"] = current.app.latest_version
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    body["signature"] = base64.b64encode(key.sign(canonical)).decode()
    updated = json.dumps(body, ensure_ascii=False, indent=2).encode()
    parse_manifest(updated, keys, current.sequence + 1, current.app.latest_version)
    return updated


def main() -> None:
    mode = os.environ["MIGRATION_MODE"]
    if mode not in ("normal", "force_migration"):
        raise SystemExit("Unknown migration mode")
    major = {"1.x": 1, "2.x": 2}[os.environ["MIGRATION_CHANNEL"]]
    url = manifest_url(major)
    key = serialization.load_pem_private_key(
        base64.b64decode(os.environ.pop("R2_SIGNING_KEY_PEM_B64")),
        password=os.environ.pop("RELEASE_KEY_PASSWORD").encode(),
    )
    if not isinstance(key, Ed25519PrivateKey):
        raise SystemExit("Invalid signing key")
    updated = change_policy(
        fetch_manifest(url), PUBLIC_KEYS, key,
        os.environ["TARGET_VERSION"] if mode == "force_migration" else None,
        os.environ["DISCORD_INVITE"], major=major,
    )
    stage_manifests(Path("firebase/public"), major, updated, PUBLIC_KEYS)
    subprocess.run([
        "firebase", "deploy", "--only", "hosting", "--project", "toolcoc",
        "--config", "firebase/firebase.json",
    ], check=True)
    for _ in range(20):
        if fetch_manifest(url) == updated:
            print(f"Verified Python policy: {mode}")
            return
        time.sleep(3)
    raise SystemExit("Published manifest does not match the requested policy")


if __name__ == "__main__":
    main()
