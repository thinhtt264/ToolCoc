from pathlib import Path

import pytest
from gametool.features.campaign.formations import resolve_campaign_positions
from gametool.features.campaign.selection import CampaignFormationSelection
from gametool.tatari_assets import TatariCatalog


def test_campaign_edits_follow_the_selected_variant_until_stage_changes():
    assets = Path(__file__).resolve().parents[1] / "assets"
    first = resolve_campaign_positions("35-36", assets)
    second = resolve_campaign_positions("35-36", assets, variant=1)
    editor = CampaignFormationSelection()
    editor.manual_enabled = True
    editor.load("35-36", first)
    position = first.positions[0]
    editor.set_cell(position.row, position.column, None)
    edited = editor.active_lookup()
    assert edited != first
    editor.load("35-36", second, 1)
    assert editor.active_lookup() == second
    assert editor.variant_for("35-36") == 1
    assert editor.variant_for("35-37") == 0
    editor.load("35-36", first)
    assert editor.active_lookup() == edited
    editor.load("35-37", resolve_campaign_positions("35-37", assets))
    editor.load("35-36", first)
    assert editor.active_lookup() == first


def test_manual_selection_replaces_recommendation_for_the_same_stage():
    assets = Path(__file__).resolve().parents[1] / "assets"
    recommended = resolve_campaign_positions("35-35", assets)
    catalog = TatariCatalog(assets)
    replacement = catalog.get("Manteeny", 1)
    assert replacement is not None
    editor = CampaignFormationSelection()

    editor.load("35-35", recommended)
    assert editor.active_lookup().formation is recommended.formation
    editor.manual_enabled = True
    editor.set_cell(3, 1, replacement)

    assert editor.active_lookup().formation.board[2][0] == replacement
    assert recommended.formation.board[2][0] != replacement
    editor.load("35-35", recommended)
    assert editor.active_lookup().formation.board[2][0] == replacement
    editor.manual_enabled = False
    assert editor.active_lookup().formation.board[2][0] != replacement


def test_manual_selection_resets_when_stage_changes_and_rejects_duplicate_family():
    assets = Path(__file__).resolve().parents[1] / "assets"
    recommended = resolve_campaign_positions("35-35", assets)
    editor = CampaignFormationSelection()
    editor.manual_enabled = True
    editor.load("35-35", recommended)
    first = recommended.formation.board[2][0]
    assert first is not None

    editor.set_cell(1, 1, first)
    assert editor.active_lookup().formation.board[0][0] == first
    assert editor.active_lookup().formation.board[2][0] is None

    editor.load("35-34", recommended)
    assert editor.active_lookup().formation.board == recommended.formation.board
    with pytest.raises(ValueError, match="outside"):
        editor.set_cell(6, 1, first)
