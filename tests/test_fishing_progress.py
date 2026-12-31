from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.config import compile_flow, load_flow
from gametool.core import Frame, Match, Rect
from gametool.features.artifact_adventure.engine import ClickGate, GatedInput
from gametool.features.fishing.runner import (
    FishingBaitBudget,
    FishingBaitReader,
    FishingProgressDetector,
    FishingResultDetector,
    FishingRunner,
    FishingTimingPredictor,
    ProgressObservation,
)
from gametool.vision.templates import FrameNormalizer


def progress_with_yellow(left: int, right: int):
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/fishing_progress_avd.png"))
    assert image is not None
    cv2.rectangle(image, (157, 637), (407, 652), (115, 80, 50), -1)
    cv2.rectangle(image, (left, 637), (right, 652), (0, 220, 255), -1)
    return image


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [("fishing_avd_home.png", 2226), ("fishing_home.jpg", 2230)],
)
def test_fishing_bait_reader_reads_home_count_and_multiplier(fixture, expected):
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures" / fixture))
    assert image is not None
    if fixture.endswith(".jpg"):
        image = image[180:1204]
    image = FrameNormalizer().normalize(cv2.resize(image, (1080, 1920)))
    clock = type("Clock", (), {"now": lambda self: 0.0})()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")

    class Input:
        def tap(self, point):
            pass

    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    cast = runner.screens["init"]["detectors"][0].detect(Frame(image, 0, 1))
    assert cast is not None
    reader = FishingBaitReader()
    assert reader.read(image, cast.rect) == expected
    assert reader.multiplier(image, cast.rect) == 1


def test_fishing_bait_reader_accepts_narrow_ones_from_pause_capture():
    counter = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_bait_211.png"))
    assert counter is not None
    image = cv2.copyMakeBorder(counter, 848, 85, 246, 214, cv2.BORDER_CONSTANT)

    assert FishingBaitReader().read(image, Rect(189, 703, 156, 156)) == 211


def test_fishing_bait_reader_reads_532_from_small_window_capture():
    image = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_pause_bait_532.png"))
    assert image is not None

    assert FishingBaitReader().read(image, Rect(189, 703, 156, 156)) == 532


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("fishing_bait_1696_unreadable.png", 1696),
        ("fishing_bait_1695_unreadable.png", 1695),
        ("fishing_bait_825_unreadable.png", 825),
        ("fishing_bait_435_unreadable.png", 435),
        ("fishing_bait_80_pause.png", 80),
    ],
)
def test_fishing_bait_reader_reads_production_pause_capture(fixture, expected):
    image = cv2.imread(str(Path(__file__).parent / "fixtures" / fixture))
    assert image is not None

    assert FishingBaitReader().read(image, Rect(189, 703, 156, 156)) == expected


def test_fishing_bait_reader_reads_20_from_emulator_screenshot():
    image = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_bait_20_emulator.jpg"))
    assert image is not None
    game = FrameNormalizer().normalize(image[40:1028, :556])
    reader = FishingBaitReader()

    assert reader.read(game, Rect(189, 703, 156, 156)) == 20
    assert reader.multiplier(game, Rect(189, 703, 156, 156)) == 5


@pytest.mark.parametrize(
    ("fixture", "expected", "brightness", "quality"),
    [
        ("fishing_bait_1696_unreadable.png", 1696, 0.85, 55),
        ("fishing_bait_1695_unreadable.png", 1695, 0.85, 55),
        ("fishing_bait_435_unreadable.png", 435, 0.85, 55),
        ("fishing_bait_435_unreadable.png", 435, 1.0, 85),
    ],
)
def test_fishing_bait_reader_reads_rescaled_capture(fixture, expected, brightness, quality):
    image = cv2.imread(str(Path(__file__).parent / "fixtures" / fixture))
    assert image is not None
    image = FrameNormalizer().normalize(
        cv2.resize(cv2.convertScaleAbs(image, alpha=brightness), (824, 1464))
    )
    encoded, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert encoded
    image = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)

    assert FishingBaitReader().read(image, Rect(189, 703, 156, 156)) == expected


