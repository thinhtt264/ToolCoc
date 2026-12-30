"""Check labeled real screenshots through the campaign recognition flow."""

import json
from pathlib import Path

import cv2
import pytest
from gametool.core import Frame
from gametool.features.campaign.board import assignment as campaign_board_assignment
from gametool.features.campaign.board.assignment import verified_campaign_inventory
from gametool.features.campaign.board.memory import (
    CampaignBoardMemory,
    infer_inventory_from_prior_board,
)
from gametool.features.campaign.deployment.arrange import arrange_formation
from gametool.features.campaign.deployment.recall import select_recall_candidates
from gametool.features.campaign.runtime import CampaignRuntime
from gametool.vision.templates import normalize_campaign_screenshot


@pytest.fixture(scope="module")
def runtime():
    return CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")


def test_campaign_66_14_recognizes_both_available_cards_in_first_grass_column(runtime):
    from gametool.desktop.session import check_resolution
    from gametool.features.campaign.deployment.deploy import _identify_roster_card, _visible_cards
    from gametool.features.campaign.deployment.direct import _fully_visible

    image = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_66-14_grass.png"))
    recognized = set()
    layout = check_resolution(720, 1280, 320).roster
    cards = _visible_cards(image, layout)
    assert [point.x for point in cards[:5]] == [55, 144, 233, 322, 411]
    for point in cards:
        if not _fully_visible(image, point):
            continue
        card = _identify_roster_card(image, point, runtime.board, "grass")
        if card is not None:
            recognized.add((point.y, card.name, card.tier))

    assert {(645, "Orchitoria", 4), (745, "Hyphoria", 3)} <= recognized


def test_campaign_66_14_keeps_first_column_on_refresh_and_retry(runtime, monkeypatch):
    from gametool.core import Point
    from gametool.desktop.session import check_resolution
    from gametool.features.campaign.deployment import direct

    image = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_66-14_grass.png"))
    layout = check_resolution(720, 1280, 320).roster
    monkeypatch.setattr(direct.time, "monotonic", lambda: 10.0)
    before = Frame(image, 9.8, 1)
    fresh = Frame(image.copy(), 10.0, 2)
    for name, y in (("Orchitoria", 645), ("Hyphoria", 745)):
        point = Point(55, y)
        assert direct._drag_refresh_issue(before, fresh, point, layout) is None
        card = runtime.catalog.find_name(name)[0]
        assert direct._available_roster_card(image, runtime.board, "grass", card, layout) == point


def test_campaign_stage_39_30_distinguishes_nine_from_zero(runtime):
    image = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_39-30_stage_unknown.png"))
    assert runtime.stage.read(image) == (39, 30)


def test_campaign_10_70_recognizes_cobbledon_in_second_rock_card(runtime):
    from gametool.features.campaign.deployment.deploy import _identify_roster_card, _visible_cards

    image = cv2.imread(str(Path(__file__).parent / "fixtures/campaign_10-70_cobbledon.png"))
    point = _visible_cards(image)[1]
    card = _identify_roster_card(image, point, runtime.board, "rock")
    assert card is not None
    assert (card.family, card.tier, card.name) == ("Rubblet", 2, "Cobbledon")
    other = _identify_roster_card(image, _visible_cards(image)[3], runtime.board, "rock")
    assert other is not None and (other.family, other.tier) == ("Dozy", 2)


@pytest.mark.parametrize(
    "fixture,element,x,name",
    [
        ("campaign_10-70_cobbledon.png", "rock", 144, "Cobbledon"),
        ("campaign_10-70_sealing.jpg", "water", 282, "Sealing"),
    ],
)
def test_campaign_10_70_index_resolves_difficult_cards_before_color_fallback(
    runtime, fixture, element, x, name
):
    from gametool.core import Point

    image = cv2.imread(str(Path(__file__).parent / "fixtures" / fixture))
    for dx in (-1, 0, 1):
        ref = runtime.board.portraits.identify(image, Point(x + dx, 645), element)
        assert ref is not None and ref.name == name


@pytest.mark.parametrize(
    "filename,expected",
    json.loads(
        (Path(__file__).resolve().parent / "campaign_captures/cases.json").read_text(
            encoding="utf-8"
        )
    ).items(),
)
def test_campaign_capture_recognizes_stage_count_and_missing_families(runtime, filename, expected):
    captured = cv2.imread(str(Path(__file__).resolve().parent / "campaign_captures" / filename))
    assert captured is not None, filename
    image = normalize_campaign_screenshot(captured)
    assert runtime.home.detect(image) is not None
    stage = runtime.stage.read(image)
    assert stage is not None
    assert f"{stage[0]}-{stage[1]}" == expected["stage"]
    count = runtime.count.read(image)
    assert count == expected["count"]
    lookup = runtime.formation(expected["stage"])
    assert lookup.formation is not None
    families = {placement.tatari.family.casefold() for placement in lookup.positions}
    names = {placement.tatari.name.casefold() for placement in lookup.positions}
    if "missing" in expected:
        observed = verified_campaign_inventory(image, runtime.board, families, names, count)
        if "prior_board" in expected:
            assert observed is None
            state = json.loads(
                (Path(__file__).resolve().parent / "campaign_captures" / expected["prior_board"])
                .read_text(encoding="utf-8")
            )
            prior_image = cv2.imread(
                str(Path(__file__).resolve().parent / "campaign_captures/board_state_35-61.png")
            )
            assert prior_image is not None
            memory = CampaignBoardMemory(
                state["stage"],
                {(row, column): family for row, column, family in state["positions"]},
                prior_image,
            )
            inventory = infer_inventory_from_prior_board(
                memory, image, runtime.board, families, names, count
            )
        else:
            assert observed is not None
            assert len(observed) == count
            inventory = set(observed.values())
        assert inventory is not None
        assert sorted(families - inventory) == sorted(expected["missing"])


