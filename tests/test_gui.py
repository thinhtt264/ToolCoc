import gc
import json
import tkinter as tk
from pathlib import Path
from queue import Queue
from threading import Event
from tkinter import ttk
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point
from gametool.desktop.session import DesktopControl, DesktopSettings, load_settings
from gametool.ui.app import GameToolWindow


@pytest.mark.usefixtures("collect_tk_cycles")
def test_main_window_links_and_donate_popup(monkeypatch, tmp_path):
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    opened = []

    def open_tab(url):
        opened.append(url)
        return True

    monkeypatch.setattr("webbrowser.open_new_tab", open_tab)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    try:
        window = GameToolWindow(root)
        root.geometry("800x580")
        root.update_idletasks()
        assert window.free_badge.itemcget("label", "text") == "Tool miễn phí"
        assert window.free_badge.winfo_ismapped()
        assert not any(
            isinstance(child, ttk.Combobox) for child in window.facebook_button.master.winfo_children()
        )
        button = window.telegram_button
        assert button.itemcget("label", "text") == "Lấy tool trên Telegram"
        assert button.winfo_ismapped()
        button.event_generate("<Enter>")
        button.event_generate("<Leave>")
        assert button.find_withtag("plane")
        assert opened == []
        button.event_generate("<Button-1>", x=18, y=18)
        window.free_badge.invoke()
        assert opened == ["https://t.me/+Lfbhv2yexBJmNjY9"] * 2
        facebook = window.facebook_button
        assert facebook.winfo_ismapped()
        assert facebook.itemcget("label", "text") == "Hỗ trợ qua Facebook"
        assert any(
            child.winfo_ismapped() and child.cget("text") == "© thinhpro264"
            for child in facebook.master.winfo_children()
            if isinstance(child, ttk.Label)
        )
        facebook.event_generate("<Button-1>", x=20, y=14)
        assert opened[-1] == "https://www.facebook.com/thinhpro264"

        window._show_initial_donate_popup()
        panel = window._donate_popup.winfo_children()[0]
        labels = [w.cget("text") for w in panel.winfo_children() if isinstance(w, tk.Label)]
        assert "GameTool hoàn toàn MIỄN PHÍ" in labels
        assert any("trà sữa" in text for text in labels)
    finally:
        root.destroy()


def test_main_does_not_create_game_window_before_forced_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gametool.ui.app import main

    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.run_startup_gate", lambda: False, raising=False)
    monkeypatch.setattr("gametool.ui.app.tk.Tk", lambda: pytest.fail("Main GUI must stay closed"))

    main()


def test_main_stays_closed_when_startup_check_fails_and_user_cancels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from gametool.ui.app import main

    def fail_check() -> bool:
        raise OSError("offline")

    prompts: list[str] = []
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.run_startup_gate", fail_check)
    monkeypatch.setattr("gametool.ui.app.tk.Tk", lambda: pytest.fail("Main GUI must stay closed"))
    monkeypatch.setattr(
        "gametool.ui.app.messagebox.askretrycancel",
        lambda _title, message: prompts.append(message) or False,
    )

    main()

    assert prompts and "offline" in prompts[0]


def test_campaign_home_log_identifies_formation_screen():
    window = object.__new__(GameToolWindow)
    window.messages = Queue()
    window.messages.put({"event": "campaign_home", "score": 0.843})
    status = SimpleNamespace(set=lambda value: setattr(status, "value", value))
    window.campaign_status_var = status
    logs = []
    window.append_log = lambda title, detail, module=None: logs.append((title, detail, module))
    window._apply_update = lambda: None
    window.root = SimpleNamespace(after=lambda *args: None)

    window.poll()

    assert status.value == "Đã nhận diện màn xếp đội hình Chiến dịch"
    assert logs == [("Màn xếp đội hình", "Đã nhận diện · độ tin cậy 0.843", "campaign")]


@pytest.mark.parametrize(
    ("size", "density"),
    [
        ((810, 1440), 360), ((1080, 2400), 480),
        ((1080, 1920), 320), ((900, 1600), 320), ((720, 1280), 240), ((540, 960), 480),
        ((1920, 1080), 480), ((1600, 900), 400), ((1280, 720), 320), ((960, 540), 240),
    ],
)
def test_gui_preflight_blocks_invalid_ldplayer_without_engine_or_tracking(
    monkeypatch, size, density
):
    from gametool.ui.event_pump import handle_event

    class Thread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    class Adb:
        def __init__(self, _path, _serial):
            pass

        def framebuffer_size(self):
            return size

        def display_density(self):
            return density

    monkeypatch.setattr("gametool.ui.session.discover_ldplayer", lambda: (Path("adb"), "one", "LDPlayer"))
    monkeypatch.setattr("gametool.ui.session.AdbClient", Adb)
    monkeypatch.setattr("gametool.ui.session.threading.Thread", Thread)
    monkeypatch.setattr(
        "gametool.ui.session.track_module_started", lambda *args, **kwargs: pytest.fail("tracked")
    )
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    ran = []

    window._start_checked_worker(lambda: ran.append(True), "worker", Event())

    assert ran == []
    events = list(window.messages.queue)
    assert [event["event"] for event in events] == ["preflight_error", "worker_done"]
    alerts = []
    monkeypatch.setattr(
        "tkinter.messagebox.showerror",
        lambda title, text, parent: alerts.append((title, text, parent)),
    )
    window.root = object()
    window.status_var = SimpleNamespace(set=lambda value: None)
    window.append_log = lambda *args: None
    handle_event(window, events[0])
    assert len(alerts) == 1
    title, message, parent = alerts[0]
    assert "LDPlayer" in title and parent is window.root
    assert f"{size[0]}×{size[1]} · {density} DPI" in message
    assert "màn hình dọc" in message
    assert [line for line in message.splitlines() if line.startswith("•")] == [
        "• 1080×1920 · 480 DPI",
        "• 900×1600 · 400 DPI",
        "• 720×1280 · 320 DPI",
        "• 540×960 · 240 DPI",
    ]


