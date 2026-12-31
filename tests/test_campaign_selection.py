from pathlib import Path
from types import SimpleNamespace

from gametool.features.campaign.formations import resolve_campaign_positions
from gametool.features.campaign.selection import CampaignFormationSelection


def test_queued_team_only_applies_on_next_turn_and_follows_its_own_stage_range():
    assets = Path(__file__).resolve().parents[1] / "assets"

    def load(code, variant=0):
        return resolve_campaign_positions(code, assets, variant=variant)

    runtime = SimpleNamespace(formation=load)
    editor = CampaignFormationSelection()
    editor.load("67-16", load("67-16"))
    editor.select("67-16", load("67-16", 1), 1, defer=True)
    assert editor.active_lookup() == load("67-16")
    assert editor.preview_lookup() == load("67-16", 1)
    for code in ("67-16", "67-17", "67-19"):
        assert editor.begin_turn(code, runtime)
        assert editor.active_lookup() == load(code, 1)
    assert not editor.begin_turn("67-20", runtime)
    assert editor.active_lookup() == load("67-20")
    assert not editor.begin_turn("67-21", runtime)


def test_pending_choice_can_be_replaced_or_cancelled_without_affecting_current_turn():
    assets = Path(__file__).resolve().parents[1] / "assets"
    first, second, third = [
        resolve_campaign_positions("67-16", assets, variant=i) for i in range(3)
    ]
    editor = CampaignFormationSelection()
    editor.load("67-16", first)
    editor.select("67-16", second, 1, defer=True)
    editor.select("67-16", third, 2, defer=True)
    assert editor.preview_lookup() == third
    assert editor.active_lookup() == first
    editor.select("67-16", first, 0, defer=True)
    assert editor.pending_variant is None
    assert editor.preview_lookup() == first
    editor.select("67-16", second, 1, defer=True)
    editor.apply_pending()
    assert editor.active_lookup() == second
    assert editor.pending_variant is None


def test_selected_team_follows_reordered_proposals_but_not_a_gap_or_another_chapter():
    assets = Path(__file__).resolve().parents[1] / "assets"
    first, second, third = [
        resolve_campaign_positions("67-16", assets, variant=i) for i in range(3)
    ]

    def load(code, variant=0):
        if code == "67-18":
            return (first, third, first)[variant]
        return (first, third, second)[variant]

    runtime = SimpleNamespace(formation=load)
    editor = CampaignFormationSelection()
    editor.load("67-16", first)
    editor.select("67-16", second, 1, defer=True)
    assert editor.begin_turn("67-17", runtime)
    assert editor.variant_for("67-17") == 2
    assert editor.active_lookup() == second
    assert not editor.begin_turn("67-19", runtime)
    assert editor.active_lookup() == first
    editor.select("67-19", second, 2, defer=True)
    assert not editor.begin_turn("68-1", runtime)
    assert editor.active_lookup() == first
