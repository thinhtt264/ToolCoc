from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest
from gametool.core import Frame, Point
from gametool.features.campaign.formations import (
    CampaignFormation,
    FormationLookup,
    resolve_campaign_positions,
)


def test_direct_deploy_collapses_expanded_roster_before_using_board_controls():
    from gametool.features.campaign.deployment.direct import _wait_for_deployment_layout
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    expanded = Frame(
        cv2.imread(str(root / "tests/fixtures/campaign_32-31_expanded_roster.jpg")), 0.0, 1
    )
    collapsed = Frame(
        cv2.imread(str(root / "tests/fixtures/campaign_32-31_droppit_after.jpg")), 1.0, 2
    )
    runtime = CampaignRuntime(root / "assets")
    taps = []

    class Source:
        def latest(self):
            return collapsed if taps else expanded

    class Controller:
        def tap(self, point):
            taps.append(point)

    assert runtime.count.read(expanded.image) is None
    assert _wait_for_deployment_layout(
        expanded, Source(), Controller(), runtime.count, lambda: False
    ) is collapsed
    assert taps == [Point(495, 773)]


def test_direct_deploy_confirms_droppit_on_intermediate_board_with_red_badges():
    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _drag_destination,
    )
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid, campaign_board_grid
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-55_droppit_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-55_droppit_after.jpg"))
    runtime = CampaignRuntime(root / "assets")

    assert runtime.count.read(before) == 1
    assert runtime.count.read(after) == 2
    grid = campaign_board_grid(before)
    assert grid == campaign_board_grid(after) == CampaignBoardGrid(False, True)
    assert _drag_destination(grid, 4, 3, 1, 0) == Point(268, 435)
    assert _confirmed_drag_position(before, after, (4, 3), {(4, 4)}, Point(54, 745), 2, runtime.count)
    assert not _confirmed_drag_position(
        before, after, (5, 3), {(4, 4)}, Point(54, 745), 2, runtime.count
    )


def test_stage_50_43_confirms_first_drag_without_a_visible_board_badge():
    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _confirmed_new_slot_evidence,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    fixtures = Path(__file__).parent / "fixtures"
    before = cv2.imread(str(fixtures / "campaign_50-43_lickflicker_before.jpg"))
    after = cv2.imread(str(fixtures / "campaign_50-43_lickflicker_after.jpg"))
    runtime = CampaignRuntime(fixtures.parents[1] / "assets")
    card = runtime.catalog.find_name("Lickflicker")[0]

    assert runtime.count.read(before) == 0
    assert runtime.count.read(after) == 1
    assert _confirmed_new_slot_evidence(before, after, runtime.board, (1, 2), card) == (
        (1, 2),
        True,
    )
    assert _confirmed_drag_position(before, after, (1, 2), set(), Point(55, 645), 1, runtime.count)
    assert not _confirmed_drag_position(
        before, after, (2, 2), set(), Point(55, 645), 1, runtime.count
    )


