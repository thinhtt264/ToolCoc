import json
from dataclasses import replace
from pathlib import Path
from queue import Queue
from threading import Event
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point
from gametool.desktop.session import DesktopControl
from gametool.features.campaign.deployment.direct import formation_signature
from gametool.features.campaign.formations import FormationLookup, resolve_campaign_positions
from gametool.features.campaign.retry import CampaignLossTracker
from gametool.features.campaign.selection import CampaignFormationSelection
from gametool.tatari_assets import TatariCatalog
from gametool.ui.app import GameToolWindow


@pytest.mark.parametrize("saved", [True, False])
def test_campaign_gui_consumes_monitor_silently_and_still_shows_progress(saved):
    from gametool.ui.tabs.campaign.tab import handle_event

    logs, statuses = [], []
    window = SimpleNamespace(
        append_log=lambda title, details, **kw: logs.append((title, details)),
        campaign_status_var=SimpleNamespace(set=statuses.append),
    )
    assert handle_event(window, {"event": "campaign_monitor", "saved": saved, "run": "test"})
    assert not logs and not statuses
    message = "Đang kéo Morphanessa vào ô 4-4"
    assert handle_event(window, {"event": "campaign_deploy_progress", "message": message})
    assert logs == [("Triển khai", message)]
    assert statuses == [message]


