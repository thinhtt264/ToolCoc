import base64
import hashlib
import io
import json
import ssl
import threading
import urllib.error
import zipfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from gametool.updater import (
    AssetsInstaller,
    JsonStateStore,
    ManifestError,
    parse_manifest,
    verify_file,
)
from gametool.updater.http import _open_https, download
from gametool.updater.service import UpdateService
from gametool.updater.startup import UpdateGateError, check_startup


def signed_manifest(key: Ed25519PrivateKey, **changes: object) -> bytes:
    body = {
        "schema": 1,
        "sequence": 2,
        "published_at": "2026-11-16T09:00:00Z",
        "app": {
            "latest_version": "2.1.0",
            "min_supported_version": "2.0.0",
            "url": "https://example.com/GameToolUpdate.exe",
            "sha256": "a" * 64,
            "size": 10,
            "notes": [],
        },
        "assets": {
            "version": 1,
            "requires_app": "2.0.0",
            "url": "https://example.com/assets-1.zip",
            "sha256": "b" * 64,
            "size": 10,
        },
        "kill_switch": {"disabled": False, "message": ""},
    }
    body.update(changes)
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    body["signature"] = base64.b64encode(key.sign(canonical)).decode()
    return json.dumps(body).encode()


def test_signed_migration_stops_startup_and_survives_offline_until_released(tmp_path, monkeypatch):
    from gametool.updater.startup import MigrationRequired

    key = Ed25519PrivateKey.generate()
    keys = [key.public_key().public_bytes_raw()]
    store = JsonStateStore(tmp_path / "state.json")
    migration = {"target_version": "2.2.0", "discord_url": "https://discord.gg/test"}
    raw = signed_manifest(key, migration=migration)
    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _: None)

    def offline():
        raise TimeoutError

    for fetch in (lambda: raw, offline):
        with pytest.raises(MigrationRequired) as caught:
            check_startup(fetch, keys, store, "2.1.0", tmp_path)
        assert caught.value.migration.target_version == "2.2.0"
        assert "https://discord.gg/test" in str(caught.value)
    assert check_startup(lambda: signed_manifest(key, sequence=3), keys, store, "2.1.0", tmp_path)
    assert check_startup(offline, keys, store, "2.1.0", tmp_path)


def test_periodic_check_only_signals_migration_to_older_versions(tmp_path):
    key = Ed25519PrivateKey.generate()
    keys = [key.public_key().public_bytes_raw()]
    store = JsonStateStore(tmp_path / "state.json")
    events = []
    migration = {"target_version": "2.1.0", "discord_url": "https://discord.gg/test"}
    raw = signed_manifest(key, migration=migration)
    service = UpdateService(lambda: raw, keys, store, "2.1.0", events.append)
    service.check(migration_only=True)
    assert not events
    assert check_startup(lambda: raw, keys, store, "2.1.0", tmp_path)
    service = UpdateService(lambda: raw, keys, store, "2.0.0", events.append)
    service.check(migration_only=True)
    assert [event["event"] for event in events] == ["migration_required"]
    assert events[0]["migration"].discord_url == "https://discord.gg/test"


@pytest.mark.parametrize("url", ["http://discord.gg/abc", "https://discord.gg.other/abc", "https://discord.gg/"])
def test_migration_requires_a_discord_invite(url):
    key = Ed25519PrivateKey.generate()
    raw = signed_manifest(key, migration={"target_version": "3.0.0", "discord_url": url})
    with pytest.raises(ManifestError):
        parse_manifest(raw, [key.public_key().public_bytes_raw()], 0, "2.0.0")