def test_fishing_bait_reader_keeps_closed_four_glyph():
    canvas = np.zeros((30, 25), dtype=np.uint8)
    cv2.putText(canvas, "4", (2, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, 255, 1, cv2.LINE_AA)
    binary = (canvas > 170).astype(np.uint8)
    rows, columns = np.where(binary)
    glyph = binary[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]
    image = np.zeros((960, 540, 3), dtype=np.uint8)
    image[855 : 855 + glyph.shape[0], 256 : 256 + glyph.shape[1]] = glyph[:, :, None] * 255

    assert FishingBaitReader().read(image, Rect(189, 703, 156, 156)) == 4


@pytest.mark.parametrize(
    ("fixture", "expected"),
    [
        ("fishing_bait_1696_unreadable.png", 1696),
        ("fishing_bait_1695_unreadable.png", 1695),
        ("fishing_bait_825_unreadable.png", 825),
        ("fishing_bait_435_unreadable.png", 435),
        ("fishing_bait_80_pause.png", 80),
    ],
)
def test_fishing_init_accepts_production_bait_before_casting(fixture, expected):
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures" / fixture))
    assert image is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)
    for index, timestamp in enumerate((0.0, 0.1, 0.2), start=1):
        clock.value = timestamp
        runner.process(Frame(image, timestamp, index))

    assert runner.paused_reason is None
    assert runner.bait_budget.remaining == expected
    assert len(taps) == 1


@pytest.mark.parametrize(
    ("fixture", "bait", "multiplier"),
    [
        ("fishing_pause_bait_532.png", 532, 1),
        ("fishing_multiplier_x200_pause.png", 3040, 200),
    ],
)
def test_fishing_init_confirms_bait_before_casting(fixture, bait, multiplier):
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures" / fixture))
    assert home is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)

    runner.process(Frame(home, 0, 1))
    assert runner.paused_reason is None
    assert taps == []
    clock.value = 0.1
    runner.process(Frame(home, 0.1, 2))

    assert runner.paused_reason is None
    assert runner.bait_budget.remaining == bait
    assert [e["value"] for e in runner.events if e["event"] == "fishing_multiplier"] == [multiplier]
    assert len(taps) == 1
    clock.value = 0.2
    runner.process(Frame(home, 0.2, 3))

    assert runner.bait_budget.remaining == bait
    assert len(taps) == 1
    assert len([event for event in runner.events if event["event"] == "bait_count" and not event["estimated"]]) == 1


def test_fishing_init_pauses_only_after_bait_stays_unreadable():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_pause_bait_532.png"))
    assert home is not None
    home[848:875, 246:326] = 0

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            raise AssertionError("cast while bait is unknown")

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)

    runner.process(Frame(home, 0, 1))
    assert runner.paused_reason is None
    clock.value = 3.1
    runner.process(Frame(home, 3.1, 2))
    assert runner.paused_reason == "fishing bait count unreadable"


def test_fishing_init_confirms_bait_on_slow_adb_frames():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_pause_bait_532.png"))
    assert home is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)

    for index, timestamp in enumerate((0.0, 0.547, 1.094, 1.641), start=1):
        clock.value = timestamp
        runner.process(Frame(home, timestamp, index))

    assert runner.paused_reason is None
    # The one-second input gate must not consume the retry on the third frame.
    assert [e["at"] for e in runner.events if e["event"] == "click"] == [0.547, 1.641]
    assert len(taps) == 2
    assert runner.bait_budget.remaining == 532


def test_fishing_init_waits_for_unreadable_multiplier_then_uses_clear_frames():
    root = Path(__file__).resolve().parents[1]
    unclear = cv2.imread(str(root / "tests/fixtures/fishing_pause_multiplier_x3.png"))
    clear = cv2.imread(str(root / "tests/fixtures/fishing_multiplier_x3_clear.png"))
    assert unclear is not None and clear is not None

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def __init__(self):
            self.taps = []

        def tap(self, point):
            self.taps.append(point)

    clock = Clock()
    control = Input()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(control, ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)

    for index, (time, image) in enumerate(
        ((0.0, unclear), (0.1, clear), (0.2, clear), (0.3, clear)), 1
    ):
        clock.value = time
        runner.process(Frame(image, time, index))

    assert runner.paused_reason is None
    assert runner.bait_budget.remaining == 512
    assert any(event["event"] == "fishing_multiplier" and event["value"] == 3 for event in runner.events)
    assert len(control.taps) == 1


def test_fishing_init_pauses_when_multiplier_never_becomes_readable():
    root = Path(__file__).resolve().parents[1]
    unclear = cv2.imread(str(root / "tests/fixtures/fishing_pause_multiplier_x3.png"))
    assert unclear is not None

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            raise AssertionError("cast while multiplier is unknown")

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)

    runner.process(Frame(unclear, 0, 1))
    assert runner.paused_reason is None
    clock.value = 0.1
    runner.process(Frame(unclear, 0.1, 2))
    clock.value = 3.2
    runner.process(Frame(unclear, 3.2, 3))
    assert runner.paused_reason == "fishing multiplier unreadable"


def test_fishing_bait_reader_ignores_cast_decoration_around_210():
    image = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_cast_210.png"))
    assert image is not None
    reader = FishingBaitReader()

    assert reader.read(image, Rect(0, 0, 156, 156)) == 210
    assert reader.multiplier(image, Rect(0, 0, 156, 156)) == 1


