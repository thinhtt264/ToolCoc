from pathlib import Path

import cv2
import numpy as np
import pytest
from gametool.config import load_flow
from gametool.core import Point
from gametool.desktop.adapters import AdbClient, AdbFrameSource, AdbInput, FileSource
from gametool.features.artifact_adventure.engine import ClickGate, GatedInput


class FakeAdb:
    def __init__(self, image):
        self.image = image
        self.taps = []

    def device_state(self):
        return "device"

    def screencap(self):
        return cv2.imencode(".png", self.image)[1].tobytes()

    def tap(self, x, y):
        self.taps.append((x, y))


def test_adb_source_normalizes_and_input_maps_back_to_device_pixels():
    image = np.zeros((1920, 1080, 3), np.uint8)
    image[200:300, 400:500] = (0, 255, 0)
    adb = FakeAdb(image)
    source = AdbFrameSource(adb)
    source.start()
    frame = source.latest()
    assert frame is not None and frame.image.shape == (960, 540, 3)
    AdbInput(adb, source).tap(Point(250, 400))
    assert adb.taps == [(500, 800)]


def test_adb_client_framebuffer_size_reads_actual_screenshot():
    client = AdbClient("adb", "serial")
    image = np.zeros((2400, 1080, 3), np.uint8)
    client.screencap = lambda: cv2.imencode(".png", image)[1].tobytes()

    assert client.framebuffer_size() == (1080, 2400)


def test_adb_client_framebuffer_size_rejects_invalid_screenshot():
    client = AdbClient("adb", "serial")
    client.screencap = lambda: b"invalid"

    with pytest.raises(ValueError, match="invalid screenshot"):
        client.framebuffer_size()


def test_adb_input_maps_through_centered_game_viewport():
    image = np.zeros((2400, 1080, 3), np.uint8)
    image[720:1680, 270:810] = (30, 150, 220)
    adb = FakeAdb(image)
    source = AdbFrameSource(adb)
    source.start()
    assert source.latest().image.shape == (960, 540, 3)
    AdbInput(adb, source).tap(Point(100, 200))
    assert adb.taps == [(370, 920)]


def test_adb_input_maps_full_native_9_by_20_frame():
    image = np.full((2400, 1080, 3), (30, 150, 220), np.uint8)
    adb = FakeAdb(image)
    source = AdbFrameSource(adb)
    source.start()
    assert source.latest().image.shape == (1200, 540, 3)
    AdbInput(adb, source).tap(Point(100, 1100))
    assert adb.taps == [(200, 2200)]


def test_adb_input_maps_full_ldplayer_1080_by_1920_frame():
    image = np.full((1920, 1080, 3), (30, 150, 220), np.uint8)
    adb = FakeAdb(image)
    source = AdbFrameSource(adb)
    source.start()
    assert source.latest().image.shape == (960, 540, 3)
    AdbInput(adb, source).tap(Point(270, 480))
    assert adb.taps == [(540, 960)]


def test_adb_client_replaces_numeric_uid_after_clearing_existing_text():
    client = AdbClient("adb", "serial")
    commands = []
    client._run = lambda args: commands.append(args) or b""

    client.replace_text(460, 1020, "33212285")

    assert commands == [
        ["shell", "input", "tap", "460", "1020"],
        ["shell", "input", "keyevent", "KEYCODE_MOVE_END", *(["KEYCODE_DEL"] * 32)],
        ["shell", "input", "text", "33212285"],
        ["shell", "input", "keyevent", "KEYCODE_ENTER"],
    ]


def test_adb_client_clears_old_uid_before_every_new_uid():
    client = AdbClient("adb", "serial")
    commands = []
    client._run = lambda args: commands.append(args) or b""

    client.replace_text(460, 1020, "33212285")
    client.replace_text(460, 1020, "30623618")

    assert commands[4:8] == [
        ["shell", "input", "tap", "460", "1020"],
        ["shell", "input", "keyevent", "KEYCODE_MOVE_END", *(["KEYCODE_DEL"] * 32)],
        ["shell", "input", "text", "30623618"],
        ["shell", "input", "keyevent", "KEYCODE_ENTER"],
    ]


