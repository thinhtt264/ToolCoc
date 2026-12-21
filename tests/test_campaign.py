import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point, Rect
from gametool.features.campaign.deployment import deploy as campaign_deploy
from gametool.features.campaign.deployment import recall as campaign_recall
from gametool.features.campaign.deployment.deploy import (
    _card_is_deployed,
    _identify_roster_card,
    _scroll_roster,
    _visible_cards,
    deploy_missing,
    missing_deployments,
)
from gametool.features.campaign.deployment.recall import (
    CampaignBoardDetector,
    CampaignDeploymentCountReader,
    CampaignSlot,
    DeployedTatari,
    campaign_board_grid,
    select_recall_candidates,
)
from gametool.features.campaign.formations import (
    EMPTY_CAMPAIGN_DEPLOYMENT_MATRIX,
    BundledFormationProvider,
    CampaignFormation,
    CampaignFormationResolver,
    CritterFormationsProvider,
    FormationLookup,
    get_campaign_deployment_groups,
    resolve_campaign_positions,
)
from gametool.features.campaign.runtime import CampaignRuntime, CampaignRuntimeCache
from gametool.features.campaign.vision import (
    CampaignContinueDetector,
    CampaignHomeDetector,
    CampaignRetryDetector,
    CampaignStageReader,
    CampaignUnlockDetector,
)
from gametool.tatari_assets import TatariCatalog


@pytest.mark.parametrize("filename", ["game_home_avd.png", "game_home_avd_night.png"])
def test_campaign_battle_icon_detects_game_home_only(filename):
    root = Path(__file__).resolve().parents[1]
    runtime = CampaignRuntime(root / "assets")
    game_home = cv2.imread(str(root / "tests/campaign_captures" / filename))
    deployment = cv2.imread(str(root / "tests/campaign_captures/avd_35-75_arranged.png"))
    battle = cv2.imread(str(root / "tests/fixtures/campaign_36-69_battle.png"))
    assert game_home is not None and deployment is not None and battle is not None

    point = runtime.game_home_battle.detect(game_home)

    assert point is not None
    assert 30 <= point.x <= 90
    assert 860 <= point.y <= 930
    assert runtime.game_home_battle.detect(deployment) is None
    assert runtime.game_home_battle.detect(battle) is None




def test_campaign_stage_reader_handles_next_stage_opened_from_game_home():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/avd_35-80_from_game_home.png"))
    assert image is not None

    assert CampaignStageReader(root / "assets").read(image) == (35, 80)


def test_campaign_stage_reader_handles_first_stage_after_chapter_transition():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/chapter_36-1_after_transition.png"))
    assert image is not None

    assert CampaignStageReader(root / "assets").read(image) == (36, 1)


def test_campaign_auto_battle_detector_does_not_match_deployment():
    root = Path(__file__).resolve().parents[1]
    runtime = CampaignRuntime(root / "assets")
    battle = cv2.imread(str(root / "tests/campaign_captures/chapter_35-80_auto_battle.png"))
    deployment = cv2.imread(str(root / "tests/campaign_captures/chapter_36-1_after_transition.png"))
    assert battle is not None and deployment is not None

    assert runtime.auto_battle.detect(battle)
    assert not runtime.auto_battle.detect(deployment)


def test_campaign_36_69_reads_stage_even_when_speed_icon_is_unrecognized():
    root = Path(__file__).resolve().parents[1]
    runtime = CampaignRuntime(root / "assets")
    battle = cv2.imread(str(root / "tests/fixtures/campaign_36-69_battle.png"))
    deployment = cv2.imread(str(root / "tests/fixtures/campaign_36-69_deployment.png"))
    assert battle is not None and deployment is not None

    assert runtime.stage.read(battle) == (36, 69)
    assert not runtime.auto_battle.detect(battle)
    assert not runtime.home.deployment_bar_visible(battle)
    assert runtime.stage.read(deployment) == (36, 69)
    assert not runtime.auto_battle.detect(deployment)
    assert runtime.home.deployment_bar_visible(deployment)


def test_campaign_continue_detector_uses_button_only():
    root = Path(__file__).resolve().parents[1]
    detector = CampaignContinueDetector(root / "assets/campaign/continue_button.png")
    victory = cv2.imread(str(root / "tests/fixtures/campaign_victory.png"))
    deployment = cv2.imread(str(root / "tests/fixtures/campaign_deployed_15.png"))

    point = detector.detect(victory)

    assert point is not None
    assert 390 <= point.x <= 460
    assert 870 <= point.y <= 920
    assert detector.detect(deployment) is None


def test_campaign_retry_detector_uses_button_only():
    root = Path(__file__).resolve().parents[1]
    detector = CampaignRetryDetector(root / "assets/campaign/retry_button.png")
    defeat = cv2.imread(str(root / "tests/fixtures/campaign_defeat.png"))
    victory = cv2.imread(str(root / "tests/fixtures/campaign_victory.png"))

    point = detector.detect(defeat)

    assert point is not None
    assert 170 <= point.x <= 220
    assert 810 <= point.y <= 850
    assert detector.detect(victory) is None








def test_campaign_unlock_detector_finds_only_the_expected_control():
    root = Path(__file__).resolve().parents[1]
    detector = CampaignUnlockDetector(root / "assets/campaign")
    unlock = cv2.imread(str(root / "tests/fixtures/campaign_unlock.png"))
    new_badge = cv2.imread(str(root / "tests/fixtures/campaign_unlock_badge_340.png"))
    after_badge = cv2.imread(str(root / "tests/fixtures/campaign_unlock_after_340.png"))
    reward = cv2.imread(str(root / "tests/fixtures/campaign_unlock_reward.png"))
    received = cv2.imread(
        str(root / "tests/fixtures/campaign_unlock_reward_received_331.png")
    )
    timeline_reward = cv2.imread(
        str(root / "tests/fixtures/campaign_unlock_reward_timeline.png")
    )
    chapter = cv2.imread(str(root / "tests/fixtures/campaign_unlock_map.png"))
    chapter_with_close = cv2.imread(
        str(root / "tests/campaign_captures/chapter_36_map_with_battle_and_close.png")
    )
    victory = cv2.imread(str(root / "tests/fixtures/campaign_victory.png"))

    assert detector.unlock_button(unlock) is not None
    assert detector.unlock_button(new_badge) is not None
    assert detector.unlock_button(after_badge) is None
    assert detector.unlock_button(timeline_reward) is not None
    assert detector.unlock_button(reward) is None
    assert detector.unlock_button(chapter) is None
    assert detector.unlock_button(victory) is None
    assert detector.reward_received(reward)
    assert detector.reward_received(received)
    assert not detector.reward_received(unlock)
    assert not detector.reward_received(timeline_reward)
    assert not detector.reward_received(chapter)
    assert detector.close_button(reward) is None
    assert detector.close_button(timeline_reward) is None
    without_banner = timeline_reward.copy()
    without_banner[510:570, 105:300] = 0
    assert detector.unlock_button(without_banner) is None
    assert detector.close_button(without_banner) is not None
    assert detector.close_button(unlock) is None
    assert detector.close_button(new_badge) is None
    assert detector.close_button(after_badge) is not None
    assert detector.close_button(chapter) is None
    assert detector.close_button(chapter_with_close) is None
    assert detector.battle_button(chapter) is not None
    assert detector.battle_button(unlock) is None
    assert detector.battle_button(victory) is None


def test_campaign_reward_close_ignores_yellow_progress_on_unconfirmed_screens():
    root = Path(__file__).resolve().parents[1]
    detector = CampaignUnlockDetector(root / "assets/campaign")
    reward = cv2.imread(str(root / "tests/fixtures/campaign_unlock_reward_timeline.png"))
    chapter = cv2.imread(
        str(root / "tests/campaign_captures/chapter_36_map_with_battle_and_close.png")
    )
    unlock = cv2.imread(str(root / "tests/fixtures/campaign_unlock.png"))
    assert reward is not None and chapter is not None and unlock is not None

    for image in (chapter, unlock):
        image[570:880, 35:70] = reward[570:880, 35:70]
        assert detector.close_button(image) is None