def test_stage_56_10_confirms_orchitoria_in_first_column():
    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _confirmed_new_slot_evidence,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    fixtures = Path(__file__).parent / "fixtures"
    before = cv2.imread(str(fixtures / "campaign_56-10_orchitoria_before_0008.jpg"))
    after = cv2.imread(str(fixtures / "campaign_56-10_orchitoria_after_0016.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(fixtures.parents[1] / "assets")
    card = runtime.catalog.find_name("Orchitoria")[0]

    assert runtime.count.read(before) == 0
    assert runtime.count.read(after) == 1
    observed, _ = _confirmed_new_slot_evidence(before, after, runtime.board, (1, 1), card)
    assert observed == (1, 1)
    assert _confirmed_drag_position(before, after, (1, 1), set(), Point(55, 645), 1, runtime.count)
    assert not _confirmed_drag_position(
        before, after, (1, 2), set(), Point(55, 645), 1, runtime.count
    )


def test_stage_17_29_recognizes_visible_cobbledon_in_rock_roster():
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_17-29_cobbledon_roster.jpg"))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    card = _identify_roster_card(image, Point(54, 645), board, "rock")

    assert card is not None
    assert (card.name, card.tier) == ("Cobbledon", 2)


@pytest.mark.parametrize(
    ("fixture", "point", "element", "name", "tier"),
    [
        ("campaign_14-50_cobbledon_roster.png", Point(232, 645), "rock", "Cobbledon", 2),
        ("campaign_15-60_ospisces_roster.png", Point(143, 745), "water", "Ospisces", 2),
    ],
)
def test_roster_card_prefers_geometrically_consistent_portrait(fixture, point, element, name, tier):
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    fixtures = Path(__file__).parent / "fixtures"
    image = cv2.imread(str(fixtures / fixture))
    assert image is not None
    board = CampaignRuntime(fixtures.parents[1] / "assets").board

    card = _identify_roster_card(image, point, board, element)

    assert card is not None
    assert (card.name, card.tier) == (name, tier)


@pytest.mark.parametrize(
    ("fixture", "point"),
    [
        ("campaign_14-50_cobbledon_roster.png", Point(232, 645)),
        ("campaign_15-80_cobbledon_before_0094.jpg", Point(143, 645)),
        ("campaign_10-70_cobbledon.png", Point(144, 645)),
    ],
)
def test_rock_roster_rechecks_cached_dozy_when_card_is_cobbledon(tmp_path, fixture, point):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    fixtures = Path(__file__).parent / "fixtures"
    image = cv2.imread(str(fixtures / fixture))
    assert image is not None
    assets = fixtures.parents[1] / "assets"
    runtime = CampaignRuntime(assets)
    cache = CampaignCardCache(tmp_path, "account", assets)
    cache.remember_available(image, point, runtime.catalog.find_name("Dozy")[0])
    assert cache.match(image, point, "available", "rock") == ("dozy", 1)

    card = _confirmed_roster_card(image, image, point, runtime.board, "rock", cache)

    assert card is not None
    assert (card.name, card.tier) == ("Cobbledon", 2)
    assert cache.match(image, point, "available", "rock") is None


def test_stage_29_5_confirms_zapup_as_zapooch_family_with_card_cache(tmp_path):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(
        str(root / "tests/fixtures/campaign_29-5_lightning_roster_after_scroll.jpg")
    )
    after = cv2.imread(
        str(root / "tests/fixtures/campaign_29-5_lightning_roster_after_scroll_stable.jpg")
    )
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    cache = CampaignCardCache(tmp_path, "stage-29-5", root / "assets")

    card = _confirmed_roster_card(
        before, after, Point(454, 745), runtime.board, "lightning", cache
    )

    assert card is not None
    assert (card.family, card.tier) == (runtime.catalog.find_name("Zapooch")[0].family, 1)


def test_stage_19_24_rejects_wrong_family_after_drag():
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_19-24_before_wrong_waddledo_drag.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_19-24_after_wrong_waddledo_drag.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    placed = runtime.board.identify_slot(after, 3, 1, "water")
    assert placed.candidates and placed.candidates[0].tatari.family == "Maskfry"
    waddledo = runtime.catalog.find_name("Waddledo")[0]

    assert _confirmed_new_slot(before, after, runtime.board, (3, 1), waddledo) is None


@pytest.mark.parametrize("attempt", (1, 2))
def test_stage_32_30_droppit_changes_only_remaining_open_slot(attempt):
    from gametool.features.campaign.deployment.deploy import _new_slot
    from gametool.features.campaign.deployment.direct import _target_is_only_changed_open_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / f"tests/fixtures/campaign_32-30_droppit_before_{attempt}.jpg"))
    after = cv2.imread(str(root / f"tests/fixtures/campaign_32-30_droppit_after_{attempt}.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    occupied = {(row, column) for row in range(3, 6) for column in range(1, 6)} - {(5, 4)}

    assert runtime.count.read(before) == 14
    assert runtime.count.read(after) == 15
    assert _new_slot(before, after, runtime.board) in occupied
    assert _target_is_only_changed_open_slot(before, after, (5, 4), occupied)
    assert not _target_is_only_changed_open_slot(before, before, (5, 4), occupied)


def test_stage_32_30_zappur_confirms_position_when_board_identity_is_ambiguous():
    import time

    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _confirmed_new_slot_evidence,
        _verified_placement,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-30_zappur_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-30_zappur_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    zappur = runtime.catalog.find_name("Zappur")[0]

    assert runtime.count.read(before) == 1
    assert runtime.count.read(after) == 2
    assert _confirmed_new_slot_evidence(before, after, runtime.board, (3, 4), zappur) == (
        (3, 4), None
    )
    assert _confirmed_drag_position(
        before, after, (3, 4), {(4, 4)}, Point(143, 645), 2, runtime.count
    )
    now = time.monotonic()
    source = Frame(before, now - 0.1, 1)
    placed = Frame(after, now, 2)
    args = (runtime.board, (3, 4), {(4, 4)}, Point(143, 645), zappur, 2, runtime.count)
    assert _verified_placement(source, placed, *args)
    assert not _verified_placement(source, replace(placed, timestamp=source.timestamp), *args)
    assert not _verified_placement(source, placed, *args[:-2], 3, runtime.count)
    assert not _confirmed_drag_position(
        before, after, (3, 5), {(4, 4)}, Point(143, 645), 2, runtime.count
    )
    assert not _confirmed_drag_position(
        before, before, (3, 4), {(4, 4)}, Point(143, 645), 2, runtime.count
    )


def test_stage_32_31_droppit_ignores_low_score_wrong_identity_and_false_badge():
    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _confirmed_new_slot_evidence,
        _target_is_only_changed_open_slot,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-31_droppit_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-31_droppit_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    droppit = runtime.catalog.find_name("Droppit")[0]
    occupied = {(row, column) for row in (1, 2) for column in range(1, 6)} | {
        (3, 2), (3, 3), (3, 5)
    }

    assert runtime.count.read(before) == 13
    assert runtime.count.read(after) == 14
    assert _confirmed_new_slot_evidence(before, after, runtime.board, (3, 4), droppit) == (
        (4, 1), None
    )
    assert _confirmed_drag_position(
        before, after, (3, 4), occupied, Point(54, 745), 14, runtime.count
    )
    assert not _target_is_only_changed_open_slot(before, after, (4, 1), occupied)
    assert not _confirmed_drag_position(
        before, before, (3, 4), occupied, Point(54, 745), 14, runtime.count
    )


def test_stage_32_31_manteeny_confirms_target_without_neighbor_animation():
    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _confirmed_new_slot_evidence,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-31_manteeny_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-31_manteeny_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    manteeny = runtime.catalog.find_name("Manteeny")[0]
    occupied = {(1, 1), (1, 2), (1, 3), (1, 4), (2, 2), (2, 4), (2, 5), (3, 2)}

    assert runtime.count.read(before) == 8
    assert runtime.count.read(after) == 9
    assert _confirmed_new_slot_evidence(before, after, runtime.board, (1, 5), manteeny) == (
        (1, 5), None
    )
    assert _confirmed_drag_position(
        before, after, (1, 5), occupied, Point(54, 645), 9, runtime.count
    )


def test_stage_32_31_pyropup_needs_settled_frame_to_confirm_position():
    from gametool.features.campaign.deployment.direct import (
        _confirmed_drag_position,
        _confirmed_new_slot_evidence,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    frames = [
        cv2.imread(str(root / f"tests/fixtures/campaign_32-31_pyropup_{phase}.jpg"))
        for phase in ("before", "initial", "settled")
    ]
    assert all(frame is not None for frame in frames)
    before, initial, settled = frames
    runtime = CampaignRuntime(root / "assets")
    pyropup = runtime.catalog.find_name("Pyropup")[0]
    occupied = {(1, 1), (1, 3), (1, 4), (2, 4)}

    assert _confirmed_new_slot_evidence(before, initial, runtime.board, (1, 2), pyropup) == (
        (1, 2), None
    )
    assert runtime.count.read(initial) == runtime.count.read(settled) == 5
    assert not _confirmed_drag_position(
        before, initial, (1, 2), occupied, Point(143, 645), 5, runtime.count
    )
    assert _confirmed_drag_position(
        before, settled, (1, 2), occupied, Point(143, 645), 5, runtime.count
    )


def test_stage_28_74_accepts_complete_board_positions_with_substituted_cards():
    from gametool.features.campaign.deployment.direct import _complete_direct_board_positions
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_28-74_full_substituted_board.png"))
    assert image is not None
    runtime = CampaignRuntime(root / "assets")
    targets = {(row, column) for row in range(2, 5) for column in range(1, 6)}

    assert runtime.count.read(image) == 15
    assert _complete_direct_board_positions(image, runtime.board, targets)
    assert not _complete_direct_board_positions(
        image, runtime.board, targets - {(2, 1)} | {(1, 1)}
    )


def test_direct_deploy_ignores_animated_badge_in_already_occupied_slot(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    snapshade = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets").catalog.find_name(
        "Snapshade"
    )[0]
    rows = [list(row) for row in lookup.formation.board]
    rows[2][2] = snapshade
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (
            (3, 2) if target == (3, 3) else target,
            None if target == (3, 3) else True,
        ),
    )
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_target_is_only_changed_open_slot",
        lambda _before, _after, target, occupied: target == (3, 3) and (3, 2) in occupied,
    )
    monkeypatch.setattr(campaign_direct_deploy.time, "sleep", lambda _seconds: None)

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot", "Snapshade")
    assert len([action for action in actions if action[0] == "drag"]) == 2


def test_formation_signature_reuses_identical_board_across_stages():
    from gametool.features.campaign.deployment.direct import formation_signature
    from gametool.tatari_assets import TatariCatalog

    assets = Path(__file__).resolve().parents[1] / "assets"
    original = resolve_campaign_positions("35-35", assets)
    assert original.formation is not None
    same_board = replace(original, formation=replace(original.formation, stages=(36,)))
    original_placement = original.positions[0]
    alternate = next(
        tatari
        for tatari in TatariCatalog(assets).family(original_placement.tatari.family)
        if tatari.tier != original_placement.tatari.tier
    )
    same_family_rows = [list(row) for row in original.formation.board]
    same_family_rows[original_placement.row - 1][original_placement.column - 1] = alternate
    same_family = replace(
        original,
        formation=replace(
            original.formation, board=tuple(tuple(row) for row in same_family_rows)
        ),
    )
    rows = [list(row) for row in original.formation.board]
    rows[2][0], rows[2][1] = rows[2][1], rows[2][0]
    changed_board = replace(
        original,
        formation=replace(original.formation, board=tuple(tuple(row) for row in rows)),
    )

    assert formation_signature(original) == formation_signature(same_board)
    assert formation_signature(original) == formation_signature(same_family)
    assert formation_signature(original) != formation_signature(changed_board)


def test_rebuild_decision_tracks_changed_formation():
    from gametool.features.campaign.deployment.direct import should_rebuild_formation

    original = ((3, 1, "pandaroo"),)
    changed = ((3, 2, "pandaroo"),)

    assert should_rebuild_formation(None, original)
    assert should_rebuild_formation(original, changed)
    assert not should_rebuild_formation(original, original)


def test_element_filter_waits_past_stale_roster_frame():
    from gametool.features.campaign.deployment.direct import _wait_for_element_filter

    root = Path(__file__).resolve().parents[1]
    rock = cv2.imread(str(root / "tests/campaign_captures/deployment_ten_of_fifteen_avd.png"))
    lightning = cv2.imread(str(root / "tests/campaign_captures/roster_lightning_36_2_avd.png"))
    assert rock is not None and lightning is not None
    stale = Frame(rock, 0.0, 1)
    fresh = Frame(lightning, 0.0, 2)

    class Source:
        def __init__(self):
            self.frames = iter((stale, fresh))
            self.calls = 0

        def latest(self):
            self.calls += 1
            return next(self.frames)

    class Controller:
        def __init__(self):
            self.taps = []

        def tap(self, point):
            self.taps.append(point)

    source = Source()
    controller = Controller()

    result = _wait_for_element_filter(source, controller, stale, 360, lambda: False)

    assert result is fresh
    assert source.calls == 2
    assert controller.taps == [Point(360, 835)]


def test_direct_deploy_uses_stable_cheerspring_identity_over_wrong_cache():
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_38-10_cheerspring_before.jpg"))
    fresh = cv2.imread(str(root / "tests/fixtures/campaign_38-10_cheerspring_fresh.jpg"))
    assert before is not None and fresh is not None
    board = CampaignRuntime(root / "assets").board

    class WrongCache:
        def match(self, *_args):
            return ("zaplet", 1)

    card = _confirmed_roster_card(before, fresh, Point(143, 645), board, "lightning", WrongCache())

    assert card is not None
    assert card.name == "Cheerspring"


def test_stage_19_25_rechecks_poisoned_cache_before_drag(tmp_path):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_19-25_cached_wrong_waddledo_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_19-25_cached_wrong_waddledo_confirm.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    point = Point(143, 745)
    cache = CampaignCardCache(tmp_path, "wrong-water-card", root / "assets")
    cache.remember_available(before, point, runtime.catalog.find_name("Waddledo")[0])

    assert cache.match(before, point, "available", "water") == ("waddledo", 1)
    assert cache.match(after, point, "available", "water") == ("waddledo", 1)
    card = _confirmed_roster_card(before, after, point, runtime.board, "water", cache)

    assert card is not None
    assert card.name == "Ospisces"
    assert cache.match(after, point, "available", "water") is None
    restored = CampaignCardCache(tmp_path, "wrong-water-card", root / "assets")
    assert restored.match(after, point, "available", "water") is None


def test_warm_cache_uses_fast_sprite_agreement_for_clear_roster_card(tmp_path, monkeypatch):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_roster_pandaroot.png"))
    assert image is not None
    runtime = CampaignRuntime(root / "assets")
    point = Point(276, 645)
    cache = CampaignCardCache(tmp_path, "fast-card", root / "assets")
    cache.remember_available(image, point, runtime.catalog.find_name("Pandaroot")[0])

    def fail_full_recognition(*_args):
        pytest.fail("Clear cached card should not require full roster recognition")

    monkeypatch.setattr(campaign_direct_deploy, "_identify_roster_card", fail_full_recognition)
    card = campaign_direct_deploy._confirmed_roster_card(
        image, image, point, runtime.board, "grass", cache
    )

    assert card is not None
    assert (card.family, card.tier) == ("Pandaroo", 2)


def test_fast_sprite_agreement_rejects_similar_wrong_rock_card():
    from gametool.features.campaign.deployment.direct import _quick_cached_roster_agreement
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/roster_31_66_rockwu.png"))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    assert _quick_cached_roster_agreement(image, Point(55, 745), board, "rock", ("popa", 2)) is None


def test_direct_deploy_rejects_identity_change_during_roster_animation():
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    transition = cv2.imread(str(root / "tests/fixtures/campaign_38-10_cheerspring_transition.jpg"))
    fresh = cv2.imread(str(root / "tests/fixtures/campaign_38-10_cheerspring_fresh.jpg"))
    assert transition is not None and fresh is not None
    board = CampaignRuntime(root / "assets").board

    class WrongCache:
        def match(self, *_args):
            return ("zaplet", 1)

    assert _confirmed_roster_card(
        transition, fresh, Point(143, 645), board, "lightning", WrongCache()
    ) is None


def _single_pandaroot_game(*, landing_point: Point | None = None):
    from gametool.core import Rect
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.deployment.recall import (
        CampaignSlot,
        DeployedTatari,
        campaign_board_grid,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_roster_pandaroot.png"))
    assert image is not None
    cleared_image = image.copy()
    cleared_image[194:530, 105:435] = 50
    runtime = CampaignRuntime(root / "assets")
    tatari = runtime.catalog.find_name("Pandaroot")[0]
    rows = [[None] * 5 for _ in range(5)]
    rows[2][1] = tatari
    lookup = FormationLookup(
        CampaignFormation(35, (55,), "Lv.768", "test", tuple(tuple(row) for row in rows)),
        "test",
        (),
    )
    frame = Frame(image, 0.0, 1)
    count = [1]
    current_image = [image]
    landed_point = [None]
    landed_tatari = [tatari]
    actions = []

    class Source:
        def latest(self):
            return Frame(current_image[0], 0.0, 2)

    class Controller:
        def tap(self, point):
            actions.append(("tap", point))
            if point == Point(505, 443):
                count[0] = 0
                current_image[0] = cleared_image

        def swipe(self, start, end, duration_ms):
            actions.append(("swipe", start, end, duration_ms))

        def drag(self, start, end, duration_ms):
            actions.append(("drag", start, end, duration_ms))
            count[0] += 1
            image_after = current_image[0].copy()
            landed = landing_point or end
            landed_point[0] = landed
            landed_tatari[0] = _identify_roster_card(image, start, runtime.board, "grass") or tatari
            image_after[landed.y - 40 : landed.y + 10, landed.x - 25 : landed.x + 25] = (
                255, 0, 0
            )
            image_after[start.y - 35 : start.y + 35, start.x - 35 : start.x + 35] //= 2
            image_after[start.y - 20 : start.y + 20, start.x - 20 : start.x + 20] = (
                0,
                255,
                0,
            )
            current_image[0] = image_after

    class CountReader:
        def read(self, image):
            return count[0]

    def identify_slot(image, row, column, element, *, require_badge=True):
        center = campaign_board_grid(image).center(row, column)
        landed = landed_point[0]
        if landed is None or abs(center.x - landed.x) > 35 or abs(center.y - landed.y) > 35:
            return CampaignSlot(row, column, ())
        return CampaignSlot(
            row,
            column,
            (DeployedTatari(landed_tatari[0], 0.95, Rect(center.x - 20, center.y - 20, 40, 40)),),
            100,
        )

    runtime.board.identify_slot = identify_slot

    return frame, lookup, Source(), Controller(), runtime.board, CountReader(), count, actions


def test_verified_drag_uses_fresh_frames_without_reidentifying_card(monkeypatch):
    import time

    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    original_latest = source.latest
    original_drag = controller.drag
    waits = []
    source.last_backend = "wgc"
    source.latest = lambda: replace(original_latest(), timestamp=time.monotonic())

    def drag(start, end, duration_ms, *, hold_ms):
        assert (duration_ms, hold_ms) == (150, 160)
        waits.clear()
        original_drag(start, end, duration_ms)

    controller.drag = drag
    monkeypatch.setattr(direct, "RECALL_STABILITY_INTERVAL_S", 0)
    monkeypatch.setattr(direct.time, "sleep", waits.append)
    monkeypatch.setattr(direct, "_checked_drag_identity", lambda *_: pytest.fail("Redundant scan"))
    monkeypatch.setattr(board, "identify_slot", lambda *_a, **_kw: pytest.fail("Redundant scan"))
    outcome = direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert outcome.deployed == ("Pandaroot",)
    assert count[0] == 1
    assert [a[0] for a in actions].count("drag") == 1
    assert not waits


@pytest.mark.parametrize(
    "change", ["count", "card", "stale", "unchanged", "pixel", "sparkle", "persistent"]
)
def test_slow_recognition_rechecks_new_frame_before_drag(monkeypatch, change):
    import time

    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    latest, drag = source.latest, controller.drag
    ready = False
    scans, messages, rescans = [], [], []
    refreshed = False

    def measure(phase, *args, **fields):
        nonlocal ready
        if phase == "scan_to_candidate":
            ready = True
            scans.append(fields["family"])
            assert len(scans) <= 6, "Repeated the same scan without progress"
        if phase == "rescan":
            rescans.append(fields)

    def refresh():
        nonlocal refreshed, ready
        current = latest()
        if ready:
            ready = False
            refreshed = True
            if change == "count":
                count[0] = 1
            if change in ("card", "persistent", "pixel", "sparkle"):
                current = replace(current, image=current.image.copy())
                if change == "pixel":
                    current.image[645, 276, 0] ^= 1
                elif change == "sparkle":
                    current.image[635:640, 268:273] = 255
                else:
                    current.image[620:670, 251:301] = 0
            if change == "stale":
                return replace(current, timestamp=time.monotonic() - 0.5)
            return replace(current, timestamp=time.monotonic())
        slow = not refreshed or (change == "persistent" and not count[0])
        return replace(current, timestamp=time.monotonic() - (0.36 if slow else 0))

    def checked_drag(start, end, duration_ms, *, hold_ms):
        assert refreshed and change != "count"
        assert len(scans) == (2 if change in ("card", "stale") else 1)
        assert messages == ["Đang kéo Pandaroot vào ô 3-2"]
        drag(start, end, duration_ms)

    def progress(message):
        if message.startswith("Đang kéo "):
            messages.append(message)

    source.latest = refresh
    source.last_backend = "wgc"
    controller.drag = checked_drag
    monkeypatch.setattr(direct, "measure", measure)
    monkeypatch.setattr(direct, "RECALL_STABILITY_INTERVAL_S", 0)
    args = frame, lookup, source, controller, board, reader
    if change in ("count", "persistent"):
        reason = "count changed" if change == "count" else "unstable"
        with pytest.raises(direct.DirectDeploymentError, match=reason):
            direct.deploy_formation_direct(*args, on_progress=progress)
        assert not messages
        assert not any(a[0] == "drag" for a in actions)
        if change == "persistent":
            assert [r["consecutive"] for r in rescans] == [1, 2, 3, 4, 5]
            assert all(r["reason"] == "portrait_changed" for r in rescans)
    else:
        outcome = direct.deploy_formation_direct(*args, on_progress=progress)
        assert outcome.deployed == ("Pandaroot",)
        assert [a[0] for a in actions].count("drag") == 1
        if change in ("card", "stale"):
            assert rescans[0]["reason"] == ("portrait_changed" if change == "card" else "stale")
        else:
            assert not rescans


def test_direct_deploy_recovers_changed_filter_without_recalling_first_card(monkeypatch):
    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    rows = [list(row) for row in lookup.formation.board]
    rows[2][2] = next(t for t, *_ in board.templates if t.name == "Snapshade")
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    wrong = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_64-20_water_selected.png"))
    latest = source.latest
    reads = 0

    def changed_filter():
        nonlocal reads
        current = latest()
        if count[0] == 1:
            reads += 1
            if reads >= 2 and actions.count(("tap", Point(240, 835))) < 2:
                changed = current.image.copy()
                changed[595:865] = wrong[595:865]
                return replace(current, image=changed)
        return current

    source.latest = changed_filter
    monkeypatch.setattr(direct, "RECALL_STABILITY_INTERVAL_S", 0)
    outcome = direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert outcome.deployed == ("Pandaroot", "Snapshade")
    assert count[0] == 2
    assert actions.count(("tap", Point(505, 443))) == 1
    assert actions.count(("tap", Point(240, 835))) == 2
    assert [a[0] for a in actions].count("drag") == 2


def test_direct_deploy_scrolls_before_using_clipped_card(monkeypatch):
    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    scrolled = False

    def scroll(_source, current, _controller, start, end):
        nonlocal scrolled
        assert start.x > end.x and not scrolled
        scrolled = True
        return current, False

    monkeypatch.setattr(direct, "RECALL_STABILITY_INTERVAL_S", 0)
    monkeypatch.setattr(direct, "_scroll_roster", scroll)
    monkeypatch.setattr(
        direct, "_visible_cards", lambda _, layout: (Point(276 if scrolled else 499, 645),)
    )
    outcome = direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert scrolled and outcome.deployed == ("Pandaroot",)
    assert [a[1] for a in actions if a[0] == "drag"] == [Point(276, 645)]


def test_direct_deploy_recalls_all_and_drags_matching_roster_card_into_target():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    outcome = deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert actions[0] == ("tap", Point(505, 443))
    assert ("tap", Point(240, 835)) in actions
    assert any(
        action[0] == "drag" and action[1:3] == (Point(276, 645), Point(212, 385))
        for action in actions
    )
    assert count[0] == 1
    assert outcome.deployed == ("Pandaroot",)


def test_stage_32_55_regression_rejects_wrong_family_and_landing():
    from gametool.features.campaign.deployment.deploy import _identify_roster_card, _new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-55_before_wrong_slot.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-55_after_wrong_slot.jpg"))
    assert before is not None and after is not None

    runtime = CampaignRuntime(root / "assets")
    # The capture belongs to the Armorjaw layout, independent of the default recommendation.
    armorjaw = next(
        placement
        for variant in range(runtime.formation("32-55").variants)
        for placement in runtime.formation("32-55", variant).positions
        if placement.tatari.name == "Armorjaw"
    )
    selected = _identify_roster_card(before, Point(233, 645), runtime.board, "water", None)

    assert selected is None or selected.family == "Snowcub"
    assert armorjaw.tatari.family == "Maskfry"
    assert (armorjaw.row, armorjaw.column) == (3, 1)
    assert _new_slot(before, after, runtime.board) == (2, 1)


def test_stage_32_55_regression_accepts_real_tideon_badge_below_old_threshold():
    from gametool.features.campaign.deployment.deploy import _new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-55_low_badge_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-55_low_badge_after.png"))
    assert before is not None and after is not None

    board = CampaignRuntime(root / "assets").board
    assert _new_slot(before, after, board) == (4, 3)


@pytest.mark.parametrize("attempt", (1, 2))
def test_stage_32_61_confirms_solaflora_when_empty_cell_has_badge_noise(attempt):
    from gametool.features.campaign.deployment.deploy import _new_slot
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.deployment.recall import campaign_board_grid
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(
        str(root / f"tests/fixtures/campaign_32-61_solaflora_before_{attempt}.jpg")
    )
    after = cv2.imread(
        str(root / f"tests/fixtures/campaign_32-61_solaflora_after_{attempt}.jpg")
    )
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    center = campaign_board_grid(before).center(4, 1)
    solaflora = runtime.catalog.find_name("Solaflora")[0]

    assert runtime.board._badge_pixels(before, center) >= 50
    assert _new_slot(before, after, runtime.board) == (4, 1)
    assert _confirmed_new_slot(before, after, runtime.board, (4, 1), solaflora) == (4, 1)
    assert _confirmed_new_slot(before, after, runtime.board, (4, 2), solaflora) == (4, 1)


def test_stage_36_15_prefers_cheerspring_at_target_over_star_effect_below():
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_36-15_cheerspring_before.jpg"))
    early = cv2.imread(str(root / "tests/fixtures/campaign_36-15_cheerspring_early.jpg"))
    settled = cv2.imread(str(root / "tests/fixtures/campaign_36-15_cheerspring_settled.jpg"))
    assert before is not None and early is not None and settled is not None
    runtime = CampaignRuntime(root / "assets")
    cheerspring = runtime.catalog.find_name("Cheerspring")[0]

    assert _confirmed_new_slot(before, early, runtime.board, (4, 4), cheerspring) == (4, 4)
    assert _confirmed_new_slot(before, settled, runtime.board, (4, 4), cheerspring) == (4, 4)
    assert _confirmed_new_slot(before, early, runtime.board, (5, 4), cheerspring) == (4, 4)


@pytest.mark.parametrize("attempt", (1, 2))
def test_stage_36_15_confirms_blitzmane_with_covered_element_badge(attempt):
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(
        str(root / f"tests/fixtures/campaign_36-15_blitzmane_hidden_badge_{attempt}.jpg")
    )
    assert image is not None
    runtime = CampaignRuntime(root / "assets")
    blitzmane = runtime.catalog.find_name("Blitzmane")[0]

    assert not runtime.board.identify_slot(image, 3, 2, "lightning").candidates
    assert _confirmed_new_slot(image, image, runtime.board, (3, 2), blitzmane) == (3, 2)


def test_stage_36_41_confirms_rockwu_at_nearest_cell_without_visible_badge():
    from gametool.features.campaign.deployment.deploy import _new_slot
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.deployment.recall import campaign_board_grid
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_36-41_rockwu_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_36-41_rockwu_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    rockwu = runtime.catalog.find_name("Rockwu")[0]
    center = campaign_board_grid(after).center(2, 3)

    assert runtime.board._badge_pixels(after, center) == 0
    assert _new_slot(before, after, runtime.board) is None
    assert _confirmed_new_slot(before, after, runtime.board, (2, 3), rockwu) == (2, 3)
    assert _confirmed_new_slot(before, after, runtime.board, (3, 3), rockwu) is None


@pytest.mark.parametrize(
    "fixture",
    ("campaign_roster_zenscarab_984.jpg", "campaign_roster_zenscarab_966.jpg"),
)
def test_stage_43_60_recognizes_zenscarab_in_rock_roster(fixture):
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures" / fixture))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    card = _identify_roster_card(image, Point(144, 745), board, "rock", None)

    assert card is not None
    assert (card.name, card.tier) == ("Zenscarab", 3)


def test_stage_48_1_recognizes_pandarrior_in_windows_roster():
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_48-1_pandarrior_roster.png"))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    card = _identify_roster_card(image, Point(60, 60), board, "grass")

    assert card is not None
    assert (card.name, card.tier) == ("Pandarrior", 3)


def test_stage_43_60_finds_sealoon_after_roster_shifts_on_failed_drag():
    from gametool.features.campaign.deployment.direct import _available_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/fixtures/campaign_sealoon_after_missed_drag.png"))
    assert image is not None
    runtime = CampaignRuntime(root / "assets")
    sealoon = runtime.catalog.find_name("Sealoon")[0]

    assert _available_roster_card(image, runtime.board, "water", sealoon) == Point(365, 645)


def test_stage_32_55_regression_confirms_clawzor_after_camera_change():
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-55_clawzor_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-55_clawzor_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    clawzor = runtime.catalog.find_name("Clawzor")[0]
    maskfry = runtime.catalog.find_name("Maskfry")[0]

    assert _confirmed_new_slot(before, after, runtime.board, (2, 1), clawzor) == (2, 1)
    assert _confirmed_new_slot(before, after, runtime.board, (2, 1), maskfry) is None


def test_stage_32_55_regression_rejects_wrong_family_even_at_target_slot():
    import time

    from gametool.features.campaign.deployment.direct import (
        _confirmed_new_slot,
        _verified_placement,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_32-55_before_wrong_slot.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_32-55_after_wrong_slot.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    maskfry = runtime.catalog.find_name("Maskfry")[0]

    assert _confirmed_new_slot(before, after, runtime.board, (2, 1), maskfry) is None
    now = time.monotonic()
    assert not _verified_placement(
        Frame(before, now - 0.1, 1), Frame(after, now, 2), runtime.board, (2, 1), set(),
        Point(233, 645), maskfry, runtime.count.read(before) + 1, runtime.count,
    )


def test_stage_49_47_confirms_phantifox_despite_neighboring_false_badge():
    from gametool.features.campaign.deployment.deploy import _new_slot
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_49-47_phantifox_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_49-47_phantifox_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    phantifox = runtime.catalog.find_name("Phantifox")[0]

    assert _new_slot(before, after, runtime.board) is None
    assert _confirmed_new_slot(before, after, runtime.board, (3, 1), phantifox) == (3, 1)
    assert _confirmed_new_slot(before, after, runtime.board, (3, 2), phantifox) is None


def test_stage_49_50_confirms_rockong_despite_weak_wrong_sprite_match():
    from gametool.features.campaign.deployment.deploy import _new_slot
    from gametool.features.campaign.deployment.direct import _confirmed_new_slot
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_49-50_rockong_before.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_49-50_rockong_after.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    rockong = runtime.catalog.find_name("Rockong")[0]
    candidates = runtime.board.identify_slot(after, 1, 4, rockong.element, require_badge=False)

    assert _new_slot(before, after, runtime.board) == (1, 4)
    assert candidates.candidates[0].tatari.family != rockong.family
    assert candidates.candidates[0].score < 0.6
    assert _confirmed_new_slot(before, after, runtime.board, (1, 4), rockong) == (1, 4)


def test_direct_deploy_rejects_wrong_slot_even_when_count_increases(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game(
        landing_point=Point(210, 302)
    )
    monkeypatch.setattr(campaign_direct_deploy, "_new_slot", lambda _before, _after, _board: (2, 2))

    with pytest.raises(DirectDeploymentError, match="wrong slot") as failure:
        campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader
        )

    assert count[0] == 1
    assert failure.value.diagnostics["expected_slot"] == [3, 2]
    assert failure.value.diagnostics["observed_slot"] == [2, 2]
    assert len([action for action in actions if action[0] == "drag"]) == 1


def test_direct_deploy_waits_for_slot_confirmation_after_animated_badge(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    observations = iter(((2, 2), (3, 2)))
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda *_args: (next(observations), True),
    )

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert len([action for action in actions if action[0] == "drag"]) == 1


def test_direct_deploy_rechecks_uncertain_target_after_animation(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    checked = []
    progress = []
    proofs = iter((False, True))
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, None),
    )
    monkeypatch.setattr(
        campaign_direct_deploy, "_confirmed_drag_position", lambda *_args: next(proofs)
    )
    monkeypatch.setattr(
        campaign_direct_deploy, "arrange_formation", lambda *_args, **_kwargs: checked.append(True)
    )
    monkeypatch.setattr(campaign_direct_deploy.time, "sleep", lambda _seconds: None)

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader, on_progress=progress.append
    )

    assert outcome.deployed == ("Pandaroot",)
    assert checked == []
    assert not any("toàn bàn" in message for message in progress)


@pytest.mark.parametrize("positions_verified", (True, False))
def test_direct_deploy_uses_board_positions_before_full_arrangement(
    monkeypatch, positions_verified
):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.arrange import ArrangementOutcome

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    checked = []
    monkeypatch.setattr(
        campaign_direct_deploy, "_confirmed_new_slot_evidence", lambda *_args: (None, None)
    )
    monkeypatch.setattr(campaign_direct_deploy, "_confirmed_drag_position", lambda *_args: False)
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_complete_direct_board_positions",
        lambda *_args: positions_verified,
    )

    def arrange(current, *_args, **_kwargs):
        checked.append(True)
        return ArrangementOutcome(current, (), (), True, "complete")

    monkeypatch.setattr(campaign_direct_deploy, "arrange_formation", arrange)
    monkeypatch.setattr(campaign_direct_deploy.time, "sleep", lambda _seconds: None)

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert len(checked) == (0 if positions_verified else 1)