def test_fishing_bait_reader_reads_three_digit_multiplier():
    badge = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_multiplier_100.png"))
    assert badge is not None
    image = cv2.copyMakeBorder(badge, 17, 0, 153, 0, cv2.BORDER_CONSTANT)

    assert FishingBaitReader().multiplier(image, Rect(0, 0, 156, 156)) == 100


@pytest.mark.parametrize("offset", [-2, 0, 2])
def test_fishing_multiplier_reads_wide_leading_digit_with_cast_offset(offset):
    image = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_multiplier_x200_pause.png"))
    assert image is not None
    assert FishingBaitReader().multiplier(image, Rect(189 + offset, 703, 156, 156)) == 200


@pytest.mark.parametrize("missing_column", [24, 36])
def test_fishing_multiplier_rejects_partial_three_digit_badge(missing_column):
    badge = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_multiplier_100.png"))
    assert badge is not None
    badge[:, missing_column : missing_column + 10] = 0
    image = cv2.copyMakeBorder(badge, 17, 0, 153, 0, cv2.BORDER_CONSTANT)

    assert FishingBaitReader().multiplier(image, Rect(0, 0, 156, 156)) is None


def test_fishing_budget_uses_game_multiplier_and_stops_at_or_below_limit():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    assert home is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    class Reader:
        count = 1000

        def read(self, image, cast_button):
            return self.count

        def multiplier(self, image, cast_button):
            return 100

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")

    def make_runner():
        return compile_flow(
            flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
        )

    budget = FishingBaitBudget(Reader(), 900)
    runner = make_runner()
    runner.bait_budget = budget
    for index, timestamp in enumerate((0, 0.1, 0.2), start=1):
        clock.value = timestamp
        runner.process(Frame(home, timestamp, index))

    assert len(taps) == 1
    assert budget.remaining == 1000
    assert not [event for event in runner.events if event["event"] == "fishing_multiplier_switch"]

    following = make_runner()
    following.bait_budget = budget
    budget.reader.count = 900
    for index, timestamp in enumerate((6, 6.1), 1):
        clock.value = timestamp
        following.process(Frame(home, timestamp, index))
    assert following.finished_reason == "bait_limit"
    assert len(taps) == 1


def test_fishing_budget_pauses_if_game_multiplier_exceeds_rods():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_bait_37_x50_pause.png"))
    assert home is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)
    for index, timestamp in enumerate((0, 0.1, 0.2), start=1):
        clock.value = timestamp
        runner.process(Frame(home, timestamp, index))

    assert runner.paused_reason == "fishing x50 requires 50 rods; available 37"
    assert taps == []


def test_fishing_budget_rechecks_game_count_after_cast_retry():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    assert home is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    class Reader:
        reads = 0

        def read(self, image, cast_button):
            self.reads += 1
            return 20

        def multiplier(self, image, cast_button):
            return 5

    clock = Clock()
    reader = Reader()
    budget = FishingBaitBudget(reader, 0)
    flow = load_flow(root / "config/fishing.yaml", root / "assets")

    def make_runner():
        runner = compile_flow(
            flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
        )
        runner.bait_budget = budget
        return runner

    first = make_runner()
    for index, timestamp in enumerate((0, 0.1, 0.2, 5.3), 1):
        clock.value = timestamp
        first.process(Frame(home, timestamp, index))
    assert len(taps) == 2
    assert budget.remaining == 20
    assert [event["count"] for event in first.events if event["event"] == "bait_count"] == [20]

    budget.remaining = 0
    second = first.new_round()
    for index, timestamp in enumerate((6, 6.1, 6.2), 1):
        clock.value = timestamp
        second.process(Frame(home, timestamp, index))

    assert reader.reads == 4
    assert second.finished_reason is None
    assert [event["count"] for event in second.events if event["event"] == "bait_count"] == [20]


@pytest.mark.parametrize("timing_clicks", [0, 2])
def test_fishing_timeout_banner_waits_for_round_end_after_recent_progress(timing_clicks):
    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/fishing_timeout_before.png"))
    banner = cv2.imread(str(root / "tests/fixtures/fishing_timeout_banner.png"))
    assert before is not None and banner is not None

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            raise AssertionError("unexpected click during timeout transition")

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.timing_clicks = timing_clicks
    runner.last_clicked_screen = "timing" if timing_clicks else "bite"
    runner.timing_armed = False
    runner.process(Frame(before, 0, 1))
    assert runner.last_progress_at == 0
    runner.progress_wait_since = -11

    clock.value = 0.6
    runner.process(Frame(banner, 0.6, 2))
    assert runner.paused_reason is None
    assert not runner.finished

    clock.value = 10.1
    runner.process(Frame(banner, 10.1, 3))
    assert runner.finished_reason == "timing_complete"