def test_campaign_home_detector_matches_reference_and_rejects_other_module():
    root = Path(__file__).resolve().parents[1]
    reference_path = root / "assets/campaign/home_reference.png"
    detector = CampaignHomeDetector(reference_path)
    reference = cv2.imread(str(reference_path))
    fishing = cv2.imread(str(root / "tests/fixtures/fishing_avd_home.png"))
    assert reference is not None
    assert fishing is not None

    home = cv2.resize(reference, (540, 960))
    other = cv2.resize(fishing, (540, 960))

    assert detector.detect(home) is not None
    assert detector.detect(other) is None
    assert detector.detect(np.zeros((1200, 540, 3), dtype=np.uint8)) is None


def test_campaign_home_detector_keeps_deployment_visible_as_count_changes():
    root = Path(__file__).resolve().parents[1]
    detector = CampaignHomeDetector(root / "assets/campaign/home_reference.png")
    deployment = cv2.imread(
        str(root / "tests/campaign_captures/deployment_two_of_fifteen_avd.png")
    )
    chapter_map = cv2.imread(str(root / "tests/fixtures/campaign_unlock_map.png"))
    assert deployment is not None
    assert chapter_map is not None

    assert detector.deployment_bar_visible(deployment)
    assert detector.detect(deployment) is not None
    assert not detector.deployment_bar_visible(chapter_map)


def test_campaign_stage_and_recommendation_for_reference_screen():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(assets / "campaign/home_reference.png"))
    assert image is not None
    frame = cv2.resize(image, (540, 960))

    reader = CampaignStageReader(assets)
    assert reader.read(frame) == (35, 35)
    covered = frame.copy()
    covered[55:105, 180:280] = 0
    assert reader.read(covered) is None
    catalog = BundledFormationProvider(assets)
    formation = catalog.get(35, 35)
    assert formation is not None
    assert formation.level == "Lv.768"
    assert catalog.get(35, 39) is formation
    boss = catalog.get(35, 40)
    assert boss is not None
    assert sum(unit is not None for row in boss.board for unit in row) == 15
    assert [unit.name if unit else None for unit in formation.board[2]] == [
        "Serrabloom",
        "Stoodbeak",
        "Rockwu",
        "Frostique",
        "Kitjitsu",
    ]
    assert sum(unit is not None for row in formation.board for unit in row) == 15


def test_campaign_stage_reader_decodes_new_stage_without_full_stage_sample():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-41.png"))

    assert reader.read(image) == (35, 41)
    covered = image.copy()
    covered[60:100, 190:270] = 0
    assert reader.read(covered) is None


def test_campaign_stage_reader_decodes_title_at_top_of_deployment_screen():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-61_top_title.png"))
    assert image is not None

    assert reader.read(image) == (35, 61)


def test_campaign_stage_reader_decodes_single_digit_chapter():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_6-60_top_title.jpg"))
    assert image is not None

    assert CampaignStageReader(root / "assets").read(image) == (6, 60)


def test_campaign_stage_reader_decodes_4_61_with_antialiased_title():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_4-61_top_title.png"))
    assert image is not None

    assert CampaignStageReader(root / "assets").read(image) == (4, 61)


def test_campaign_stage_reader_decodes_single_digit_chapter_and_stage():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_6-60_top_title.jpg"))
    assert image is not None
    image[19:38, 245:258] = 0  # Remove the trailing 0 from the title.

    assert CampaignStageReader(root / "assets").read(image) == (6, 6)


def test_campaign_stage_reader_decodes_28_26_from_deployment():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_28-26_top_title.png"))
    assert image is not None

    assert CampaignStageReader(root / "assets").read(image) == (28, 26)


def test_campaign_stage_reader_decodes_35_71_after_battle():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-71_top_title.png"))
    assert image is not None

    assert reader.read(image) == (35, 71)


def test_campaign_stage_reader_reads_stage_during_battle():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/fixtures/campaign_battle_35-45.png"))

    assert reader.read(image) == (35, 45)


def test_campaign_stage_reader_ignores_recommendation_icon_next_to_title():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-45.png"))

    assert reader.read(image) == (35, 45)


def test_campaign_stage_reader_decodes_six_in_boss_stage():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-60.png"))

    assert reader.read(image) == (35, 60)


def test_campaign_stage_reader_decodes_36_10_after_boss_entry():
    root = Path(__file__).resolve().parents[1]
    reader = CampaignStageReader(root / "assets")
    image = cv2.imread(str(root / "tests/campaign_captures/stage_36_10_after_boss.png"))
    assert image is not None

    assert reader.read(image) == (36, 10)


def test_campaign_stage_reader_decodes_38_20_after_boss_entry():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_38-20_after_boss.png"))
    assert image is not None
    reader = CampaignStageReader(root / "assets")

    assert reader._read_digits(image) == (38, 20)
    assert reader.read(image) == (38, 20)


def test_campaign_stage_reader_decodes_40_75_title_from_ldplayer():
    root = Path(__file__).resolve().parents[1]
    title = cv2.imread(str(root / "tests/fixtures/campaign_stage_40-75_title.png"))
    assert title is not None and title.shape == (40, 105, 3)
    image = np.zeros((960, 540, 3), dtype=np.uint8)
    image[10:50, 175:280] = title

    reader = CampaignStageReader(root / "assets")

    assert reader.read(image) == (40, 75)


def test_campaign_stage_reader_decodes_49_18_title_from_ldplayer():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_49-18.png"))
    assert image is not None

    reader = CampaignStageReader(root / "assets")

    assert reader.read(image) == (49, 18)


def test_campaign_stage_reader_distinguishes_nine_from_zero_at_49_50():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_49-50.jpg"))
    assert image is not None

    reader = CampaignStageReader(root / "assets")

    assert reader.read(image) == (49, 50)


@pytest.mark.parametrize(
    "name",
    (
        "campaign_32-30_stage_unknown_27.jpg",
        "campaign_32-30_stage_unknown_36.jpg",
        "campaign_32-30_stage_unknown_42.jpg",
    ),
)
def test_campaign_stage_reader_32_30_from_user_capture(name):
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures" / name))
    assert image is not None

    assert CampaignStageReader(root / "assets").read(image) == (32, 30)


def test_campaign_stage_reader_decodes_48_71_after_battle():
    root = Path(__file__).resolve().parents[1]
    title = cv2.imread(str(root / "tests/fixtures/campaign_stage_48-71_title.png"))
    assert title is not None and title.shape == (40, 105, 3)
    image = np.zeros((960, 540, 3), dtype=np.uint8)
    image[10:50, 175:280] = title

    assert CampaignStageReader(root / "assets").read(image) == (48, 71)


def test_campaign_stage_reader_distinguishes_six_from_eight_after_boss_entry():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_38-60_after_boss.png"))
    assert image is not None
    reader = CampaignStageReader(root / "assets")

    assert reader._read_digits(image) == (38, 60)
    assert reader.read(image) == (38, 60)


def test_campaign_board_grid_tracks_camera_zoom_from_deployment_badges():
    root = Path(__file__).resolve().parents[1]
    large = cv2.imread(str(root / "tests/fixtures/campaign_fifteen_two_hidden.png"))
    small = cv2.imread(str(root / "tests/fixtures/campaign_small_board_15.png"))

    assert campaign_board_grid(large).center(5, 5) == Point(390, 476)
    assert campaign_board_grid(small).center(5, 5) == Point(360, 496)
    assert CampaignDeploymentCountReader(root / "assets")._occupied_count(small) == 15


def test_campaign_board_grid_recognizes_a_single_intermediate_badge():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-61_top_title.png"))
    assert image is not None
    single_badge = np.zeros_like(image)
    single_badge[303:319, 137:153] = image[303:319, 137:153]

    assert campaign_board_grid(single_badge).center(1, 1) == Point(160, 270)