def test_campaign_capture_35_61_can_plan_arrangement(runtime):
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "campaign_captures/board_state_35-61.png")
    )
    assert image is not None
    frame = Frame(image, 0.0, 1)
    lookup = runtime.formation("35-61")
    observed = []

    class Source:
        def latest(self):
            return frame

    class Controller:
        def swipe(self, *args):
            pytest.fail("Planning must not send a swipe")

    outcome = arrange_formation(
        frame,
        lookup,
        Source(),
        Controller(),
        runtime.board,
        runtime.count.read,
        on_observed_board=lambda board, _: observed.append(board),
        max_drags=0,
    )
    assert outcome.reason == "complete"
    assert len(observed) == 1
    assert set(observed[0].values()) == {
        placement.tatari.family.casefold() for placement in lookup.positions
    }


def test_campaign_capture_rejects_incorrect_prior_board(runtime):
    root = Path(__file__).resolve().parent / "campaign_captures"
    image = cv2.imread(str(root / "recall_35-75.png"))
    prior_image = cv2.imread(str(root / "board_state_35-61.png"))
    assert image is not None and prior_image is not None
    state = json.loads((root / "board_state_35-61.json").read_text(encoding="utf-8"))
    positions = {(row, column): family for row, column, family in state["positions"]}
    positions[(2, 2)] = positions[(2, 1)]
    lookup = runtime.formation("35-75")

    assert infer_inventory_from_prior_board(
        CampaignBoardMemory("35-61", positions, prior_image),
        image,
        runtime.board,
        {placement.tatari.family.casefold() for placement in lookup.positions},
        {placement.tatari.name.casefold() for placement in lookup.positions},
        13,
    ) is None


def test_campaign_capture_rejects_prior_board_with_hidden_extras(runtime):
    root = Path(__file__).resolve().parent / "campaign_captures"
    image = cv2.imread(str(root / "recall_35-75.png"))
    prior_image = cv2.imread(str(root / "board_state_35-61.png"))
    assert image is not None and prior_image is not None
    state = json.loads((root / "board_state_35-61.json").read_text(encoding="utf-8"))
    lookup = runtime.formation("35-75")

    assert infer_inventory_from_prior_board(
        CampaignBoardMemory(
            state["stage"],
            {(row, column): family for row, column, family in state["positions"]},
            prior_image,
        ),
        image, runtime.board,
        {placement.tatari.family.casefold() for placement in lookup.positions},
        {placement.tatari.name.casefold() for placement in lookup.positions}, 13,
    ) is None


def test_campaign_avd_capture_finds_voltmare_after_first_recall(runtime):
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "campaign_captures/avd_35-75_extra_voltmare.png")
    )
    assert image is not None
    lookup = runtime.formation("35-75")
    families = {placement.tatari.family.casefold() for placement in lookup.positions}

    slots = runtime.board.rank_slots(image, families)
    candidates = select_recall_candidates(slots, families)

    assert [(slot.row, slot.column, item.tatari.name) for slot, item in candidates] == [
        (2, 3, "Voltmare"),
        (2, 5, "Voltling"),
    ]


def test_campaign_avd_capture_rejects_ambiguous_prior_inventory(runtime):
    root = Path(__file__).resolve().parent / "campaign_captures"
    image = cv2.imread(str(root / "avd_35-75_after_recall.png"))
    prior_image = cv2.imread(str(root / "board_state_35-61.png"))
    assert image is not None and prior_image is not None
    state = json.loads((root / "board_state_35-61.json").read_text(encoding="utf-8"))
    memory = CampaignBoardMemory(
        state["stage"],
        {(row, column): family for row, column, family in state["positions"]},
        prior_image,
    )
    lookup = runtime.formation("35-75")

    assert infer_inventory_from_prior_board(
        memory, image, runtime.board,
        {placement.tatari.family.casefold() for placement in lookup.positions},
        {placement.tatari.name.casefold() for placement in lookup.positions},
        13,
    ) is None