def test_fishing_progress_reappearing_after_gap_starts_a_new_timing_wait():
    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/fishing_timeout_before.png"))
    banner = cv2.imread(str(root / "tests/fixtures/fishing_timeout_banner.png"))
    assert before is not None and banner is not None

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            raise AssertionError("unexpected click while timing is uncertain")

    class Predictor:
        uncertainty = float("inf")

        def predict(self, observation, observed_at, now):
            return None

        def reset(self):
            pass

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.predictor = Predictor()
    runner.timing_armed = False
    runner.process(Frame(before, 0, 1))
    runner.progress_wait_since = -11
    clock.value = 2
    runner.process(Frame(banner, 2, 2))
    clock.value = 2.1
    runner.process(Frame(before, 2.1, 3))

    assert runner.paused_reason is None
    assert runner.progress_wait_since == 2.1


@pytest.mark.parametrize(
    ("fixture", "yellow", "marker"),
    [
        ("fishing_progress.jpg", (160, 290), (380, 420)),
        ("fishing_progress_avd.png", (260, 390), (195, 235)),
    ],
)
def test_progress_detector_finds_moving_marker_and_yellow_on_real_frames(fixture, yellow, marker):
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures" / fixture))
    assert image is not None
    if image.shape[1] != 540:
        image = FrameNormalizer().normalize(image)

    observation = FishingProgressDetector(root / "assets").observe(image)

    assert observation is not None
    assert yellow[0] <= observation.yellow_left <= observation.yellow_right <= yellow[1]
    assert marker[0] <= observation.marker_left <= observation.marker_right <= marker[1]
    assert not observation.ready


@pytest.mark.parametrize(
    ("yellow", "ready"),
    [((350, 365), False), ((225, 245), False), ((205, 229), True)],
)
def test_progress_detector_uses_yellow_at_any_position_and_length(yellow, ready):
    root = Path(__file__).resolve().parents[1]
    observation = FishingProgressDetector(root / "assets").observe(progress_with_yellow(*yellow))

    assert observation is not None
    assert observation.ready is ready


def test_timing_predictor_uses_velocity_and_input_delay():
    predictor = FishingTimingPredictor()
    assert predictor.predict(ProgressObservation(240, 280, 195, 205, 170, 400), 0.0, 0.0) is None
    position = predictor.predict(ProgressObservation(240, 280, 212, 222, 170, 400), 0.1, 0.26)
    assert position is not None and 245 <= position <= 250


def test_timing_predictor_is_ready_after_two_frames_without_learning_a_lap():
    predictor = FishingTimingPredictor()
    predictor.predict(ProgressObservation(240, 280, 195, 205, 170, 400), 0.0, 0.0)
    position = predictor.predict(ProgressObservation(240, 280, 212, 222, 170, 400), 0.1, 0.23)
    assert position is not None
    assert 240 <= position <= 280


def test_timing_predictor_schedules_narrow_zone_before_marker_enters_it():
    predictor = FishingTimingPredictor()
    predictor.predict(ProgressObservation(250, 262, 195, 205, 170, 400), 0.0, 0.0)
    predictor.predict(ProgressObservation(250, 262, 212, 222, 170, 400), 0.1, 0.1)
    delay = predictor.next_center_delay(ProgressObservation(250, 262, 212, 222, 170, 400), 0.1)
    assert delay is not None and 0.15 <= delay <= 0.25


def test_timing_predictor_uses_recorded_178_pixels_per_second():
    predictor = FishingTimingPredictor()
    predictor.predict(ProgressObservation(360, 390, 195, 205, 170, 400), 0.0, 0.0)
    position = predictor.predict(ProgressObservation(360, 390, 284, 294, 170, 400), 0.5, 1.0)
    assert position is not None and 379 <= position <= 381


def test_timing_predictor_reflects_marker_at_bar_end():
    predictor = FishingTimingPredictor()
    predictor.predict(ProgressObservation(370, 395, 375, 385, 170, 400), 0.0, 0.0)
    position = predictor.predict(ProgressObservation(370, 395, 391, 399, 170, 400), 0.1, 0.18)
    assert position is not None and 385 <= position <= 395


def test_timing_predictor_keeps_speed_when_marker_reverses_at_limit():
    predictor = FishingTimingPredictor()
    predictor.predict(ProgressObservation(200, 280, 370, 390, 170, 400), 0.0, 0.0)
    predictor.predict(ProgressObservation(200, 280, 390, 410, 170, 400), 0.1, 0.1)
    forecast = predictor.predict(ProgressObservation(200, 280, 382, 402, 170, 400), 0.2, 0.25)
    assert forecast is not None and 379 <= forecast <= 382