def test_direct_deploy_honors_stop_during_final_arrangement(monkeypatch):
    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    progress = []
    monkeypatch.setattr(direct.time, "sleep", lambda _seconds: None)

    with pytest.raises(InterruptedError):
        direct.deploy_formation_direct(
            frame,
            lookup,
            source,
            controller,
            board,
            reader,
            verify_board=True,
            on_progress=progress.append,
            should_stop=lambda: "Đang kiểm tra và chỉnh lại toàn bộ đội hình" in progress,
        )


@pytest.mark.parametrize("verified", (True, False))
def test_direct_deploy_requires_full_board_verification_before_completion(monkeypatch, verified):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.arrange import ArrangementOutcome
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    checked = []

    def arrange(current, *args, **kwargs):
        checked.append(current)
        return ArrangementOutcome(
            current, (), (), verified, "complete" if verified else "board_unverified"
        )

    monkeypatch.setattr(campaign_direct_deploy, "arrange_formation", arrange)
    if verified:
        outcome = campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader, verify_board=True
        )
        assert outcome.deployed == ("Pandaroot",)
    else:
        with pytest.raises(DirectDeploymentError, match="board unverified"):
            campaign_direct_deploy.deploy_formation_direct(
                frame, lookup, source, controller, board, reader, verify_board=True
            )
    assert len(checked) == 1


