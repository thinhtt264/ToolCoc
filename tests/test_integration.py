from pathlib import Path

import cv2
import numpy as np
import pytest
from gametool.cli import diagnose_frame, main
from gametool.config import FlowConfig, compile_flow, load_flow
from gametool.core import Frame, Point
from gametool.features.artifact_adventure.engine import ClickGate, GatedInput


class Clock:
    time = 0.0

    def now(self):
        return self.time


class Input:
    def tap(self, point: Point):
        raise AssertionError("diagnostic must not click")


def test_artifact_flow_compiles_and_diagnoses_cropped_template():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    compile_flow(flow, root / "assets", GatedInput(Input(), ClickGate(Clock())), Clock())
    template = cv2.imread(str(root / "assets/btn_start.png"))
    frame = np.zeros((960, 540, 3), np.uint8)
    frame[200:302, 100:338] = template
    report = diagnose_frame(frame, flow, root / "assets")
    assert report["screens"]["init"]["found"] is True
    assert report["screens"]["init"]["center"] == [219, 251]
    assert report["screens"]["init"]["click"] == [219, 251]


def test_init_detects_button_at_native_pixel_8a_scale():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    original = cv2.imread(str(root / "assets/btn_start.png"))
    button = cv2.resize(original, (125, 54), interpolation=cv2.INTER_AREA)
    frame = np.zeros((1200, 540, 3), np.uint8)
    frame[1034:1088, 264:389] = button

    result = diagnose_frame(frame, flow, root / "assets")["screens"]["init"]

    assert result["found"] is True
    assert result["click"] == [326, 1061]


def test_advance_detects_button_at_native_pixel_8a_scale():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    original = cv2.imread(str(root / "assets/btn_advance.png"))
    button = cv2.resize(original, (88, 20), interpolation=cv2.INTER_AREA)
    frame = np.zeros((1200, 540, 3), np.uint8)
    frame[1058:1078, 227:315] = button

    result = diagnose_frame(frame, flow, root / "assets")["screens"]["advance"]

    assert result["found"] is True
    assert result["click"] == [271, 1023]


def test_advance_detects_real_ldplayer_text_crop():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    crop = cv2.imread(str(root / "tests/advance_ldplayer.png"))
    image = np.zeros((960, 540, 3), np.uint8)
    image[818:838, 227:315] = crop

    result = diagnose_frame(image, flow, root / "assets")["screens"]["advance"]

    assert result["found"] is True
    assert [candidate["found"] for candidate in result["candidates"]] == [False, True]
    assert result["candidates"][1]["score"] >= 0.95
    assert result["candidates"][1]["rect"] == [227, 818, 88, 20]
    assert result["click"] == [271, 783]


def test_advance_ignores_matching_text_outside_button_region():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    original = cv2.imread(str(root / "assets/btn_advance.png"))
    crop = cv2.resize(original, (88, 20), interpolation=cv2.INTER_AREA)
    image = np.zeros((960, 540, 3), np.uint8)
    image[300:320, 227:315] = crop

    result = diagnose_frame(image, flow, root / "assets")["screens"]["advance"]

    assert result["found"] is False


def test_detect_any_uses_second_template_when_first_rejects():
    root = Path(__file__).resolve().parents[1]
    flow = FlowConfig.model_validate(
        {
            "module": "test",
            "screens": {
                "advance": {
                    "detect_any": [
                        {"template": "btn_advance.png", "scales": [0.52], "threshold": 0.99},
                        {"template": "btn_advance.png", "scales": [0.54], "threshold": 0.90},
                    ],
                    "action": {"type": "click"},
                }
            },
        }
    )
    original = cv2.imread(str(root / "assets/btn_advance.png"))
    crop = cv2.resize(original, (90, 20), interpolation=cv2.INTER_AREA)
    image = np.zeros((960, 540, 3), np.uint8)
    image[818:838, 227:317] = crop
    report = diagnose_frame(image, flow, root / "assets")["screens"]["advance"]
    clicks: list[Point] = []

    class RecordingInput:
        def tap(self, point: Point) -> None:
            clicks.append(point)

        def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
            raise AssertionError("advance should only tap")

    clock = Clock()
    runner = compile_flow(
        flow,
        root / "assets",
        GatedInput(RecordingInput(), ClickGate(clock, jitter=(0, 0))),
        clock,
    )
    runner.process(Frame(image, 0.0, 1))

    assert report["found"] is True
    assert [candidate["found"] for candidate in report["candidates"]] == [False, True]
    assert clicks == [Point(272, 828)]


def test_claim_now_detects_popup_at_native_pixel_8a_scale():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    original = cv2.imread(str(root / "assets/btn_claim_now.png"))
    button = cv2.resize(original, (152, 34), interpolation=cv2.INTER_AREA)
    frame = np.zeros((1200, 540, 3), np.uint8)
    frame[1110:1144, 195:347] = button

    result = diagnose_frame(frame, flow, root / "assets")["interrupts"]["claim_now"]

    assert result["found"] is True
    assert result["rect"] == [195, 1110, 152, 34]