def test_timing_predictor_expands_uncertainty_after_unexpected_motion():
    predictor = FishingTimingPredictor()
    predictor.predict(ProgressObservation(200, 280, 190, 210, 170, 400), 0.0, 0.0)
    predictor.predict(ProgressObservation(200, 280, 210, 230, 170, 400), 0.1, 0.1)
    predictor.predict(ProgressObservation(200, 280, 240, 260, 170, 400), 0.2, 0.2)
    assert predictor.uncertainty >= 10


def test_timing_predictor_fits_bouncing_motion_from_sparse_frames():
    predictor = FishingTimingPredictor()

    def position(time_s):
        travel = (200 + 170 * time_s - 170) % 460
        return 170 + min(travel, 460 - travel)

    for time_s in (0.0, 0.8, 1.6, 2.4):
        center = round(position(time_s))
        predictor.predict(
            ProgressObservation(240, 300, center - 10, center + 10, 170, 400),
            time_s,
            time_s + 0.6,
        )
    center = round(position(3.2))
    forecast = predictor.predict(
        ProgressObservation(240, 300, center - 10, center + 10, 170, 400),
        3.2,
        3.8,
    )
    assert forecast is not None
    assert abs(forecast - position(3.8)) < 15


def test_fishing_runner_clicks_timing_button_immediately_when_marker_touches_yellow():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    assert home is not None
    assert bite is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )

    class Predictor:
        uncertainty = 1.0

        def __init__(self):
            self.positions = iter((None, 216, 216, 216, 216, 216))

        def predict(self, observation, observed_at, now):
            return next(self.positions)

        def reset(self):
            pass

    runner.predictor = Predictor()

    runner.process(Frame(home, clock.now(), 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), clock.now(), 2))
    assert len(taps) == 2
    assert not runner.finished

    clock.value = 2.05
    runner.process(Frame(progress_with_yellow(350, 365), clock.now(), 3))
    assert len(taps) == 2

    clock.value = 2.1
    runner.process(Frame(progress_with_yellow(205, 229), clock.now(), 4))
    assert len(taps) == 3
    assert runner.events[-1]["frame_age_ms"] == 0
    assert 240 <= taps[2].x <= 300
    assert 700 <= taps[2].y <= 850
    assert not runner.finished

    clock.value = 2.15
    runner.process(Frame(progress_with_yellow(205, 229), clock.now(), 5))
    assert len(taps) == 3

    clock.value = 2.2
    runner.process(Frame(progress_with_yellow(350, 365), clock.now(), 6))
    clock.value = 2.25
    runner.process(Frame(progress_with_yellow(205, 229), clock.now(), 7))
    assert len(taps) == 4

    clock.value = 3.5
    runner.process(Frame(FrameNormalizer().normalize(bite), clock.now(), 8))
    clock.value = 3.55
    runner.process(Frame(progress_with_yellow(205, 229), clock.now(), 9))
    assert len(taps) == 5

    clock.value = 13.6
    runner.process(Frame(FrameNormalizer().normalize(bite), clock.now(), 10))
    assert runner.finished_reason == "timing_complete"


def test_fishing_runner_waits_when_narrow_yellow_is_less_certain_than_prediction():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    assert home is not None and bite is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    class Predictor:
        uncertainty = 8.0

        def predict(self, observation, observed_at, now):
            return 208.0

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.predictor = Predictor()
    runner.process(Frame(home, 0, 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), 2, 2))
    runner.process(Frame(progress_with_yellow(201, 216), 1, 3))
    assert len(taps) == 2

    runner.predictor.uncertainty = 2.0
    runner.process(Frame(progress_with_yellow(201, 216), 2.1, 4))
    assert len(taps) == 3


def test_fishing_runner_reports_missing_progress_after_bite():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    waiting = cv2.imread(str(root / "tests/fixtures/fishing_waiting_avd.png"))
    assert home is not None and bite is not None and waiting is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.process(Frame(home, 0, 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), 2, 2))
    assert len(taps) == 2
    clock.value = 17.1
    runner.process(Frame(waiting, 17.1, 3))

    assert runner.paused_reason == "fishing progress not detected after bite"
    assert runner.fishing_diagnostic["state"] == "progress_not_detected"


def test_fishing_runner_reports_stalled_timing_prediction():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    assert home is not None and bite is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    class Predictor:
        uncertainty = float("inf")

        def predict(self, observation, observed_at, now):
            return None

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.predictor = Predictor()
    runner.process(Frame(home, 0, 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), 2, 2))
    runner.process(Frame(progress_with_yellow(205, 229), 2, 3))
    clock.value = 12.1
    runner.process(Frame(progress_with_yellow(205, 229), 12.1, 4))

    assert len(taps) == 2
    assert runner.paused_reason == "fishing timing stalled: prediction_unavailable"
    assert runner.fishing_diagnostic["state"] == "prediction_unavailable"