@pytest.mark.parametrize("verified", (True, False))
@pytest.mark.parametrize("observed", (None, (3, 2)))
def test_direct_deploy_defers_unrecognized_slot_to_full_board_verification(
    monkeypatch, verified, observed
):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.arrange import ArrangementOutcome
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    checked = []

    monkeypatch.setattr(
        campaign_direct_deploy, "_confirmed_new_slot_evidence", lambda *_args: (observed, None)
    )
    monkeypatch.setattr(campaign_direct_deploy, "_confirmed_drag_position", lambda *_args: False)
    monkeypatch.setattr(campaign_direct_deploy.time, "sleep", lambda _seconds: None)

    def arrange(current, *args, **kwargs):
        checked.append(current)
        return ArrangementOutcome(
            current, (), (), verified, "complete" if verified else "board_unverified"
        )

    monkeypatch.setattr(campaign_direct_deploy, "arrange_formation", arrange)
    if verified:
        outcome = campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader, verify_board=True
        )
        assert outcome.deployed == ("Pandaroot",)
    else:
        with pytest.raises(DirectDeploymentError, match="board unverified") as failure:
            campaign_direct_deploy.deploy_formation_direct(
                frame, lookup, source, controller, board, reader, verify_board=True
            )
        assert failure.value.diagnostics["deferred_slots"] == [
            {
                "name": "Pandaroot",
                "expected_slot": [3, 2],
                "observed_slot": list(observed) if observed else None,
                "expected_count": 1,
                "observed_count": 1,
            }
        ]
    assert len(checked) == 1
    assert len([action for action in actions if action[0] == "drag"]) == 1