def test_campaign_board_grid_recognizes_top_row_badge():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-61_top_title.png"))
    assert image is not None
    single_badge = np.zeros_like(image)
    single_badge[249:265, 191:207] = image[303:319, 137:153]

    assert campaign_board_grid(single_badge).center(2, 2) == Point(214, 325)


def test_campaign_board_grid_recognizes_a_single_compact_badge():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/deployment_two_of_fifteen_avd.png"))
    assert image is not None

    assert campaign_board_grid(image).center(1, 1) == Point(180, 312)


def test_campaign_board_grid_tracks_intermediate_zoom_at_stage_35_61():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-61_top_title.png"))
    assert image is not None

    grid = campaign_board_grid(image)

    assert grid.center(2, 1) == Point(160, 325)
    assert grid.center(5, 5) == Point(376, 490)


def test_campaign_board_grid_keeps_intermediate_zoom_when_badges_are_covered():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-70_intermediate.png"))
    assert image is not None

    grid = campaign_board_grid(image)

    assert grid.center(2, 1) == Point(160, 325)
    assert grid.center(5, 5) == Point(376, 490)


def test_campaign_board_grid_keeps_compact_layout_when_effects_hide_badges():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_stage_35-60.png"))
    filled = cv2.imread(str(root / "tests/fixtures/campaign_unarranged_35-60.png"))

    assert campaign_board_grid(image).center(5, 5) == Point(360, 496)
    assert campaign_board_grid(filled).center(5, 5) == Point(360, 496)


def test_formation_resolver_uses_bundle_before_live_source():
    assets = Path(__file__).resolve().parents[1] / "assets"

    def unexpected_fetch(chapter: int) -> str:
        raise AssertionError(f"Unexpected network lookup for chapter {chapter}")

    lookup = CampaignFormationResolver(
        BundledFormationProvider(assets),
        CritterFormationsProvider(assets, fetch_page=unexpected_fetch),
    ).resolve(35, 35)

    assert lookup.formation is not None
    assert lookup.provider == "BundledFormationProvider"
    assert lookup.errors == ()


@pytest.mark.parametrize(
    ("chapter", "stage", "stages"),
    [(35, 61, (60, 61, 62, 63, 64)), (35, 63, (60, 61, 62, 63, 64)), (36, 7, (5, 6, 7))],
)
def test_unbundled_campaign_stages_use_live_formation_source(
    chapter: int, stage: int, stages: tuple[int, ...]
):
    assets = Path(__file__).resolve().parents[1] / "assets"
    cells = ['<div class="cell"></div>' for _ in range(25)]
    cells[5] = '<div class="cell occupied"><img src="/sprites/blitzmane.png"></div>'
    cells[24] = '<div class="cell occupied"><img src="/sprites/silversear.png"></div>'
    html = (
        f'<article class="stage" id="stage-{chapter}-{stages[0]}" data-chapter="{chapter}" '
        f'data-stages="{",".join(map(str, stages))}"><h2><span class="level">Lv.768</span></h2>'
        '<div class="board">' + "".join(cells) + "</div></article>"
    )
    lookup = CampaignFormationResolver(
        BundledFormationProvider(assets),
        CritterFormationsProvider(assets, fetch_page=lambda chapter: html),
    ).resolve(chapter, stage)

    assert lookup.provider == "CritterFormationsProvider"
    assert lookup.formation is not None
    assert lookup.formation.chapter == chapter
    assert lookup.formation.stages == stages
    assert lookup.formation.board[1][0].name == "Blitzmane"
    assert lookup.formation.board[4][4].name == "Silversear"


def test_live_formations_reuse_chapter_page_across_stages():
    assets = Path(__file__).resolve().parents[1] / "assets"

    def article(stage: int, name: str) -> str:
        cells = ['<div class="cell"></div>' for _ in range(25)]
        cells[5] = f'<div class="cell"><img src="/sprites/{name}.png"></div>'
        return (
            f'<article class="stage" id="stage-37-{stage}" data-chapter="37" '
            f'data-stages="{stage}"><span class="level">Lv.799</span>'
            '<div class="board">' + "".join(cells) + "</div></article>"
        )

    calls = []

    def fetch(chapter: int) -> str:
        calls.append(chapter)
        if len(calls) > 1:
            raise TimeoutError("The read operation timed out")
        return article(75, "blitzmane") + article(80, "serrabloom")

    provider = CritterFormationsProvider(assets, fetch_page=fetch)
    first = provider.get(37, 75)
    next_stage = provider.get(37, 80)

    assert first is not None and first.board[1][0].name == "Blitzmane"
    assert next_stage is not None and next_stage.board[1][0].name == "Serrabloom"
    assert calls == [37]


def test_live_formations_retry_first_page_timeout():
    assets = Path(__file__).resolve().parents[1] / "assets"
    cells = ['<div class="cell"></div>' for _ in range(25)]
    cells[5] = '<div class="cell"><img src="/sprites/serrabloom.png"></div>'
    html = (
        '<article class="stage" id="stage-37-80" data-chapter="37" data-stages="80">'
        '<span class="level">Lv.799</span><div class="board">'
        + "".join(cells)
        + "</div></article>"
    )
    calls = []

    def fetch(chapter: int) -> str:
        calls.append(chapter)
        if len(calls) == 1:
            raise TimeoutError("The read operation timed out")
        return html

    formation = CritterFormationsProvider(assets, fetch_page=fetch).get(37, 80)

    assert formation is not None and formation.board[1][0].name == "Serrabloom"
    assert calls == [37, 37]


def test_live_formations_resolve_glitter_sprite_to_base_tatari():
    assets = Path(__file__).resolve().parents[1] / "assets"
    cells = ['<div class="cell"></div>' for _ in range(25)]
    cells[1] = '<div class="cell"><img src="/sprites/serrabloom-glitter.png"></div>'
    cells[2] = '<div class="cell"><img src="/sprites/voltmare-glitter.png"></div>'
    html = (
        '<article class="stage" id="stage-41-11" data-chapter="41" '
        'data-stages="11,12,13,14"><span class="level">Lv.845</span>'
        '<div class="board">' + "".join(cells) + "</div></article>"
    )

    formation = CritterFormationsProvider(assets, fetch_page=lambda chapter: html).get(41, 14)

    assert formation is not None
    assert formation.board[0][1] is not None
    assert formation.board[0][1].name == "Serrabloom"
    assert formation.board[0][2] is not None
    assert formation.board[0][2].name == "Voltmare"


def test_campaign_positions_api_returns_1_based_row_and_column():
    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions(
        "35-35", assets, CampaignFormationResolver(BundledFormationProvider(assets))
    )

    assert len(lookup.positions) == 15
    assert (lookup.positions[0].tatari.name, lookup.positions[0].position) == (
        "Serrabloom",
        "3-1",
    )
    assert (lookup.positions[-1].tatari.name, lookup.positions[-1].position) == (
        "Azurion",
        "5-5",
    )
    assert all(position.tatari.image_path.is_file() for position in lookup.positions)


def test_campaign_positions_group_element_then_family_without_losing_positions():
    assets = Path(__file__).resolve().parents[1] / "assets"
    catalog = TatariCatalog(assets)
    manteeny = catalog.get("Manteeny", 1)
    serrabloom = catalog.get("Manteeny", 3)
    charflutter = catalog.get("Ashlarva", 3)
    assert manteeny is not None and serrabloom is not None and charflutter is not None
    board = (
        (manteeny, charflutter, None, None, None),
        (serrabloom, None, None, None, None),
        *EMPTY_CAMPAIGN_DEPLOYMENT_MATRIX[2:],
    )
    lookup = FormationLookup(CampaignFormation(1, (1,), "", "", board), "Test", ())

    assert [
        (group.element, [family.family for family in group.families]) for group in lookup.groups
    ] == [
        ("grass", ["Manteeny"]),
        ("fire", ["Ashlarva"]),
    ]
    assert [placement.position for placement in lookup.groups[0].families[0].placements] == [
        "1-1",
        "2-1",
    ]
    assert [placement.position for placement in lookup.groups[1].families[0].placements] == ["1-2"]


