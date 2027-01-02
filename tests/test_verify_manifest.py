import base64
import importlib.util
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from gametool.updater.manifest import ManifestError

spec = importlib.util.spec_from_file_location(
    "verify_manifest", Path(__file__).resolve().parents[1] / "tools" / "verify_manifest.py"
)
assert spec is not None and spec.loader is not None
verify_manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify_manifest)


def signed_manifest(key: Ed25519PrivateKey, version: str) -> bytes:
    body = {
        "schema": 1,
        "sequence": 1,
        "published_at": "2026-11-23T00:00:00Z",
        "app": {
            "latest_version": version,
            "min_supported_version": "2.0.0",
            "url": "https://example.com/GameToolUpdate.exe",
            "sha256": "a" * 64,
            "size": 10,
            "notes": [],
        },
        "assets": {
            "version": 1,
            "requires_app": version,
            "url": "https://example.com/assets.zip",
            "sha256": "b" * 64,
            "size": 10,
        },
        "kill_switch": {"disabled": False, "message": ""},
    }
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    body["signature"] = base64.b64encode(key.sign(canonical)).decode()
    return json.dumps(body).encode()


def test_verifier_selects_v2_channel(monkeypatch):
    from urllib.error import HTTPError

    key = Ed25519PrivateKey.generate()
    urls = []

    def fetch(url):
        urls.append(url)
        if len(urls) == 1:
            raise HTTPError(url, 404, "not published yet", None, None)
        return signed_manifest(key, "2.0.0")

    monkeypatch.setattr(verify_manifest, "PUBLIC_KEYS", [key.public_key().public_bytes_raw()])
    monkeypatch.setattr(verify_manifest, "fetch_manifest", fetch)
    monkeypatch.setattr(verify_manifest.time, "sleep", lambda _: None)
    verify_manifest.wait_for_published_manifest("2.0.0")
    assert urls == ["https://toolcoc.firebaseapp.com/v2/version.json"] * 2


def test_verifier_waits_for_signed_release_to_be_published(monkeypatch: pytest.MonkeyPatch) -> None:
    key = Ed25519PrivateKey.generate()
    responses = iter((signed_manifest(key, "2.0.7"), signed_manifest(key, "2.0.8")))
    sleeps: list[float] = []
    monkeypatch.setattr(verify_manifest, "PUBLIC_KEYS", [key.public_key().public_bytes_raw()])
    monkeypatch.setattr(verify_manifest, "fetch_manifest", lambda _url: next(responses))
    monkeypatch.setattr(verify_manifest.time, "sleep", sleeps.append)

    manifest = verify_manifest.wait_for_published_manifest("2.0.8")

    assert manifest.app.latest_version == "2.0.8"
    assert sleeps == [3]


def test_verifier_fails_after_stale_manifest_retry_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    key = Ed25519PrivateKey.generate()
    stale = signed_manifest(key, "2.0.7")
    fetches: list[str] = []
    sleeps: list[float] = []
    monkeypatch.setattr(verify_manifest, "PUBLIC_KEYS", [key.public_key().public_bytes_raw()])
    monkeypatch.setattr(verify_manifest, "fetch_manifest", lambda url: fetches.append(url) or stale)
    monkeypatch.setattr(verify_manifest.time, "sleep", sleeps.append)

    with pytest.raises(ManifestError, match="still at 2.0.7; expected 2.0.8"):
        verify_manifest.wait_for_published_manifest("2.0.8")

    assert len(fetches) == 30
    assert len(sleeps) == 29


def test_verifier_rejects_invalid_signature_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    key = Ed25519PrivateKey.generate()
    fetches: list[str] = []
    sleeps: list[float] = []
    monkeypatch.setattr(verify_manifest, "PUBLIC_KEYS", [key.public_key().public_bytes_raw()])
    monkeypatch.setattr(
        verify_manifest,
        "fetch_manifest",
        lambda url: fetches.append(url) or signed_manifest(Ed25519PrivateKey.generate(), "2.0.8"),
    )
    monkeypatch.setattr(verify_manifest.time, "sleep", sleeps.append)

    with pytest.raises(ManifestError, match="signature"):
        verify_manifest.wait_for_published_manifest("2.0.8")

    assert len(fetches) == 1
    assert not sleeps
