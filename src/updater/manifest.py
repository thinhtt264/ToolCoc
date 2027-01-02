from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from packaging.version import InvalidVersion, Version


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class AppRelease:
    latest_version: str
    min_supported_version: str
    url: str
    sha256: str
    size: int
    notes: tuple[str, ...]


@dataclass(frozen=True)
class AssetsRelease:
    version: int
    requires_app: str
    url: str
    sha256: str
    size: int


@dataclass(frozen=True)
class Migration:
    target_version: str
    discord_url: str

    @property
    def message(self) -> str:
        return (
            "Phiên bản GameTool hiện tại không còn được hỗ trợ. "
            f"Vui lòng vào Discord để tải và cài đặt GameTool {self.target_version}."
        )


@dataclass(frozen=True)
class Manifest:
    sequence: int
    app: AppRelease
    assets: AssetsRelease
    disabled: bool
    message: str
    migration: Migration | None = None


DISCORD_INVITE_PATTERN = re.compile(r"https://discord\.gg/[A-Za-z0-9_-]{1,100}")


def _migration(value: object) -> Migration | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ManifestError("Invalid migration policy")
    target = _version(value.get("target_version"))
    invite = value.get("discord_url")
    if not isinstance(invite, str) or not DISCORD_INVITE_PATTERN.fullmatch(invite):
        raise ManifestError("Invalid Discord invite")
    return Migration(str(target), invite)


def _version(value: object) -> Version:
    if not isinstance(value, str) or not re.fullmatch(r"\d+\.\d+\.\d+", value):
        raise ManifestError("Invalid version")
    try:
        return Version(value)
    except InvalidVersion as error:
        raise ManifestError("Invalid version") from error


def _url(value: object) -> str:
    if not isinstance(value, str):
        raise ManifestError("Invalid download URL")
    parsed = urlsplit(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise ManifestError("Download URL must use HTTPS")
    return value


def _hash(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", value):
        raise ManifestError("Invalid SHA256")
    return value.lower()


def _integer(value: object, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise ManifestError("Invalid integer in manifest")
    return value


def parse_manifest(
    raw: bytes, public_keys: list[bytes], max_sequence: int, current_version: str
) -> Manifest:
    if len(raw) > 65536:
        raise ManifestError("Manifest too large")
    try:
        document = json.loads(raw)
        if not isinstance(document, dict) or not public_keys:
            raise ManifestError("No trusted manifest key")
        signature = base64.b64decode(document["signature"], validate=True)
        if len(signature) != 64:
            raise ManifestError("Invalid signature")
        payload = {key: value for key, value in document.items() if key != "signature"}
        canonical = json.dumps(
            payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
        verified = False
        for key in public_keys:
            try:
                Ed25519PublicKey.from_public_bytes(key).verify(signature, canonical)
                verified = True
                break
            except (InvalidSignature, ValueError):
                continue
        if not verified:
            raise ManifestError("Manifest signature invalid")
        if document["schema"] != 1:
            raise ManifestError("Unsupported manifest schema")
        sequence = _integer(document["sequence"], 1)
        if sequence < max_sequence:
            raise ManifestError("Manifest sequence replayed")
        app_data, assets_data, switch = document["app"], document["assets"], document["kill_switch"]
        latest = _version(app_data["latest_version"])
        minimum = _version(app_data["min_supported_version"])
        current = _version(current_version)
        if latest < current or minimum > latest:
            raise ManifestError("Manifest attempts downgrade or has invalid minimum")
        notes = app_data["notes"]
        if not isinstance(notes, list) or not all(isinstance(note, str) for note in notes):
            raise ManifestError("Invalid release notes")
        if type(switch["disabled"]) is not bool or not isinstance(switch["message"], str):
            raise ManifestError("Invalid kill switch")
        app_url = _url(app_data["url"])
        if urlsplit(app_url).path.rsplit("/", 1)[-1] != "GameToolUpdate.exe":
            raise ManifestError("App update must be GameToolUpdate.exe")
        return Manifest(
            sequence,
            AppRelease(
                str(latest),
                str(minimum),
                app_url,
                _hash(app_data["sha256"]),
                _integer(app_data["size"], 1),
                tuple(notes),
            ),
            AssetsRelease(
                _integer(assets_data["version"], 0),
                str(_version(assets_data["requires_app"])),
                _url(assets_data["url"]),
                _hash(assets_data["sha256"]),
                _integer(assets_data["size"], 1),
            ),
            switch["disabled"],
            switch["message"],
            _migration(document.get("migration")),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        if isinstance(error, ManifestError):
            raise
        raise ManifestError("Malformed manifest") from error


def verify_file(path: Path, expected_sha256: str, expected_size: int) -> None:
    if path.stat().st_size != expected_size:
        raise ManifestError("Download size mismatch")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected_sha256:
        raise ManifestError("Download SHA256 mismatch")
