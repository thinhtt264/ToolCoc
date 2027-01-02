"""Upload immutable release objects to R2, then sign Firebase manifest."""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError

from botocore.exceptions import ClientError
from cryptography.hazmat.primitives import serialization
from gametool import __version__
from gametool.updater.http import _open_https
from packaging.version import Version
from release_r2 import r2_client


def digest(path: Path) -> tuple[str, int]:
    sha = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest(), path.stat().st_size


def package_assets(output: Path) -> None:
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as bundle:
        paths = [(Path("config/artifact_adventure.yaml"), "flow.yaml")]
        paths += [
            (path, f"templates/{path.name}")
            for suffix in ("*.png", "*.jpg")
            for path in sorted(Path("assets").glob(suffix))
        ]
        for path, name in paths:
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            bundle.writestr(info, path.read_bytes())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--private-key", type=Path, default=Path("release-secrets/release-key.pem"))
    parser.add_argument("--version", required=True)
    parser.add_argument("--assets-version", type=int, required=True)
    parser.add_argument("--sequence", type=int, required=True)
    parser.add_argument("--min-supported", required=True)
    parser.add_argument("--note", action="append", default=[])
    parser.add_argument("--deploy", action="store_true")
    args = parser.parse_args()
    if (
        args.sequence < 1
        or args.assets_version < 1
        or Version(args.min_supported) > Version(args.version)
    ):
        raise SystemExit("Invalid release versions or sequence")
    if args.version != __version__:
        raise SystemExit("--version must match gametool.__version__ embedded in the Windows build")
    if Version(args.version).major != 1:
        raise SystemExit("The Python update endpoint is reserved for 1.x installers")
    package_version = json.loads(Path("package.json").read_text())["version"]
    if args.version != package_version:
        raise SystemExit("Release version must match package.json")
    try:
        with urllib.request.urlopen(
            "https://toolcoc.firebaseapp.com/version.json", timeout=8
        ) as response:
            published = json.load(response)
    except HTTPError as error:
        if error.code != 404:
            raise
    else:
        if published.get("migration"):
            raise SystemExit("Restore normal mode before publishing another Python release")
        if args.sequence <= int(published["sequence"]):
            raise SystemExit("Release sequence must exceed published manifest")
        if Version(args.version) < Version(published["app"]["latest_version"]):
            raise SystemExit("Cannot publish an older app version")
    client = r2_client()
    app_file = Path("dist/GameToolUpdate.exe")
    if not app_file.is_file():
        raise SystemExit("Build dist/GameToolUpdate.exe first on Windows")
    output = Path("dist") / f"assets-{args.assets_version}.zip"
    package_assets(output)
    key = serialization.load_pem_private_key(
        args.private_key.read_bytes(),
        password=(
            os.environ.get("RELEASE_KEY_PASSWORD") or getpass.getpass("Private key password: ")
        ).encode(),
    )
    from gametool.updater.trusted_keys import PUBLIC_KEYS

    if key.public_key().public_bytes_raw() not in PUBLIC_KEYS:
        raise SystemExit("Private key does not match embedded public key")
    public = "https://pub-732846c85342468eb151e46b6250460e.r2.dev"
    objects = {
        f"releases/v{args.version}/GameToolUpdate.exe": app_file,
        f"releases/v{args.version}/assets-{args.assets_version}.zip": output,
    }
    for name, path in objects.items():
        checksum = digest(path)[0]
        upload_required = True
        try:
            existing = client.head_object(Bucket="toolcoc", Key=name)
        except ClientError as error:
            if error.response["Error"]["Code"] not in ("404", "NoSuchKey", "NotFound"):
                raise
        else:
            if existing.get("Metadata", {}).get("sha256") != checksum:
                raise SystemExit(f"R2 object already exists with different contents: {name}")
            upload_required = False
        if upload_required:
            client.upload_file(
                str(path), "toolcoc", name, ExtraArgs={"Metadata": {"sha256": checksum}}
            )
        url = f"{public}/{name}"
        for attempt in range(5):
            try:
                with _open_https(url, 10) as response:
                    if hashlib.sha256(response.read()).hexdigest() == digest(path)[0]:
                        break
            except OSError:
                pass
            time.sleep(2)
        else:
            raise SystemExit(f"Public R2 object unavailable or hash mismatch: {url}")
    app_hash, app_size = digest(app_file)
    assets_hash, assets_size = digest(output)
    body = {
        "schema": 1,
        "sequence": args.sequence,
        "published_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "app": {
            "latest_version": args.version,
            "min_supported_version": args.min_supported,
            "url": f"{public}/releases/v{args.version}/GameToolUpdate.exe",
            "sha256": app_hash,
            "size": app_size,
            "notes": args.note,
        },
        "assets": {
            "version": args.assets_version,
            "requires_app": args.version,
            "url": f"{public}/releases/v{args.version}/assets-{args.assets_version}.zip",
            "sha256": assets_hash,
            "size": assets_size,
        },
        "kill_switch": {"disabled": False, "message": ""},
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    body["signature"] = base64.b64encode(key.sign(canonical)).decode()
    manifest = Path("firebase/public/version.json")
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Verified R2 objects and wrote {manifest}")
    if args.deploy:
        subprocess.run(
            [
                "firebase",
                "deploy",
                "--only",
                "hosting",
                "--project",
                "toolcoc",
                "--config",
                "firebase/firebase.json",
            ],
            check=True,
        )


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    main()
