from pathlib import Path
from types import SimpleNamespace

import cv2
import pytest
from gametool.core import Frame, Point
from gametool.features.campaign.retry import (
    CampaignLossTracker,
    CampaignRetry,
    CampaignRetryTimeout,
)
from gametool.features.campaign.runtime import CampaignRuntime


@pytest.fixture(scope="module")
def runtime():
    return CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")


def image(name):
    result = cv2.imread(str(Path(__file__).with_name("fixtures") / name))
    assert result is not None
    return result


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


def test_retry_waits_for_report_and_rejects_overlapped_deployment(runtime):
    defeat = image("campaign_defeat.png")
    report = image("campaign_pinball_defeat_report.png")
    overlap = image("campaign_47-25_report_over_deployment.jpg")
    clean = image("campaign_47-11_deployment.png")
    assert runtime.retry_button.detect(defeat) == Point(196, 831)
    assert runtime.retry_button.report_retry(defeat) is None
    assert not runtime.retry_button.report_title.match(overlap)
    assert runtime.retry_button.report_visible(overlap)
    assert runtime.home.deployment_bar_visible(overlap)
    assert runtime.stage.read(overlap) == (47, 25)
    assert not runtime.home.deployment_ready(overlap)

    taps = []
    controller = SimpleNamespace(tap=taps.append)
    retry = CampaignRetry()
    for index, screen in enumerate((defeat, defeat, report, defeat, report, report), 1):
        frame = Frame(screen, index, index)
        assert retry.step(frame, index, runtime, controller) == (True, None)
        if index == 3:
            assert retry.step(frame, index + 0.5, runtime, controller) == (True, None)
        assert len(taps) == (1 if index == 6 else 0)

    # A partially covered report interrupts the clean-screen streak.
    for index, screen in enumerate((overlap, clean, overlap, clean), 7):
        assert retry.step(Frame(screen, index, index), index, runtime, controller) == (True, None)
    assert retry.step(Frame(clean, 11, 11), 11, runtime, controller) == (False, "47-11")
    assert taps == [Point(313, 844)]


@pytest.mark.parametrize(
    "result, point, delay",
    [
        ("campaign_pinball_defeat_report.png", Point(313, 844), 0),
        ("campaign_defeat_retry_unverified.png", Point(196, 831), 2),
    ],
)
def test_retry_clicks_again_only_after_the_button_is_reconfirmed(runtime, result, point, delay):
    screen = image(result)
    clean = image("campaign_stage_28-26_top_title.png")
    taps = []
    controller = SimpleNamespace(tap=taps.append)
    retry = CampaignRetry()
    if delay:
        assert retry.step(Frame(screen, 0, 1), 0, runtime, controller) == (True, None)
    candidate = Frame(screen, delay, 2)
    assert retry.step(candidate, delay, runtime, controller) == (True, None)
    assert retry.step(candidate, delay + 0.25, runtime, controller) == (True, None)
    assert taps == []
    for index, offset in enumerate((0.5, 1, 1.5, 2.5), 3):
        now = delay + offset
        assert retry.step(Frame(screen, now, index), now, runtime, controller) == (True, None)
        assert taps == [point] * (2 if index == 6 else 1)
    assert retry.step(Frame(clean, delay + 3, 7), delay + 3, runtime, controller) == (True, None)
    assert retry.step(Frame(clean, delay + 4, 8), delay + 4, runtime, controller) == (False, "28-26")


@pytest.mark.parametrize("clicked", [False, True])
def test_retry_timeout_names_the_unconfirmed_step(runtime, clicked):
    screen = image(
        "campaign_pinball_defeat_report.png" if clicked
        else "campaign_47-25_report_over_deployment.jpg"
    )
    taps = []
    retry = CampaignRetry()
    controller = SimpleNamespace(tap=taps.append)
    retry.step(Frame(screen, 1, 1), 1, runtime, controller)
    retry.step(Frame(screen, 2, 2), 2, runtime, controller)
    expected = "đóng và bàn triển khai" if clicked else "nút Thử Lại sẵn sàng"
    with pytest.raises(CampaignRetryTimeout, match=expected):
        retry.step(Frame(screen, 18, 3), 18, runtime, controller)
    assert len(taps) == int(clicked)
