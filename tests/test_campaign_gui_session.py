import json
from dataclasses import replace
from itertools import count as indices
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point
from gametool.desktop.session import DesktopControl
from gametool.features.campaign.deployment.direct import formation_signature
from gametool.features.campaign.formations import FormationLookup, resolve_campaign_positions
from gametool.features.campaign.selection import CampaignFormationSelection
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
    ("count", "errors", "expected_battles"),
    [
        (15, (), 3),
        (14, (), 0),
        (None, (), 0),
        (15, ("Source unavailable",), 0),
    ],
)
def test_campaign_uses_full_existing_lineup_when_recommendation_is_missing(
    tmp_path, monkeypatch, count, errors, expected_battles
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
    confirming = False
    battles = 0
    events = []
    editor = CampaignFormationSelection()
    detector = CampaignHomeDetector(assets / "campaign/home_reference.png")
    count_reader = CampaignDeploymentCountReader(assets)
    assert count_reader.read(image) == 15

    def start_battle(*args):
        nonlocal battles, current
        battles += 1
        assert battles <= expected_battles
        current = defeat
        return SimpleNamespace(frame=defeat, started=True)

    def retry(_retry, frame, *_):
        nonlocal current, confirming
        if frame is defeat:
            current = home
            confirming = True
            return True, None
        if confirming:
            confirming = False
            return False, "7-6"
        return False, None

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
    monkeypatch.setattr(runner.CampaignRetry, "step", retry)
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
    ("formation_changes", "platform", "queue_team"),
    [
        (False, "darwin", False),
        (True, "darwin", False),
        (False, "win32", False),
        (False, "win32", True),
    ],
)
def test_campaign_gui_rebuilds_at_start_and_only_after_changed_formation_on_loss(
    tmp_path, monkeypatch, formation_changes, platform, queue_team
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
    editor = window._campaign_editor = CampaignFormationSelection()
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
            return battle if phase[0] == "battle" else deployment

        def stop(self):
            pass

    class Adb:
        def __init__(self, path, serial):
            pass

        def display_density(self):
            return 480

    def rebuild(frame, lookup, *args, **kwargs):
        rebuilt.append(lookup)
        if queue_team and len(rebuilt) == 1:
            editor.select("35-35", changed, 1, defer=True)
            assert editor.active_lookup() == first
        assert kwargs["card_cache"] is loaded_card_caches[0]
        assert "verify_board" not in kwargs
        return SimpleNamespace(frame=frame, deployed=tuple(p.tatari.name for p in lookup.positions))

    def start_battle(*args):
        battles.append(len(rebuilt))
        phase[0] = "battle"
        if len(battles) == 2:
            window.campaign_control.stop_event.set()
        return SimpleNamespace(frame=battle, started=True)

    def retry(*args):
        if phase[0] == "battle" and not losses[0]:
            losses[0] = 1
            phase[0] = "deployment_pending"
            return True, None
        if phase[0] == "deployment_pending":
            phase[0] = "deployment"
            return False, "35-35"
        return False, None

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image[0, 0, 0] == 1,
            deployment_ready=lambda image: image[0, 0, 0] == 1,
            detect=lambda image: 0.99 if image[0, 0, 0] == 1 else None,
        ),
        stage=SimpleNamespace(
            read=lambda image: (35, 35)
        ),
        formation=lambda stage, variant=0: (
            changed if variant == 1 or (formation_changes and losses[0]) else first
        ),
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
    monkeypatch.setattr(gui.CampaignRetry, "step", retry)

    window.run_campaign_worker(
        device=(tmp_path / "adb", "one", "AVD"), output=tmp_path / "campaign/output"
    )

    assert losses == [1], list(window.messages.queue)
    assert len(loaded_card_caches) == 1
    assert card_cache_roots == [tmp_path / "campaign/card_cache"]
    assert len(rebuilt) == (2 if formation_changes or queue_team else 1)
    assert len(battles) == 2
    events = [item["event"] for item in window.messages.queue]
    assert "campaign_deploy" in events
    assert not (tmp_path / "campaign/output/deployment_frames").exists()
    if queue_team:
        assert rebuilt == [first, changed]
        assert any(
            item["event"] == "campaign_retry" and item["losses"] == 1 and item["variant"] == 2
            for item in window.messages.queue
        )
    elif not formation_changes:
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