def test_direct_deploy_rejects_wrong_identity_despite_target_position_proof(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy, "_confirmed_new_slot_evidence", lambda *_args: (None, False)
    )
    monkeypatch.setattr(campaign_direct_deploy, "_confirmed_drag_position", lambda *_args: True)
    monkeypatch.setattr(campaign_direct_deploy.time, "sleep", lambda _seconds: None)

    with pytest.raises(DirectDeploymentError, match="wrong Tatari"):
        campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader
        )


def test_direct_deploy_rejects_checked_card_without_new_board_unit():
    from gametool.features.campaign.deployment.direct import (
        DirectDeploymentError,
        deploy_formation_direct,
    )

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    original_drag = controller.drag

    def drag_without_new_unit(start, end, duration_ms):
        original_drag(start, end, duration_ms)
        count[0] = 0

    controller.drag = drag_without_new_unit

    class Cache:
        remembered = False

        def match(self, *args):
            return None

        def remember_available(self, *args):
            self.remembered = True

    cache = Cache()

    with pytest.raises(DirectDeploymentError, match="Campaign drag was not accepted"):
        deploy_formation_direct(frame, lookup, source, controller, board, reader, card_cache=cache)

    assert count[0] == 0
    assert not cache.remembered
    assert len([action for action in actions if action[0] == "drag"]) == 1


@pytest.mark.parametrize("identity_verified", (True, False))
def test_direct_deploy_caches_only_board_verified_identity(monkeypatch, identity_verified):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.arrange import ArrangementOutcome

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    checked = []
    progress = []

    class Cache:
        remembered = False

        def match(self, *_args):
            return None

        def remember_available(self, *_args):
            self.remembered = True

    cache = Cache()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, identity_verified or None),
    )

    def arrange(current, *_args, **_kwargs):
        checked.append(current)
        return ArrangementOutcome(current, (), (), True, "complete")

    monkeypatch.setattr(campaign_direct_deploy, "arrange_formation", arrange)
    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader,
        card_cache=cache, on_progress=progress.append,
    )

    assert outcome.deployed == ("Pandaroot",)
    assert cache.remembered is identity_verified
    assert checked == []
    assert not any("toàn bàn" in message for message in progress)


def test_campaign_34_50_checked_card_is_the_humbleetle_alternate():
    from gametool.features.campaign.deployment.deploy import (
        _card_is_deployed,
        _identify_roster_card,
        _visible_cards,
    )
    from gametool.features.campaign.runtime import CampaignRuntime

    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    fixture = Path(__file__).parent / "fixtures/campaign_34-50_zenscarab_as_rockfu.jpg"
    image = cv2.imread(str(fixture))
    assert runtime.count.read(image) == 4
    point = _visible_cards(image)[2]
    assert _card_is_deployed(image, point)
    card = _identify_roster_card(image, point, runtime.board, "rock")
    assert card is not None and card.name == "Zenscarab"
    assert card.family == runtime.catalog.find_name("Humbleetle")[0].family


def test_campaign_34_50_board_recognizes_zenscarab_in_rockfu_slot():
    from gametool.features.campaign.deployment.direct import _checked_drag_identity
    from gametool.features.campaign.runtime import CampaignRuntime

    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    fixture = Path(__file__).parent / "fixtures/campaign_34-50_zenscarab_as_rockfu.jpg"
    image = cv2.imread(str(fixture))
    slot = runtime.board.identify_slot(image, 3, 3, "rock", require_badge=False)
    assert slot.candidates[0].tatari.name == "Zenscarab"
    rockfu = runtime.catalog.find_name("Rockfu")[0]
    actual = _checked_drag_identity(image, image, runtime.board, (3, 3), Point(232, 645), rockfu)
    assert actual is not None and actual.name == "Zenscarab"


@pytest.mark.parametrize("move_confirmed", (True, False))
def test_direct_deploy_redirects_mislabeled_card_and_keeps_original_family(
    monkeypatch, move_confirmed
):
    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    alternate = next(t for t, *_ in board.templates if t.name == "Snapshade")
    rows = [list(row) for row in lookup.formation.board]
    rows[0][0] = alternate
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    monkeypatch.setattr(direct, "_checked_drag_identity", lambda *_args: alternate)

    def evidence(_before, _after, _board, target, _card):
        if count[0] == 2:
            return target, True
        if target == (1, 1) and move_confirmed:
            return target, True
        return target, None

    monkeypatch.setattr(direct, "_confirmed_new_slot_evidence", evidence)
    if not move_confirmed:
        with pytest.raises(direct.DirectDeploymentError, match="wrong Tatari"):
            direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
        assert count[0] == 1
        return

    # Simulate the original family being found on another card after the redirect.
    identify = direct._identify_roster_card
    pandaroot = rows[2][1]

    def identify_remaining(image, point, board, element, cache=None):
        if count[0] == 1 and point == Point(365, 645):
            return pandaroot
        return identify(image, point, board, element, cache)

    monkeypatch.setattr(direct, "_identify_roster_card", identify_remaining)
    outcome = direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert outcome.deployed == ("Snapshade", "Pandaroot")
    assert [action[0] for action in actions if action[0] != "tap"] == ["drag", "swipe", "drag"]
    assert count[0] == 2


def test_first_drag_uses_visible_floor_before_any_badges(monkeypatch):
    from gametool.features.campaign.deployment import direct
    from gametool.features.campaign.deployment.recall import campaign_board_grid

    fixtures = Path(__file__).parent / "fixtures"
    empty = cv2.imread(str(fixtures / "campaign_64-20_lightning_selected.png"))
    deployed = cv2.imread(str(fixtures / "campaign_64-21_deployed.png"))
    assert campaign_board_grid(deployed).center(1, 3) == Point(268, 270)
    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    rows = [list(row) for row in lookup.formation.board]
    rows[0][2], rows[2][1] = rows[2][1], None
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    latest = source.latest

    def empty_floor():
        current = latest()
        if not count[0]:
            current.image[220:530, 115:420] = empty[220:530, 115:420]
        return current

    source.latest = empty_floor
    monkeypatch.setattr(direct, "RECALL_STABILITY_INTERVAL_S", 0)
    direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert [a[2] for a in actions if a[0] == "drag"] == [Point(268, 270)]