@pytest.mark.parametrize("yellow_right", [262, 334])
def test_fishing_runner_schedules_click_before_arrival(monkeypatch, yellow_right):
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    assert home is not None and bite is not None
    taps = []
    waits = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    class Predictor:
        uncertainty = 3.0

        def predict(self, observation, observed_at, now):
            return 216.0

        def next_center_delay(self, observation, now):
            return 0.07

    monkeypatch.setattr("gametool.features.fishing.runner.time.sleep", waits.append)
    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.predictor = Predictor()
    runner.process(Frame(home, 0, 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), 2, 2))
    runner.process(Frame(progress_with_yellow(250, yellow_right), 2, 3))

    assert len(taps) == 3
    assert waits == [0.07]
    assert runner.events[-1]["screen"] == "timing"


def test_fishing_runner_schedules_click_from_slow_adb_trace(monkeypatch):
    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def __init__(self):
            self.taps = []

        def tap(self, point):
            self.taps.append(point)

    class Detector:
        def detect(self, frame):
            return Match(1.0, Rect(180, 699, 180, 180))

    class Progress:
        def __init__(self):
            self.observations = iter(
                (
                    ProgressObservation(229, 316, 173, 199, 168, 402),
                    ProgressObservation(229, 316, 270, 296, 168, 402),
                    ProgressObservation(229, 316, 367, 393, 168, 402),
                )
            )

        def observe(self, image):
            return next(self.observations)

    clock = Clock()
    input_control = Input()
    monkeypatch.setattr(
        "gametool.features.fishing.runner.time.sleep", lambda delay: setattr(clock, "value", clock.value + delay)
    )
    runner = FishingRunner(
        {"bite": {"detectors": [Detector()]}},
        [],
        GatedInput(input_control, ClickGate(clock, jitter=(0, 0))),
        clock,
        Progress(),
        3,
        2,
        40,
        10,
    )
    runner.progress_wait_since = -8.5
    image = np.zeros((960, 540, 3), dtype=np.uint8)

    for index, timestamp, age in ((2650, 0.0, 0.547), (2651, 0.547, 0.547), (2652, 1.094, 0.547)):
        clock.value = timestamp + age
        runner.process(Frame(image, timestamp, index))

    assert len(input_control.taps) == 1
    assert runner.events[-1]["screen"] == "timing"
    assert runner.events[-1]["scheduled_ms"] == pytest.approx(294, abs=2)
    assert runner.paused_reason is None


def assert_tap_left_of_close(point):
    assert point is not None
    assert 140 <= point.x <= 190
    assert 900 <= point.y <= 945


@pytest.fixture
def fishing_round():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    window = cv2.imread(str(root / "tests/fixtures/fishing_result_shell_ldplayer.jpg"))
    # Exclude the LDPlayer title bar and right toolbar.
    result = FrameNormalizer().normalize(window[28:1015, 2:557])
    taps = []
    clock = SimpleNamespace(value=0.0, now=lambda: clock.value)
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    controller = GatedInput(SimpleNamespace(tap=taps.append), ClickGate(clock, 0, (0, 0)))
    runner = compile_flow(flow, root / "assets", controller, clock)
    return runner, clock, taps, home, result


def test_shell_result_retries_only_on_fresh_frames_until_home(fishing_round):
    runner, clock, taps, home, result = fishing_round
    runner.process(Frame(home, 0, 1))
    for index, timestamp, expected in [
        (2, 1.0, 2),
        (3, 1.1, 2),
        (3, 1.2, 2),
        (4, 1.2, 3),
        (5, 1.4, 4),
        (6, 1.6, 5),
    ]:
        clock.value = timestamp
        runner.process(Frame(result, timestamp, index))
        assert len(taps) == expected
        assert_tap_left_of_close(taps[-1])
        assert runner.paused_reason is None

    clock.value = 2
    runner.process(Frame(home, 2, 7))
    assert runner.finished_reason == "returned_to_home"
    assert len(taps) == 5
    next_round = runner.new_round()
    next_round.bait_budget = FishingBaitBudget(FishingBaitReader(), None)
    for index, (timestamp, expected) in enumerate(
        [(2.01, 5), (2.24, 5), (2.25, 6), (2.74, 6), (2.75, 7)], 8
    ):
        clock.value = timestamp
        next_round.process(Frame(home, timestamp, index))
        assert len(taps) == expected
    assert taps[5:] == [taps[0], taps[0]]


@pytest.mark.parametrize("obstruction", ["home", "overlay"])
def test_fishing_avoids_occupied_dismiss_area(fishing_round, obstruction):
    runner, clock, taps, home, result = fishing_round
    target = home if obstruction == "home" else result
    target[900:945, 140:191] = home[901:946, 245:296]
    runner.process(Frame(home, 0, 1))
    for index in (2, 3):
        clock.value = index
        runner.process(Frame(result, clock.value, index))
    assert len(taps) == 1
    assert runner.paused_reason is None


