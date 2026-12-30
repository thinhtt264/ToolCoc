from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from gametool.core import Frame, Point
from gametool.features.campaign.retry import CampaignLossTracker, retry_if_defeated
from gametool.features.campaign.vision import CampaignHomeDetector, CampaignStageReader


def test_campaign_loss_tracker_is_per_run_and_stage_and_consumes_each_battle_once():
    tracker = CampaignLossTracker("one")
    original = ((3, 2, "rockwu"),)
    changed = ((3, 3, "rockwu"),)
    tracker.enter("64-67")
    for expected in range(1, 4):
        tracker.started(original)
        assert tracker.defeated("64-67") == expected
        assert tracker.defeated("64-67") is None
    assert tracker.count(original) == 3
    assert tracker.count(changed) == 0
    assert CampaignLossTracker("one").count(original) == 0
    tracker.started(changed)
    assert tracker.defeated("64-68") is None
    tracker.enter("64-68")
    assert tracker.count(original) == 0
    assert tracker.count(changed) == 0


def test_campaign_retry_discovers_stage_after_click(tmp_path, monkeypatch):
    defeat = Frame(np.zeros((960, 540, 3), np.uint8), 0, 1)
    home = Frame(np.ones((960, 540, 3), np.uint8), 1, 2)
    taps = []
    monkeypatch.setattr("gametool.features.campaign.retry.time.sleep", lambda seconds: None)

    result = retry_if_defeated(
        defeat,
        SimpleNamespace(latest=lambda: home),
        SimpleNamespace(tap=taps.append),
        lambda image: Point(196, 831) if image is defeat.image else None,
        lambda image: image is home.image,
        lambda image: (35, 45) if image is home.image else None,
    )

    assert result is not None
    assert result.reason == "retry"
    assert result.stage == "35-45"
    assert result.frame is home
    assert taps == [Point(196, 831)]


def test_campaign_retry_clicks_again_when_button_stays_visible(monkeypatch):
    clock = [0.0]
    defeat = Frame(np.zeros((960, 540, 3), np.uint8), 0, 1)
    home = Frame(np.ones((960, 540, 3), np.uint8), 1, 2)
    taps = []

    def advance(seconds):
        clock[0] += seconds

    monkeypatch.setattr("gametool.features.campaign.retry.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("gametool.features.campaign.retry.time.sleep", advance)

    result = retry_if_defeated(
        defeat,
        SimpleNamespace(latest=lambda: defeat if len(taps) < 2 else home),
        SimpleNamespace(tap=lambda point: taps.append((clock[0], point))),
        lambda image: Point(196, 831) if image is defeat.image else None,
        lambda image: image is home.image,
        lambda image: (32, 10),
    )

    assert result is not None
    assert result.reason == "retry"
    assert result.stage == "32-10"
    assert [point for _, point in taps] == [Point(196, 831)] * 2
    assert taps[1][0] - taps[0][0] >= 2


def test_campaign_retry_verifies_return_to_stage_28_26(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_28-26_top_title.png"))
    assert image is not None
    defeat = Frame(np.zeros_like(image), 0, 1)
    home = Frame(image, 1, 2)
    assets = root / "assets"
    detector = CampaignHomeDetector(assets / "campaign/home_reference.png")
    reader = CampaignStageReader(assets)
    taps = []
    clock = [0.0]

    def advance(seconds):
        clock[0] += seconds

    monkeypatch.setattr("gametool.features.campaign.retry.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("gametool.features.campaign.retry.time.sleep", advance)

    result = retry_if_defeated(
        defeat,
        SimpleNamespace(latest=lambda: home),
        SimpleNamespace(tap=taps.append),
        lambda image: Point(196, 831) if image is defeat.image else None,
        detector.deployment_bar_visible,
        reader.read,
    )

    assert result is not None
    assert (result.reason, result.stage) == ("retry", "28-26")
    assert taps == [Point(196, 831)]


def test_campaign_retry_accepts_deployment_even_when_retry_matches(monkeypatch):
    defeat = Frame(np.zeros((960, 540, 3), np.uint8), 0, 1)
    home = Frame(np.ones((960, 540, 3), np.uint8), 1, 2)
    taps = []
    monkeypatch.setattr("gametool.features.campaign.retry.time.sleep", lambda seconds: None)

    result = retry_if_defeated(
        defeat,
        SimpleNamespace(latest=lambda: home),
        SimpleNamespace(tap=taps.append),
        lambda image: Point(196, 831),
        lambda image: image is home.image,
        lambda image: (37, 25) if image is home.image else None,
    )

    assert result is not None
    assert result.reason == "retry"
    assert result.stage == "37-25"
    assert taps == [Point(196, 831)]