@pytest.mark.parametrize("visible", [True, False])
def test_empty_board_release_and_retries_stay_in_drag_preview(visible):
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid, _drag_destination

    # Dashed tile boundaries in campaign_33-69_sonarbat_drag.jpg.
    grid = CampaignBoardGrid(False, visible)
    for row, top in enumerate((253, 307, 361, 415, 469), 1):
        for column, left in enumerate((135, 189, 243, 297, 351), 1):
            points = [_drag_destination(grid, row, column, 0, i) for i in range(3)]
            assert len(set(points)) == 3
            for point in points:
                assert left + 3 <= point.x <= left + 51
                assert top + 3 <= point.y <= top + 51


def test_empty_board_sonarbat_retries_stay_inside_row_three():
    from gametool.features.campaign.deployment.direct import _drag_destination
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid
    from gametool.features.campaign.runtime import CampaignRuntime

    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    image = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_33-69_sonarbat_drag.jpg"))
    assert runtime.count.read(image) == 0
    points = [_drag_destination(CampaignBoardGrid(False), 3, 5, 0, i) for i in range(3)]
    # Dashed grid in the drag preview. The old retry (383, 354) was above row 3.
    assert all(352 < point.x < 406 and 361 < point.y < 415 for point in points)
    assert len(set(points)) == 3


def test_direct_deploy_uses_safe_row_four_target_on_empty_board():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    rows = [list(row) for row in lookup.formation.board]
    rows[3][3] = rows[2][1]
    rows[2][1] = None
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))

    deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert any(
        action[0] == "drag" and action[1:3] == (Point(276, 645), Point(326, 437))
        for action in actions
    )


def test_direct_deploy_uses_safe_row_one_target_on_empty_board():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    rows = [list(row) for row in lookup.formation.board]
    rows[0][1] = rows[2][1]
    rows[2][1] = None
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))

    deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert any(
        action[0] == "drag" and action[1:3] == (Point(276, 645), Point(212, 263))
        for action in actions
    )


def test_direct_deploy_uses_current_grid_after_first_card(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, True),
    )
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[0][0] = runtime.catalog.find_name("Snapshade")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    monkeypatch.setattr(
        campaign_direct_deploy,
        "campaign_board_grid",
        lambda _image: CampaignBoardGrid(False, True) if count[0] else CampaignBoardGrid(True),
    )

    campaign_direct_deploy.deploy_formation_direct(frame, lookup, source, controller, board, reader)

    drags = [action for action in actions if action[0] == "drag"]
    assert len(drags) == 2
    assert drags[1][2] == CampaignBoardGrid(False, True).center(1, 1)


def test_direct_deploy_uses_intermediate_grid_when_single_badge_is_unrecognized(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, True),
    )
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[0][0] = runtime.catalog.find_name("Snapshade")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    monkeypatch.setattr(
        campaign_direct_deploy,
        "campaign_board_grid",
        lambda _image: CampaignBoardGrid(False) if count[0] == 1 else CampaignBoardGrid(False, True),
    )

    campaign_direct_deploy.deploy_formation_direct(frame, lookup, source, controller, board, reader)

    drags = [action for action in actions if action[0] == "drag"]
    assert len(drags) == 2
    assert drags[1][2] == Point(160, 270)


def test_direct_deploy_uses_safe_row_one_target_when_grid_looks_compact(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.recall import CampaignBoardGrid
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, True),
    )
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[0][0] = runtime.catalog.find_name("Snapshade")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    monkeypatch.setattr(
        campaign_direct_deploy, "campaign_board_grid", lambda _image: CampaignBoardGrid(True)
    )
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_new_slot",
        lambda _before, _after, _board: (3, 2) if count[0] == 1 else (1, 1),
    )

    campaign_direct_deploy.deploy_formation_direct(frame, lookup, source, controller, board, reader)

    drags = [action for action in actions if action[0] == "drag"]
    assert len(drags) == 2
    assert drags[1][2] == Point(170, 293)


def test_direct_deploy_raises_when_recall_all_does_not_clear_board():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    controller.tap = lambda point: actions.append(("tap", point))

    with pytest.raises(RuntimeError, match="Recall all"):
        deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert count[0] == 1
    assert not any(action[0] == "drag" for action in actions)


def test_direct_deploy_retries_unstable_recall_once(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.recall import CampaignCountConfirmation

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    confirm = campaign_direct_deploy.confirm_recall_count
    calls = [0]

    def unstable_once(*args, **kwargs):
        calls[0] += 1
        if calls[0] == 1:
            return CampaignCountConfirmation(frame, 1, (0, 1), False, False, 0)
        return confirm(*args, **kwargs)

    monkeypatch.setattr(campaign_direct_deploy, "confirm_recall_count", unstable_once)
    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert [action for action in actions if action == ("tap", Point(505, 443))] == [
        ("tap", Point(505, 443)),
        ("tap", Point(505, 443)),
    ]


def test_stage_30_49_retries_recall_when_original_team_returns(monkeypatch):
    from gametool.features.campaign.deployment import direct
    from gametool.features.campaign.runtime import CampaignRuntime

    fixtures = Path(__file__).parent / "fixtures"
    before, clearing, restored = (
        Frame(cv2.imread(str(fixtures / f"campaign_30-49_{name}.jpg")), elapsed, index)
        for index, (name, elapsed) in enumerate(
            (
                ("before_recall_0001", 0.0),
                ("during_recall_0002", 0.188),
                ("reverted_recall_0005", 0.688),
            )
        )
    )
    runtime = CampaignRuntime(fixtures.parents[1] / "assets")
    _, lookup, *_ = _single_pandaroot_game()
    now = [0.0]
    taps = []

    class Source:
        def latest(self):
            if not taps or now[0] < clearing.timestamp:
                return before
            return restored if now[0] >= restored.timestamp else clearing

    class Controller:
        def tap(self, point):
            taps.append(point)

        def drag(self, *_args):
            pytest.fail("Cannot drag until recall is confirmed")

    def sleep(seconds):
        now[0] += seconds

    monkeypatch.setattr(direct.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(direct.time, "sleep", sleep)

    with pytest.raises(InterruptedError):
        direct.deploy_formation_direct(
            before,
            lookup,
            Source(),
            Controller(),
            runtime.board,
            runtime.count,
            should_stop=lambda: len(taps) >= 2 or now[0] > 7,
        )

    assert taps == [Point(505, 443), Point(505, 443)]


def test_direct_deploy_stops_if_recalled_board_reappears_during_filter(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()

    def reverted_filter(_source, _controller, current, _x, _should_stop):
        count[0] = 1
        return current

    monkeypatch.setattr(campaign_direct_deploy, "_wait_for_element_filter", reverted_filter)
    with pytest.raises(DirectDeploymentError, match="count changed") as failure:
        campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader
        )

    assert failure.value.diagnostics["observed_count"] == 1
    assert not any(action[0] == "drag" for action in actions)


def test_direct_deploy_stops_if_recalled_board_reappears_after_filter(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.deployment.direct import DirectDeploymentError

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    filter_finished = [False]
    original_latest = source.latest

    def filtered(_source, _controller, current, _x, _should_stop):
        filter_finished[0] = True
        return current

    def reverted_latest():
        if filter_finished[0]:
            count[0] = 1
        return original_latest()

    monkeypatch.setattr(campaign_direct_deploy, "_wait_for_element_filter", filtered)
    source.latest = reverted_latest

    with pytest.raises(DirectDeploymentError, match="count changed") as failure:
        campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader
        )

    assert failure.value.diagnostics["observed_count"] == 1
    assert not any(action[0] == "drag" for action in actions)


def test_direct_deploy_raises_when_drag_does_not_add_unit():
    from gametool.features.campaign.deployment.direct import (
        DirectDeploymentError,
        deploy_formation_direct,
    )

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    controller.drag = lambda start, end, duration_ms: actions.append(
        ("drag", start, end, duration_ms)
    )

    with pytest.raises(DirectDeploymentError, match="not accepted") as failure:
        deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert count[0] == 0
    assert failure.value.diagnostics["observed_count"] == 0
    assert failure.value.diagnostics["attempts"][0]["name"] == "Pandaroot"
    assert not failure.value.diagnostics["attempts"][0]["target_changed"]
    assert len([action for action in actions if action[0] == "drag"]) == 3


def test_direct_deploy_retries_only_the_missed_drag():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    rows = [list(row) for row in lookup.formation.board]
    rows[4][3] = rows[2][1]
    rows[2][1] = None
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    original_drag = controller.drag
    attempts = 0

    def intermittent_drag(start, end, duration_ms):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            actions.append(("drag", start, end, duration_ms))
            return
        original_drag(start, end, duration_ms)

    controller.drag = intermittent_drag
    progress = []
    outcome = deploy_formation_direct(
        frame, lookup, source, controller, board, reader, on_progress=progress.append
    )

    assert attempts == 2
    assert [msg for msg in progress if msg.startswith("Đang kéo")] == [
        "Đang kéo Pandaroot vào ô 5-4",
        "Đang kéo lại Pandaroot vào ô 5-4",
    ]
    assert count[0] == 1
    assert outcome.deployed == ("Pandaroot",)
    assert [action[2] for action in actions if action[0] == "drag"] == [
        Point(326, 483),
        Point(326, 476),
    ]


def test_direct_deploy_rescans_when_failed_drag_moves_card_out_of_view(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    identify = campaign_direct_deploy._identify_roster_card
    dragged = False

    def missed_drag(start, end, duration_ms):
        nonlocal dragged
        dragged = True
        actions.append(("drag", start, end, duration_ms))

    def identify_after_scroll(image, point, board, element, cache):
        return None if dragged else identify(image, point, board, element, cache)

    def stop_after_rescan(*_args):
        raise RuntimeError("roster rescan reached")

    controller.drag = missed_drag
    monkeypatch.setattr(campaign_direct_deploy, "_identify_roster_card", identify_after_scroll)
    monkeypatch.setattr(campaign_direct_deploy, "_available_roster_card", lambda *_: None)
    monkeypatch.setattr(campaign_direct_deploy, "_scroll_roster", stop_after_rescan)

    with pytest.raises(RuntimeError, match="roster rescan reached"):
        campaign_direct_deploy.deploy_formation_direct(
            frame, lookup, source, controller, board, reader
        )

    assert len([action for action in actions if action[0] == "drag"]) == 1


def test_direct_deploy_relocates_roster_card_before_drag_retry(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, True),
    )
    original_drag = controller.drag
    attempts = 0

    def shifted_drag(start, end, duration_ms):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            actions.append(("drag", start, end, duration_ms))
            return
        original_drag(start, end, duration_ms)

    controller.drag = shifted_drag
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_available_roster_card",
        lambda image, board, element, card, layout: Point(365, 645),
    )

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert [action[1] for action in actions if action[0] == "drag"] == [
        Point(276, 645),
        Point(365, 645),
    ]


def test_direct_deploy_retries_right_edge_cell_below_center(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()
    rows = [list(row) for row in lookup.formation.board]
    rows[2][4] = rows[2][1]
    rows[2][1] = None
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    original_drag = controller.drag
    attempts = 0

    def intermittent_drag(start, end, duration_ms):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            actions.append(("drag", start, end, duration_ms))
            return
        original_drag(start, end, duration_ms)

    controller.drag = intermittent_drag
    monkeypatch.setattr(campaign_direct_deploy, "_new_slot", lambda _before, _after, _board: (3, 5))
    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert count[0] == 1
    assert outcome.deployed == ("Pandaroot",)
    assert [action[2] for action in actions if action[0] == "drag"] == [
        Point(379, 385),
        Point(379, 384),
        Point(379, 386),
    ]


def test_direct_deploy_stops_before_dragging_any_card():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()

    with pytest.raises(InterruptedError):
        deploy_formation_direct(
            frame,
            lookup,
            source,
            controller,
            board,
            reader,
            should_stop=lambda: len(actions) >= 1,
        )

    assert not any(action[0] == "drag" for action in actions)


def test_direct_deploy_identifies_each_unchanged_roster_card_once(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_confirmed_new_slot_evidence",
        lambda _before, _after, _board, target, _card: (target, True),
    )
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[2][2] = runtime.catalog.find_name("Snapshade")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    original = campaign_direct_deploy._identify_roster_card
    identifications = []

    def identify(image, point, board, element, card_cache):
        identifications.append(point)
        return original(image, point, board, element, card_cache)

    monkeypatch.setattr(campaign_direct_deploy, "_identify_roster_card", identify)
    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot", "Snapshade")
    assert identifications.count(Point(98, 645)) == 1
    assert identifications.count(Point(187, 645)) == 1
    assert len([action for action in actions if action[0] == "drag"]) == 2


@pytest.mark.parametrize("first_match", ["unknown", "wrong_family"])
def test_direct_deploy_rechecks_roster_card_after_reversing_scroll(monkeypatch, first_match):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    wanted = lookup.positions[0].tatari
    wrong = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets").catalog.find_name(
        "Snapshade"
    )[0]
    identities = iter((None if first_match == "unknown" else wrong, wanted))
    calls = []

    def identify(image, point, board, element, card_cache):
        calls.append(point)
        return next(identities)

    monkeypatch.setattr(campaign_direct_deploy, "_visible_cards", lambda image, layout: (Point(276, 645),))
    monkeypatch.setattr(campaign_direct_deploy, "_identify_roster_card", identify)
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_scroll_roster",
        lambda source, current, controller, start, end: (current, True),
    )

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert calls == [Point(276, 645), Point(276, 645)]