@pytest.mark.parametrize(
    ("size", "density"),
    [((1080, 1920), 480), ((900, 1600), 400), ((720, 1280), 320), ((540, 960), 240)],
)
def test_gui_preflight_starts_engine_only_after_valid_display_and_respects_stop(
    monkeypatch, size, density
):
    class Thread:
        def __init__(self, *, target, **_kwargs):
            self.target = target

        def start(self):
            self.target()

    class Adb:
        def __init__(self, _path, _serial):
            pass

        def framebuffer_size(self):
            return size

        def display_density(self):
            return density

    monkeypatch.setattr("gametool.ui.session.discover_ldplayer", lambda: (Path("adb"), "one", "LDPlayer"))
    monkeypatch.setattr("gametool.ui.session.AdbClient", Adb)
    monkeypatch.setattr("gametool.ui.session.threading.Thread", Thread)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    ran = []

    window._start_checked_worker(lambda: ran.append(True), "worker", Event())
    assert ran == [True]
    assert window.messages.empty()

    stopped = Event()
    stopped.set()
    window._start_checked_worker(lambda: ran.append(True), "worker", stopped)
    assert ran == [True]
    assert [event["event"] for event in window.messages.queue] == ["stopped", "worker_done"]


def test_ready_status_uses_actual_display_density():
    from gametool.ui.event_pump import handle_event

    window = object.__new__(GameToolWindow)
    status = []
    logs = []
    window.status_var = SimpleNamespace(set=status.append)
    window.append_log = lambda title, detail: logs.append(detail)
    handle_event(window, {"event": "ready", "resolution": "720x1280", "density": 320,
                          "timeout_ms": 5000})
    assert "720 × 1280 · 320 DPI" in status[0]
    assert "720 × 1280 · 320 DPI" in logs[0]


def test_campaign_source_link_opens_formation_url_and_clears_when_missing(monkeypatch):
    import webbrowser

    window = object.__new__(GameToolWindow)
    window.messages = Queue()
    source = SimpleNamespace(set=lambda value: setattr(source, "value", value))
    window.campaign_source_var = source
    window.campaign_status_var = SimpleNamespace(set=lambda value: None)
    window.campaign_stage_var = SimpleNamespace(set=lambda value: None)
    window._render_campaign_board = lambda: None
    window.append_log = lambda *args, **kwargs: None
    window._apply_update = lambda: None
    window.root = SimpleNamespace(after=lambda *args: None)
    opened = []
    monkeypatch.setattr(webbrowser, "open_new_tab", opened.append)
    url = "https://critterformations.com/chapter/41/#stage-41-11"

    window.messages.put({
        "event": "campaign_formation", "chapter": 41, "stage": 14,
        "level": "Lv.845", "source_url": url, "errors": [],
    })
    window.poll()
    window._open_campaign_source()

    assert source.value == f"Nguồn: {url}"
    assert opened == [url]

    window.messages.put({
        "event": "campaign_formation_missing", "chapter": 41, "stage": 15,
        "errors": [], "diagnosis": "diagnosis.json",
    })
    window.poll()
    window._open_campaign_source()

    assert source.value == ""
    assert opened == [url]


def test_fishing_capture_diagnostic_stays_out_of_module_log():
    window = object.__new__(GameToolWindow)
    window.messages = Queue()
    window.messages.put(
        {
            "event": "capture_diagnostic",
            "kind": "backend_changed",
            "previous": "wgc",
            "backend": "adb",
            "reason": "wgc_timeout",
            "frame_index": 12,
            "capture_ms": 3400.0,
        }
    )
    window.messages.put(
        {
            "event": "capture_diagnostic",
            "kind": "post_click_stale",
            "backend": "adb",
            "frame_index": 13,
            "post_click_ms": 0.0,
            "age_ms": 547.0,
        }
    )
    logs = []
    window.append_log = lambda title, detail, module=None: logs.append((title, detail, module))
    window._apply_update = lambda: None
    window.root = SimpleNamespace(after=lambda *args: None)

    window.poll()

    assert logs == []


def test_clear_logs_button_clears_visible_rows_and_saved_capture(tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    (output / "events.jsonl").write_text("event", encoding="utf-8")
    (output / "paused.png").write_bytes(b"image")
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)

    class Log:
        def __init__(self):
            self.rows = ["old"]

        def get_children(self):
            return self.rows[:]

        def delete(self, row):
            self.rows.remove(row)

    class Status:
        value = ""

        def set(self, value):
            self.value = value

    window = GameToolWindow.__new__(GameToolWindow)
    window.worker = None
    window.log = Log()
    window.status_var = Status()

    window.clear_logs()

    assert window.log.rows == []
    assert not output.exists()
    assert window.status_var.value == "Đã xóa log và ảnh chụp"


@pytest.mark.parametrize(
    ("worker", "directory"),
    [
        ("run_worker", "output"),
        ("run_fishing_worker", "fishing/output"),
        ("run_campaign_worker", "campaign/output"),
    ],
)
def test_module_worker_error_is_saved_separately(
    tmp_path: Path, monkeypatch, worker: str, directory: str
):
    owner = {
        "run_worker": "gametool.features.artifact_adventure.session",
        "run_fishing_worker": "gametool.features.fishing.session",
        "run_campaign_worker": "gametool.features.campaign.runner",
    }[worker]
    monkeypatch.setattr(f"{owner}.data_root", lambda: tmp_path)

    def fail_discovery():
        raise RuntimeError("LDPlayer discovery failed")

    monkeypatch.setattr(f"{owner}.discover_ldplayer", fail_discovery)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()

    window.control = DesktopControl()
    window.fishing_control = DesktopControl()
    window.campaign_control = DesktopControl()
    window.assets_installer = SimpleNamespace()
    window.update_state = SimpleNamespace()
    if worker == "run_campaign_worker":
        window.campaign_control.stop_event.set()

    getattr(window, worker)()

    output = tmp_path / directory
    errors = [json.loads(line) for line in (output / "errors.jsonl").read_text().splitlines()]
    assert len(errors) == 1
    assert errors[0]["event"] == "error"
    assert errors[0]["reason"] == "LDPlayer discovery failed"
    assert "RuntimeError: LDPlayer discovery failed" in errors[0]["traceback"]
    assert not (output / "events.jsonl").exists()


