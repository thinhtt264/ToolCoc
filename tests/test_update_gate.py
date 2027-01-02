import tkinter as tk
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from gametool.ui import event_pump, updates
from gametool.ui.app import GameToolWindow
from gametool.ui.tabs import treasure_hunt
from gametool.ui.tabs.campaign import tab as campaign
from gametool.updater.startup import UpdateGateError, check_startup
from gametool.updater.state import JsonStateStore
from gametool.updater.windows_installer import UpdateLock


@pytest.fixture
def window(collect_tk_cycles, monkeypatch, tmp_path):
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", [])
    monkeypatch.setattr(updates, "data_root", lambda: tmp_path)
    monkeypatch.setattr(updates.messagebox, "showerror", lambda *a, **kw: None)
    monkeypatch.setattr(updates.messagebox, "showinfo", lambda *a, **kw: None)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    destroy = root.destroy
    try:
        yield GameToolWindow(root)
    finally:
        destroy()


def starts(window):
    return (
        window.start_button, window.fishing_start_button, window.rally_start_button,
        window.campaign_start_button, window.treasure_button,
    )


def test_migration_replaces_startup_instead_of_creating_main_window(tmp_path, monkeypatch):
    from gametool.ui import app
    from gametool.updater.manifest import Migration
    from gametool.updater.startup import MigrationRequired

    migration = Migration("2.0.0", "https://discord.gg/test")
    shown = []
    monkeypatch.setattr(app, "data_root", lambda: tmp_path)
    monkeypatch.setattr(app, "run_startup_gate", Mock(side_effect=MigrationRequired(migration)))
    monkeypatch.setattr(app, "show_migration", shown.append)
    monkeypatch.setattr(app.tk, "Tk", lambda: pytest.fail("Main GUI must stay closed"))
    app.main()
    assert shown == [migration]


def test_migration_during_session_shows_only_popup_after_close(tmp_path, monkeypatch, collect_tk_cycles):
    from gametool.ui import app
    from gametool.updater.manifest import Migration

    migration = Migration("2.0.0", "https://discord.gg/test")
    order = []
    monkeypatch.setattr(app, "data_root", lambda: tmp_path)
    monkeypatch.setattr(app, "PUBLIC_KEYS", [])
    monkeypatch.setattr(app, "run_startup_gate", lambda: True)
    monkeypatch.setattr(app, "start_usage_session", lambda *_: None)
    monkeypatch.setattr(app, "finish_usage_session", lambda: order.append("stopped"))
    monkeypatch.setattr(app, "show_migration", lambda value: order.append(value))
    original = app.GameToolWindow

    def create(root):
        root.withdraw()
        window = original(root)
        window.messages.put({"event": "migration_required", "migration": migration})
        root.after(1000, root.destroy)
        return window

    monkeypatch.setattr(app, "GameToolWindow", create)
    try:
        app.main()
    except tk.TclError as error:
        if "display" in str(error):
            pytest.skip("Tk display unavailable")
        raise
    assert order == ["stopped", migration]


def test_migration_closes_active_gui_and_stops_event_pump(window, monkeypatch):
    from gametool.updater.manifest import Migration

    migration = Migration("2.0.0", "https://discord.gg/test")
    window.worker = SimpleNamespace(is_alive=lambda: True)
    monkeypatch.setattr(window, "_stop_treasure", Mock())
    monkeypatch.setattr(window.root, "destroy", Mock())
    monkeypatch.setattr(window, "_apply_update", Mock())
    window.messages.put({"event": "migration_required", "migration": migration})
    window.messages.put({"event": "update_current"})
    window.poll()
    assert window._migration == migration
    assert window._starts_blocked()
    assert window.control.stop_event.is_set()
    window._stop_treasure.assert_called_once()
    window.root.destroy.assert_called_once()
    window._apply_update.assert_not_called()