@pytest.mark.parametrize("scan", ["wrong_family", "unreadable", "edge_only"])
def test_direct_deploy_distinguishes_missing_family_after_final_scan(monkeypatch, scan):
    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    from gametool.tatari_assets import TatariCatalog
    wrong = TatariCatalog(Path(__file__).resolve().parents[1] / "assets").find_name("Snapshade")[0]
    point = Point(42 if scan == "edge_only" else 276, 645)
    monkeypatch.setattr(direct, "_visible_cards", lambda image, layout: (point,))
    monkeypatch.setattr(
        direct, "_identify_roster_card", lambda *args: None if scan == "unreadable" else wrong
    )
    monkeypatch.setattr(direct, "_scroll_roster", lambda *args: (frame, True))
    with pytest.raises(direct.DirectDeploymentError) as error:
        direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert error.value.diagnostics["missing"][0]["name"] == "Pandaroot"
    assert isinstance(error.value, direct.MissingTatariError) == (scan == "wrong_family")


def test_direct_deploy_rechecks_last_roster_page_before_reporting_missing(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    wanted = lookup.positions[0].tatari
    wrong = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets").catalog.find_name(
        "Snapshade"
    )[0]
    identities = iter((wrong, wrong, wanted))
    calls = []

    def identify(image, point, board, element, card_cache):
        calls.append(point)
        return next(identities)

    monkeypatch.setattr(campaign_direct_deploy, "_visible_cards", lambda image, layout: (Point(276, 645),))
    monkeypatch.setattr(campaign_direct_deploy, "_identify_roster_card", identify)
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_scroll_roster",
        lambda source, current, controller, start, end: (current, True),
    )

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert calls == [Point(276, 645)] * 3


@pytest.mark.parametrize("stable_reads", [0, 1])
def test_direct_deploy_rechecks_card_position_after_roster_animation(monkeypatch, stable_reads):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    shifted = frame.image.copy()
    shifted[595:795, 10:470] = np.roll(frame.image[595:795, 10:470], 24, axis=1)
    wanted = lookup.positions[0].tatari
    identified = False
    reads_after_identification = 0

    def identify(image, point, board, element, card_cache):
        nonlocal identified
        identified = True
        return wanted

    original_latest = source.latest

    def latest():
        nonlocal reads_after_identification
        if identified:
            reads_after_identification += 1
            if reads_after_identification > stable_reads:
                return Frame(shifted, 0.0, 3)
        return original_latest()

    source.latest = latest
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_visible_cards",
        lambda image, layout: (Point(300, 645),) if image is shifted else (Point(276, 645),),
    )
    monkeypatch.setattr(campaign_direct_deploy, "_identify_roster_card", identify)
    monkeypatch.setattr(campaign_direct_deploy, "_new_slot", lambda _before, _after, _board: (3, 2))

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert [action[1] for action in actions if action[0] == "drag"] == [Point(300, 645)]


def test_direct_deploy_confirms_count_before_dragging_next_card():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[2][2] = runtime.catalog.find_name("Snapshade")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    original_read = reader.read

    def read(image):
        actions.append(("read",))
        return original_read(image)

    reader.read = read
    deploy_formation_direct(frame, lookup, source, controller, board, reader)

    drags = [index for index, action in enumerate(actions) if action[0] == "drag"]
    assert len(drags) == 2
    assert any(action[0] == "read" for action in actions[drags[0] + 1 : drags[1]])
    assert any(action[0] == "read" for action in actions[drags[1] + 1 :])


def test_direct_deploy_uses_available_tier_of_the_same_family():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[2][1] = runtime.catalog.find_name("Clucky")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))

    outcome = deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert outcome.deployed == ("Cluckeroo",)
    assert outcome.substitutions == (("Clucky T1", "Cluckeroo T2"),)
    assert any(action[0] == "drag" and action[1] == Point(454, 645) for action in actions)


def test_direct_deploy_saves_new_tier_after_correcting_stale_cache(tmp_path):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment.direct import deploy_formation_direct
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
    assets = Path(__file__).resolve().parents[1] / "assets"
    old_card = CampaignRuntime(assets).catalog.find_name("Pandaroo")[0]
    rows = [list(row) for row in lookup.formation.board]
    rows[2][1] = old_card
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))
    point = Point(276, 645)
    cache = CampaignCardCache(tmp_path, "evolved-card", assets)
    cache.remember_available(frame.image, point, old_card)
    assert cache.match(frame.image, point, "available", "grass") == ("pandaroo", 1)

    outcome = deploy_formation_direct(
        frame, lookup, source, controller, board, reader, card_cache=cache
    )

    assert outcome.substitutions == (("Pandaroo T1", "Pandaroot T2"),)
    restored = CampaignCardCache(tmp_path, "evolved-card", assets)
    assert restored.match(frame.image, point, "available", "grass") == ("pandaroo", 2)