def test_remote_toggle_preserves_release_and_restores_normal_policy(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from manage_migration import change_policy

    key = Ed25519PrivateKey.generate()
    keys = [key.public_key().public_bytes_raw()]
    current = json.loads(signed_manifest(key))
    current["app"].update(latest_version="1.4.0", min_supported_version="1.0.0")
    current["assets"]["requires_app"] = "1.4.0"
    raw = signed_manifest(key, app=current["app"], assets=current["assets"])
    enabled = change_policy(raw, keys, key, "2.0.0", "https://discord.gg/test")
    forced = parse_manifest(enabled, keys, 3, "1.4.0")
    assert forced.app.min_supported_version == "1.4.0"
    assert forced.migration.target_version == "2.0.0"
    assert forced.app.url == current["app"]["url"]
    assert json.loads(enabled)["assets"] == current["assets"]
    disabled = change_policy(enabled, keys, key, None, "")
    restored = parse_manifest(disabled, keys, forced.sequence + 1, "1.4.0")
    assert restored.migration is None
    assert json.loads(disabled)["app"] == current["app"]
    with pytest.raises(ManifestError):
        change_policy(raw, keys, key, "1.4.0", "https://discord.gg/test")
    with pytest.raises(ManifestError):
        change_policy(raw, keys, key, "2.0.0", "https://example.org/test")
    with pytest.raises(ManifestError):
        change_policy(raw.replace(b"1.4.0", b"1.3.3"), keys, key, None, "")
    current["app"]["latest_version"] = "1.3.3"
    old = signed_manifest(key, app=current["app"])
    with pytest.raises(ManifestError):
        change_policy(old, keys, key, "2.0.0", "https://discord.gg/test")


def test_cli_poll_only_checks_when_due_and_reports_migration(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from gametool.updater import startup

    key = Ed25519PrivateKey.generate()
    calls = []
    now = [0]
    monkeypatch.setattr(startup, "PUBLIC_KEYS", [key.public_key().public_bytes_raw()])
    monkeypatch.setattr(startup, "__version__", "2.1.0")
    monkeypatch.setattr(startup, "data_root", lambda: tmp_path)
    monkeypatch.setattr(startup.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(startup, "threading", SimpleNamespace(
        Thread=lambda target, kwargs, daemon: SimpleNamespace(start=lambda: target(**kwargs))
    ))

    def fetch(url):
        calls.append(url)
        return signed_manifest(
            key, migration={"target_version": "3.0.0", "discord_url": "https://discord.gg/test"}
        )

    monkeypatch.setattr(startup, "fetch_manifest", fetch)
    check = startup.cli_migration_check()
    assert check() is None
    assert not calls
    now[0] = 300
    assert "https://discord.gg/test" in check()
    assert len(calls) == 1


def test_v2_policy_can_be_changed_without_switching_the_legacy_channel(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from manage_migration import change_policy

    key = Ed25519PrivateKey.generate()
    keys = [key.public_key().public_bytes_raw()]
    raw = signed_manifest(key)
    invite = "https://discord.gg/test"
    with pytest.raises(ManifestError):
        change_policy(raw, keys, key, "3.0.0", invite)
    enabled = change_policy(raw, keys, key, "3.0.0", invite, major=2)
    assert parse_manifest(enabled, keys, 3, "2.1.0").migration.target_version == "3.0.0"
    restored = change_policy(enabled, keys, key, None, "", major=2)
    assert parse_manifest(restored, keys, 4, "2.1.0").migration is None


def test_v2_startup_ignores_legacy_migration_and_keeps_separate_signed_cache(tmp_path, monkeypatch):
    from gametool.updater import startup

    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(startup, "PUBLIC_KEYS", [key.public_key().public_bytes_raw()])
    monkeypatch.setattr(startup, "__version__", "2.0.0")
    monkeypatch.setattr(startup, "data_root", lambda: tmp_path)
    legacy = JsonStateStore(tmp_path / "state.json")
    legacy.update(max_sequence=9999, cached_manifest="legacy")
    calls = []

    def fetch(url):
        calls.append(url)
        return signed_manifest(key)

    monkeypatch.setattr(startup, "fetch_manifest", fetch)
    assert startup.run_startup_gate()
    assert calls == ["https://toolcoc.firebaseapp.com/v2/version.json"]
    assert legacy.read()["max_sequence"] == 9999
    assert JsonStateStore(tmp_path / "v2/state.json").read()["max_sequence"] == 2


@pytest.mark.parametrize("major", [1, 2])
def test_hosting_deploy_keeps_the_other_signed_channel(tmp_path, monkeypatch, major):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    from hosting import stage_manifests

    key = Ed25519PrivateKey.generate()
    keys = [key.public_key().public_bytes_raw()]
    release = json.loads(signed_manifest(key))
    release["app"].update(latest_version="1.4.0", min_supported_version="1.4.0")
    release["assets"]["requires_app"] = "1.4.0"
    legacy = signed_manifest(
        key, app=release["app"], assets=release["assets"],
        migration={"target_version": "2.0.0", "discord_url": "https://discord.gg/test"},
    )
    current = signed_manifest(key)
    manifests = {1: legacy, 2: current}
    seen = []

    def fetch(url):
        seen.append(url)
        return manifests[3 - major]

    stage_manifests(tmp_path, major, manifests[major], keys, fetch)
    assert seen == ["https://toolcoc.firebaseapp.com/" + ("v2/" if major == 1 else "") + "version.json"]
    assert (tmp_path / "version.json").read_bytes() == legacy
    assert (tmp_path / "v2/version.json").read_bytes() == current
    with pytest.raises(ManifestError):
        stage_manifests(tmp_path, major, manifests[major], keys, lambda _: manifests[major])
    with pytest.raises(ManifestError):
        stage_manifests(tmp_path, major, manifests[major], keys, lambda _: b"tampered")


def test_manifest_signature_sequence_and_version() -> None:
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes_raw()
    raw = signed_manifest(key)
    assert parse_manifest(raw, [public], 1, "2.0.0").app.latest_version == "2.1.0"
    with pytest.raises(ManifestError):
        parse_manifest(raw.replace(b"2.1.0", b"2.2.0"), [public], 1, "2.0.0")
    with pytest.raises(ManifestError):
        parse_manifest(raw, [public], 3, "2.0.0")
    with pytest.raises(ManifestError):
        parse_manifest(
            signed_manifest(
                key,
                app={
                    "latest_version": "1.0.0",
                    "min_supported_version": "1.0.0",
                    "url": "https://example.com/a",
                    "sha256": "a" * 64,
                    "size": 1,
                    "notes": [],
                },
            ),
            [public],
            1,
            "2.0.0",
        )


def test_manifest_rejects_old_standalone_executable() -> None:
    key = Ed25519PrivateKey.generate()
    old_app = {
        "latest_version": "2.4.11",
        "min_supported_version": "1.0.0",
        "url": "https://example.com/GameTool.exe",
        "sha256": "a" * 64,
        "size": 10,
        "notes": [],
    }
    with pytest.raises(ManifestError, match="GameToolUpdate.exe"):
        parse_manifest(
            signed_manifest(key, app=old_app),
            [key.public_key().public_bytes_raw()],
            0,
            "1.0.0",
        )


def test_state_and_hash(tmp_path: Path) -> None:
    store = JsonStateStore(tmp_path / "state.json")
    store.update(max_sequence=4)
    assert JsonStateStore(tmp_path / "state.json").read()["max_sequence"] == 4
    artifact = tmp_path / "artifact"
    artifact.write_bytes(b"test")
    verify_file(artifact, hashlib.sha256(b"test").hexdigest(), 4)
    with pytest.raises(ManifestError):
        verify_file(artifact, "0" * 64, 4)


def test_app_download_uses_update_installer_and_rejects_bad_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    app = {
        "latest_version": "2.1.0",
        "min_supported_version": "2.0.0",
        "url": "https://example.com/GameToolUpdate.exe",
        "sha256": hashlib.sha256(b"good").hexdigest(),
        "size": 4,
        "notes": [],
    }
    service = UpdateService(
        lambda: signed_manifest(key, app=app),
        [key.public_key().public_bytes_raw()],
        JsonStateStore(tmp_path / "state.json"),
        "2.0.0",
        lambda _event: None,
    )
    service.check()

    def bad_download(_url: str, destination: Path, *_args: object) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"evil")
        return destination

    monkeypatch.setattr("gametool.updater.service.download", bad_download)
    with pytest.raises(ManifestError, match="SHA256"):
        service.download_release("app", tmp_path)
    assert not (tmp_path / "updates" / "GameToolUpdate.exe").exists()


def test_assets_reject_zip_slip_and_keep_current(tmp_path: Path) -> None:
    archive = tmp_path / "bad.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../escape", "bad")
    installer = AssetsInstaller(tmp_path / "assets")
    with pytest.raises(ManifestError):
        installer.apply(archive, 1)
    assert not (tmp_path / "escape").exists()
    assert installer.current_version() == 0


def test_assets_can_revert_to_previous_version(tmp_path: Path) -> None:
    root = tmp_path / "assets"
    (root / "v1").mkdir(parents=True)
    (root / "v2").mkdir()
    (root / "v3.tmp").mkdir()
    (root / "current.json").write_text('{"version": 2}')
    installer = AssetsInstaller(root)
    assert installer.rollback_previous() == 1
    assert installer.current_version() == 1


def test_service_uses_signed_cached_kill_switch_offline(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    raw = signed_manifest(key, kill_switch={"disabled": True, "message": "Maintenance"})
    events: list[dict] = []
    store = JsonStateStore(tmp_path / "state.json")
    store.update(cached_manifest=base64.b64encode(raw).decode(), max_sequence=2)

    def offline() -> bytes:
        raise OSError("offline")

    service = UpdateService(
        offline, [key.public_key().public_bytes_raw()], store, "2.0.0", events.append
    )
    service.check(manual=False)
    assert events[-1] == {"event": "update_blocked", "message": "Maintenance"}


def test_service_reports_available_and_rejects_duplicate_check(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    raw = signed_manifest(key)
    events: list[dict] = []
    service = UpdateService(
        lambda: raw,
        [key.public_key().public_bytes_raw()],
        JsonStateStore(tmp_path / "state.json"),
        "2.0.0",
        events.append,
    )
    service.check(manual=True)
    assert events[-1]["event"] == "update_available"
    assert {"event": "update_allowed"} in events
    assert service.manifest is not None


def test_service_requires_native_update_below_minimum(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    app = {
        "latest_version": "2.1.0",
        "min_supported_version": "2.1.0",
        "url": "https://example.com/GameToolUpdate.exe",
        "sha256": "a" * 64,
        "size": 10,
        "notes": [],
    }
    events: list[dict] = []
    service = UpdateService(
        lambda: signed_manifest(key, app=app),
        [key.public_key().public_bytes_raw()],
        JsonStateStore(tmp_path / "state.json"),
        "2.0.0",
        events.append,
    )

    service.check()

    assert events[-1]["event"] == "update_mandatory"
    assert not any(event["event"] == "update_allowed" for event in events)


@pytest.mark.parametrize("version", ["2.0.0", "2.1.0"])
def test_startup_gate_allows_supported_version_from_signed_cache_when_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str
) -> None:
    key = Ed25519PrivateKey.generate()
    raw = signed_manifest(key)
    store = JsonStateStore(tmp_path / "state.json")
    store.update(cached_manifest=base64.b64encode(raw).decode(), max_sequence=2)
    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _seconds: None)

    def offline() -> bytes:
        raise TimeoutError("TLS handshake timed out")

    assert check_startup(
        offline,
        [key.public_key().public_bytes_raw()],
        store,
        version,
        tmp_path,
        lambda _path: pytest.fail("Supported version must not install"),
    ) is True


def test_startup_gate_still_requires_update_from_signed_cache_when_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    app = {
        "latest_version": "2.1.0",
        "min_supported_version": "2.1.0",
        "url": "https://example.com/GameToolUpdate.exe",
        "sha256": "a" * 64,
        "size": 10,
        "notes": [],
    }
    raw = signed_manifest(key, app=app)
    store = JsonStateStore(tmp_path / "state.json")
    store.update(cached_manifest=base64.b64encode(raw).decode(), max_sequence=2)
    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _seconds: None)

    def offline() -> bytes:
        raise TimeoutError("TLS handshake timed out")

    def download_unavailable(_self: UpdateService, _kind: str, _root: Path) -> Path:
        raise OSError("offline")

    monkeypatch.setattr(UpdateService, "download_release", download_unavailable)

    with pytest.raises(OSError, match="offline"):
        check_startup(
            offline,
            [key.public_key().public_bytes_raw()],
            store,
            "2.0.0",
            tmp_path,
            lambda _path: pytest.fail("Installer must not launch without download"),
        )


def test_startup_gate_rejects_invalid_signed_cache_when_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    other_key = Ed25519PrivateKey.generate()
    raw = signed_manifest(other_key)
    store = JsonStateStore(tmp_path / "state.json")
    store.update(cached_manifest=base64.b64encode(raw).decode(), max_sequence=2)
    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _seconds: None)

    def offline() -> bytes:
        raise OSError("offline")

    with pytest.raises(UpdateGateError, match="signature invalid"):
        check_startup(
            offline,
            [key.public_key().public_bytes_raw()],
            store,
            "2.1.0",
            tmp_path,
            lambda _path: pytest.fail("Installer must not launch"),
        )


def test_startup_gate_enforces_new_minimum_after_connection_recovers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    public_key = key.public_key().public_bytes_raw()
    store = JsonStateStore(tmp_path / "state.json")
    cached = signed_manifest(key)
    store.update(cached_manifest=base64.b64encode(cached).decode(), max_sequence=2)
    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _seconds: None)

    def offline() -> bytes:
        raise OSError("offline")

    assert check_startup(
        offline, [public_key], store, "2.0.0", tmp_path,
        lambda _path: pytest.fail("Supported version must not install"),
    ) is True

    app = {
        "latest_version": "2.1.0",
        "min_supported_version": "2.1.0",
        "url": "https://example.com/GameToolUpdate.exe",
        "sha256": "a" * 64,
        "size": 10,
        "notes": [],
    }
    setup = tmp_path / "GameToolUpdate.exe"
    downloads: list[tuple[str, Path]] = []
    monkeypatch.setattr(
        UpdateService,
        "download_release",
        lambda _self, kind, root: downloads.append((kind, root)) or setup,
    )
    launched: list[Path] = []

    assert check_startup(
        lambda: signed_manifest(key, sequence=3, app=app),
        [public_key], store, "2.0.0", tmp_path, launched.append,
    ) is False
    assert downloads == [("app", tmp_path)]
    assert launched == [setup]
    assert store.read()["max_sequence"] == 3