def test_campaign_deployment_groups_api_returns_typed_objects_without_json():
    assets = Path(__file__).resolve().parents[1] / "assets"
    groups = get_campaign_deployment_groups(
        "35-35", assets, CampaignFormationResolver(BundledFormationProvider(assets))
    )

    assert isinstance(groups, tuple)
    assert groups[0].element == "grass"
    assert groups[0].families[0].family == "Manteeny"
    assert groups[0].families[0].placements[0].tatari.name == "Serrabloom"
    assert groups[0].families[0].placements[0].position == "3-1"


def test_campaign_runtime_preloads_and_reuses_local_catalog():
    assets = Path(__file__).resolve().parents[1] / "assets"
    cache = CampaignRuntimeCache(assets)

    runtime = cache.get()
    assert cache.get() is runtime
    assert runtime.bundled.tatari is runtime.catalog
    assert runtime.bundled._by_stage is not None
    assert runtime.board.templates
    assert runtime.formation("35-35").formation is runtime.bundled.get(35, 35)


def test_campaign_deployment_reuses_recall_scan_and_identifies_one_new_slot():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(Path(__file__).resolve().parent / "fixtures/campaign_deployed_12.png"))
    assert image is not None
    runtime = CampaignRuntime(assets)
    lookup = runtime.formation("35-35")
    serrabloom = runtime.catalog.find_name("Serrabloom")[0]
    slot = CampaignSlot(3, 5, (DeployedTatari(serrabloom, 0.79, Rect(360, 390, 40, 40)),), 150)

    missing = missing_deployments(lookup, (slot,), set())

    assert len(missing) == 14
    assert "Serrabloom" not in missing
    identified = runtime.board.identify_slot(image, 3, 5, "grass")
    assert identified.candidates[0].tatari.name == "Serrabloom"
    assert identified.candidates[0].score >= 0.5
    assert _card_is_deployed(image, Point(145, 645))
    assert not _card_is_deployed(image, Point(235, 645))
    assert not _card_is_deployed(image, Point(325, 745))


def test_campaign_dark_rockwu_card_is_available_without_green_checkmark():
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "campaign_captures/deployment_ten_of_fifteen_avd.png")
    )
    assert image is not None

    assert not _card_is_deployed(image, Point(54, 745))
    assert _card_is_deployed(image, Point(143, 745))


def test_campaign_tiers_share_one_family_identity_for_recall_and_missing_list():
    assets = Path(__file__).resolve().parents[1] / "assets"
    runtime = CampaignRuntime(assets)
    lookup = runtime.formation("35-35")
    waddledo = runtime.catalog.get("Waddledo", 1)
    assert waddledo is not None
    slot = CampaignSlot(3, 2, (DeployedTatari(waddledo, 0.9, Rect(160, 340, 40, 40)),), 100)

    assert campaign_recall.recall_slot_reason(slot, {"waddledo"}) == "recommended"
    assert "Stoodbeak" not in missing_deployments(lookup, (slot,), set())


def test_campaign_board_identifies_added_tatari_when_existing_units_reflow():
    assets = Path(__file__).resolve().parents[1] / "assets"
    runtime = CampaignRuntime(assets)
    before_crop = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_before_reflow_11.png")
    )
    after_crop = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_after_reflow_12.png")
    )
    assert before_crop is not None and after_crop is not None
    before = np.zeros((960, 540, 3), np.uint8)
    after = before.copy()
    before[194:530, 105:435] = before_crop
    after[194:530, 105:435] = after_crop

    assert campaign_deploy._new_slot(before, after, runtime.board) is None
    detected = campaign_deploy._identify_added_from_board(before, after, runtime.board, "grass")

    assert detected is not None
    assert detected.tatari.name == "Pandaroot"


@pytest.mark.parametrize(
    ("board_name", "reason", "deployed"),
    [
        (None, "attempt_limit", ("Manteeny",)),
        ("Pandaroot", "identity_conflict", ()),
    ],
)
def test_campaign_checks_card_against_any_confident_board_identity(
    monkeypatch, board_name, reason, deployed
):
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(Path(__file__).resolve().parent / "fixtures/campaign_deployed_12.png"))
    assert image is not None
    before_image = image.copy()
    after_image = image.copy()
    before_image[0, 0, 0] = 11
    after_image[0, 0, 0] = 12
    before = Frame(before_image, 0, 1)
    after = Frame(after_image, 1, 2)
    taps: list[Point] = []
    swipes: list[tuple[Point, Point]] = []

    class Source:
        def latest(self):
            return after if len(taps) >= 2 else before

    class Controller:
        def tap(self, point):
            taps.append(point)

        def swipe(self, start, end, duration_ms):
            swipes.append((start, end))

    class UncertainBoard:
        def _badge_pixels(self, image, center):
            return 0

        def identify_slot(self, image, row, column, element):
            if board_name is None:
                return CampaignSlot(row, column, ())
            tatari = TatariCatalog(assets).find_name(board_name)[0]
            return CampaignSlot(row, column, (DeployedTatari(tatari, 0.9, Rect(0, 0, 20, 20)),))

    formation = BundledFormationProvider(assets).get(35, 35)
    assert formation is not None
    lookup = FormationLookup(formation, "test", ())
    cache_calls = []
    card_cache = SimpleNamespace(
        match=lambda *args: None,
        remember=lambda *args: cache_calls.append(args),
    )
    monkeypatch.setattr(
        campaign_deploy,
        "_identify_roster_card",
        lambda *args: TatariCatalog(assets).get("Manteeny", 1),
    )
    monkeypatch.setattr(campaign_deploy, "_new_slot", lambda *args: (3, 1))
    outcome = deploy_missing(
        before,
        lookup,
        (),
        set(),
        Source(),
        Controller(),
        UncertainBoard(),
        SimpleNamespace(read=lambda image: int(image[0, 0, 0])),
        max_attempts=1,
        card_cache=card_cache,
    )

    assert outcome.reason == reason
    assert outcome.deployed == deployed
    assert len(taps) == 2
    assert not swipes
    assert len(cache_calls) == (1 if board_name is None else 0)


def test_campaign_roster_card_centers_follow_horizontal_scroll():
    image = cv2.imread(str(Path(__file__).resolve().parent / "fixtures/campaign_deployed_12.png"))
    assert image is not None
    shifted = image.copy()
    shifted[590:795] = 255
    shifted[590:795, 43:] = image[590:795, :-43]

    assert [point.x for point in _visible_cards(image)[:5]] == [54, 143, 232, 321, 410]
    assert [point.x for point in _visible_cards(shifted)[:5]] == [97, 186, 275, 364, 453]


def test_campaign_roster_finds_water_families_under_interrupted_top_borders():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_17-43_water_roster.jpg"))
    assert image is not None
    runtime = CampaignRuntime(root / "assets")
    cards = _visible_cards(image)

    for point, name, family in (
        (Point(54, 645), "Waveflutter", "Dewgrub"),
        (Point(143, 645), "Frostique", "Frostnip"),
        (Point(54, 745), "Tideon", "Droppit"),
    ):
        assert point in cards
        assert not _card_is_deployed(image, point)
        card = _identify_roster_card(image, point, runtime.board, "water")
        assert card is not None and (card.name, card.family) == (name, family)


def test_campaign_roster_recognizes_zapup_after_scroll_on_stage_29_5():
    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(
        str(root / "tests/fixtures/campaign_29-5_lightning_roster_before_scroll.jpg")
    )
    after = cv2.imread(
        str(root / "tests/fixtures/campaign_29-5_lightning_roster_after_scroll.jpg")
    )
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    board = runtime.board

    assert Point(454, 745) not in _visible_cards(before)
    assert Point(454, 745) in _visible_cards(after)
    card = _identify_roster_card(after, Point(454, 745), board, "lightning")
    other = _identify_roster_card(after, Point(454, 645), board, "lightning")

    requested = runtime.catalog.find_name("Zapooch")[0]
    assert card is not None and (card.family, card.tier) == (requested.family, 1)
    assert other is not None and other.family == "Wobbler"