def test_campaign_worker_opens_campaign_from_game_home(tmp_path, monkeypatch):
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/game_home_avd.png"))
    assert image is not None
    frame = Frame(image, 0.0, 1)
    runtime = CampaignRuntime(root / "assets")
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    taps = []

    class Source:
        raw_width = 1080
        raw_height = 1920
        captures = 0

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            self.captures += 1
            if self.captures >= 2 and not taps:
                window.campaign_control.stop_event.set()
            return frame

        def stop(self):
            pass

    class Input:
        def __init__(self, adb, source):
            pass

        def tap(self, point):
            taps.append(point)
            window.campaign_control.stop_event.set()

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    monkeypatch.setattr("gametool.features.campaign.runner.sys.platform", "darwin")
    monkeypatch.setattr("gametool.features.campaign.runner.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.features.campaign.runner.discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer"))
    monkeypatch.setattr("gametool.features.campaign.runner.AdbClient", Adb)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbFrameSource", Source)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbInput", Input)
    monkeypatch.setattr("gametool.features.campaign.runner.CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))

    window.run_campaign_worker()

    assert len(taps) == 1
    assert 30 <= taps[0].x <= 90
    assert any(event["event"] == "campaign_game_home_entry" for event in window.messages.queue)


def test_campaign_worker_clicks_chapter_map_battle_button(tmp_path, monkeypatch):
    from gametool.features.campaign.vision import CampaignUnlockDetector

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_unlock_map.png"))
    assert image is not None
    frame = Frame(image, 0.0, 1)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    taps = []

    class Source:
        raw_width = 1080
        raw_height = 1920
        captures = 0

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            self.captures += 1
            if self.captures >= 3:
                window.campaign_control.stop_event.set()
            return frame

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def tap(point):
        taps.append(point)
        window.campaign_control.stop_event.set()

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr("gametool.features.campaign.runner.sys.platform", "darwin")
    monkeypatch.setattr("gametool.features.campaign.runner.data_root", lambda: tmp_path)
    monkeypatch.setattr(
        "gametool.features.campaign.runner.discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer")
    )
    monkeypatch.setattr("gametool.features.campaign.runner.AdbClient", Adb)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbFrameSource", Source)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(
        "gametool.features.campaign.runner.CampaignRuntimeCache",
        lambda assets: SimpleNamespace(get=lambda: runtime),
    )

    window.run_campaign_worker()

    assert len(taps) == 1
    assert 200 < taps[0].x < 340
    assert 810 < taps[0].y < 880
    assert any(
        event["event"] == "campaign_chapter_battle_entry" for event in window.messages.queue
    )


@pytest.mark.parametrize(
    "fixture,event_name,expected_x,expected_y,bar_visible,hide_banner",
    [
        ("campaign_unlock.png", "campaign_unlock_tap", 421, 567, False, False),
        ("campaign_unlock.png", "campaign_unlock_tap", 421, 567, True, False),
        ("campaign_unlock_badge_340.png", "campaign_unlock_tap", 415, 568, False, False),
        ("campaign_unlock_reward_timeline.png", "campaign_unlock_tap", 202, 538, False, False),
        ("campaign_unlock_reward_timeline.png", "campaign_unlock_tap", 202, 538, True, False),
        ("campaign_unlock_reward_timeline.png", "campaign_reward_close", 270, 919, False, True),
    ],
)
def test_campaign_worker_advances_reward_popups(
    tmp_path, monkeypatch, fixture, event_name, expected_x, expected_y, bar_visible, hide_banner
):
    from gametool.features.campaign.vision import CampaignUnlockDetector

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures" / fixture))
    assert image is not None
    if hide_banner:
        image[510:570, 105:300] = 0
    frame = Frame(image, 0.0, 1)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    taps = []

    class Source:
        raw_width = 1080
        raw_height = 1920
        captures = 0

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            self.captures += 1
            if self.captures >= 3:
                window.campaign_control.stop_event.set()
            return frame

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def tap(point):
        taps.append(point)
        window.campaign_control.stop_event.set()

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: bar_visible,
            deployment_ready=lambda image: bar_visible,
            detect=lambda image: None,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr("gametool.features.campaign.runner.sys.platform", "darwin")
    monkeypatch.setattr("gametool.features.campaign.runner.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbClient", Adb)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbFrameSource", Source)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(
        "gametool.features.campaign.runner.CampaignRuntimeCache",
        lambda assets: SimpleNamespace(get=lambda: runtime),
    )

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    if event_name is None:
        assert taps == []
        assert not any(event["event"] == "campaign_reward_close" for event in window.messages.queue)
    else:
        assert len(taps) == 1
        assert abs(taps[0].x - expected_x) <= 5
        assert abs(taps[0].y - expected_y) <= 5
        assert any(event["event"] == event_name for event in window.messages.queue)


def test_campaign_worker_confirms_reward_before_dismissing_and_closing(tmp_path, monkeypatch):
    from gametool.features.campaign.vision import CampaignUnlockDetector

    root = Path(__file__).resolve().parents[1]
    fixture_names = (
        "campaign_unlock.png",
        "campaign_unlock_reward_timeline.png",
        "campaign_unlock.png",
        "campaign_unlock_reward_received_331.png",
        "campaign_unlock_reward_received_331.png",
        "campaign_unlock_reward_timeline.png",
        "campaign_unlock_reward_received_331.png",
        "campaign_unlock_reward_timeline.png",
    )
    images = [cv2.imread(str(root / "tests/fixtures" / name)) for name in fixture_names]
    assert all(image is not None for image in images)
    images[-1][510:570, 105:300] = 0
    frames = [Frame(image, float(index), index) for index, image in enumerate(images)]
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    taps = []

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            self.index = 0

        def start(self):
            pass

        def latest(self):
            frame = frames[min(self.index, len(frames) - 1)]
            self.index += 1
            if self.index > len(frames) + 1:
                window.campaign_control.stop_event.set()
            return frame

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def tap(point):
        taps.append(point)
        if len(taps) == 5:
            window.campaign_control.stop_event.set()

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr("gametool.features.campaign.runner.sys.platform", "darwin")
    monkeypatch.setattr("gametool.features.campaign.runner.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbClient", Adb)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbFrameSource", Source)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(
        "gametool.features.campaign.runner.CampaignRuntimeCache",
        lambda assets: SimpleNamespace(get=lambda: runtime),
    )

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    assert len(taps) == 5
    assert abs(taps[0].x - 421) <= 5 and abs(taps[0].y - 567) <= 5
    assert taps[1] == Point(450, 690)
    assert abs(taps[2].x - 202) <= 5 and abs(taps[2].y - 538) <= 5
    assert taps[3] == Point(450, 690)
    assert abs(taps[4].x - 270) <= 5 and abs(taps[4].y - 919) <= 5
    events = [event["event"] for event in window.messages.queue]
    assert events.count("campaign_unlock") == 2
    assert events.index("campaign_unlock_tap") < events.index("campaign_unlock")
    assert events.index("campaign_unlock") < events.index("campaign_reward_dismiss")
    assert events.index("campaign_reward_dismiss") < events.index("campaign_reward_close")