@pytest.mark.parametrize(
    ("count", "manual", "errors", "expected_battles"),
    [
        (15, False, (), 3),
        (14, False, (), 0),
        (None, False, (), 0),
        (15, True, (), 0),
        (15, False, ("Source unavailable",), 0),
    ],
)
def test_campaign_uses_full_existing_lineup_when_recommendation_is_missing(
    tmp_path, monkeypatch, count, manual, errors, expected_battles
):
    from gametool.features.campaign import runner
    from gametool.features.campaign.deployment.recall import CampaignDeploymentCountReader
    from gametool.features.campaign.vision import CampaignHomeDetector, CampaignStageReader

    root = Path(__file__).resolve().parents[1]
    assets = root / "assets"
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_7-6_full_lineup.jpg"))
    assert image is not None
    home = Frame(image, 0, 1)
    defeat = Frame(np.zeros_like(image), 1, 2)
    current = home
    battles = 0
    events = []
    editor = CampaignFormationSelection()
    editor.manual_enabled = manual
    detector = CampaignHomeDetector(assets / "campaign/home_reference.png")
    count_reader = CampaignDeploymentCountReader(assets)
    assert count_reader.read(image) == 15

    def start_battle(*args):
        nonlocal battles, current
        battles += 1
        assert battles <= expected_battles
        current = defeat
        return SimpleNamespace(frame=defeat, started=True)

    def retry(*args):
        nonlocal current
        current = home
        return SimpleNamespace(stage="7-6", reason="retry")

    runtime = SimpleNamespace(
        home=detector,
        stage=CampaignStageReader(assets),
        formation=lambda stage: FormationLookup(None, None, errors),
        count=SimpleNamespace(
            read=lambda frame: count_reader.read(frame) if count == 15 else count
        ),
        retry_button=SimpleNamespace(detect=lambda frame: None),
        game_home_battle=SimpleNamespace(detect=lambda frame: None),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    source = SimpleNamespace(
        start=lambda: None,
        stop=lambda: None,
        latest=lambda: current,
        raw_width=1080,
        raw_height=1920,
    )
    monkeypatch.setattr(
        runner, "AdbClient", lambda *args: SimpleNamespace(display_density=lambda: 480)
    )
    monkeypatch.setattr(runner, "AdbFrameSource", lambda adb: source)
    monkeypatch.setattr(runner, "AdbInput", lambda *args: object())
    monkeypatch.setattr(runner, "CampaignCardCache", lambda *args: object())
    monkeypatch.setattr(runner, "start_auto_battle", start_battle)
    monkeypatch.setattr(runner, "retry_if_defeated", retry)
    monkeypatch.setattr(
        runner, "deploy_formation_direct", lambda *args, **kwargs: pytest.fail("Unexpected rebuild")
    )

    runner.run_campaign(
        DesktopControl(),
        events.append,
        cache=SimpleNamespace(get=lambda: runtime),
        editor=editor,
        device=(tmp_path / "adb", "one", "AVD"),
        output=tmp_path,
        retry_after_error=False,
    )

    monitor = [
        json.loads(line) for line in (tmp_path / "performance.jsonl").read_text().splitlines()
    ]
    assert monitor[-1]["phase"] == "run_end"
    assert monitor[-1]["outcome"] == "completed"
    assert events[-2]["event"] == "campaign_monitor" and events[-2]["saved"]
    assert battles == expected_battles, events
    if expected_battles:
        assert [event["reason"] for event in events if event["event"] == "campaign_retry"] == [
            "retry",
            "retry",
            "loss_limit",
        ]
        assert sum(e["event"] == "campaign_existing_lineup" for e in events) == 3
    else:
        assert any(e["event"] == "campaign_formation_missing" for e in events)
    assert not any(e["event"] == "error" for e in events)


@pytest.mark.parametrize(
    ("formation_changes", "manual", "platform"),
    [
        (False, False, "darwin"),
        (True, False, "darwin"),
        (False, True, "darwin"),
        (False, False, "win32"),
    ],
)
def test_campaign_gui_rebuilds_at_start_and_only_after_changed_formation_on_loss(
    tmp_path, monkeypatch, formation_changes, manual, platform
):
    from gametool.features.campaign import runner as gui

    assets = Path(__file__).resolve().parents[1] / "assets"
    first = resolve_campaign_positions("35-35", assets)
    assert first.formation is not None
    rows = [list(row) for row in first.formation.board]
    rows[2][0], rows[2][1] = rows[2][1], rows[2][0]
    changed = replace(first, formation=replace(first.formation, board=tuple(map(tuple, rows))))
    deployment = Frame(np.full((960, 540, 3), 1, np.uint8), 0.0, 1)
    battle = Frame(np.full((960, 540, 3), 2, np.uint8), 0.0, 2)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    if manual:
        editor = CampaignFormationSelection()
        editor.load("35-35", first)
        editor.manual_enabled = True
        editor.set_cell(3, 1, TatariCatalog(assets).get("Manteeny", 1))
        window._campaign_editor = editor
        window._campaign_resume = Event()
        window._campaign_resume.set()
    phase = ["deployment"]
    losses = [0]
    rebuilt = []
    battles = []
    loaded_card_caches = []
    card_cache_roots = []

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            return deployment if phase[0] == "deployment" else battle

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def rebuild(frame, lookup, *args, **kwargs):
        rebuilt.append(lookup)
        assert kwargs["card_cache"] is loaded_card_caches[0]
        assert "verify_board" not in kwargs
        return SimpleNamespace(frame=frame, deployed=tuple(p.tatari.name for p in lookup.positions))

    def start_battle(*args):
        battles.append(len(rebuilt))
        phase[0] = "battle"
        if len(battles) == 2:
            window.campaign_control.stop_event.set()
        return SimpleNamespace(frame=battle, started=True)

    def retry(*args, **kwargs):
        if phase[0] == "battle" and not losses[0]:
            losses[0] = 1
            phase[0] = "deployment"
            return SimpleNamespace(stage="35-36", losses=1, reason="retry")
        return None

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image[0, 0, 0] == 1,
            detect=lambda image: 0.99 if image[0, 0, 0] == 1 else None,
        ),
        stage=SimpleNamespace(
            read=lambda image: (35, 36) if image is battle or losses[0] and not manual else (35, 35)
        ),
        formation=lambda stage: changed if formation_changes and losses[0] else first,
        board=SimpleNamespace(rank_slots=lambda *args: pytest.fail("Unexpected full board scan")),
        count=SimpleNamespace(read=lambda image: 15),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        retry_button=SimpleNamespace(detect=lambda image: None),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr(gui.sys, "platform", platform)
    monkeypatch.setattr(gui, "data_root", lambda: tmp_path)
    monkeypatch.setattr(
        gui, "discover_ldplayer", lambda: pytest.fail("Explicit AVD must skip LDPlayer discovery")
    )
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(
        gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=lambda point: None)
    )
    monkeypatch.setattr(
        gui, "CampaignRuntimeCache", lambda root: SimpleNamespace(get=lambda: runtime)
    )
    monkeypatch.setattr(gui, "deploy_formation_direct", rebuild, raising=False)
    def load_card_cache(root, profile, assets):
        card_cache_roots.append(root)
        loaded_card_caches.append(object())
        return loaded_card_caches[-1]

    monkeypatch.setattr(gui, "CampaignCardCache", load_card_cache)
    monkeypatch.setattr(gui, "start_auto_battle", start_battle)
    monkeypatch.setattr(gui, "retry_if_defeated", retry)

    window.run_campaign_worker(
        device=(tmp_path / "adb", "one", "AVD"), output=tmp_path / "campaign/output"
    )

    assert losses == [1], list(window.messages.queue)
    assert len(loaded_card_caches) == 1
    assert card_cache_roots == [tmp_path / "campaign/card_cache"]
    assert len(rebuilt) == (2 if formation_changes else 1)
    assert len(battles) == 2
    if manual:
        assert rebuilt[0].formation.board[2][0].name == "Manteeny"
    events = [item["event"] for item in window.messages.queue]
    assert "campaign_deploy" in events
    assert not (tmp_path / "campaign/output/deployment_frames").exists()
    if not formation_changes:
        assert "campaign_formation_reused" in events
        assert any(
            item["event"] == "campaign_retry" and item["losses"] == 1
            for item in window.messages.queue
        )
    else:
        assert any(
            item["event"] == "campaign_retry" and item["reason"] == "formation_changed"
            for item in window.messages.queue
        )