def test_campaign_scrolled_roster_finds_armorjaw_family_under_level_labels():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_32-55_water_scrolled_armorjaw.jpg"))
    assert image is not None

    cards = _visible_cards(image)
    assert len(cards) == 10
    armorjaw = next(point for point in cards if abs(point.x - 362) <= 2 and point.y == 745)
    card = _identify_roster_card(image, armorjaw, CampaignRuntime(root / "assets").board, "water")

    assert card is not None
    assert card.family == "Maskfry"
    assert card.name == "Ospisces"


def test_campaign_roster_finds_sealoon_when_card_borders_are_interrupted():
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "campaign_captures/deployment_35-75.png")
    )
    assert image is not None
    cards = _visible_cards(image)

    assert any(abs(point.x - 232) <= 5 and point.y == 645 for point in cards)
    assert any(abs(point.x - 410) <= 5 and point.y == 645 for point in cards)
    sealoon = next(
        (point for point in cards if abs(point.x - 499) <= 5 and point.y == 645), None
    )
    assert sealoon is not None
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    tatari = _identify_roster_card(image, sealoon, runtime.board, "water")
    assert tatari is not None and tatari.family == "Sealing"


def test_campaign_roster_waits_for_cut_off_capobeetle_to_scroll_into_view():
    root = Path(__file__).resolve().parents[1]
    cut_off = cv2.imread(
        str(root / "tests/campaign_captures/roster_grass_capobeetle_cutoff.png")
    )
    visible = cv2.imread(
        str(root / "tests/campaign_captures/roster_grass_capobeetle_visible.png")
    )
    assert cut_off is not None and visible is not None
    board = CampaignRuntime(root / "assets").board

    assert _identify_roster_card(cut_off, Point(499, 645), board, "grass") is None
    card = _identify_roster_card(visible, Point(364, 645), board, "grass")
    assert card is not None and card.name == "Capobeetle"


def test_campaign_roster_identifies_rockwu_with_weak_color_match():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/roster_31_66_rockwu.png"))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    card = _identify_roster_card(image, Point(55, 745), board, "rock")

    assert card is not None and card.name == "Rockwu"


def test_campaign_roster_identifies_sprite_inside_tier_background():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_roster_pandaroot.png")
    )
    assert image is not None
    runtime = CampaignRuntime(assets)

    pandaroot = _identify_roster_card(image, Point(275, 645), runtime.board, "grass")
    cluckeroo = _identify_roster_card(image, Point(453, 645), runtime.board, "grass")

    assert pandaroot is not None and pandaroot.name == "Pandaroot"
    assert cluckeroo is not None and cluckeroo.name == "Cluckeroo"
    assert cluckeroo.family == "Clucky"


def test_campaign_roster_groups_water_tier_variant_with_formation_family():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(Path(__file__).resolve().parent / "fixtures/campaign_water_sealoon.png"))
    assert image is not None
    runtime = CampaignRuntime(assets)

    card = _identify_roster_card(image, Point(352, 645), runtime.board, "water")
    target = next(
        placement.tatari
        for placement in runtime.formation("35-35").positions
        if placement.tatari.name == "Seaswirl"
    )

    assert card is not None and card.name == "Sealoon"
    assert card.family == target.family


def test_campaign_roster_uses_sprite_features_when_color_calls_frostique_polarpaw():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_water_frostique_equipped.png")
    )
    assert image is not None
    runtime = CampaignRuntime(assets)

    card = _identify_roster_card(image, Point(143, 745), runtime.board, "water")

    assert card is not None and card.name == "Frostique"
    assert card.family == "Frostnip"


def test_campaign_roster_identifies_frugagon_with_equipment_over_face():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_grass_frugagon_equipped.png")
    )
    assert image is not None
    runtime = CampaignRuntime(assets)

    card = _identify_roster_card(image, Point(143, 645), runtime.board, "grass")

    assert card is not None
    assert card.name == "Frugagon"
    assert card.family == "Frugling"