def test_campaign_worker_closes_reward_map_after_popup_auto_dismisses(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.vision import CampaignUnlockDetector

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_unlock_badge_340.png"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_unlock_after_340.png"))
    assert before is not None and after is not None
    clock = [0.0]
    stopped = [False]
    taps = []
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()

    class StopEvent:
        def is_set(self):
            return stopped[0]

        def set(self):
            stopped[0] = True

        def wait(self, seconds):
            clock[0] += seconds
            return stopped[0]

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            return Frame(after if taps else before, clock[0], len(taps))

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def tap(point):
        taps.append(point)
        if len(taps) == 2:
            stopped[0] = True

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    window.campaign_control = SimpleNamespace(stop_event=StopEvent())
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    assert len(taps) == 2
    assert abs(taps[0].x - 415) <= 5 and abs(taps[0].y - 568) <= 5
    assert abs(taps[1].x - 270) <= 5 and abs(taps[1].y - 919) <= 5
    events = [event["event"] for event in window.messages.queue]
    assert events.index("campaign_unlock_tap") < events.index("campaign_unlock")
    assert events.index("campaign_unlock") < events.index("campaign_reward_close")
    assert "campaign_reward_dismiss" not in events
    assert "campaign_unlock_timeout" not in events


def test_campaign_worker_prioritizes_defeat_over_close_button(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.vision import CampaignRetryDetector, CampaignUnlockDetector

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_defeat.png"))
    assert image is not None
    frame = Frame(image, 0.0, 1)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    taps = []

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            return frame

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def tap(point):
        taps.append(point)
        window.campaign_control.stop_event.set()

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=CampaignRetryDetector(root / "assets/campaign/retry_button.png"),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))
    clock = [0.0]
    def wait(seconds):
        clock[0] += seconds
        return False

    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(window.campaign_control.stop_event, "wait", wait)

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    assert taps == []
    assert any(
        event["event"] == "campaign_retry"
        and event["reason"] == "retry_unverified"
        and event["stage"] is None
        and event["frame"] == str(tmp_path / "retry_unverified.png")
        for event in window.messages.queue
    )
    assert (tmp_path / "retry_unverified.png").exists()


def test_campaign_worker_waits_for_stage_title_to_settle(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.deployment.recall import CampaignDeploymentCountReader
    from gametool.features.campaign.vision import (
        CampaignHomeDetector,
        CampaignStageReader,
        CampaignUnlockDetector,
    )

    root = Path(__file__).resolve().parents[1]
    captures = [
        cv2.imread(str(root / "tests/campaign_captures" / name))
        for name in ("stage_36_11_transient.png", "stage_36_11_settled.png")
    ]
    assert all(image is not None for image in captures)
    stage_reader = CampaignStageReader(root / "assets")
    assert stage_reader.read(captures[0]) is None
    assert stage_reader.read(captures[1]) == (36, 11)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    requested = []

    class Source:
        raw_width = 1080
        raw_height = 1920
        index = 0

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            image = captures[min(self.index, 1)]
            self.index += 1
            return Frame(image, 0.0, self.index)

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def formation(stage):
        requested.append(stage)
        return SimpleNamespace(formation=None, errors=())

    runtime = SimpleNamespace(
        home=CampaignHomeDetector(root / "assets/campaign/home_reference.png"),
        stage=stage_reader,
        formation=formation,
        count=CampaignDeploymentCountReader(root / "assets"),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=lambda point: None))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))
    monkeypatch.setattr(
        gui, "start_auto_battle",
        lambda *args: SimpleNamespace(started=False, frame=Frame(captures[1], 0.0, 2)),
    )

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    assert requested == ["36-11"]
    assert {"event": "campaign_existing_lineup", "stage": "36-11"} in window.messages.queue
    assert not any(event["event"] == "campaign_stage_unknown" for event in window.messages.queue)


def test_campaign_worker_retries_still_visible_chapter_battle_button_with_adb(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.vision import CampaignUnlockDetector

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_unlock_map.png"))
    assert image is not None
    clock = [0.0]
    stopped = [False]
    taps = []
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()

    class StopEvent:
        def is_set(self):
            return stopped[0]

        def set(self):
            stopped[0] = True

        def wait(self, seconds):
            clock[0] += seconds
            return stopped[0]

    class Source:
        raw_width = 1080
        raw_height = 1920
        window_valid = True

        def __init__(self, *args, **kwargs):
            self.offset = 0 if "locator" in kwargs else 0.001
            self.running = False
            self.captured = False

        def start(self):
            self.running = True

        def latest(self):
            assert self.running
            self.captured = True
            return Frame(image, clock[0] + self.offset, 1)

        def stop(self):
            self.running = False

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 400

        def framebuffer_size(self):
            return 900, 1600

    def input_for(backend, source=None):
        def tap(point):
            if backend == "adb":
                assert source is not None and source.captured
            taps.append((backend, point))
            if backend == "adb":
                stopped[0] = True

        return SimpleNamespace(tap=tap)

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=CampaignUnlockDetector(root / "assets/campaign"),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    window.campaign_control = SimpleNamespace(stop_event=StopEvent())
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gui.sys, "platform", "win32")
    monkeypatch.setattr(gui, "discover_ldplayer", lambda: (tmp_path / "adb", "one", "clone 22kg team"))
    monkeypatch.setattr(gui, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=42)])
    selected_windows = []

    def locate_viewport(*, root_hwnd):
        selected_windows.append(root_hwnd)
        return object()

    monkeypatch.setattr(gui, "locate_viewport", locate_viewport)
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "WgcSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: input_for("adb", source))
    monkeypatch.setattr(gui, "PostMessageInput", lambda viewport, delay_s: input_for("window"))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))

    window.run_campaign_worker(output=tmp_path / "campaign/output")

    assert [backend for backend, _ in taps] == ["window", "adb"]
    assert all(200 < point.x < 340 and 810 < point.y < 880 for _, point in taps)
    assert clock[0] >= 2
    assert selected_windows == [42]