@pytest.mark.parametrize(
    "destination, queue_team, expected_variant",
    [
        ("35-40", False, 0),
        ("35-36", True, 1),
        ("35-40", True, 0),
    ],
)
def test_campaign_gui_rebuilds_when_next_stage_recommends_new_formation(
    tmp_path, monkeypatch, destination, queue_team, expected_variant
):
    from gametool.features.campaign import runner as gui

    assets = Path(__file__).resolve().parents[1] / "assets"
    first = resolve_campaign_positions("35-35", assets)
    next_stage = resolve_campaign_positions(destination, assets, variant=expected_variant)
    assert formation_signature(first) != formation_signature(next_stage)
    deployment = Frame(np.full((960, 540, 3), 1, np.uint8), 0.0, 1)
    battle = Frame(np.full((960, 540, 3), 2, np.uint8), 0.0, 2)
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    editor = window._campaign_editor = CampaignFormationSelection()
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
            if queue_team:
                second = resolve_campaign_positions("35-35", assets, variant=1)
                editor.select("35-35", second, 1, defer=True)
                assert editor.active_lookup() == first
            stage[0] = destination
            phase[0] = "deployment"
        else:
            window.campaign_control.stop_event.set()
        return SimpleNamespace(frame=battle, started=True)

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image is deployment.image,
            deployment_ready=lambda image: image is deployment.image,
            detect=lambda image: 0.99 if image is deployment.image else None,
        ),
        stage=SimpleNamespace(read=lambda image: tuple(map(int, stage[0].split("-")))),
        formation=lambda code, variant=0: resolve_campaign_positions(code, assets, variant=variant),
        board=object(),
        count=SimpleNamespace(read=lambda image: 15),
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
    monkeypatch.setattr(gui.CampaignRetry, "step", lambda *args: (False, None))

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=tmp_path)

    assert deployed == [formation_signature(first), formation_signature(next_stage)]
    assert battles == ["35-35", destination]
    assert editor.variant_for(destination) == expected_variant
    assert not any(event["event"] == "campaign_retry" for event in window.messages.queue)