def test_adb_client_rejects_nonnumeric_uid_before_sending_input():
    client = AdbClient("adb", "serial")
    commands = []
    client._run = lambda args: commands.append(args) or b""

    with pytest.raises(ValueError, match="UID"):
        client.replace_text(460, 1020, "12;34")

    assert commands == []


def test_adb_input_maps_uid_field_tap_to_device_pixels():
    class FakeTextAdb(FakeAdb):
        def __init__(self, image):
            super().__init__(image)
            self.replaced = []

        def replace_text(self, x, y, value):
            self.replaced.append((x, y, value))

    adb = FakeTextAdb(np.zeros((2400, 1080, 3), np.uint8))
    source = AdbFrameSource(adb)
    source.start()
    assert source.latest() is not None

    AdbInput(adb, source).replace_text(Point(230, 510), "33212285")

    assert adb.replaced == [(460, 1020, "33212285")]


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        (b"Physical density: 480\n", 480),
        (b"Physical density: 320\nOverride density: 480\n", 480),
        (b"Physical density: 480\nOverride density: 320\n", 320),
    ],
)
def test_adb_display_density_uses_effective_android_density(output: bytes, expected: int):
    client = AdbClient("adb", "emulator-5554")
    commands = []

    def run(args):
        commands.append(args)
        return output

    client._run = run

    assert client.display_density() == expected
    assert commands == [["shell", "wm", "density"]]


def test_adb_display_density_rejects_unknown_output():
    client = AdbClient("adb", "emulator-5554")
    client._run = lambda args: b"Unknown command\n"

    with pytest.raises(ValueError, match="density"):
        client.display_density()


def test_adb_zoom_out_sends_android_zoom_key() -> None:
    client = AdbClient("adb", "emulator-5554")
    commands = []
    client._run = lambda args: commands.append(args) or b""

    client.zoom_out()

    assert commands == [["shell", "input", "keyevent", "KEYCODE_ZOOM_OUT"]]


def test_file_source_replays_images_once(tmp_path: Path):
    path = tmp_path / "frame.png"
    cv2.imwrite(str(path), np.zeros((960, 540, 3), np.uint8))
    source = FileSource([path])
    source.start()
    assert source.latest().index == 1
    assert source.latest() is None


def test_flow_rejects_missing_template_and_unsafe_click_interval(tmp_path: Path):
    path = tmp_path / "flow.yaml"
    path.write_text("""
module: demo
standard_resolution: [540, 960]
safety: {min_click_interval_ms: 500}
screens:
  init:
    detect: {template: missing.png, scales: [1.0], threshold: 0.9}
    action: {type: click}
""")
    with pytest.raises(ValueError, match="min_click_interval_ms"):
        load_flow(path, tmp_path)
    path.write_text(path.read_text().replace("500", "0"))
    with pytest.raises(ValueError, match="min_click_interval_ms"):
        load_flow(path, tmp_path)
    path.write_text(path.read_text().replace("min_click_interval_ms: 0", "min_click_interval_ms: 1000"))
    with pytest.raises(FileNotFoundError):
        load_flow(path, tmp_path)


def test_flow_rejects_roi_outside_540_by_960(tmp_path: Path):
    cv2.imwrite(str(tmp_path / "button.png"), np.zeros((30, 30, 3), np.uint8))
    path = tmp_path / "flow.yaml"
    path.write_text("""
module: demo
standard_resolution: [540, 960]
screens:
  init:
    detect: {template: button.png, scales: [1.0], threshold: 0.9, roi: [500, 0, 100, 100]}
    action: {type: click}
""")
    with pytest.raises(ValueError, match="ROI"):
        load_flow(path, tmp_path)