def test_campaign_worker_retries_still_visible_boss_button_with_adb(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.vision import CampaignBossEntryDetector

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/chapter_31_70_boss_button.png"))
    assert image is not None
    boss = CampaignBossEntryDetector(root / "assets/campaign/boss_button.png")
    assert boss.detect(image) is not None
    clock = [0.0]
    stopped = [False]
    taps = []
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()

    class StopEvent:
        def is_set(self):
            return stopped[0]

        def set(self):
            stopped[0] = True

        def wait(self, seconds):
            clock[0] += seconds
            return stopped[0]

    class Source:
        raw_width = 1080
        raw_height = 1920
        window_valid = True

        def __init__(self, *args, **kwargs):
            self.offset = 0 if "locator" in kwargs else 0.001
            self.running = False

        def start(self):
            self.running = True

        def latest(self):
            return Frame(image, clock[0] + self.offset, 1)

        def stop(self):
            self.running = False

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 400

        def framebuffer_size(self):
            return 900, 1600

    def input_for(backend):
        def tap(point):
            taps.append((backend, point))
            if backend == "adb":
                stopped[0] = True

        return SimpleNamespace(tap=tap)

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=boss,
        auto_battle=SimpleNamespace(detect=lambda image: False),
        unlock=SimpleNamespace(
            reward_received=lambda image: False,
            unlock_button=lambda image: None,
            battle_button=lambda image: None,
            close_button=lambda image: None,
        ),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    window.campaign_control = SimpleNamespace(stop_event=StopEvent())
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gui.sys, "platform", "win32")
    monkeypatch.setattr(gui, "discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer"))
    monkeypatch.setattr(gui, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=42)])
    monkeypatch.setattr(gui, "locate_viewport", lambda *, root_hwnd: object())
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "WgcSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: input_for("adb"))
    monkeypatch.setattr(gui, "PostMessageInput", lambda viewport, delay_s: input_for("window"))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))

    window.run_campaign_worker(output=tmp_path / "campaign/output")

    assert [backend for backend, _ in taps] == ["window", "adb"]
    assert all(200 < point.x < 300 and 810 < point.y < 880 for _, point in taps)
    assert clock[0] >= 2


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_campaign_worker_retries_continue_until_deployment_is_confirmed(
    tmp_path, monkeypatch, platform
):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.formations import FormationLookup
    from gametool.features.campaign.vision import CampaignContinueDetector

    root = Path(__file__).resolve().parents[1]
    victory = cv2.imread(str(root / "tests/fixtures/campaign_victory.png"))
    assert victory is not None
    next_screen = cv2.imread(str(root / "tests/fixtures/campaign_47-11_deployment.png"))
    assert next_screen is not None
    clock = [0.0]
    taps = []
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()

    class StopEvent:
        def is_set(self):
            return any(
                event["event"] == "campaign_continue_confirmed"
                for event in window.messages.queue
            )

        def wait(self, seconds):
            clock[0] += seconds
            return self.is_set()

    class Source:
        raw_width = 1080
        raw_height = 1920
        window_valid = True

        def __init__(self, *args, **kwargs):
            self.offset = 0 if "locator" in kwargs else 0.001
            self.running = False

        def start(self):
            self.running = True

        def latest(self):
            image = victory if len(taps) < 2 else next_screen
            return Frame(image, clock[0] + self.offset, len(taps))

        def stop(self):
            self.running = False

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

        def framebuffer_size(self):
            return 1080, 1920

    def input_for(backend):
        def tap(point):
            assert not any(
                event["event"] == "campaign_continue_confirmed"
                for event in window.messages.queue
            )
            taps.append((backend, clock[0], point))

        return SimpleNamespace(tap=tap)

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image is next_screen,
            deployment_ready=lambda image: image is next_screen,
            detect=lambda image: 0.9 if image is next_screen else None,
        ),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        stage=SimpleNamespace(read=lambda image: (47, 11) if image is next_screen else None),
        formation=lambda _: FormationLookup(None, None, ()),
        count=SimpleNamespace(read=lambda image: 0),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=CampaignContinueDetector(root / "assets/campaign/continue_button.png"),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    window.campaign_control = SimpleNamespace(stop_event=StopEvent())
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gui.sys, "platform", platform)
    monkeypatch.setattr(gui, "discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer"))
    monkeypatch.setattr(gui, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=42)])
    monkeypatch.setattr(gui, "locate_viewport", lambda *, root_hwnd: object())
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "WgcSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: input_for("adb"))
    monkeypatch.setattr(gui, "PostMessageInput", lambda viewport, delay_s: input_for("window"))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))

    window.run_campaign_worker(output=tmp_path / "campaign/output")

    assert [backend for backend, _, _ in taps] == (
        ["window", "adb"] if platform == "win32" else ["adb", "adb"]
    )
    assert taps[1][1] - taps[0][1] >= 2
    assert [
        event["attempt"]
        for event in window.messages.queue
        if event["event"] == "campaign_continue"
    ] == [1, 2]
    assert [
        event["attempts"]
        for event in window.messages.queue
        if event["event"] == "campaign_continue_confirmed"
    ] == [2]