def test_startup_gate_runs_native_installer_before_allowing_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    app = {
        "latest_version": "2.1.0",
        "min_supported_version": "2.1.0",
        "url": "https://example.com/GameToolUpdate.exe",
        "sha256": "a" * 64,
        "size": 10,
        "notes": [],
    }
    setup = tmp_path / "GameToolUpdate.exe"
    setup.write_bytes(b"installer")
    downloads: list[tuple[str, Path]] = []
    monkeypatch.setattr(
        UpdateService,
        "download_release",
        lambda self, kind, root: downloads.append((kind, root)) or setup,
    )
    launched: list[Path] = []

    allowed = check_startup(
        lambda: signed_manifest(key, app=app),
        [key.public_key().public_bytes_raw()],
        JsonStateStore(tmp_path / "state.json"),
        "2.0.0",
        tmp_path,
        launched.append,
    )

    assert allowed is False
    assert downloads == [("app", tmp_path)]
    assert launched == [setup]


def test_startup_gate_rejects_unverified_version_without_launching_main_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _seconds: None)

    def offline() -> bytes:
        raise OSError("offline")

    with pytest.raises(UpdateGateError, match="xác minh"):
        check_startup(
            offline,
            [key.public_key().public_bytes_raw()],
            JsonStateStore(tmp_path / "state.json"),
            "2.0.0",
            tmp_path,
            lambda _path: pytest.fail("Installer must not launch"),
        )