def test_campaign_gui_rebuilds_when_next_stage_recommends_new_formation(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui

    assets = Path(__file__).resolve().parents[1] / "assets"
    first = resolve_campaign_positions("35-35", assets)
    next_stage = resolve_campaign_positions("35-40", assets)
    assert formation_signature(first) != formation_signature(next_stage)
    deployment = Frame(np.full((960, 540, 3), 1, np.uint8), 0.0, 1)
    battle = Frame(np.full((960, 540, 3), 2, np.uint8), 0.0, 2)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    phase = ["deployment"]
    stage = ["35-35"]
    deployed = []
    battles = []

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            return deployment if phase[0] == "deployment" else battle

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def rebuild(frame, lookup, *args, **kwargs):
        deployed.append(formation_signature(lookup))
        return SimpleNamespace(frame=frame, deployed=tuple(p.tatari.name for p in lookup.positions))

    def start_battle(*args):
        battles.append(stage[0])
        if len(battles) == 1:
            stage[0] = "35-40"
            phase[0] = "deployment"
        else:
            window.campaign_control.stop_event.set()
        return SimpleNamespace(frame=battle, started=True)

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image is deployment.image,
            detect=lambda image: 0.99 if image is deployment.image else None,
        ),
        stage=SimpleNamespace(read=lambda image: tuple(map(int, stage[0].split("-")))),
        formation=lambda code: first if code == "35-35" else next_stage,
        board=object(),
        count=object(),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        retry_button=SimpleNamespace(detect=lambda image: None),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
    )
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=lambda point: None))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda root: SimpleNamespace(get=lambda: runtime))
    monkeypatch.setattr(gui, "CampaignCardCache", lambda root, profile, assets: object())
    monkeypatch.setattr(gui, "deploy_formation_direct", rebuild)
    monkeypatch.setattr(gui, "start_auto_battle", start_battle)
    monkeypatch.setattr(gui, "retry_if_defeated", lambda *args: None)

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    assert deployed == [formation_signature(first), formation_signature(next_stage)]
    assert battles == ["35-35", "35-40"]
    assert not any(event["event"] == "campaign_retry" for event in window.messages.queue)


def test_campaign_gui_reuses_persisted_formation_after_restart_on_defeat(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui

    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions("35-35", assets)
    output = tmp_path / "campaign/output"
    tracker = CampaignLossTracker(output / "losses.json", "one")
    tracker.remember_deployed(formation_signature(lookup))
    tracker.record()
    deployment = Frame(np.full((960, 540, 3), 1, np.uint8), 0.0, 1)
    defeat = Frame(np.full((960, 540, 3), 2, np.uint8), 0.0, 2)
    phase = ["defeat"]
    taps = []
    battles = []
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            return defeat if phase[0] == "defeat" else deployment

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def tap(point):
        taps.append(point)
        phase[0] = "deployment"

    def start_battle(*args):
        battles.append(True)
        phase[0] = "defeat"
        return SimpleNamespace(frame=defeat, started=True)

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image is deployment.image,
            detect=lambda image: 0.99 if image is deployment.image else None,
        ),
        stage=SimpleNamespace(
            read=lambda image: (35, 36) if image is deployment.image else None,
        ),
        formation=lambda stage: lookup,
        board=SimpleNamespace(),
        count=SimpleNamespace(),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        retry_button=SimpleNamespace(
            detect=lambda image: Point(196, 831) if image is defeat.image else None,
        ),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr("gametool.features.campaign.retry.time.sleep", lambda seconds: None)
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda root: SimpleNamespace(get=lambda: runtime))
    monkeypatch.setattr(gui, "CampaignCardCache", lambda root, profile, assets: object())
    monkeypatch.setattr(
        gui,
        "deploy_formation_direct",
        lambda *args, **kwargs: pytest.fail("Same formation should not be recalled"),
    )
    monkeypatch.setattr(gui, "start_auto_battle", start_battle)

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=output)

    events = list(window.messages.queue)
    assert {event["event"] for event in events} >= {
        "campaign_retry", "campaign_formation_reused", "campaign_battle"
    }
    assert [event["losses"] for event in events if event["event"] == "campaign_retry"] == [2, 3]
    assert [event["reason"] for event in events if event["event"] == "campaign_retry"] == [
        "retry", "loss_limit"
    ]
    assert battles == [True]
    assert len(taps) == 2
    assert tracker.count() == 3