def test_campaign_ldplayer_capture_finds_hidden_extra(runtime):
    root = Path(__file__).resolve().parent / "campaign_captures"
    image = cv2.imread(str(root / "ldplayer_35-75_hidden_extras.png"))
    assert image is not None
    lookup = runtime.formation("35-75")
    families = {placement.tatari.family.casefold() for placement in lookup.positions}
    state = json.loads((root / "board_state_35-61.json").read_text(encoding="utf-8"))
    memory = CampaignBoardMemory(
        state["stage"],
        {(row, column): family for row, column, family in state["positions"]},
        cv2.imread(str(root / "board_state_35-61.png")),
    )

    slots = runtime.board.rank_slots(image, families)
    candidates = select_recall_candidates(slots, families)

    assert (2, 5, "Voltling") in [
        (slot.row, slot.column, item.tatari.name) for slot, item in candidates
    ]
    assert (3, 5, "Dozy") in [
        (slot.row, slot.column, item.tatari.name) for slot, item in candidates
    ]
    assert infer_inventory_from_prior_board(
        memory, image, runtime.board, families,
        {placement.tatari.name.casefold() for placement in lookup.positions}, 13,
    ) is None


def test_campaign_ldplayer_animation_still_finds_hidden_extra(runtime):
    image = cv2.imread(str(
        Path(__file__).resolve().parent
        / "campaign_captures/ldplayer_35-75_hidden_extras_animation.png"
    ))
    assert image is not None
    lookup = runtime.formation("35-75")
    families = {placement.tatari.family.casefold() for placement in lookup.positions}

    slots = runtime.board.rank_slots(image, families)

    assert (3, 5, "Dozy") in [
        (slot.row, slot.column, item.tatari.name)
        for slot, item in select_recall_candidates(slots, families)
    ]


def test_campaign_avd_compact_capture_finds_hidden_extras(runtime):
    image = cv2.imread(str(
        Path(__file__).resolve().parent
        / "campaign_captures/avd_35-75_hidden_extras_compact.png"
    ))
    assert image is not None
    lookup = runtime.formation("35-75")
    families = {placement.tatari.family.casefold() for placement in lookup.positions}

    slots = runtime.board.rank_slots(image, families)

    assert [
        (slot.row, slot.column, item.tatari.name)
        for slot, item in select_recall_candidates(slots, families)
    ] == [(2, 5, "Voltling"), (3, 5, "Zapooch")]


@pytest.mark.parametrize("filename,stage", [
    ("diagnosis_35-75.png", "35-75"),
])
def test_campaign_hidden_slot_scan_keeps_recommended_units(runtime, filename, stage):
    image = cv2.imread(str(Path(__file__).resolve().parent / "campaign_captures" / filename))
    assert image is not None
    lookup = runtime.formation(stage)
    families = {placement.tatari.family.casefold() for placement in lookup.positions}

    assert select_recall_candidates(runtime.board.rank_slots(image, families), families) == ()


def test_campaign_avd_capture_can_plan_arrangement_after_deploy(runtime):
    image = cv2.imread(str(
        Path(__file__).resolve().parent
        / "campaign_captures/avd_35-75_ready_to_arrange.png"
    ))
    assert image is not None
    frame = Frame(image, 0.0, 1)
    lookup = runtime.formation("35-75")
    observed = []

    class Source:
        def latest(self):
            return frame

    class Controller:
        def swipe(self, *args):
            pytest.fail("Planning must not send a swipe")

    outcome = arrange_formation(
        frame, lookup, Source(), Controller(), runtime.board, runtime.count.read,
        on_observed_board=lambda board, _: observed.append(board), max_drags=0,
    )

    assert outcome.reason == "move_limit"
    assert len(observed) == 1
    assert set(observed[0].values()) == {
        placement.tatari.family.casefold() for placement in lookup.positions
    }


def test_campaign_avd_capture_verifies_final_arrangement(runtime):
    image = cv2.imread(str(
        Path(__file__).resolve().parent / "campaign_captures/avd_35-75_arranged.png"
    ))
    assert image is not None
    lookup = runtime.formation("35-75")
    frame = Frame(image, 0.0, 1)

    class Source:
        def latest(self):
            return frame

    class Controller:
        def swipe(self, *args):
            pytest.fail("Already arranged board must not send a swipe")

    outcome = arrange_formation(
        frame, lookup, Source(), Controller(), runtime.board, runtime.count.read,
        max_drags=0,
    )

    assert outcome.reason == "complete"
    assert outcome.verified
    assert outcome.sent == ()


def test_campaign_capture_reuses_verified_board_when_only_roster_changes(monkeypatch):
    image = cv2.imread(
        str(Path(__file__).resolve().parent / "campaign_captures/diagnosis_35-75.png")
    )
    assert image is not None
    runtime = CampaignRuntime(Path(__file__).resolve().parents[1] / "assets")
    lookup = runtime.formation("35-75")
    families = {placement.tatari.family.casefold() for placement in lookup.positions}
    names = {placement.tatari.name.casefold() for placement in lookup.positions}
    observed = campaign_board_assignment.verified_campaign_inventory(
        image, runtime.board, families, names, 13
    )
    assert observed is not None
    changed_roster = image.copy()
    changed_roster[640, 150] = 0
    monkeypatch.setattr(
        campaign_board_assignment,
        "verified_partial_recommended_inventory",
        lambda *args: pytest.fail("Unchanged board should reuse its verified inventory"),
    )

    assert campaign_board_assignment.verified_campaign_inventory(
        changed_roster, runtime.board, families, names, 13
    ) == observed