def test_stall_menu_interrupt_clicks_continue_button():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    button = cv2.imread(str(root / "assets/btn_resume_stall.png"))
    frame = np.zeros((1200, 540, 3), np.uint8)
    frame[1026:1131, 210:330] = button
    clicks: list[Point] = []

    class RecordingInput:
        def tap(self, point: Point) -> None:
            clicks.append(point)

        def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
            raise AssertionError("stall menu should only tap")

    clock = Clock()
    runner = compile_flow(
        flow, root / "assets", GatedInput(RecordingInput(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.process(Frame(frame, 0.0, 1))

    assert clicks == [Point(270, 1058)]
    assert runner.events[0]["event"] == "interrupt"
    assert runner.events[0]["name"] == "resume_stall"


def test_bench_reports_runtime_route_and_exhaustive_cost(tmp_path: Path, capsys):
    root = Path(__file__).resolve().parents[1]
    image = np.zeros((960, 540, 3), np.uint8)
    image[200:302, 100:338] = cv2.imread(str(root / "assets/btn_start.png"))
    path = tmp_path / "frame.png"
    cv2.imwrite(str(path), image)
    assert (
        main(
            [
                "--config",
                str(root / "config/artifact_adventure.yaml"),
                "--assets",
                str(root / "assets"),
                "bench",
                "--image",
                str(path),
                "--iterations",
                "2",
            ]
        )
        == 0
    )
    output = capsys.readouterr().out
    assert '"runtime_route_mean_ms"' in output
    assert '"exhaustive_mean_ms"' in output


def test_cli_accepts_config_and_asset_paths_after_subcommand(tmp_path: Path, capsys):
    root = Path(__file__).resolve().parents[1]
    image = np.zeros((960, 540, 3), np.uint8)
    image[200:302, 100:338] = cv2.imread(str(root / "assets/btn_start.png"))
    path = tmp_path / "frame.png"
    cv2.imwrite(str(path), image)
    result = main(
        [
            "diagnose",
            "--config",
            str(root / "config/artifact_adventure.yaml"),
            "--assets",
            str(root / "assets"),
            "--image",
            str(path),
        ]
    )
    assert result == 0
    assert '"found": true' in capsys.readouterr().out


@pytest.mark.parametrize(
    "asset,scale,position,screen",
    [
        ("btn_advance.png", 0.54, (227, 818), "advance"),
        ("tap_continue.png", 0.97, (120, 880), "tap_continue"),
        ("btn_accept.png", 0.54, (200, 300), "accept"),
        ("btn_claim_now.png", 0.54, (200, 300), "claim_now"),
    ],
)
def test_supplied_crop_is_detected_at_configured_scale(asset, scale, position, screen):
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    original = cv2.imread(str(root / "assets" / asset))
    crop = cv2.resize(
        original,
        (round(original.shape[1] * scale), round(original.shape[0] * scale)),
        interpolation=cv2.INTER_AREA,
    )
    image = np.zeros((960, 540, 3), np.uint8)
    x, y = position
    image[y : y + crop.shape[0], x : x + crop.shape[1]] = crop
    report = diagnose_frame(image, flow, root / "assets")
    if screen == "claim_now":
        assert report["interrupts"][screen]["found"] is True
        assert report["screens"]["accept"]["found"] is False
    else:
        assert report["screens"][screen]["found"] is True
        if screen == "accept":
            assert report["interrupts"]["claim_now"]["found"] is False


def test_choice_uses_color_relative_to_fight_crop():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    image = np.zeros((960, 540, 3), np.uint8)
    for name, x in (("btn_retreat.png", 100), ("btn_fight.png", 300)):
        original = cv2.imread(str(root / "assets" / name))
        crop = cv2.resize(
            original,
            (round(original.shape[1] * 0.54), round(original.shape[0] * 0.54)),
            interpolation=cv2.INTER_AREA,
        )
        image[620 : 620 + crop.shape[0], x : x + crop.shape[1]] = crop
    image[710:738, 270:467] = (104, 225, 176)
    report = diagnose_frame(image, flow, root / "assets")
    assert report["screens"]["choice"]["found"] is True
    assert report["screens"]["choice"]["color"]["label"] == "green"
    assert report["screens"]["choice"]["click"][0] > 300


def test_real_native_green_choice_selects_fight():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    crop = cv2.imread(str(root / "tests/choice_green_native.png"))
    image = np.zeros((1200, 540, 3), np.uint8)
    image[840:1128] = crop

    choice = diagnose_frame(image, flow, root / "assets")["screens"]["choice"]

    assert choice["found"] is True
    assert choice["color"]["label"] == "green"
    assert choice["click"] == [392, 983]


def test_real_yellow_choice_is_classified_yellow():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    crop = cv2.imread(str(root / "tests/choice_yellow_native.jpg"))
    crop = cv2.resize(crop, (540, round(crop.shape[0] * 540 / crop.shape[1])))
    image = np.zeros((1200, 540, 3), np.uint8)
    image[780 : 780 + crop.shape[0]] = crop

    choice = diagnose_frame(image, flow, root / "assets")["screens"]["choice"]

    assert choice["found"] is True
    assert choice["color"]["label"] == "yellow"


@pytest.mark.parametrize(
    ("mode", "retreat"),
    [("yellow", True), ("red", False), ("never", False)],
)
def test_real_yellow_choice_obeys_retreat_mode(mode: str, retreat: bool):
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    crop = cv2.imread(str(root / "tests/choice_yellow_native.jpg"))
    crop = cv2.resize(crop, (540, round(crop.shape[0] * 540 / crop.shape[1])))
    image = np.zeros((1200, 540, 3), np.uint8)
    image[780 : 780 + crop.shape[0]] = crop
    clicks: list[Point] = []

    class RecordingInput:
        def tap(self, point: Point) -> None:
            clicks.append(point)

        def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
            raise AssertionError("choice should only tap")

    clock = Clock()
    runner = compile_flow(
        flow,
        root / "assets",
        GatedInput(RecordingInput(), ClickGate(clock, jitter=(0, 0))),
        clock,
    )
    runner.retreat_at = mode

    runner.process(Frame(image, 0, 1))

    assert len(clicks) == 1
    assert (clicks[0].x < 270) is retreat


def test_real_red_choice_remains_classified_red():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    crop = cv2.imread(str(root / "assets/photo_2026-11-14_16-05-09.jpg"))
    crop = cv2.resize(crop, (540, round(crop.shape[0] * 540 / crop.shape[1])))
    image = np.zeros((1200, 540, 3), np.uint8)
    image[760 : 760 + crop.shape[0]] = crop

    choice = diagnose_frame(image, flow, root / "assets")["screens"]["choice"]

    assert choice["found"] is True
    assert choice["color"]["label"] == "red"
    assert choice["click"][0] < 270


@pytest.mark.parametrize(
    ("milestone_reward", "legacy_flow"), [(False, False), (True, False), (True, True)]
)
def test_adventure_accept_finishes_after_returning_to_start(milestone_reward, legacy_flow):
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    if legacy_flow:
        flow.screens["accept"].session_end = True
        flow.screens["accept"].next = []
    crop = cv2.imread(str(root / "tests/accept_native.png"))
    result = np.zeros((960, 540, 3), np.uint8)
    result[800:920] = crop
    clicks: list[Point] = []

    class RecordingInput:
        def tap(self, point: Point) -> None:
            clicks.append(point)

        def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
            raise AssertionError("accept should only tap")

    clock = Clock()
    runner = compile_flow(
        flow, root / "assets", GatedInput(RecordingInput(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.process(Frame(result, 0.0, 1))

    assert len(clicks) == 1
    assert 195 <= clicks[0].x <= 345
    assert 869 <= clicks[0].y <= 904
    assert runner.events[0]["screen"] == "accept"
    if milestone_reward:
        popup = cv2.imread(str(root / "tests/fixtures/artifact_adventure_milestone_reward.jpg"))
        clock.time = 0.5
        runner.process(Frame(popup, clock.time, 2))
        assert len(clicks) == 1
        clock.time = 1.0
        runner.process(Frame(popup, clock.time, 3))
        assert len(clicks) == 2
        assert 190 <= clicks[-1].x <= 345
        assert 848 <= clicks[-1].y <= 885
        assert runner.events[-1]["name"] == "claim_now"

    assert runner.finished is False
    home = np.zeros_like(result)
    home[200:302, 100:338] = cv2.imread(str(root / "assets/btn_start.png"))
    clock.time = 2.0
    runner.process(Frame(home, clock.time, 4))

    assert runner.finished is True
    assert runner.finished_reason == "returned_to_start"
    assert len(clicks) == (2 if milestone_reward else 1)


def test_diagnose_shows_candidate_score_when_below_threshold():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    image = np.random.default_rng(44).integers(0, 256, (960, 540, 3), dtype=np.uint8)
    result = diagnose_frame(image, flow, root / "assets")["screens"]["init"]
    assert result["found"] is False
    assert result["candidates"][0]["score"] < 0.9
    assert result["candidates"][0]["reason"] == "score below threshold"
    assert len(result["candidates"][0]["rect"]) == 4


def test_real_red_choice_crop_routes_to_retreat():
    root = Path(__file__).resolve().parents[1]
    flow = load_flow(root / "config/artifact_adventure.yaml", root / "assets")
    sample = cv2.imread(str(root / "assets/photo_2026-11-14_16-05-09.jpg"))
    sample = cv2.resize(
        sample, (540, round(sample.shape[0] * 540 / sample.shape[1])), interpolation=cv2.INTER_AREA
    )
    image = np.zeros((960, 540, 3), np.uint8)
    image[450 : 450 + sample.shape[0]] = sample
    choice = diagnose_frame(image, flow, root / "assets")["screens"]["choice"]
    assert choice["found"] is True
    assert choice["color"]["label"] == "red"
    assert choice["click"][0] < 270