def test_flow_rejects_invalid_scale_and_unknown_next_screen(tmp_path: Path):
    cv2.imwrite(str(tmp_path / "button.png"), np.zeros((30, 30, 3), np.uint8))
    path = tmp_path / "flow.yaml"
    path.write_text("""
module: demo
screens:
  init:
    detect: {template: button.png, scales: [-1.0], threshold: 0.9}
    action: {type: click}
    next: [missing]
""")
    with pytest.raises(ValueError, match="scale"):
        load_flow(path, tmp_path)
    path.write_text(path.read_text().replace("-1.0", "1.0"))
    with pytest.raises(ValueError, match="next screen"):
        load_flow(path, tmp_path)


def test_flow_rejects_unknown_previous_screen(tmp_path: Path):
    cv2.imwrite(str(tmp_path / "button.png"), np.zeros((30, 30, 3), np.uint8))
    path = tmp_path / "flow.yaml"
    path.write_text("""
module: demo
screens:
  init:
    detect: {template: button.png, scales: [1.0], threshold: 0.9}
    action: {type: click}
  followup:
    detect: {template: button.png, scales: [1.0], threshold: 0.9}
    action: {type: click}
    requires_previous: missing
""")

    with pytest.raises(ValueError, match="previous screen"):
        load_flow(path, tmp_path)


def test_flow_rejects_swipe_without_required_points(tmp_path: Path):
    cv2.imwrite(str(tmp_path / "button.png"), np.zeros((30, 30, 3), np.uint8))
    path = tmp_path / "flow.yaml"
    path.write_text("""
module: demo
screens:
  init:
    detect: {template: button.png, scales: [1.0], threshold: 0.9}
    action: {type: swipe, duration_ms: 200}
""")
    with pytest.raises(ValueError, match="start"):
        load_flow(path, tmp_path)


def test_flow_rejects_empty_detect_all(tmp_path: Path):
    path = tmp_path / "flow.yaml"
    path.write_text("""
module: demo
screens:
  choice:
    detect_all: []
    action: {type: click}
""")
    with pytest.raises(ValueError, match="detect_all"):
        load_flow(path, tmp_path)


def test_flow_compiles_optional_glyph_fallback(tmp_path: Path):
    from gametool.config import compile_flow
    from gametool.vision.glyph import GlyphNumberReader

    for name in ("retreat", "fight"):
        cv2.imwrite(str(tmp_path / f"{name}.png"), np.zeros((30, 30, 3), np.uint8))
    for name in "0123456789%+":
        cv2.imwrite(str(tmp_path / f"{name}.png"), np.full((10, 10, 3), 255, np.uint8))
    glyphs = ", ".join(f"'{name}': '{name}.png'" for name in "0123456789%+")
    path = tmp_path / "flow.yaml"
    path.write_text(f"""
module: demo
screens:
  choice:
    detect_all:
      - {{name: retreat, template: retreat.png, scales: [1.0], threshold: 0.9}}
      - {{name: fight, template: fight.png, scales: [1.0], threshold: 0.9}}
    decide:
      type: by_color
      classifier: {{rect: [0, 0, 100, 30], references: {{green: [104, 225, 176]}}}}
      map: {{green: fight}}
      fallback_digits:
        relative_to: fight
        rect: [0, 90, 100, 30]
        glyph_templates: {{{glyphs}}}
        mode: white
        fight: fight
        retreat: retreat
""")

    class Clock:
        def now(self):
            return 0.0

    class Input:
        def tap(self, point):
            pass

    clock = Clock()
    flow = load_flow(path, tmp_path)
    runner = compile_flow(flow, tmp_path, GatedInput(Input(), ClickGate(clock)), clock)
    assert isinstance(runner.screens["choice"]["decide"]["fallback"]["reader"], GlyphNumberReader)