@pytest.mark.parametrize("battle_until", [0, 80])
def test_campaign_worker_uses_separate_transition_and_battle_timeouts(
    tmp_path, monkeypatch, battle_until
):
    from gametool.core import Point
    from gametool.features.campaign import runner as gui

    clock = [0.0]
    waits = []
    taps = []
    victory = np.full((960, 540, 3), 1, np.uint8)
    battle = np.full((960, 540, 3), 2, np.uint8)
    transition = np.full((960, 540, 3), 3, np.uint8)

    class StopEvent:
        def is_set(self):
            return clock[0] >= 700

        def wait(self, seconds):
            waits.append(seconds)
            clock[0] += seconds
            return False

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            image = victory if not taps else battle if clock[0] < battle_until else transition
            return Frame(image, clock[0], len(waits))

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: False, deployment_ready=lambda image: False,
        ),
        stage=SimpleNamespace(read=lambda image: None),
        retry_button=SimpleNamespace(
            detect=lambda image: None, report_visible=lambda image: False,
        ),
        continue_button=SimpleNamespace(
            detect=lambda image: Point(400, 900) if image is victory else None
        ),
        boss=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: image is battle),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = SimpleNamespace(stop_event=StopEvent())
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr("gametool.features.campaign.runner.sys.platform", "darwin")
    monkeypatch.setattr("gametool.features.campaign.runner.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.features.campaign.runner.discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer"))
    monkeypatch.setattr("gametool.features.campaign.runner.AdbClient", Adb)
    monkeypatch.setattr("gametool.features.campaign.runner.AdbFrameSource", Source)
    monkeypatch.setattr(
        "gametool.features.campaign.runner.AdbInput",
        lambda adb, source: SimpleNamespace(tap=taps.append),
    )
    monkeypatch.setattr(
        "gametool.features.campaign.runner.CampaignRuntimeCache",
        lambda assets: SimpleNamespace(get=lambda: runtime),
    )

    window.run_campaign_worker()

    assert taps == [Point(400, 900)]
    assert (
        59.5 <= clock[0] <= 60
        if battle_until == 0
        else 600 <= clock[0] <= 601
    )
    assert waits and all(seconds == pytest.approx(0.5) for seconds in waits)
    assert any(
        event["event"] == (
            "campaign_deployment_timeout" if battle_until == 0 else "campaign_battle_timeout"
        )
        for event in window.messages.queue
    )


@pytest.mark.parametrize("end_screen", ("deployment", "game_home"))
def test_campaign_worker_keeps_battle_state_when_speed_icon_is_missed(
    tmp_path, monkeypatch, end_screen
):
    from gametool.core import Point
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.deployment.arrange import BattleOutcome
    from gametool.features.campaign.deployment.direct import DirectDeploymentOutcome
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    battle = cv2.imread(str(root / "tests/fixtures/campaign_36-69_battle.png"))
    deployment = cv2.imread(str(root / "tests/fixtures/campaign_36-69_deployment.png"))
    game_home = cv2.imread(str(root / "tests/campaign_captures/game_home_avd.png"))
    assert battle is not None and deployment is not None and game_home is not None
    runtime = CampaignRuntime(root / "assets")
    runtime.unlock = None
    monkeypatch.setattr(runtime.auto_battle, "detect", lambda image: False)
    original_game_home_detect = runtime.game_home_battle.detect
    monkeypatch.setattr(
        runtime.game_home_battle,
        "detect",
        lambda image: Point(60, 900) if image is battle else original_game_home_detect(image),
    )
    monkeypatch.setattr(runtime.retry_button, "detect", lambda image: None)
    monkeypatch.setattr(runtime.continue_button, "detect", lambda image: None)
    monkeypatch.setattr(runtime.boss, "detect", lambda image: None)
    clock = [0.0]
    started = [False]
    taps = []
    formation_calls = []

    class StopEvent:
        def is_set(self):
            return bool(taps) or clock[0] >= 100

        def wait(self, seconds):
            clock[0] += seconds
            return False

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            image = (
                deployment if not started[0]
                else battle if clock[0] < 80
                else deployment if end_screen == "deployment"
                else game_home
            )
            return Frame(image, clock[0], round(clock[0] * 2))

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    formation = SimpleNamespace(level="Lv.965", source_url="", board=((None,) * 5,) * 5)

    def get_formation(stage):
        formation_calls.append(stage)
        return SimpleNamespace(
            formation=formation if len(formation_calls) == 1 else None,
            variants=1,
            errors=(),
            provider="test",
        )

    monkeypatch.setattr(runtime, "formation", get_formation)
    monkeypatch.setattr(runtime, "save_diagnosis", lambda *args: tmp_path / "diagnosis.json")
    monkeypatch.setattr(gui.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "data_root", lambda: tmp_path)
    monkeypatch.setattr(gui, "discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer"))
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=taps.append))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda assets: SimpleNamespace(get=lambda: runtime))
    monkeypatch.setattr(gui, "formation_signature", lambda lookup: ((3, 1, "test"),))
    monkeypatch.setattr(
        gui,
        "deploy_formation_direct",
        lambda frame, *args, **kwargs: DirectDeploymentOutcome(frame, ("test",)),
    )

    def start_battle(*args):
        started[0] = True
        return BattleOutcome(Frame(battle, clock[0], 1), True)

    monkeypatch.setattr(gui, "start_auto_battle", start_battle)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = SimpleNamespace(stop_event=StopEvent())

    window.run_campaign_worker(output=tmp_path / "campaign/output")

    events = [event["event"] for event in window.messages.queue]
    assert formation_calls == (["36-69", "36-69"] if end_screen == "deployment" else ["36-69"])
    assert clock[0] >= 80
    if end_screen == "deployment":
        assert taps == []
        assert "campaign_formation_missing" in events
        assert "campaign_game_home_entry" not in events
    else:
        assert len(taps) == 1
        assert clock[0] >= 83
        assert "campaign_game_home_entry" in events
        assert "campaign_formation_missing" not in events
    assert "campaign_deployment_timeout" not in events
    assert "campaign_battle_timeout" not in events