def test_migration_popup_explains_the_required_setup_and_opens_discord(monkeypatch, collect_tk_cycles):
    from gametool.ui.migration import build_migration
    from gametool.updater.manifest import Migration

    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        opened = []
        monkeypatch.setattr("webbrowser.open_new_tab", lambda url: opened.append(url) or True)
        build_migration(root, Migration("2.0.0", "https://discord.gg/test"))
        labels = " ".join(w.cget("text") for w in root.winfo_children() if isinstance(w, tk.Label))
        assert "không còn được hỗ trợ" in labels
        assert "Vui lòng vào Discord" in labels
        assert "2.0.0" in labels
        next(w for w in root.winfo_children() if isinstance(w, tk.Canvas)).invoke()
        assert opened == ["https://discord.gg/test"]
    finally:
        root.destroy()


@pytest.mark.parametrize("module", ["artifact_adventure", "campaign", "fishing", "rally"])
def test_update_stops_before_download_and_latches_all_starts(window, monkeypatch, module):
    window.active_module = module
    window.worker = SimpleNamespace(is_alive=lambda: True)
    observed = []
    downloaded = Event()

    def download(kind, root):
        observed.append(window._active_control().stop_event.is_set())
        downloaded.set()

    monkeypatch.setattr(window.updates, "download_release", download)
    window._download_update("app")
    assert downloaded.wait(2)
    assert observed == [True]
    assert all(button.instate(["disabled"]) for button in starts(window))
    campaign.handle_event(window, {"event": "campaign_pinball", "message": "Pinball"})
    event_pump.handle_event(window, {"event": "worker_done"})
    for event in ("update_check_done", "update_current", "update_error"):
        updates.handle_event(window, {"event": event, "message": "cancelled"})
    window._refresh_start_buttons()
    assert all(button.instate(["disabled"]) for button in starts(window))
    assert window.update_button.instate(["!disabled"])


def test_stale_enabled_buttons_and_direct_calls_cannot_bypass_update(window, monkeypatch):
    window._update_blocked = True
    window.worker = SimpleNamespace(is_alive=lambda: True)
    window.start_campaign()
    assert window.campaign_stop_button.instate(["disabled"])
    window.worker = None
    monkeypatch.setattr("gametool.ui.app.sys", SimpleNamespace(platform="win32"))
    for start in (window.start, window.start_fishing, window.start_campaign, window.start_rally):
        start()
        assert window.worker is None
    window._start_checked_worker(lambda: None, "blocked", Event())
    assert window.worker is None