def test_campaign_gui_does_not_start_battle_after_failed_first_rebuild(tmp_path, monkeypatch):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions("35-35", assets)
    frame = Frame(np.full((960, 540, 3), 1, np.uint8), 0.0, 1)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    battles = []
    deployments = []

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

    runtime = SimpleNamespace(
        home=SimpleNamespace(deployment_bar_visible=lambda image: True, detect=lambda image: 0.99),
        stage=SimpleNamespace(read=lambda image: (35, 35)),
        formation=lambda stage: lookup,
        board=SimpleNamespace(rank_slots=lambda *args: pytest.fail("Unexpected full board scan")),
        count=SimpleNamespace(read=lambda image: 15),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "data_root", lambda: tmp_path)
    monkeypatch.setattr(gui, "discover_ldplayer", lambda: (tmp_path / "adb", "one", "LDPlayer"))
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(
        gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=lambda point: None)
    )
    monkeypatch.setattr(
        gui, "CampaignRuntimeCache", lambda root: SimpleNamespace(get=lambda: runtime)
    )
    def failed_deployment(*args, **kwargs):
        deployments.append(True)
        raise DirectDeploymentError("Final count mismatch", frame, {"expected_count": 15})

    monkeypatch.setattr(gui, "deploy_formation_direct", failed_deployment)
    monkeypatch.setattr(gui, "start_auto_battle", lambda *args: battles.append(True))

    window.run_campaign_worker()

    assert battles == []
    assert deployments == [True, True]
    assert sum(item["event"] == "campaign_worker_retry" for item in window.messages.queue) == 1
    assert any(
        item["event"] == "error" and item["drag_diagnostics"] == {"expected_count": 15}
        for item in window.messages.queue
    )
    frame_logs = [
        Path(item["frame_log"])
        for item in window.messages.queue
        if item["event"] in ("campaign_worker_retry", "error")
    ]
    assert len(frame_logs) == 2
    assert all((folder / "timeline.jsonl").is_file() for folder in frame_logs)


@pytest.mark.parametrize("failures", [1, 2])
def test_campaign_worker_retries_one_unexpected_error_then_stops(tmp_path, monkeypatch, failures):
    from gametool.features.campaign import runner as gui

    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    starts = []

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            assert not (tmp_path / "performance.jsonl").exists()
            starts.append(True)

        def latest(self):
            if len(starts) <= failures:
                raise RuntimeError("Temporary capture failure")
            window.campaign_control.stop_event.set()

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    runtime = SimpleNamespace(home=object(), stage=object())
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: object())
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda root: SimpleNamespace(get=lambda: runtime))

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    events = list(window.messages.queue)
    assert len(starts) == 2
    rows = [json.loads(line) for line in (tmp_path / "performance.jsonl").read_text().splitlines()]
    assert len({row["run"] for row in rows}) == 1
    assert sum(row["phase"] == "worker_retry" for row in rows) == 1
    assert rows[-1]["phase"] == "run_end"
    assert rows[-1]["outcome"] == ("error" if failures == 2 else "stopped")
    assert not (tmp_path / "performance.1.jsonl").exists()
    assert [event["event"] for event in events].count("campaign_worker_retry") == 1
    assert [event["event"] for event in events].count("worker_done") == 1
    assert [event["event"] for event in events].count("error") == failures - 1