@pytest.mark.parametrize(
    "fail_once, start_variant, pinball_teams",
    [(False, 0, 0), (True, 0, 0), (False, 1, 0), (True, 0, 3), (False, 1, 3), (False, 0, 1)],
)
def test_campaign_gui_starts_fresh_and_rotates_after_three_losses(
    tmp_path, monkeypatch, fail_once, start_variant, pinball_teams
):
    from gametool.features.campaign import runner as gui
    from gametool.features.campaign.vision import CampaignRetryDetector

    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions("35-35", assets)
    output = tmp_path / "campaign/output"
    output.mkdir(parents=True)
    old = output / "losses.json"
    original = json.dumps({"accounts": {"one": {"losses": 3, "formation": json.dumps(formation_signature(lookup))}}})
    old.write_text(original)
    rebuilt = []
    from gametool.features.campaign.formations import BundledFormationProvider
    provider = BundledFormationProvider(assets)

    pinball = pinball_teams > 0

    def load(stage, variant=0):
        formation = provider.get(35, 36, variant)
        if pinball:
            formation = replace(formation, variants=pinball_teams)
        return FormationLookup(formation, "local", ())

    total = load("35-36").variants
    assert total >= 1
    expected = 3 * total

    def deploy(frame, lookup, *args, **kwargs):
        nonlocal fail_once
        if fail_once and len(rebuilt) == 1:
            fail_once = False
            raise RuntimeError("Reconnect during second team deployment")
        rebuilt.append(formation_signature(lookup))
        return SimpleNamespace(frame=frame, deployed=())

    deployment = Frame(np.full((960, 540, 3), 1, np.uint8), 0.0, 1)
    defeat_image = cv2.imread(str(assets.parent / "tests/fixtures/campaign_defeat_retry_unverified.png"))
    assert defeat_image is not None
    defeat = Frame(defeat_image, 0.0, 2)
    phase = ["defeat"]
    frame_indices = indices(1)
    taps = []
    battles = []
    window = GameToolWindow.__new__(GameToolWindow)
    window.messages = Queue()
    window.campaign_control = DesktopControl()
    window._campaign_editor = CampaignFormationSelection()
    window._campaign_pinball_run = pinball
    now = 0.0

    def wait(seconds):
        nonlocal now
        now += seconds
        return False

    monkeypatch.setattr(gui.time, "monotonic", lambda: now)
    monkeypatch.setattr(window.campaign_control.stop_event, "wait", wait)
    if start_variant:
        window._campaign_editor.load("35-36", load("35-36", start_variant), start_variant)

    class Source:
        raw_width = 1080
        raw_height = 1920

        def __init__(self, adb):
            pass

        def start(self):
            pass

        def latest(self):
            frame = defeat if phase[0] == "defeat" else deployment
            return replace(frame, index=next(frame_indices))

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
        assert len(battles) < expected
        battles.append(window._campaign_editor.variant_for("35-36"))
        if pinball and total == 3 and len(battles) == 5:
            # The second team is now exhausted. A late GUI request cannot revive it.
            spent = (start_variant + 1) % total
            window._campaign_editor.select("35-36", load("35-36", spent), spent, defer=True)
        phase[0] = "defeat"
        return SimpleNamespace(frame=defeat, started=True)

    runtime = SimpleNamespace(
        pinball=SimpleNamespace(
            popup_close=lambda *_: None,
            television=lambda image: None,
        ),
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: image is deployment.image,
            deployment_ready=lambda image: image is deployment.image,
            detect=lambda image: 0.99 if image is deployment.image else None,
        ),
        stage=SimpleNamespace(
            read=lambda image: (35, 36) if image is deployment.image else None,
        ),
        formation=load,
        board=SimpleNamespace(),
        count=SimpleNamespace(),
        game_home_battle=SimpleNamespace(detect=lambda image: None),
        auto_battle=SimpleNamespace(detect=lambda image: False),
        retry_button=CampaignRetryDetector(assets / "campaign/retry_button.png"),
        continue_button=SimpleNamespace(detect=lambda image: None),
        boss=SimpleNamespace(detect=lambda image: None),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    monkeypatch.setattr(gui.sys, "platform", "darwin")
    monkeypatch.setattr(gui, "AdbClient", Adb)
    monkeypatch.setattr(gui, "AdbFrameSource", Source)
    monkeypatch.setattr(gui, "AdbInput", lambda adb, source: SimpleNamespace(tap=tap))
    monkeypatch.setattr(gui, "CampaignRuntimeCache", lambda root: SimpleNamespace(get=lambda: runtime))
    monkeypatch.setattr(gui, "CampaignCardCache", lambda root, profile, assets: object())
    monkeypatch.setattr(
        gui,
        "deploy_formation_direct",
        deploy,
    )
    monkeypatch.setattr(gui, "start_auto_battle", start_battle)

    window.run_campaign_worker(device=(tmp_path / "adb", "one", "AVD"), output=output)

    events = list(window.messages.queue)
    assert {event["event"] for event in events} >= {
        "campaign_retry", "campaign_formation_reused", "campaign_battle"
    }
    retry = [event for event in events if event["event"] == "campaign_retry"]
    if pinball and total > 1:
        assert [event["losses"] for event in retry] == [1] + [1, 2, 3] * (total - 1) + [2, 3]
        assert retry[0]["reason"] == "rotate"
        assert retry[-1]["reason"] == "loss_limit"
    else:
        assert [event["losses"] for event in retry] == [1, 2, 3] * total
        assert [e["reason"] for e in retry] == (
            ["retry", "retry", "rotate"] * (total - 1) + ["retry", "retry", "loss_limit"]
        )
    assert not fail_once
    assert len(battles) == expected
    assert taps == [Point(196, 831)] * (expected + 1)
    order = [(start_variant + i) % total for i in range(expected // 3)]
    expected_order = [i for i in order for _ in range(3)]
    if pinball and total > 1:
        expected_order = [start_variant, *expected_order[3:], start_variant, start_variant]
        order.append(start_variant)
    assert battles == expected_order
    assert rebuilt == [formation_signature(load("35-36", i)) for i in order]
    assert old.read_text() == original


@pytest.mark.parametrize("backend", ["adb", "wgc"])
def test_campaign_uses_android_size_for_roster_even_in_a_smaller_window(
    tmp_path, monkeypatch, backend
):
    from gametool.features.campaign import runner
    from gametool.features.campaign.deployment.deploy import _visible_cards
    from gametool.vision.templates import FrameNormalizer

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_66-14_grass.png"))
    lookup = resolve_campaign_positions("66-14", root / "assets")
    control = DesktopControl()
    centers = []

    class Source:
        raw_width, raw_height = (540, 960) if backend == "wgc" else (720, 1280)

        def __init__(self, *args, **kwargs):
            self.normalizer = FrameNormalizer()

        def start(self):
            pass

        def latest(self):
            return Frame(image, 0, 1)

        def stop(self):
            pass

    def deploy(frame, *args, layout, **kwargs):
        centers.extend(point.x for point in _visible_cards(frame.image, layout) if point.y == 645)
        raise InterruptedError

    runtime = SimpleNamespace(
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: True, deployment_ready=lambda image: True,
            detect=lambda image: 0.99,
        ),
        stage=SimpleNamespace(read=lambda image: (66, 14)),
        formation=lambda stage: lookup,
        board=object(),
        count=SimpleNamespace(read=lambda image: 6),
        save_diagnosis=lambda *args: tmp_path / "diagnosis.json",
    )
    adb = SimpleNamespace(display_density=lambda: 320, framebuffer_size=lambda: (720, 1280))
    monkeypatch.setattr(runner, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(runner, "AdbClient", lambda *args: adb)
    monkeypatch.setattr(runner, "AdbFrameSource", Source)
    monkeypatch.setattr(runner, "WgcSource", Source)
    monkeypatch.setattr(runner, "find_ldplayer_windows", lambda: [SimpleNamespace(hwnd=1)])
    monkeypatch.setattr(runner, "locate_viewport", lambda **kwargs: object())
    monkeypatch.setattr(runner, "PostMessageInput", lambda *args, **kwargs: object())
    device = (tmp_path / "adb", "one", "LDPlayer")
    monkeypatch.setattr(runner, "discover_ldplayer", lambda: device)
    monkeypatch.setattr(runner, "deploy_formation_direct", deploy)
    events = []
    runner.run_campaign(
        control, events.append, cache=SimpleNamespace(get=lambda: runtime),
        device=device if backend == "adb" else None, output=tmp_path, retry_after_error=False,
    )
    assert centers[:5] == [55, 144, 233, 322, 411], events


@pytest.mark.parametrize("missing", [False, True])
def test_campaign_gui_does_not_start_battle_after_failed_first_rebuild(tmp_path, monkeypatch, missing):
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
        home=SimpleNamespace(
            deployment_bar_visible=lambda image: True, deployment_ready=lambda image: True,
            detect=lambda image: 0.99,
        ),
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
        if missing:
            raise gui.MissingTatariError("missing", frame, {"missing": [
                {"name": "Charflutter", "tier": 3}, {"name": "Frostique", "tier": 3}
            ]})
        raise DirectDeploymentError("Final count mismatch", frame, {"expected_count": 15})

    monkeypatch.setattr(gui, "deploy_formation_direct", failed_deployment)
    monkeypatch.setattr(gui, "start_auto_battle", lambda *args: battles.append(True))

    window.run_campaign_worker()

    assert battles == []
    if missing:
        from gametool.ui.tabs.campaign import tab

        assert deployments == [True]
        alerts = [item for item in window.messages.queue if item["event"] == "campaign_missing_tatari"]
        assert len(alerts) == 1
        assert not any(e["event"] in ("campaign_worker_retry", "campaign_retry") for e in window.messages.queue)
        dialogs = []
        window.root = object()
        window.append_log = lambda *args, **kwargs: None
        window.campaign_status_var = SimpleNamespace(set=lambda value: None)
        monkeypatch.setattr(tab.messagebox, "showerror", lambda title, msg, **kw: dialogs.append(msg))
        assert tab.handle_event(window, alerts[0])
        assert len(dialogs) == 1
        assert all(
            x in dialogs[0] for x in ("35-35", f"1/{lookup.variants}", "Charflutter T3", "Frostique T3")
        )
        return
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