def test_cast_retries_quickly_only_while_cast_button_is_active(fishing_round):
    runner, clock, taps, home, _ = fishing_round
    runner.process(Frame(home, 0, 1))
    clock.value = 0.5
    runner.process(Frame(home, 0.5, 2))
    assert len(taps) == 2
    waiting = cv2.imread(str(Path(__file__).parent / "fixtures/fishing_waiting_avd.png"))
    clock.value = 1
    runner.process(Frame(waiting, 1, 3))
    assert len(taps) == 2


def test_repeated_dismissals_respect_rolling_click_limit(fishing_round):
    runner, clock, taps, home, result = fishing_round
    runner.max_clicks_per_minute = 2
    runner.process(Frame(home, 0, 1))
    for index, timestamp in enumerate((61.0, 61.2, 61.4), 2):
        clock.value = timestamp
        runner.process(Frame(result, timestamp, index))
    assert len(taps) == 3
    assert runner.paused_reason == "max clicks per minute"


def test_fishing_runner_dismisses_dynamic_result_in_dark_area():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    result = cv2.imread(str(root / "tests/fixtures/fishing_result_avd.png"))
    assert home is not None
    assert bite is not None
    assert result is not None
    result[380:520, 200:340] = (20, 120, 240)
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )

    runner.process(Frame(home, clock.now(), 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), clock.now(), 2))
    clock.value = 3.1
    runner.process(Frame(result, clock.now(), 3))

    assert len(taps) == 3
    assert_tap_left_of_close(taps[2])
    assert not runner.finished

    clock.value = 3.2
    runner.process(Frame(result, clock.now(), 4))
    assert len(taps) == 3

    clock.value = 8.2
    runner.process(Frame(result, clock.now(), 5))
    assert len(taps) == 4
    assert_tap_left_of_close(taps[3])

    clock.value = 9
    runner.process(Frame(home, clock.now(), 6))
    assert len(taps) == 4
    assert runner.finished_reason == "returned_to_home"


def test_fishing_runner_claims_reward_before_dismissing_overlay():
    root = Path(__file__).resolve().parents[1]
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    bite = cv2.imread(str(root / "tests/fixtures/fishing_bite.jpg"))
    reward = cv2.imread(str(root / "tests/fixtures/fishing_reward.png"))
    assert home is not None and bite is not None and reward is not None
    taps = []

    class Clock:
        value = 0.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.process(Frame(home, 0, 1))
    clock.value = 2
    runner.process(Frame(FrameNormalizer().normalize(bite), 2, 2))
    clock.value = 3.1
    runner.process(Frame(reward, 3.1, 3))
    assert len(taps) == 3
    assert 230 <= taps[-1].x <= 310
    assert 805 <= taps[-1].y <= 875
    assert runner.events[-1]["screen"] == "reward"

    clock.value = 3.2
    runner.process(Frame(reward, 3.2, 4))
    assert len(taps) == 3

    clock.value = 4.2
    runner.process(Frame(home, 4.2, 5))
    assert runner.finished_reason == "returned_to_home"


def test_reward_button_detection_ignores_dynamic_fish_and_normal_home():
    root = Path(__file__).resolve().parents[1]
    reward = cv2.imread(str(root / "tests/fixtures/fishing_reward.png"))
    home = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    result = cv2.imread(str(root / "tests/fixtures/fishing_result_avd.png"))
    assert reward is not None and home is not None and result is not None
    reward[300:620, 130:410] = (120, 50, 200)
    detector = FishingResultDetector()

    point = detector.claim_point(reward)

    assert point is not None and 230 <= point.x <= 310 and 805 <= point.y <= 875
    assert detector.claim_point(home) is None
    assert detector.claim_point(result) is None


@pytest.mark.parametrize(
    "fixture",
    ["fishing_competition_result_personal.png", "fishing_competition_result_team.png"],
)
def test_fishing_competition_result_dismisses_left_of_close(fixture):
    root = Path(__file__).resolve().parents[1]
    result = FrameNormalizer().normalize(cv2.imread(str(root / "tests/fixtures" / fixture)))
    home = FrameNormalizer().normalize(
        cv2.imread(str(root / "tests/fixtures/fishing_competition_home.png"))
    )
    detector = FishingResultDetector()

    point = detector.dismiss_point(result)

    assert_tap_left_of_close(point)
    assert detector.dismiss_point(home) is None