def test_campaign_scroll_waits_when_first_capture_precedes_roster_animation(monkeypatch):
    before = Frame(np.zeros((960, 540, 3), np.uint8), 0, 1)
    after_image = before.image.copy()
    after_image[600:700] = 255
    after = Frame(after_image, 1, 2)

    class Source:
        calls = 0

        def latest(self):
            self.calls += 1
            return before if self.calls == 1 else after

    source = Source()
    swipes = []
    monkeypatch.setattr(campaign_deploy.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(campaign_deploy, "_wait_for_roster", lambda source, frame: frame)

    result, at_edge = _scroll_roster(
        source,
        before,
        SimpleNamespace(swipe=lambda *args: swipes.append(args)),
        Point(445, 690),
        Point(95, 690),
    )

    assert result is after
    assert at_edge is False
    assert source.calls >= 2
    assert len(swipes) == 1


def test_campaign_scroll_detects_elastic_edge_after_roster_settles(monkeypatch):
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_roster_edge_rest.png")
    )
    rebound = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_roster_edge_stretched.png")
    )
    assert image is not None and rebound is not None
    before = Frame(image, 0, 1)
    frames = iter((Frame(rebound, 1, 2), Frame(image, 2, 3), Frame(image, 3, 4)))

    class Source:
        calls = 0

        def latest(self):
            self.calls += 1
            return next(frames)

    source = Source()
    monkeypatch.setattr(campaign_deploy.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(campaign_deploy, "_wait_for_roster", lambda source, frame: frame)

    result, at_edge = _scroll_roster(
        source,
        before,
        SimpleNamespace(swipe=lambda *args: None),
        Point(445, 690),
        Point(95, 690),
    )

    assert at_edge
    assert result.image is image
    assert source.calls == 3


def test_campaign_scroll_ignores_delayed_initial_frame(monkeypatch):
    before = Frame(np.zeros((960, 540, 3), np.uint8), 0, 1)
    changed_image = before.image.copy()
    changed_image[600:700] = 255
    changed = Frame(changed_image, 1, 2)
    frames = iter((before, before, changed, changed))

    class Source:
        calls = 0

        def latest(self):
            self.calls += 1
            return next(frames)

    source = Source()
    monkeypatch.setattr(campaign_deploy.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(campaign_deploy, "_wait_for_roster", lambda source, frame: frame)

    result, at_edge = _scroll_roster(
        source,
        before,
        SimpleNamespace(swipe=lambda *args: None),
        Point(445, 690),
        Point(95, 690),
    )

    assert not at_edge
    assert result is changed
    assert source.calls == 4


@pytest.mark.parametrize(
    ("fixture", "point", "element", "family"),
    [
        ("campaign_lightning_left.png", Point(54, 745), "lightning", "Voltfawn"),
        ("campaign_lightning_left.png", Point(143, 745), "lightning", "Zappur"),
        ("campaign_lightning_left.png", Point(321, 745), "lightning", "Voltkit"),
        ("campaign_lightning_right.png", Point(453, 645), "lightning", "Zapup"),
        ("campaign_water_right.png", Point(453, 745), "water", "Capywata"),
    ],
)
def test_campaign_card_recognizes_cut_off_tier_variant(fixture, point, element, family):
    image = cv2.imread(str(Path(__file__).resolve().parent / "fixtures" / fixture))
    assert image is not None
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")

    tatari = _identify_roster_card(image, point, runtime.board, element)

    assert tatari is not None
    assert tatari.family == family


def test_campaign_deployment_skips_cards_without_a_confident_wanted_name(monkeypatch):
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_roster_pandaroot.png")
    )
    assert image is not None
    lookup = resolve_campaign_positions("35-35", assets)
    frame = Frame(image, 0, 1)
    taps: list[Point] = []
    monkeypatch.setattr(campaign_deploy.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(campaign_deploy, "_identify_roster_card", lambda *args: None)

    outcome = deploy_missing(
        frame,
        lookup,
        (),
        set(),
        SimpleNamespace(latest=lambda: frame),
        SimpleNamespace(tap=taps.append, swipe=lambda *args: None),
        SimpleNamespace(),
        SimpleNamespace(read=lambda image: 10),
        max_duration_s=5,
    )

    assert outcome.reason == "not_found"
    assert outcome.attempts == 0
    assert taps and all(point.y == 835 for point in taps)


def test_campaign_deployment_reuses_checked_card_cache_without_tapping(monkeypatch):
    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions("35-35", assets)
    slots = tuple(
        CampaignSlot(
            placement.row,
            placement.column,
            (DeployedTatari(placement.tatari, 0.9, Rect(0, 0, 20, 20)),),
            100,
        )
        for placement in lookup.positions
        if placement.tatari.name != "Clucky"
    )
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_roster_pandaroot.png")
    )
    assert image is not None
    frame = Frame(image, 0, 1)
    taps: list[Point] = []
    monkeypatch.setattr(campaign_deploy.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(campaign_deploy, "_wait_for_roster", lambda source, frame: frame)
    monkeypatch.setattr(campaign_deploy, "_visible_cards", lambda image: (Point(100, 645),))
    monkeypatch.setattr(campaign_deploy, "_card_is_deployed", lambda image, point: True)

    outcome = deploy_missing(
        frame,
        lookup,
        slots,
        set(),
        SimpleNamespace(latest=lambda: frame),
        SimpleNamespace(tap=taps.append, swipe=lambda *args: None),
        SimpleNamespace(),
        SimpleNamespace(read=lambda image: 14),
        card_cache=SimpleNamespace(
            match=lambda image, point, state, element: ("clucky", 2),
            remember=lambda *args: pytest.fail("Already checked card must not be selected"),
        ),
    )

    assert outcome.reason == "inventory_unverified"
    assert outcome.attempts == 0
    assert taps and all(point.y == 835 for point in taps)


@pytest.mark.parametrize(
    ("start_page", "target_page", "reset_on_filter"),
    [(0, 9, True), (12, 0, True), (12, 0, False)],
)
def test_campaign_deployment_scans_long_roster_from_reset_or_retained_offset(
    monkeypatch, start_page, target_page, reset_on_filter
):
    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions("35-35", assets)
    wanted = next(item.tatari for item in lookup.positions if item.tatari.name == "Stoodbeak")
    slots = tuple(
        CampaignSlot(
            item.row,
            item.column,
            (DeployedTatari(item.tatari, 0.9, Rect(0, 0, 20, 20)),),
            100,
        )
        for item in lookup.positions
        if item.tatari.name != wanted.name
    )

    class Game:
        count = 14

        def __init__(self):
            self.page = start_page
            self.taps: list[Point] = []
            self.swipes: list[tuple[Point, Point]] = []

        def latest(self):
            image = np.zeros((960, 540, 3), np.uint8)
            image[0, 0, 0] = self.page
            image[0, 0, 1] = self.count
            image[610:680, 65:135] = self.page * 20
            return Frame(image, 0, self.page + 1)

        def tap(self, point):
            self.taps.append(point)
            if point.y == 835 and reset_on_filter:
                self.page = 0
            elif point.y == 645:
                self.count = 15

        def swipe(self, start, end, duration_ms):
            self.swipes.append((start, end))
            self.page = max(0, min(12, self.page + (1 if start.x > end.x else -1)))

    game = Game()
    monkeypatch.setattr(campaign_deploy.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(campaign_deploy, "_wait_for_roster", lambda source, frame: frame)
    monkeypatch.setattr(
        campaign_deploy,
        "_same_roster",
        lambda first, second: first[0, 0, 0] == second[0, 0, 0],
    )
    monkeypatch.setattr(campaign_deploy, "_visible_cards", lambda image: (Point(100, 645),))
    monkeypatch.setattr(campaign_deploy, "_card_is_deployed", lambda image, point: False)
    monkeypatch.setattr(
        campaign_deploy,
        "_identify_roster_card",
        lambda image, point, board, element, card_cache: (
            wanted if image[0, 0, 0] == target_page else None
        ),
    )
    monkeypatch.setattr(campaign_deploy, "_new_slot", lambda *args: None)
    monkeypatch.setattr(
        campaign_deploy,
        "confirm_recall_count",
        lambda source, reader, expected, **kwargs: SimpleNamespace(
            stopped=False, verified=True, frame=source.latest()
        ),
    )

    outcome = deploy_missing(
        game.latest(),
        lookup,
        slots,
        set(),
        game,
        game,
        SimpleNamespace(),
        SimpleNamespace(read=lambda image: int(image[0, 0, 1])),
    )

    assert outcome.deployed == ("Stoodbeak",)
    assert outcome.reason == "complete"
    assert game.page == target_page
    assert len([point for point in game.taps if point.y == 645]) == 1
    assert all(start.y == end.y == 625 for start, end in game.swipes)


def test_campaign_deployment_attempt_limit_sends_no_input():
    assets = Path(__file__).resolve().parents[1] / "assets"
    formation = BundledFormationProvider(assets).get(35, 35)
    assert formation is not None
    lookup = FormationLookup(formation, "test", ())
    unavailable = lambda *args: pytest.fail("No capture or input expected")

    outcome = deploy_missing(
        Frame(np.zeros((960, 540, 3), np.uint8), 0, 1),
        lookup,
        (),
        set(),
        SimpleNamespace(latest=unavailable),
        SimpleNamespace(tap=unavailable, swipe=unavailable),
        SimpleNamespace(),
        SimpleNamespace(read=lambda image: 9),
        max_attempts=0,
    )

    assert outcome.reason == "attempt_limit"
    assert outcome.attempts == 0


def test_campaign_card_tap_without_count_change_stops_at_attempt_limit(monkeypatch):
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(Path(__file__).resolve().parent / "fixtures/campaign_deployed_12.png"))
    assert image is not None
    formation = BundledFormationProvider(assets).get(35, 35)
    assert formation is not None
    lookup = FormationLookup(formation, "test", ())
    frame = Frame(image, 0, 1)
    taps: list[Point] = []
    monkeypatch.setattr("gametool.features.campaign.deployment.deploy.time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        "gametool.features.campaign.deployment.deploy.confirm_recall_count",
        lambda *args, **kwargs: SimpleNamespace(stopped=False, verified=False, frame=frame),
    )
    monkeypatch.setattr(
        campaign_deploy,
        "_identify_roster_card",
        lambda *args: lookup.positions[0].tatari,
    )

    outcome = deploy_missing(
        frame,
        lookup,
        (),
        set(),
        SimpleNamespace(latest=lambda: frame),
        SimpleNamespace(tap=taps.append, swipe=lambda *args: None),
        SimpleNamespace(),
        SimpleNamespace(read=lambda image: 9),
        max_attempts=1,
    )

    assert outcome.reason == "attempt_limit"
    assert outcome.attempts == 1
    assert len(taps) == 2  # element filter and one card, without a rollback tap


def test_campaign_diagnosis_reports_home_anchor_and_stage_sample_scores():
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(assets / "campaign/home_reference.png"))
    assert image is not None
    frame = cv2.resize(image, (540, 960))
    runtime = CampaignRuntime(assets)

    recognized = runtime.diagnose(frame)
    assert recognized["home"]["found"] is True
    assert len(recognized["home"]["anchors"]) == 3
    assert recognized["stage"]["selected"] == "35-35"
    assert "glyphs" in recognized["count"]

    covered = frame.copy()
    covered[55:105, 180:280] = 0
    unknown = runtime.diagnose(covered)
    assert unknown["stage"]["selected"] is None
    assert unknown["stage"]["samples"][0]["reason"] == "below_threshold"


def test_campaign_diagnosis_saves_recall_reason_inside_campaign_output(tmp_path: Path):
    assets = Path(__file__).resolve().parents[1] / "assets"
    image = cv2.imread(str(assets / "campaign/home_reference.png"))
    assert image is not None
    frame = cv2.resize(image, (540, 960))
    runtime = CampaignRuntime(assets)
    tatari = runtime.catalog.get("Buddi", 3)
    assert tatari is not None
    slot = CampaignSlot(2, 5, (DeployedTatari(tatari, 0.55, Rect(360, 390, 40, 40)),), 100)

    diagnosis = runtime.save_diagnosis(
        tmp_path / "campaign/output", frame, "no_candidates", (slot,), set()
    )
    report = json.loads(diagnosis.read_text(encoding="utf-8"))

    assert diagnosis.parent == tmp_path / "campaign/output"
    assert report["reason"] == "no_candidates"
    assert report["board"][0]["reason"] == "recall_candidate"
    assert Path(report["frame"]).is_file()


def test_campaign_deployment_count_reader_uses_local_game_glyphs():
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    for value in (15, 8):
        image = cv2.imread(str(assets / f"campaign/deployment_count_{value}.png"))
        assert image is not None
        assert reader.read(image) == value
    home = cv2.imread(str(assets.parent / "tests/fixtures/campaign_deployed_15.png"))
    assert home is not None
    assert reader.read(home) == 15
    loading = cv2.imread(str(assets.parent / "tests/fixtures/campaign_loading_15.png"))
    assert loading is not None
    assert reader.read(loading) == 15


def test_campaign_count_reader_accepts_six_after_bubbit_drag():
    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_19-24_six_deployed_count.png"))
    assert image is not None

    assert CampaignDeploymentCountReader(root / "assets").read(image) == 6


def test_campaign_count_reader_falls_back_to_occupied_slots_for_unknown_digit():
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    image = cv2.imread(str(assets.parent / "tests/fixtures/campaign_deployed_13.png"))
    assert image is not None

    assert reader.read(image) == 13
    assert reader.diagnose(image)["badge_count"] == 13
    assert CampaignBoardDetector._badge_pixels(image, Point(390, 476)) < 50


def test_campaign_winter_board_does_not_count_blue_background_as_badges():
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    fixtures = assets.parent / "tests/fixtures"

    for filename, expected in (
        ("campaign_52-1_full_roster.jpg", 15),
        ("campaign_52-1_first_drag.jpg", 1),
    ):
        image = cv2.imread(str(fixtures / filename))
        assert image is not None
        assert reader.read(image) == expected
        assert reader.diagnose(image)["badge_count"] == expected


def test_campaign_full_roster_cards_remain_visible_with_narrow_dark_borders():
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "fixtures/campaign_52-1_full_roster.jpg")
    )
    assert image is not None

    assert _visible_cards(image) == tuple(
        Point(x, y) for y in (645, 745) for x in (61, 150, 239, 328, 417)
    )


