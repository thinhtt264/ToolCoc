from pathlib import Path

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Rect
from gametool.features.rally.vision import RallySlotReader, RallyTarget, RallyVision
from gametool.vision.templates import FrameNormalizer

ROOT = Path(__file__).resolve().parents[1]


def captured(name: str) -> Frame:
    image = cv2.imread(str(ROOT / "tests/fixtures/rally" / f"{name}.png"))
    return Frame(FrameNormalizer().normalize(image), 0, 1)


def emulator_photo(name: str) -> Frame:
    photo = cv2.imread(str(ROOT / "tests/fixtures/rally" / f"{name}.jpg"))
    # The three 598×1029 LDPlayer captures include a title bar and right toolbar.
    image, _ = FrameNormalizer().normalize_with_viewport(photo, Rect(1, 40, 556, 989))
    return Frame(image, 0, 1)


def test_lost_city_map_can_reopen_chat_after_leaving_arena():
    vision = RallyVision(ROOT / "assets")
    frame = emulator_photo("lost_city_map")
    assert vision.screen(frame) == "map"
    assert vision.popup(frame) is None
    button = vision.nav_point(frame, "open_chat")
    assert button is not None and 475 <= button.x <= 525 and 730 <= button.y <= 770


def test_arena_recovery_identifies_arena_and_targets_only_back():
    vision = RallyVision(ROOT / "assets")
    frame = emulator_photo("arena")
    assert vision.screen(frame) == "arena"
    back = vision.nav_point(frame, "back")
    assert back is not None and 20 <= back.x <= 70 and 880 <= back.y <= 940


def test_player_profile_blocks_chat_even_while_send_is_visible():
    vision = RallyVision(ROOT / "assets")
    frame = emulator_photo("chat_player_profile")
    assert not vision.chat_ready(frame)
    assert vision.screen(frame) == "player_profile"


def test_map_requires_alliance_label_and_targets_the_chat_button():
    vision = RallyVision(ROOT / "assets")
    frame = captured("map")
    assert vision.screen(frame) == "map"
    button = vision.nav_point(frame, "open_chat")
    assert button is not None and 470 < button.x < 530 and 720 < button.y < 780
    frame.image[790:920, 415:] = 0
    assert vision.screen(frame) != "map"
    assert vision.nav_point(frame, "open_chat") is None


def test_sand_maze_map_is_recognized_and_can_open_chat():
    vision = RallyVision(ROOT / "assets")
    frame = captured("sand_maze_map")
    assert vision.screen(frame) == "map"
    button = vision.nav_point(frame, "open_chat")
    assert button is not None and 475 <= button.x <= 525 and 731 <= button.y <= 768


def test_green_full_button_is_read_from_the_correct_chat_card():
    vision = RallyVision(ROOT / "assets")
    frame = captured("chat_full")
    assert vision.screen(frame) == "chat"
    targets = vision.joins(frame, "chat")
    assert len(targets) == 1
    assert targets[0].slots == (4, 4)
    assert targets[0].full
    assert vision.result(frame, "chat", targets[0]) == "unavailable"
    assert vision.slots.read(frame.image[730:795, 260:385]) == (1, 4)
    assert vision.confirm_point(frame) is None


@pytest.mark.parametrize("screen", ["chat", "list"])
def test_result_requires_status_on_the_same_rally_card(screen):
    vision = RallyVision(ROOT / "assets")
    frame = captured("chat_full")
    joined_bounds = Rect(279, 553, 94, 26)
    visible_anchor = vision._anchor(frame.image, joined_bounds, screen)
    joined = RallyTarget(joined_bounds, visible_anchor)
    assert vision.result(frame, screen, joined) == "joined"
    another_card = RallyTarget(joined_bounds, b"other rally")
    assert vision.result(frame, screen, another_card) == "unknown"

    frame.image[537:595, 190:469] = 140
    assert vision.result(frame, screen, joined) == "unknown"


def test_detail_requires_positive_join_status():
    vision = RallyVision(ROOT / "assets")
    frame = captured("detail_pending_approval")
    assert vision.screen(frame) == "detail"
    bounds = Rect(242, 875, 90, 34)
    prior = RallyTarget(bounds, vision._anchor(frame.image, bounds, "detail"))
    assert vision.result(frame, "detail", RallyTarget(bounds, b"another rally")) == "unknown"
    assert vision.result(frame, "detail", prior) == "joined"

    button = cv2.imread(str(ROOT / "assets/common/btn_join.png"))
    button = cv2.resize(button, None, fx=0.6, fy=0.6)
    height, width = button.shape[:2]
    frame.image[870 : 870 + height, 100 : 100 + width] = button
    assert vision.result(frame, "detail", prior) == "still_available"

    frame.image[857:937, 84:534] = 0
    assert vision.result(frame, "detail", prior) == "unknown"