@pytest.mark.usefixtures("collect_tk_cycles")
def test_shared_button_opens_selected_modules_log_directory(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    opened = []
    monkeypatch.setattr("gametool.ui.app.subprocess.Popen", lambda args: opened.append(args))
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        tabs = window.notebook.tabs()
        window.notebook.insert(0, tabs[-1])
        for tab, directory in zip(
            tabs,
            ("output", "fishing/output", "campaign/output", "rally/output", "treasure_hunt/output"),
            strict=True,
        ):
            window.notebook.select(tab)
            window.open_logs_button.invoke()
            assert (tmp_path / directory).is_dir()
            assert opened[-1][-1] == str(tmp_path / directory)
    finally:
        root.destroy()


def test_clear_logs_waits_for_running_session_to_close_files(tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    (output / "events.jsonl").write_text("event", encoding="utf-8")
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)

    class Worker:
        def is_alive(self):
            return True

    class Button:
        def configure(self, **kwargs):
            pass

    class Status:
        value = ""

        def set(self, value):
            self.value = value

    class Log:
        def get_children(self):
            return ["old"]

        def delete(self, row):
            pass

    class Root:
        def after(self, delay, callback):
            pass

    window = GameToolWindow.__new__(GameToolWindow)
    window.worker = Worker()
    window.control = type("Control", (), {"stop_event": Event()})()
    window.start_button = Button()
    window.stop_button = Button()
    window.status_var = Status()
    window.log = Log()
    window.root = Root()
    window.messages = Queue()
    window._clear_after_stop = False
    window.append_log = lambda event, details, **kwargs: None

    window.clear_logs()

    assert window.control.stop_event.is_set()
    assert output.exists()

    window.messages.put({"event": "worker_done"})
    window.poll()

    assert not output.exists()
    assert window.status_var.value == "Đã xóa log và ảnh chụp"


def test_apply_saves_session_interval_and_run_mode(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)

    class Value:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

        def set(self, value):
            self.value = value

    window = GameToolWindow.__new__(GameToolWindow)
    window.control = DesktopControl()
    window.timeout_var = Value("2500")
    window.interval_var = Value("7500")
    window.run_count_var = Value("3")
    window.forever_var = Value(True)
    window.retreat_var = Value("Khô máu")
    window.append_log = lambda event, details, **kwargs: None

    assert window.apply() is True
    assert window.control.settings() == DesktopSettings(2500, 7500, 3, True, "never")
    assert load_settings(tmp_path / "settings.json") == DesktopSettings(
        2500, 7500, 3, True, "never"
    )


def test_retry_events_show_delay_and_exhaustion_in_gui():
    class Status:
        value = ""

        def set(self, value):
            self.value = value

    class Root:
        def after(self, delay, callback):
            pass

    window = GameToolWindow.__new__(GameToolWindow)
    window.status_var = Status()
    window.root = Root()
    window.messages = Queue()
    logs = []
    window.append_log = lambda event, details: logs.append((event, details))

    window.messages.put(
        {"event": "retry", "reason": "session paused", "attempt": 2, "max": 5, "delay_ms": 3000}
    )
    window.poll()
    assert "2/5" in window.status_var.value
    assert "3000 ms" in window.status_var.value

    window.messages.put({"event": "retry_exhausted", "reason": "session paused", "attempts": 5})
    window.poll()
    assert "5" in window.status_var.value
    assert logs[-1][0] == "Hết lượt thử"


def test_campaign_third_loss_shows_dialog(monkeypatch):
    from gametool.ui import app as gui

    class Status:
        value = ""

        def set(self, value):
            self.value = value

    class Root:
        def after(self, delay, callback):
            pass

    window = GameToolWindow.__new__(GameToolWindow)
    window.campaign_status_var = Status()
    window.root = Root()
    window.messages = Queue()
    window.append_log = lambda *args, **kwargs: None
    window._apply_update = lambda: None
    dialogs = []
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *args, **kwargs: dialogs.append(args))

    window.messages.put({
        "event": "campaign_retry", "stage": "36-5", "losses": 3, "reason": "loss_limit"
    })
    window.poll()

    assert window.campaign_status_var.value == "Dừng ải 36-5 · đã thua 3 lần"
    assert dialogs == [("Chiến dịch đã dừng", "Ải 36-5 đã thua 3 lần. Tool đã dừng.")]


def test_campaign_waiting_for_bar_keeps_current_status():
    from gametool.ui.tabs.campaign import tab

    window = object.__new__(GameToolWindow)
    logs = []
    window.append_log = lambda *args, **kwargs: logs.append(args)
    status = SimpleNamespace(value="Đã mở Trùm")
    status.set = lambda value: setattr(status, "value", value)
    window.campaign_status_var = status

    for _ in range(2):
        assert tab.handle_event(window, {"event": "campaign_waiting_for_bar"})
    assert status.value == "Đã mở Trùm"
    assert len(logs) == 1


@pytest.mark.usefixtures("collect_tk_cycles")
def test_campaign_arrows_preview_before_start_and_during_battle(tmp_path, monkeypatch):
    from dataclasses import replace

    from gametool.features.campaign.formations import resolve_campaign_positions
    from gametool.ui import event_pump
    from gametool.ui.tabs.campaign import tab

    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        previous, following = window.campaign_variant_buttons
        assert previous.instate(["disabled"]) and following.instate(["disabled"])
        assets = Path(__file__).resolve().parents[1] / "assets"

        def load(stage, variant=0):
            return resolve_campaign_positions(stage, assets, variant=variant)

        runtime = SimpleNamespace(formation=load)
        monkeypatch.setattr(window.campaign_runtime_cache, "get", lambda: runtime)
        monkeypatch.setattr(window, "_start_checked_worker", lambda *_: None)
        editor = window._campaign_editor
        first = load("35-36")
        total = first.variants
        assert total >= 3
        editor.load("35-36", first)
        event_pump.handle_event(window, {"event": "worker_done"})
        previous.invoke()
        assert f"Đội {total}/{total}" in window.campaign_stage_var.get()
        following.invoke()
        assert f"Đội 1/{total}" in window.campaign_stage_var.get()
        following.invoke()
        second = load("35-36", 1)
        assert editor.active_lookup() == second
        assert window.campaign_stage_var.get() == f"Màn 35-36 · Đội 2/{total} · {second.formation.level}"
        for row, units in zip(window.campaign_cells, second.formation.board, strict=True):
            for cell, unit in zip(row, units, strict=True):
                assert bool(cell.cget("image")) == (unit is not None)
        window.start_campaign()
        assert window.campaign_start_button.instate(["disabled"])
        assert editor.variant_for("35-36") == 1
        window.worker = SimpleNamespace(is_alive=lambda: True)
        tab.handle_event(window, {
            "event": "campaign_formation", "chapter": 35, "stage": 36, "variant": 2,
            "variants": total, "level": second.formation.level, "source_url": "", "errors": [],
        })
        assert window.campaign_pinball_button.instate(["disabled"])
        following.invoke()
        assert "Lượt sau" in window.campaign_stage_var.get()
        assert f"Đội 3/{total}" in window.campaign_stage_var.get()
        assert editor.active_lookup() == second
        assert editor.preview_lookup() == load("35-36", 2)
        previous.invoke()
        assert "Lượt sau" not in window.campaign_stage_var.get()
        following.invoke()
        window.start_campaign()
        assert editor.active_lookup() == second
        event_pump.handle_event(window, {"event": "worker_done"})
        assert window.campaign_pinball_button.instate(["!disabled"])
        assert editor.active_lookup() == load("35-36", 2)
        assert "Lượt sau" not in window.campaign_stage_var.get()
        single = load("1-1")
        editor.load("1-1", replace(single, formation=replace(single.formation, variants=1)))
        event_pump.handle_event(window, {"event": "worker_done"})
        assert previous.instate(["disabled"]) and following.instate(["disabled"])
    finally:
        root.destroy()