@pytest.mark.parametrize(
    "fixture",
    ["fishing_result_orange_before.png", "fishing_result_orange_after.png"],
)
def test_fishing_result_with_bright_confetti_dismisses_left_of_close(fixture):
    image = cv2.imread(str(Path(__file__).parent / "fixtures" / fixture))
    assert image is not None

    point = FishingResultDetector().dismiss_point(image)

    assert_tap_left_of_close(point)


def test_fishing_result_waits_through_obscured_close_button_without_progress_pause():
    root = Path(__file__).resolve().parents[1]
    result = cv2.imread(str(root / "tests/fixtures/fishing_result_orange_before.png"))
    home = cv2.imread(str(root / "tests/fixtures/fishing_pause_bait_532.png"))
    assert result is not None and home is not None
    obscured = cv2.imread(str(root / "tests/fixtures/fishing_result_orange_after.png"))
    assert obscured is not None
    obscured[890:950, 235:305] = 0
    taps = []

    class Clock:
        value = 11.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.last_clicked_screen = "timing"
    runner.progress_wait_since = 0

    runner.process(Frame(result, 11, 1))
    clock.value = 12
    runner.process(Frame(obscured, 12, 2))
    assert runner.paused_reason is None
    assert len(taps) == 1

    clock.value = 13
    runner.process(Frame(home, 13, 3))
    assert runner.finished_reason == "returned_to_home"


def test_fishing_result_can_appear_with_close_button_temporarily_hidden():
    root = Path(__file__).resolve().parents[1]
    result = cv2.imread(str(root / "tests/fixtures/fishing_result_orange_after.png"))
    home = cv2.imread(str(root / "tests/fixtures/fishing_pause_bait_532.png"))
    assert result is not None and home is not None
    obscured = result.copy()
    obscured[890:950, 235:305] = 0
    taps = []

    class Clock:
        value = 11.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.last_clicked_screen = "timing"
    runner.progress_wait_since = 0

    runner.process(Frame(obscured, 11, 1))
    assert runner.paused_reason is None
    assert taps == []
    clock.value = 12
    runner.process(Frame(result, 12, 2))
    assert len(taps) == 1
    assert_tap_left_of_close(taps[0])
    clock.value = 13
    runner.process(Frame(home, 13, 3))
    assert runner.finished_reason == "returned_to_home"


def test_fishing_result_with_hidden_close_button_has_a_bounded_wait():
    root = Path(__file__).resolve().parents[1]
    result = cv2.imread(str(root / "tests/fixtures/fishing_result_orange_after.png"))
    assert result is not None
    result[890:950, 235:305] = 0

    class Clock:
        value = 11.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            raise AssertionError("clicked without a visible close button")

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.last_clicked_screen = "timing"
    runner.progress_wait_since = 0

    runner.process(Frame(result, 11, 1))
    assert runner.paused_reason is None
    clock.value = 32
    runner.process(Frame(result, 32, 2))
    assert runner.paused_reason == "fishing result did not close"


def test_fishing_competition_home_reads_bait_and_multiplier():
    root = Path(__file__).resolve().parents[1]
    image = FrameNormalizer().normalize(
        cv2.imread(str(root / "tests/fixtures/fishing_competition_home.png"))
    )
    clock = type("Clock", (), {"now": lambda self: 0.0})()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")

    class Input:
        def tap(self, point):
            pass

    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    cast = runner.screens["init"]["detectors"][0].detect(Frame(image, 0, 1))

    assert cast is not None
    reader = FishingBaitReader()
    assert reader.read(image, cast.rect) == 13
    assert reader.multiplier(image, cast.rect) == 1


def test_fishing_runner_finishes_after_competition_result_returns_home():
    root = Path(__file__).resolve().parents[1]
    result = FrameNormalizer().normalize(
        cv2.imread(str(root / "tests/fixtures/fishing_competition_result_team.png"))
    )
    home = FrameNormalizer().normalize(
        cv2.imread(str(root / "tests/fixtures/fishing_competition_home.png"))
    )
    taps = []

    class Clock:
        value = 11.0

        def now(self):
            return self.value

    class Input:
        def tap(self, point):
            taps.append(point)

    clock = Clock()
    flow = load_flow(root / "config/fishing.yaml", root / "assets")
    runner = compile_flow(
        flow, root / "assets", GatedInput(Input(), ClickGate(clock, jitter=(0, 0))), clock
    )
    runner.bait_budget = FishingBaitBudget(FishingBaitReader(), None)
    runner.last_clicked_screen = "timing"
    runner.progress_wait_since = 0

    runner.process(Frame(result, clock.now(), 1))
    assert runner.paused_reason is None
    assert len(taps) == 1
    assert_tap_left_of_close(taps[0])

    clock.value = 12.5
    runner.process(Frame(home, clock.now(), 2))
    assert runner.paused_reason is None
    assert runner.finished_reason == "returned_to_home"
    assert runner.bait_budget.remaining is None