def test_treasure_stops_and_install_waits_for_capture_exit(window, monkeypatch, tmp_path):
    running, stopped, release = Event(), Event(), Event()

    def track(source, size, stop, emit, **kwargs):
        running.set()
        if stop.wait(3):
            stopped.set()
        release.wait(3)

    monkeypatch.setattr(treasure_hunt, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(treasure_hunt, "open_source", object)
    monkeypatch.setattr(treasure_hunt, "track", track)
    applied = []
    monkeypatch.setattr(window.updates, "apply_assets", lambda path, root: applied.append(path))
    monkeypatch.setattr(updates, "subprocess", SimpleNamespace(Popen=Mock()))
    monkeypatch.setattr(window.root, "destroy", Mock())
    archive = tmp_path / "assets.zip"
    window.treasure_button.invoke()
    try:
        assert running.wait(2)
        updates.handle_event(window, {"event": "update_downloading", "kind": "assets"})
        assert stopped.wait(1)
        assert not window._treasure_tracking()
        assert all(button.instate(["disabled"]) for button in starts(window))
        updates.handle_event(window, {"event": "update_ready", "kind": "assets", "path": archive})
        assert not applied
    finally:
        release.set()
    for _ in range(100):
        window._apply_update()
        if applied:
            break
        Event().wait(0.01)
    assert applied == [archive]
    window._refresh_start_buttons()
    assert all(button.instate(["disabled"]) for button in starts(window))
    window.treasure_button.configure(state="normal")
    window.treasure_button.invoke()
    assert not window._treasure_tracking()


@pytest.mark.parametrize("frozen", [False, True])
def test_assets_update_relaunches_without_success_dialog(window, monkeypatch, tmp_path, frozen):
    archive = tmp_path / "assets.zip"
    lock = UpdateLock(tmp_path)
    actions = []

    def apply_assets(path, root):
        assert (path, root) == (archive, tmp_path)
        actions.append("apply")

    def launch(args, *, env):
        assert lock.active()
        if frozen:
            assert args == ["GameTool.exe", "--after-update"]
            assert env["PYINSTALLER_RESET_ENVIRONMENT"] == "1"
        else:
            assert args == ["python", "-m", "gametool.gui", "--after-update"]
        actions.append("launch")

    def close():
        assert lock.active()
        actions.append("close")

    executable = "GameTool.exe" if frozen else "python"
    monkeypatch.setattr(updates, "sys", SimpleNamespace(executable=executable, frozen=frozen))
    monkeypatch.setattr(updates, "subprocess", SimpleNamespace(Popen=launch))
    monkeypatch.setattr(window.updates, "apply_assets", apply_assets)
    monkeypatch.setattr(window.root, "destroy", close)
    dialog = Mock()
    monkeypatch.setattr(updates.messagebox, "showinfo", dialog)
    window._update_lock.acquire()

    updates.handle_event(window, {"event": "update_ready", "kind": "assets", "path": archive})

    dialog.assert_not_called()
    assert actions == ["apply", "launch", "close"]
    assert window._restarting
    assert not lock.active()


def test_failed_assets_relaunch_can_retry_without_reinstalling(window, monkeypatch, tmp_path):
    lock = UpdateLock(tmp_path)
    archive = tmp_path / "assets.zip"
    apply_assets = Mock()
    launch = Mock(side_effect=[OSError("cannot relaunch"), None])
    close = Mock()
    error_dialog = Mock()
    monkeypatch.setattr(window.updates, "apply_assets", apply_assets)
    monkeypatch.setattr(updates, "subprocess", SimpleNamespace(Popen=launch))
    monkeypatch.setattr(window.root, "destroy", close)
    monkeypatch.setattr(updates.messagebox, "showerror", error_dialog)
    window._update_lock.acquire()

    updates.handle_event(window, {"event": "update_ready", "kind": "assets", "path": archive})

    error_dialog.assert_called_once()
    close.assert_not_called()
    assert not lock.active()
    assert all(button.instate(["disabled"]) for button in starts(window))
    window.update_button.invoke()

    apply_assets.assert_called_once_with(archive, tmp_path)
    assert launch.call_count == 2
    close.assert_called_once()
    assert not lock.active()


def test_installer_waits_for_worker_and_never_unlocks_before_exit(window, monkeypatch, tmp_path):
    launched = []
    monkeypatch.setattr(updates.WindowsInstaller, "apply", lambda self, path: launched.append(path))
    setup = tmp_path / "GameToolUpdate.exe"
    busy = Event()
    busy.set()
    window.worker = SimpleNamespace(is_alive=busy.is_set)
    updates.handle_event(window, {"event": "update_downloading", "kind": "app"})
    updates.handle_event(window, {"event": "update_ready", "kind": "app", "path": setup})
    assert not launched
    assert window.update_button.instate(["disabled"])
    busy.clear()
    with monkeypatch.context() as patch:
        patch.setattr(window.root, "destroy", lambda: None)
        event_pump.handle_event(window, {"event": "worker_done"})
        assert launched == [setup]
        assert window._restarting
        assert all(button.instate(["disabled"]) for button in starts(window))


def test_second_launch_blocked_before_manifest_while_update_is_running(tmp_path):
    marker = tmp_path / "updates" / "update.lock"
    marker.parent.mkdir()
    marker.touch()
    with pytest.raises(UpdateGateError, match="đang cập nhật"):
        check_startup(
            lambda: pytest.fail("blocked before network access"), [],
            JsonStateStore(tmp_path / "state.json"), "1.2.8", tmp_path,
            lambda _: pytest.fail("another installer must not start"),
        )


def test_another_window_stops_and_stays_blocked_after_install(window, tmp_path):
    marker = tmp_path / "updates" / "update.lock"
    marker.parent.mkdir(exist_ok=True)
    marker.touch()
    window.worker = SimpleNamespace(is_alive=lambda: True)
    window.poll()
    assert window.control.stop_event.is_set()
    marker.unlink()
    event_pump.handle_event(window, {"event": "worker_done"})
    window.poll()
    assert all(button.instate(["disabled"]) for button in starts(window))


def test_download_failure_releases_other_instances_but_keeps_local_start_locked(
    window, tmp_path, monkeypatch
):
    marker = tmp_path / "updates" / "update.lock"
    observed = []

    def download(kind, root):
        observed.append(marker.exists())
        raise OSError("offline")

    monkeypatch.setattr(window.updates, "download_release", download)
    for _ in range(2):
        window._download_update("app")
        event = window.messages.get(timeout=2)
        assert event["event"] == "update_error"
        assert marker.exists()
        updates.handle_event(window, event)
        assert not marker.exists()
        assert all(button.instate(["disabled"]) for button in starts(window))
    assert observed == [True, True]


def test_declining_optional_update_does_not_stop_tool(window, monkeypatch):
    window.worker = SimpleNamespace(is_alive=lambda: True)
    monkeypatch.setattr(updates.messagebox, "askyesno", lambda *args, **kwargs: False)
    manifest = SimpleNamespace(app=SimpleNamespace(notes=[], latest_version="2.0.0"))
    updates.handle_event(window, {"event": "update_available", "manifest": manifest})
    assert not window.control.stop_event.is_set()
    assert not window._starts_blocked()


def test_failed_installer_launch_can_retry_without_unlocking_start(window, monkeypatch, tmp_path):
    started = Event()
    lock = UpdateLock(tmp_path)

    def download(kind, root):
        started.set()

    def launch(self, path):
        assert lock.active()
        raise OSError("installer failed")

    monkeypatch.setattr(window.updates, "download_release", download)
    monkeypatch.setattr(updates.WindowsInstaller, "apply", launch)
    window._download_update("app")
    assert started.wait(2)
    updates.handle_event(window, {
        "event": "update_ready", "kind": "app", "path": tmp_path / "GameToolUpdate.exe",
    })
    assert not lock.active()
    assert not window._restarting
    assert window.update_button.instate(["!disabled"])
    assert all(button.instate(["disabled"]) for button in starts(window))


def test_late_worker_done_does_not_skip_wait_for_campaign_preload(window, tmp_path, monkeypatch):
    loading = Event()
    loading.set()
    window._campaign_preload = SimpleNamespace(is_alive=loading.is_set)
    applied = []
    monkeypatch.setattr(window.updates, "apply_assets", lambda path, root: applied.append(path))
    monkeypatch.setattr(updates, "subprocess", SimpleNamespace(Popen=Mock()))
    monkeypatch.setattr(window.root, "destroy", Mock())
    archive = tmp_path / "assets.zip"
    window.worker = SimpleNamespace(is_alive=lambda: True)
    updates.handle_event(window, {"event": "update_downloading", "kind": "assets"})
    updates.handle_event(window, {"event": "update_ready", "kind": "assets", "path": archive})
    event_pump.handle_event(window, {"event": "worker_done"})
    assert not applied
    loading.clear()
    window._apply_update()
    assert applied == [archive]


def test_other_process_cannot_steal_or_release_an_update_lock(tmp_path):
    first, second = UpdateLock(tmp_path), UpdateLock(tmp_path)
    first.acquire()
    try:
        with pytest.raises(OSError):
            second.acquire()
        second.release()
        assert first.active() and second.active()
    finally:
        first.release()
    assert not second.active()