def test_startup_gate_allows_supported_version(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    allowed = check_startup(
        lambda: signed_manifest(key),
        [key.public_key().public_bytes_raw()],
        JsonStateStore(tmp_path / "state.json"),
        "2.0.0",
        tmp_path,
        lambda _path: pytest.fail("Supported version must not install"),
    )
    assert allowed is True


@pytest.mark.parametrize("module_name", ["gametool.cli", "gametool.campaign_cli"])
def test_windows_module_entrypoints_stop_before_running_when_update_is_required(
    module_name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib
    import io
    from types import SimpleNamespace

    module = importlib.import_module(module_name)
    monkeypatch.setattr(module, "sys", SimpleNamespace(platform="win32", stderr=io.StringIO()), raising=False)
    monkeypatch.setattr(module, "run_startup_gate", lambda: False, raising=False)
    monkeypatch.setattr(module, "_parser", lambda: pytest.fail("Module started"), raising=False)

    assert module.main() == 0


def test_service_retries_transient_manifest_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = Ed25519PrivateKey.generate()
    events: list[dict] = []
    attempts = 0

    def fetch() -> bytes:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("temporary")
        return signed_manifest(key)

    monkeypatch.setattr("gametool.updater.service.time.sleep", lambda _seconds: None)
    service = UpdateService(
        fetch,
        [key.public_key().public_bytes_raw()],
        JsonStateStore(tmp_path / "state.json"),
        "2.0.0",
        events.append,
    )
    service.check()
    assert attempts == 2
    assert events[-1]["event"] == "update_available"


def test_download_cleans_partial_file_on_size_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "gametool.updater.http._open_https", lambda _url, _timeout: io.BytesIO(b"too large")
    )
    target = tmp_path / "artifact.exe"
    with pytest.raises(ManifestError):
        download(
            "https://example.com/file", target, 3, lambda _done, _total: None, threading.Event()
        )
    assert not target.exists()
    assert not target.with_suffix(".exe.part").exists()


def test_download_honors_cancel_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "gametool.updater.http._open_https", lambda _url, _timeout: io.BytesIO(b"file")
    )
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(ManifestError, match="cancelled"):
        download(
            "https://example.com/file",
            tmp_path / "artifact",
            4,
            lambda _done, _total: None,
            cancelled,
        )
    assert not (tmp_path / "artifact.part").exists()