@pytest.mark.usefixtures("collect_tk_cycles")
def test_campaign_mode_persists_before_start_and_rolls_back_on_write_error(tmp_path, monkeypatch):
    from gametool.desktop.session import CampaignSettings, FishingSettings, save_settings
    from gametool.ui.tabs.campaign import tab

    path = tmp_path / "campaign/settings.json"
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    errors = []
    monkeypatch.setattr(tab.messagebox, "showerror", lambda *a, **kw: errors.append(a))
    for expected in (False, True, False):
        try:
            root = tk.Tk()
        except tk.TclError:
            pytest.skip("Tk display unavailable")
        try:
            root.tk.call("tk", "scaling", 1.5)
            window = GameToolWindow(root)
            monkeypatch.setattr(window, "_start_checked_worker", lambda *_: None)
            window.notebook.select(window.notebook.tabs()[2])
            root.geometry("800x580")
            root.update()
            button = window.campaign_pinball_button
            assert button.winfo_width() >= button.winfo_reqwidth()
            assert window.campaign_return_to_pinball.get() is expected
            if not expected and not path.exists():
                button.focus_force()
                root.update()
                button.event_generate("<space>")
                root.update()
            else:
                button.invoke()
            assert CampaignSettings.load(path).return_to_pinball is not expected
            save_settings(tmp_path / "fishing/settings.json", FishingSettings(20))
            assert json.loads(path.read_text()) == {"return_to_pinball": not expected}
            if expected:
                window.start_campaign()
                assert button.instate(["disabled"])
                button.invoke()
                assert not window.campaign_return_to_pinball.get()
                window.stop()
                assert button.instate(["!disabled"])

            def fail(*args):
                raise OSError("full")

            with monkeypatch.context() as patch:
                patch.setattr(tab, "save_settings", fail)
                button.invoke()
                assert window.campaign_return_to_pinball.get() is not expected
        finally:
            root.destroy()
    assert len(errors) == 3


@pytest.mark.usefixtures("collect_tk_cycles")
def test_campaign_images_and_log_are_visible_together(tmp_path: Path, monkeypatch):
    from gametool.features.campaign.formations import resolve_campaign_positions

    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        root.geometry("940x760")
        window.notebook.select(window.notebook.tabs()[2])
        assets = Path(__file__).resolve().parents[1] / "assets"
        window._campaign_editor.load("35-35", resolve_campaign_positions("35-35", assets))
        window._render_campaign_board()
        root.deiconify()
        root.update()

        assert window._campaign_warm_started
        assert not window.campaign_return_to_pinball.get()
        controls = window.campaign_start_button.master.winfo_children()
        assert not any(widget.winfo_class() == "TCombobox" for widget in controls)
        assert not any(
            widget.winfo_class() == "TLabel" and widget.cget("text") == "Chụp ảnh"
            for widget in controls
        )
        assert window.campaign_cells[2][0].cget("image")
        assert window.campaign_cells[2][0].cget("text") == ""
        assert window.campaign_log.winfo_ismapped()
        assert window.campaign_log.winfo_width() >= 350
        assert window.campaign_log.winfo_height() >= 150
        for row in window.campaign_cells:
            for cell in row:
                assert cell.winfo_class() == "TLabel"
                assert not root.tk.getboolean(cell.cget("takefocus"))
                assert cell.cget("text") != "+"
                assert not cell.bind("<Button-1>") and not cell.bind("<space>")
        window.campaign_cells[2][0].event_generate("<Enter>")
        assert "Ô 3-1" in window.campaign_hover_var.get()

        # The reported window's client area excludes the Windows title and menu bars.
        capture = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_clipped_client.png"))
        height, width = capture.shape[:2]
        window.campaign_stage_var.set("Màn 21-71 · Đội 1/3 · Lv.407")
        window.campaign_source_var.set("")
        initial_image_height = next(iter(window._campaign_images.values())).height()
        for geometry in (f"{width}x{height}", "800x580", "940x760"):
            root.geometry(geometry)
            root.update_idletasks()
            board = window.campaign_cells[0][0].master
            stage_row = window.campaign_source_label.master
            gap = board.winfo_rooty() - (stage_row.winfo_rooty() + stage_row.winfo_height())
            assert 0 <= gap <= 6
            heights = []
            for row in window.campaign_cells:
                for cell in row:
                    assert cell.winfo_ismapped()
                    assert cell.winfo_y() + cell.winfo_height() <= board.winfo_height()
                    heights.append(cell.winfo_height())
            assert len(heights) == 25
            assert max(heights) - min(heights) <= 1
            assert window.campaign_cells[2][0].cget("image")
            assert all(image.height() <= min(heights) for image in window._campaign_images.values())
            assert window.campaign_log.winfo_ismapped()
        assert next(iter(window._campaign_images.values())).height() == initial_image_height
    finally:
        window._campaign_images.clear()
        del window
        root.destroy()
        gc.collect()


@pytest.mark.usefixtures("collect_tk_cycles")
def test_adventure_clear_logs_keeps_running_fishing_and_its_log(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("gametool.ui.app.data_root", lambda: tmp_path)
    monkeypatch.setattr("gametool.ui.app.PUBLIC_KEYS", {})
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")
    root.withdraw()
    try:
        window = GameToolWindow(root)
        (tmp_path / "output").mkdir()
        (tmp_path / "output/events.jsonl").write_text("adventure", encoding="utf-8")
        (tmp_path / "fishing_farm/output").mkdir(parents=True)
        (tmp_path / "fishing_farm/output/events.jsonl").write_text("fishing", encoding="utf-8")
        window.log.insert("", "end", values=("12:00", "Adventure", "old"))
        window.fishing_log.insert("", "end", values=("12:00", "Fishing", "keep"))
        window.active_module = "fishing_farm"
        window.worker = type("Worker", (), {"is_alive": lambda self: True})()

        window.clear_logs()

        assert not window.fishing_control.stop_event.is_set()
        assert not (tmp_path / "output").exists()
        assert (tmp_path / "fishing_farm/output/events.jsonl").read_text() == "fishing"
        assert len(window.log.get_children()) == 0
        assert len(window.fishing_log.get_children()) == 1
    finally:
        root.destroy()