def test_campaign_count_reader_handles_seven_joined_to_slash():
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    image = cv2.imread(str(assets.parent / "tests/campaign_captures/deployment_seven_of_fifteen_avd.png"))
    assert image is not None

    assert reader.read(image) == 7


def test_campaign_count_reader_does_not_choose_seven_as_slash(monkeypatch):
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    image = cv2.imread(str(assets.parent / "tests/fixtures/campaign_count_7_prod.png"))
    assert image is not None
    monkeypatch.setattr(reader, "_occupied_count", lambda _image: 8)

    assert reader.read(image) == 7


def test_campaign_count_reader_splits_seven_joined_to_slash(monkeypatch):
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    image = cv2.imread(str(assets.parent / "tests/fixtures/campaign_count_7_joined_prod.png"))
    assert image is not None
    monkeypatch.setattr(reader, "_occupied_count", lambda _image: 25)

    assert reader.read(image) == 7


def test_campaign_count_reader_prefers_clear_digits_during_recall_animation():
    assets = Path(__file__).resolve().parents[1] / "assets"
    reader = CampaignDeploymentCountReader(assets)
    image = cv2.imread(str(assets.parent / "tests/fixtures/campaign_deployed_12.png"))
    assert image is not None

    assert reader.diagnose(image)["badge_count"] == 11
    assert reader.read(image) == 12


def test_campaign_count_confirmation_captures_until_expected_value():
    class Source:
        def __init__(self):
            self.values = iter((12, 11))
            self.calls = 0

        def latest(self):
            self.calls += 1
            image = np.full((960, 540, 3), next(self.values), np.uint8)
            return Frame(image, 0.0, self.calls)

    class Reader:
        def read(self, image):
            return int(image[0, 0, 0])

    source = Source()
    observed = []

    result = campaign_recall.confirm_recall_count(
        source, Reader(), 11, timeout_s=10, on_read=lambda value, elapsed: observed.append(value)
    )

    assert result.verified is True
    assert result.count == 11
    assert result.readings == (12, 11)
    assert observed == [12, 11]
    assert source.calls == 2


def test_campaign_count_confirmation_waits_out_transient_recall_zero():
    class Source:
        def __init__(self):
            self.values = (15, 0, 15, 0)
            self.calls = 0

        def latest(self):
            value = self.values[min(self.calls, len(self.values) - 1)]
            self.calls += 1
            return Frame(np.full((960, 540, 3), value, np.uint8), 0.0, self.calls)

    class Reader:
        def read(self, image):
            return int(image[0, 0, 0])

    source = Source()
    result = campaign_recall.confirm_recall_count(
        source, Reader(), 0, timeout_s=1, stable_for_s=0.06
    )

    assert result.verified
    assert result.readings == (15, 0, 15, 0)
    assert source.calls >= 6


def test_campaign_count_confirmation_reports_unmet_target_after_timeout():
    class Source:
        def latest(self):
            return Frame(np.full((960, 540, 3), 12, np.uint8), 0.0, 1)

    class Reader:
        def read(self, image):
            return int(image[0, 0, 0])

    result = campaign_recall.confirm_recall_count(Source(), Reader(), 11, timeout_s=0)

    assert result.verified is False
    assert result.count == 12
    assert result.readings == (12,)


def test_campaign_count_confirmation_does_not_repeat_unchanged_readings():
    class Source:
        def latest(self):
            return Frame(np.full((960, 540, 3), 14, np.uint8), 0.0, 1)

    class Reader:
        def read(self, image):
            return int(image[0, 0, 0])

    observed = []
    result = campaign_recall.confirm_recall_count(
        Source(), Reader(), 13, timeout_s=0.02,
        on_read=lambda value, elapsed: observed.append(value),
    )

    assert result.verified is False
    assert result.readings == (14,)
    assert observed == [14]


def test_campaign_recall_retries_unregistered_window_tap_through_adb():
    class Source:
        def __init__(self, value):
            self.value = value
            self.started = False
            self.stopped = False

        def start(self):
            self.started = True

        def latest(self):
            return Frame(np.full((960, 540, 3), self.value, np.uint8), 0.0, 1)

        def stop(self):
            self.stopped = True

    class Reader:
        def read(self, image):
            return int(image[0, 0, 0])

    window = Source(14)
    adb = Source(14)
    taps = []
    point = Point(376, 435)

    class Input:
        def tap(self, target):
            taps.append(target)
            adb.value = 13

    result = campaign_recall.confirm_recall_with_adb_retry(
        window, Reader(), 13, 14, adb, Input(), point,
        timeout_s=0.01, retry_timeout_s=0.01,
    )

    assert result.verified is True
    assert result.count == 13
    assert taps == [point]
    assert adb.started and adb.stopped


def test_campaign_recall_does_not_retry_when_adb_already_sees_expected_count():
    class Source:
        def __init__(self, value):
            self.value = value

        def start(self):
            pass

        def latest(self):
            return Frame(np.full((960, 540, 3), self.value, np.uint8), 0.0, 1)

        def stop(self):
            pass

    class Reader:
        def read(self, image):
            return int(image[0, 0, 0])

    taps = []
    result = campaign_recall.confirm_recall_with_adb_retry(
        Source(14), Reader(), 13, 14, Source(13),
        SimpleNamespace(tap=taps.append), Point(376, 435),
        timeout_s=0.01, retry_timeout_s=0.01,
    )

    assert result.verified is True
    assert result.count == 13
    assert taps == []