def test_https_download_identifies_gametool_to_r2(monkeypatch: pytest.MonkeyPatch) -> None:
    class Response(io.BytesIO):
        url = "https://example.com/file"

    def open_request(request: object, **_kwargs: object) -> Response:
        assert request.get_header("User-agent").startswith("GameTool/")
        return Response(b"ok")

    monkeypatch.setattr("gametool.updater.http.urllib.request.urlopen", open_request)
    with _open_https("https://example.com/file", 8) as response:
        assert response.read() == b"ok"


def test_https_retries_certificate_failure_with_bundled_ca(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response(io.BytesIO):
        url = "https://example.com/file"

    contexts: list[ssl.SSLContext] = []

    def open_request(_request: object, **kwargs: object) -> Response:
        context = kwargs["context"]
        assert isinstance(context, ssl.SSLContext)
        contexts.append(context)
        if len(contexts) == 1:
            raise urllib.error.URLError(ssl.SSLCertVerificationError("certificate has expired"))
        return Response(b"ok")

    monkeypatch.setattr("gametool.updater.http.urllib.request.urlopen", open_request)
    with _open_https("https://example.com/file", 8) as response:
        assert response.read() == b"ok"
    assert len(contexts) == 2
    assert all(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname for context in contexts)
    assert contexts[0] is not contexts[1]


def test_https_reports_certificate_failure_after_ca_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def open_request(_request: object, **_kwargs: object) -> None:
        nonlocal attempts
        attempts += 1
        raise urllib.error.URLError(ssl.SSLCertVerificationError("certificate has expired"))

    monkeypatch.setattr("gametool.updater.http.urllib.request.urlopen", open_request)
    with pytest.raises(OSError, match="đồng bộ ngày, giờ và múi giờ Windows"):
        _open_https("https://example.com/file", 8)
    assert attempts == 2