def test_direct_deploy_uses_t2_when_formation_requests_t3():
    from gametool.features.campaign.deployment.direct import deploy_formation_direct
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    rows = [list(row) for row in lookup.formation.board]
    rows[2][1] = runtime.catalog.find_name("Pandarrior")[0]
    lookup = replace(lookup, formation=replace(lookup.formation, board=tuple(map(tuple, rows))))

    outcome = deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert outcome.deployed == ("Pandaroot",)
    assert outcome.substitutions == (("Pandarrior T3", "Pandaroot T2"),)
    assert any(action[0] == "drag" and action[1] == Point(276, 645) for action in actions)


def test_direct_deploy_uses_visible_family_without_roster_scroll(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_scroll_roster",
        lambda source, frame, controller, start, end: pytest.fail("roster scrolled"),
    )

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert any(action[0] == "drag" and action[1] == Point(276, 645) for action in actions)


def test_direct_deploy_scans_cards_revealed_while_scrolling_back(monkeypatch):
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy
    from gametool.features.campaign.runtime import CampaignRuntime

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    wanted = runtime.catalog.find_name("Pandaroot")[0]
    first_page = frame.image.copy()
    last_page = first_page.copy()
    last_page[610:680, 240:310] = 200
    visible_image = [last_page]
    source.latest = lambda: Frame(visible_image[0], 0.0, 2)
    monkeypatch.setattr(campaign_direct_deploy, "_wait_for_roster", lambda _source, current: current)
    monkeypatch.setattr(campaign_direct_deploy, "_new_slot", lambda _before, _after, _board: (3, 2))
    monkeypatch.setattr(
        campaign_direct_deploy, "_visible_cards", lambda _image, layout: (Point(276, 645),)
    )
    monkeypatch.setattr(
        campaign_direct_deploy,
        "_identify_roster_card",
        lambda image, point, board, element, card_cache: (
            wanted if image[645, 276, 0] != 200 else None
        ),
    )
    scrolls = iter(
        (
            (Frame(last_page, 0.0, 3), True),
            (Frame(first_page, 0.0, 4), False),
            (Frame(first_page, 0.0, 5), True),
        )
    )
    def scroll(source, frame, controller, start, end):
        result = next(scrolls)
        visible_image[0] = result[0].image
        return result

    monkeypatch.setattr(campaign_direct_deploy, "_scroll_roster", scroll)

    outcome = campaign_direct_deploy.deploy_formation_direct(
        frame, lookup, source, controller, board, reader
    )

    assert outcome.deployed == ("Pandaroot",)
    assert any(action[0] == "drag" and action[1] == Point(276, 645) for action in actions)


def test_direct_deploy_rejects_count_increase_without_visible_new_slot():
    from gametool.features.campaign.deployment.direct import (
        DirectDeploymentError,
        deploy_formation_direct,
    )

    frame, lookup, source, controller, board, reader, count, actions = _single_pandaroot_game()

    def miss_target(start, end, duration_ms):
        actions.append(("drag", start, end, duration_ms))
        count[0] += 1

    controller.drag = miss_target

    with pytest.raises(DirectDeploymentError, match="unverified") as failure:
        deploy_formation_direct(frame, lookup, source, controller, board, reader)

    assert count[0] == 1
    assert failure.value.diagnostics["expected_slot"] == [3, 2]
    assert failure.value.diagnostics["observed_slot"] is None


def test_drag_diagnosis_marks_camera_transition_as_uncertain():
    from gametool.features.campaign.deployment.direct import _diagnose_drags

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/campaign_captures/deployment_two_of_fifteen_avd.png"))
    assert before is not None
    after = cv2.bitwise_not(before)
    attempt = (
        "Blitzmane",
        3,
        2,
        Point(143, 745),
        Point(210, 360),
        Frame(before, 0.0, 1),
        Frame(after, 0.0, 2),
    )

    diagnosis = _diagnose_drags([attempt])[0]

    assert diagnosis["camera_transition"] is True
    assert diagnosis["target_changed"] is None


def test_live_roster_identifies_zapantler_after_other_cards_are_deployed():
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/deployment_two_of_fifteen_avd.png"))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    card = _identify_roster_card(image, Point(54, 745), board, "lightning")

    assert card is not None
    assert (card.name, card.tier) == ("Zapantler", 3)


@pytest.mark.parametrize(
    ("number", "row", "expected"),
    [(1050, 645, "Zapup"), (1100, 645, "Zapup"), (1050, 745, "Wobbler")],
)
def test_stage_30_10_recognizes_cards_with_costumes_at_roster_end(number, row, expected):
    from gametool.features.campaign.deployment.deploy import _identify_roster_card, _visible_cards
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / f"tests/fixtures/campaign_30-10_lightning_roster_{number}.jpg"))
    assert image is not None
    runtime = CampaignRuntime(root / "assets")
    point = max((point for point in _visible_cards(image) if point.y == row), key=lambda p: p.x)

    card = _identify_roster_card(image, point, runtime.board, "lightning")

    assert card == runtime.catalog.find_name(expected)[0]


@pytest.mark.parametrize(
    ("point", "expected"),
    [(Point(55, 645), "Boltallion"), (Point(233, 645), "Zapantler")],
)
def test_stage_53_60_confirms_lightning_roster_identity(point, expected, tmp_path):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_53-60_lightning_roster_0180.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_53-60_lightning_roster_0192.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    cache = CampaignCardCache(tmp_path, "stage-53-60", root / "assets")

    card = _confirmed_roster_card(before, after, point, runtime.board, "lightning", cache)

    assert card == runtime.catalog.find_name(expected)[0]


@pytest.mark.parametrize(
    ("point", "name", "family", "tier", "stale_name"),
    [
        (Point(55, 645), "Boltallion", "Zapuni", 4, None),
        (Point(55, 645), "Boltallion", "Zapuni", 4, "Voltmare"),
        (Point(233, 645), "Zapantler", "Voltfawn", 3, None),
    ],
)
def test_stage_54_20_confirms_lightning_card_after_scroll(
    point, name, family, tier, stale_name, tmp_path
):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment.direct import _confirmed_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    before = cv2.imread(str(root / "tests/fixtures/campaign_54-20_lightning_roster_0162.jpg"))
    after = cv2.imread(str(root / "tests/fixtures/campaign_54-20_lightning_roster_0163.jpg"))
    assert before is not None and after is not None
    runtime = CampaignRuntime(root / "assets")
    cache = CampaignCardCache(tmp_path, "stage-54-20", root / "assets")
    if stale_name is not None:
        cache.remember_available(before, point, runtime.catalog.find_name(stale_name)[0])
        assert cache.match(after, point, "available", "lightning") == ("zapuni", 3)

    card = _confirmed_roster_card(before, after, point, runtime.board, "lightning", cache)

    assert card is not None
    assert (card.name, card.family, card.tier) == (name, family, tier)
    assert cache.match(after, point, "available", "lightning") is None


@pytest.mark.parametrize(
    ("point", "family"),
    [(Point(144, 745), "Voltfawn"), (Point(233, 745), "Zappur")],
)
def test_production_lightning_roster_separates_similar_adjacent_families(point, family):
    from gametool.features.campaign.deployment.deploy import _identify_roster_card
    from gametool.features.campaign.runtime import CampaignRuntime

    root = Path(__file__).resolve().parents[1]
    image = cv2.imread(str(root / "tests/campaign_captures/roster_lightning_production_31_66.png"))
    assert image is not None
    board = CampaignRuntime(root / "assets").board

    card = _identify_roster_card(image, point, board, "lightning")

    assert card is not None
    assert card.family == family


def test_direct_deploy_reuses_cached_family_on_next_run(tmp_path, monkeypatch):
    from gametool.features.campaign.card_cache import CampaignCardCache
    from gametool.features.campaign.deployment import direct as campaign_direct_deploy

    matches: list[tuple[str, int] | None] = []
    original = CampaignCardCache.match

    def match(self, image, point, state, element):
        result = original(self, image, point, state, element)
        matches.append(result)
        return result

    monkeypatch.setattr(CampaignCardCache, "match", match)
    first_pass_hits = None
    for pass_number in range(2):
        frame, lookup, source, controller, board, reader, _, _ = _single_pandaroot_game()
        campaign_direct_deploy.deploy_formation_direct(
            frame,
            lookup,
            source,
            controller,
            board,
            reader,
            card_cache=CampaignCardCache(
                tmp_path, "emulator-5554", Path(__file__).resolve().parents[1] / "assets"
            ),
        )
        if pass_number == 0:
            first_pass_hits = sum(result is not None for result in matches)

    assert first_pass_hits == 0
    assert any(result is not None for result in matches)


def test_no_duplicate_drag_when_post_input_capture_is_lost(monkeypatch):
    from gametool.features.campaign.deployment import direct

    frame, lookup, source, controller, board, reader, _, actions = _single_pandaroot_game()
    original_latest = source.latest
    attempts = []
    controller.drag = lambda *args: attempts.append(args)
    source.latest = lambda: None if attempts else original_latest()
    monkeypatch.setattr(direct.time, "sleep", lambda _: None)
    monkeypatch.setattr(direct, "RECALL_STABILITY_INTERVAL_S", 0)
    with pytest.raises(direct.DirectDeploymentError, match="not accepted"):
        direct.deploy_formation_direct(frame, lookup, source, controller, board, reader)
    assert len(attempts) == 1
    assert not any(action[0] == "swipe" for action in actions)