@pytest.mark.parametrize(
    ("text", "expected"),
    [("4/4", (4, 4)), ("8/8", (8, 8)), ("12/12", (12, 12)), ("30/30", (30, 30)),
     ("31/30", (31, 30)),
     ("1/4", (1, 4)), ("8/12", (8, 12)), ("29/30", (29, 30)), ("12", None)],
)
def test_slot_reader_reads_both_numbers(text, expected):
    reader = RallySlotReader(ROOT / "assets/rally")
    crop = np.full((31, 130), 255, np.uint8)
    cv2.putText(crop, text, (2, 23), cv2.FONT_HERSHEY_DUPLEX, 0.7, 0, 2)
    assert reader.read_text(crop) == expected


def test_green_confirm_is_independent_of_the_popup_title():
    vision = RallyVision(ROOT / "assets")
    image = np.full((960, 540, 3), 30, dtype=np.uint8)
    button = cv2.imread(str(ROOT / "assets/common/btn_confirm.png"))
    button = cv2.resize(button, None, fx=0.6, fy=0.6)
    h, w = button.shape[:2]
    image[610 : 610 + h, 201 : 201 + w] = button
    frame = Frame(image, 0, 1)
    confirm = vision.confirm_point(frame)
    assert confirm and abs(confirm.x - 266) <= 2 and abs(confirm.y - 627) <= 2
    image[:] = cv2.cvtColor(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
    assert vision.confirm_point(frame) is None


def test_attack_unavailable_popup_targets_confirm_button():
    vision = RallyVision(ROOT / "assets")
    popup = vision.popup(captured("attack_unavailable"))
    assert popup is not None and popup[0] == "confirm"
    button = popup[1]
    assert button is not None and 260 <= button.x <= 280 and 594 <= button.y <= 617


@pytest.mark.parametrize("height", [960, 1080])
def test_map_tile_details_use_the_achievement_label_and_bottom_close(height):
    vision = RallyVision(ROOT / "assets")
    photo = cv2.imread(str(ROOT / "tests/fixtures/rally/map_tile_details.jpg"))
    image = cv2.resize(FrameNormalizer().normalize(photo), (540, height))
    frame = Frame(image, 0, 1)
    popup = vision.popup(frame)
    assert popup is not None and popup[0] == "map_tile"
    close = popup[1]
    assert close is not None and abs(close.x - 270) <= 4 and abs(close.y - height * 0.97) <= 5

    image[: round(height * 0.75)] = 0
    image[round(height * 0.80) : round(height * 0.94)] = 0
    assert vision.popup(frame) == popup

    image[round(height * 0.94) :, 240:300] = image[round(height * 0.94) :, 310:370]
    assert vision.popup(frame) == ("map_tile", None)


def test_map_close_icon_without_achievement_label_does_not_trigger_popup():
    vision = RallyVision(ROOT / "assets")
    frame = captured("sand_maze_map")
    assert vision.nav_point(frame, "close_list") is not None
    assert vision.popup(frame) is None


def test_arena_and_profile_recovery_require_independent_landmarks():
    vision = RallyVision(ROOT / "assets")
    arena = emulator_photo("arena")
    arena.image[:90] = 0
    assert vision.screen(arena) == "unknown"
    profile = emulator_photo("chat_player_profile")
    profile.image[845:950, 340:425] = 0
    assert vision.screen(profile) != "player_profile"
    assert not vision.chat_ready(profile)


def test_profile_can_move_with_chat_and_must_not_be_treated_as_a_rally():
    vision = RallyVision(ROOT / "assets")
    frame = emulator_photo("chat_player_profile")
    frame.image[225:735, 60:430] = frame.image[435:945, 60:430].copy()
    frame.image[735:945, 60:430] = 0
    assert vision.screen(frame) == "player_profile"
    assert not vision.chat_ready(frame)


def test_unrelated_confirm_blocks_input_without_authorizing_a_tap():
    vision = RallyVision(ROOT / "assets")
    frame = captured("attack_unavailable")
    frame.image[250:370] = 0
    assert vision.confirm_point(frame) is not None
    assert vision.popup(frame) == ("confirm", None)


def test_detail_result_is_not_credited_after_title_changes():
    vision = RallyVision(ROOT / "assets")
    frame = captured("detail_pending_approval")
    bounds = Rect(242, 875, 90, 34)
    target = RallyTarget(bounds, vision._anchor(frame.image, bounds, "detail"))
    frame.image[446:480, 215:325] = 0  # countdown changes independently
    assert vision.result(frame, "detail", target) == "joined"
    frame.image[395:438, 80:430] = 0
    assert vision.result(frame, "detail", target) == "unknown"