def test_campaign_recall_never_selects_an_already_handled_board_slot():
    assets = Path(__file__).resolve().parents[1] / "assets"
    tatari = TatariCatalog(assets).get("Pyropup", 3)
    assert tatari is not None
    slot = CampaignSlot(1, 1, (DeployedTatari(tatari, 0.8, Rect(120, 320, 40, 40)),), 100)
    empty_slot = CampaignSlot(1, 1, slot.candidates, 0)

    assert select_recall_candidates((slot,), set()) == ((slot, slot.candidates[0]),)
    assert select_recall_candidates((slot,), set(), {(1, 1)}) == ()
    assert select_recall_candidates((empty_slot,), set()) == ()


def test_campaign_recall_accepts_lower_score_only_with_clear_identity_margin():
    assets = Path(__file__).resolve().parents[1] / "assets"
    catalog = TatariCatalog(assets)
    solaflora = catalog.get("Buddi", 3)
    hootlet = catalog.get("Hootlet", 1)
    assert solaflora is not None and hootlet is not None
    candidate = DeployedTatari(solaflora, 0.55, Rect(360, 390, 40, 40))
    ambiguous = DeployedTatari(hootlet, 0.50, Rect(360, 390, 40, 40))
    distinct = DeployedTatari(hootlet, 0.40, Rect(360, 390, 40, 40))

    assert select_recall_candidates((CampaignSlot(2, 5, (candidate, ambiguous), 100),), set()) == ()
    clear_slot = CampaignSlot(2, 5, (candidate, distinct), 100)
    assert select_recall_candidates((clear_slot,), set()) == ((clear_slot, candidate),)


def test_campaign_recall_accepts_ambiguous_names_when_all_plausible_names_are_extra():
    assets = Path(__file__).resolve().parents[1] / "assets"
    catalog = TatariCatalog(assets)
    dozy = catalog.find_name("Dozy")[0]
    polarpaw = catalog.find_name("Polarpaw")[0]
    rockwu = catalog.find_name("Rockwu")[0]
    slot = CampaignSlot(
        3,
        1,
        (
            DeployedTatari(dozy, 0.643, Rect(130, 340, 40, 40)),
            DeployedTatari(polarpaw, 0.594, Rect(130, 340, 40, 40)),
            DeployedTatari(rockwu, 0.44, Rect(130, 340, 40, 40)),
        ),
        100,
    )

    assert select_recall_candidates((slot,), {"rockwu"}) == ((slot, slot.candidates[0]),)


def test_campaign_slot_diagnosis_explains_why_recall_is_withheld():
    assets = Path(__file__).resolve().parents[1] / "assets"
    catalog = TatariCatalog(assets)
    solaflora = catalog.get("Buddi", 3)
    hootlet = catalog.get("Hootlet", 1)
    assert solaflora is not None and hootlet is not None
    first = DeployedTatari(solaflora, 0.55, Rect(360, 390, 40, 40))
    second = DeployedTatari(hootlet, 0.50, Rect(360, 390, 40, 40))

    assert (
        campaign_recall.recall_slot_reason(CampaignSlot(2, 5, (first,), 0), set()) == "empty_slot"
    )
    assert campaign_recall.recall_slot_reason(CampaignSlot(2, 5, (), 100), set()) == "no_match"
    assert (
        campaign_recall.recall_slot_reason(CampaignSlot(2, 5, (first, second), 100), set())
        == "ambiguous_match"
    )
    assert (
        campaign_recall.recall_slot_reason(CampaignSlot(2, 5, (first,), 100), {"solaflora"})
        == "recommended"
    )
    assert (
        campaign_recall.recall_slot_reason(CampaignSlot(2, 5, (first,), 100), set())
        == "recall_candidate"
    )


def test_campaign_hidden_slot_needs_a_clear_sprite_match():
    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    voltling = catalog.find_name("Voltling")[0]
    dolphie = catalog.find_name("Dolphie")[0]
    clear = DeployedTatari(voltling, 0.877, Rect(350, 300, 40, 40))
    alternative = DeployedTatari(dolphie, 0.504, Rect(350, 300, 40, 40))
    weak = DeployedTatari(voltling, 0.58, Rect(350, 300, 40, 40))

    assert campaign_recall.recall_slot_reason(
        CampaignSlot(2, 5, (clear, alternative), 17, True), set()
    ) == "recall_candidate"
    assert campaign_recall.recall_slot_reason(
        CampaignSlot(2, 5, (weak, alternative), 17, True), set()
    ) == "ambiguous_match"
    assert campaign_recall.recall_slot_reason(
        CampaignSlot(2, 5, (clear, alternative), 17, True), {"voltkit"}
    ) == "recommended"


def test_campaign_recall_keeps_a_close_recommended_alternative():
    assets = Path(__file__).resolve().parents[1] / "assets"
    catalog = TatariCatalog(assets)
    fumekit = catalog.find_name("Fumekit")[0]
    cheerspring = catalog.find_name("Cheerspring")[0]
    slot = CampaignSlot(
        4,
        2,
        (
            DeployedTatari(fumekit, 0.551, Rect(165, 365, 40, 40)),
            DeployedTatari(cheerspring, 0.443, Rect(165, 365, 40, 40)),
        ),
        120,
    )

    assert campaign_recall.recall_slot_reason(slot, {"cheerspring"}) == (
        "recommended_alternative_close"
    )


def test_campaign_positions_script_json_groups_for_element_filtering():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts/campaign_positions.py"), "35-35", "--json"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    payload = json.loads(result.stdout)
    groups = payload["groups"]

    assert [group["element"] for group in groups] == [
        "grass",
        "water",
        "rock",
        "fire",
        "lightning",
    ]
    assert sum(len(family["placements"]) for group in groups for family in group["families"]) == 15
    assert groups[0]["families"][0]["family"] == "Manteeny"
    assert groups[0]["families"][0]["placements"][0]["position"] == "3-1"


def test_campaign_positions_script_previews_array_without_text_headers():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts/campaign_positions.py"), "35-35"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.startswith("[{'element': 'grass'")
    assert "'family': 'Manteeny'" in result.stdout
    assert "'position': '3-1'" in result.stdout
    assert "Hệ " not in result.stdout


@pytest.mark.parametrize("stage_code", ["35", "35-", "0-1", "35-0", "foo-bar"])
def test_campaign_positions_api_rejects_invalid_stage_codes(stage_code: str):
    assets = Path(__file__).resolve().parents[1] / "assets"
    with pytest.raises(ValueError):
        resolve_campaign_positions(stage_code, assets)


def test_formation_resolver_falls_back_after_source_failure():
    assets = Path(__file__).resolve().parents[1] / "assets"
    cells = ['<div class="cell"></div>' for _ in range(25)]
    cells[10] = '<div class="cell occupied"><img src="/sprites/serrabloom.png"></div>'
    cells[24] = '<div class="cell occupied"><img src="/sprites/azurion.png"></div>'
    html = (
        '<article class="stage" id="stage-35-35" data-chapter="35" data-stages="35,36">'
        '<h2><span class="level">Lv.768</span></h2><div class="board">'
        + "".join(cells)
        + "</div></article>"
    )

    class FailedProvider:
        def get(self, chapter: int, stage: int):
            raise OSError("Offline snapshot unavailable")

    lookup = CampaignFormationResolver(
        FailedProvider(), CritterFormationsProvider(assets, fetch_page=lambda chapter: html)
    ).resolve(35, 35)

    assert lookup.provider == "CritterFormationsProvider"
    assert lookup.errors == ("FailedProvider: Offline snapshot unavailable",)
    assert lookup.formation is not None
    assert lookup.formation.stages == (35, 36)
    assert lookup.formation.source_url.endswith("#stage-35-35")
    assert lookup.formation.board[2][0] is not None
    assert lookup.formation.board[2][0].name == "Serrabloom"
    assert lookup.formation.board[4][4] is not None
    assert lookup.formation.board[4][4].name == "Azurion"
