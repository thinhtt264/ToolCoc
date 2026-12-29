import tkinter as tk
from threading import Event
from types import SimpleNamespace

import pytest
from gametool.core import Point
from gametool.features.rally.runner import RallyObservationChanged
from gametool.features.rally.windows import RallyWindowInput
from gametool.ui.app import GameToolWindow
from gametool.ui.event_pump import handle_event
from gametool.ui.tabs import rally
from gametool.ui.tabs.campaign import tab as campaign


@pytest.mark.usefixtures("collect_tk_cycles")
def test_san_vang_tab_has_visible_new_badge_and_start_stop(monkeypatch, tmp_path):
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    monkeypatch.setattr(GameToolWindow, "_show_initial_donate_popup", lambda _: None)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    try:
        window = GameToolWindow(root)
        root.update_idletasks()
        tab = next(
            tab for tab in window.notebook.tabs() if window.notebook.tab(tab, "text") == "Săn vàng"
        )
        assert window.notebook.tab(tab, "text") == "Săn vàng"
        badge, treasure_badge = (
            child for child in window.notebook.winfo_children()
            if isinstance(child, tk.Label) and child.cget("text") == "Mới"
        )
        assert badge.winfo_manager() == "place"
        assert window.notebook.index(f"@{badge.winfo_x() + badge.winfo_width() - 1},16") == 3
        assert badge.winfo_y() == 5
        assert badge.winfo_width() >= 38 and badge.winfo_height() >= 20
        assert window._new_module_badge_image.transparency_get(0, 0)
        assert window._new_module_badge_image.get(19, 10) == (207, 32, 51)
        assert treasure_badge.winfo_manager() == "place"
        assert treasure_badge.cget("image") == badge.cget("image")
        treasure_badge.event_generate("<Button-1>", x=3, y=3)
        root.update()
        assert window.notebook.tab(window.notebook.select(), "text") == "Treasure Hunt"
        assert treasure_badge.cget("background") == "#ffffff"
        assert window.notebook.cget("style") == "Module.TNotebook"
        assert all(image.transparency_get(0, 0) for image in window._module_tab_images)
        assert window.notebook.select() != tab
        badge.event_generate("<Button-1>", x=3, y=3)
        root.update()
        assert window.notebook.select() == tab
        assert badge.cget("background") == "#ffffff"
        starts = (
            window.start_button,
            window.fishing_start_button,
            window.campaign_start_button,
            window.rally_start_button,
            window.treasure_button,
        )
        stops = (
            window.stop_button,
            window.fishing_stop_button,
            window.campaign_stop_button,
            window.rally_stop_button,
        )
        assert all(button.instate(["!disabled"]) for button in starts)
        assert all(button.instate(["disabled"]) for button in stops)

        monkeypatch.setattr("gametool.ui.app.sys", SimpleNamespace(platform="win32"))
        monkeypatch.setattr(window, "_start_checked_worker", lambda *_: None)
        rally.handle_event(window, {"event": "rally_update", "message": "Đã bấm Tham gia", "joined": 2})
        window.start_rally()
        assert window.active_module == "rally"
        assert all(button.instate(["disabled"]) for button in starts)
        assert [button for button in stops if button.instate(["!disabled"])] == [
            window.rally_stop_button
        ]
        assert window.rally_count_var.get() == "Đã bấm Tham gia: 2"
        window.stop()
        assert window.rally_control.stop_event.is_set()
        assert all(button.instate(["disabled"]) for button in (*starts, *stops))
        handle_event(window, {"event": "worker_done"})
        assert all(button.instate(["!disabled"]) for button in starts)
        assert all(button.instate(["disabled"]) for button in stops)

        window.start_campaign()
        window.stop()
        campaign.handle_event(window, {"event": "campaign_manual_ready"})
        assert all(button.instate(["disabled"]) for button in (*starts, *stops))
        handle_event(window, {"event": "worker_done"})
        assert all(button.instate(["!disabled"]) for button in starts)
    finally:
        root.destroy()


def test_input_routes_by_frame_backend_and_revalidates_wgc_geometry():
    sent = []
    viewport = object()
    actual = [viewport]
    source = SimpleNamespace(last_backend="adb", window_valid=True, closed=False, viewport=viewport)
    stop = Event()
    window = SimpleNamespace(tap=lambda point: sent.append(("window", point)))
    adb = SimpleNamespace(tap=lambda point: sent.append(("adb", point)))
    controller = RallyWindowInput(source, lambda: actual[0], window, adb, stop)
    point = Point(100, 200)
    controller.tap(point)
    source.last_backend = "wgc"
    controller.tap(point)
    actual[0] = object()
    with pytest.raises(RallyObservationChanged):
        controller.tap(point)
    stop.set()
    source.last_backend = "adb"
    with pytest.raises(RallyObservationChanged):
        controller.tap(point)
    assert sent == [("adb", point), ("window", point)]


def test_profile_back_uses_bound_adb_device_and_checks_window_before_input(monkeypatch):
    from gametool.desktop.adapters import AdbClient, AdbFrameSource, AdbInput

    commands = []
    def execute(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout=b"")

    monkeypatch.setattr("gametool.desktop.adapters.subprocess.run", execute)
    adb = AdbClient("adb", "test-device")
    viewport = object()
    source = SimpleNamespace(last_backend="wgc", window_valid=True, closed=False, viewport=viewport)
    stop = Event()
    controller = RallyWindowInput(
        source, lambda: viewport, SimpleNamespace(), AdbInput(adb, AdbFrameSource(adb)), stop,
    )
    controller.back()
    assert source.last_input_backend == "adb"
    source.closed = True
    with pytest.raises(RallyObservationChanged):
        controller.back()
    stop.set()
    with pytest.raises(RallyObservationChanged):
        controller.back()
    assert commands == [["adb", "-s", "test-device", "shell", "input", "keyevent", "KEYCODE_BACK"]]
