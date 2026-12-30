from pathlib import Path

import pytest
from gametool.features.campaign.formations import (
    BundledFormationProvider,
    resolve_campaign_positions,
)


def test_offline_catalog_and_stage_boundaries():
    assets = Path(__file__).resolve().parents[1] / "assets"
    lookup = resolve_campaign_positions("64-67", assets)
    assert lookup.variants == 3
    assert lookup.formation.source_url == ""
    provider = BundledFormationProvider(assets)
    assert provider.get(1, 1) is not None
    for invalid in [(1, 0), (0, 1), (1, 81), (999, 1)]:
        assert provider.get(*invalid) is None
    assert len({provider.get(64, 67, i).board for i in range(3)}) == 3
    with pytest.raises(IndexError):
        provider.get(64, 67, 3)


def test_truncated_offline_catalog_is_an_error(tmp_path):
    (tmp_path / "campaign").mkdir()
    (tmp_path / "campaign/formations.bin").write_bytes(b"bad")
    assert resolve_campaign_positions("64-67", tmp_path).errors


@pytest.fixture
def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import build_campaign

    return build_campaign


def test_offline_merge_preserves_overlap_and_positions(builder, tmp_path):
    from gametool.tatari_assets import TatariCatalog

    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    rows = [
        ("one", "a", 1, [1, 2], None, [(1, 1, "charflutter-glitter")]),
        ("two", "b", 1, [2], 10, [(1, 1, "Firecoil")]),
        ("two", "c", 1, [2], None, [(1, 2, "Charflutter")]),
        ("two", "d", 1, [2], None, [(1, 1, "Firecoil"), (1, 2, "Charflutter")]),
        ("two", "e", 1, [2], None, [(1, 1, "Firecoil"), (1, 1, "Blitzmane")]),
        ("two", "f", 1, [2], None, [(1, 1, "Unknown")]),
    ]
    stages, rejected = builder.merge(rows, catalog)
    assert len(rejected) == 3
    assert builder.encode(stages) == builder.encode(builder.merge(reversed(rows), catalog)[0])
    (tmp_path / "campaign").mkdir()
    builder.publish(stages, tmp_path, catalog)
    provider = BundledFormationProvider(tmp_path, catalog)
    assert provider.get(1, 1).board[0][0].name == "Charflutter"
    assert provider.get(1, 2).variants == 2
    assert provider.get(1, 2).board[0][0].name == "Firecoil"
    assert provider.get(1, 2, 1).board[0][1].name == "Charflutter"
    assert provider.get(1, 3) is None
    provider.close()
    target = tmp_path / "campaign/formations.bin"
    original = target.read_bytes()
    with pytest.raises(ValueError, match="Lost variants"):
        builder.publish({key: choices[:1] for key, choices in stages.items()}, tmp_path, catalog)
    assert target.read_bytes() == original
    with pytest.raises(ValueError, match="Lost coverage"):
        builder.publish({(1, 1): stages[1, 1]}, tmp_path, catalog)


def test_import_keeps_multiple_articles_for_same_stage(builder):
    from campaign_sources import parse_chapter

    cells = '<div class="cell"></div>' * 24
    article = (
        '<article class="stage" id="abc" data-chapter="2" data-stages="11,12">'
        '<span class="level">Lv.100</span><div class="board">'
        '<div class="cell occupied"><img src="/sprites/tideon.png"></div>'
        + cells
        + "</div></article>"
    )
    rows = list(parse_chapter(2, article + article.replace("tideon", "clucky")))
    assert [row[-1][0] for row in rows] == ["tideon", "clucky"]
    assert not list(parse_chapter(2, '<p class="empty-chapter">No teams</p>'))
    with pytest.raises(ValueError):
        list(parse_chapter(2, article[:-10]))


def test_tatatool_pagination_and_incomplete_coverage(builder, monkeypatch):
    import json
    from urllib.parse import parse_qs, urlsplit

    import campaign_sources
    from gametool.tatari_assets import TatariCatalog

    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")

    def fetch(url, headers=None):
        if url.endswith("/vuot-ai"):
            return '<script src="/assets/index-test.js"></script>'
        if url.endswith(".js"):
            return "`https://example.supabase.co`,`sb_publishable_example`"
        if "stage_coverage" in url:
            return '[{"chapter":1,"teams":1001,"stages":[1]}]'
        if "/tatari?" in url:
            return '[{"id":"flametail","name":"Flametail","family":"sparkit","tier":2}]'
        start = int(parse_qs(urlsplit(url).query)["offset"][0])
        return json.dumps(
            [
                {
                    "id": i,
                    "chapter": 1,
                    "level": None,
                    "stages": [1],
                    "cells": [{"r": 1, "c": 1, "t": "flametail"}],
                }
                for i in range(start, min(1001, start + 1000))
            ]
        )

    monkeypatch.setattr(campaign_sources, "fetch", fetch)
    source = campaign_sources.tatatool()
    data = {"tatatool": source, "critter": {"formations": []}, "bundled": []}
    assert len(source["formations"]) == 1001
    assert next(builder.records(data, catalog))[-1] == [(1, 1, "Firefox")]
    source["formations"].pop()
    with pytest.raises(ValueError, match="Incomplete"):
        list(builder.records(data, catalog))


def test_alias_for_first_tier_of_lullelly(builder):
    from gametool.tatari_assets import TatariCatalog

    source = {
        "coverage": [{"chapter": 1, "stages": [2], "teams": 1}],
        "formations": [
            {
                "chapter": 1,
                "stages": [2],
                "level": 1,
                "id": "one",
                "cells": [{"r": 1, "c": 1, "t": "lullely"}],
            }
        ],
        "tatari": [{"id": "lullely", "name": "Lullely", "family": "lullely", "tier": 1}],
    }
    data = {"tatatool": source, "critter": {"formations": []}, "bundled": []}
    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    stages, errors = builder.merge(builder.records(data, catalog), catalog)
    assert not errors
    assert stages[1, 2][0][0][0] == ("Lullelly", 1)
    source["tatari"][0].update(name="Charflutter", family="ashlarva", tier=2)
    stages, errors = builder.merge(builder.records(data, catalog), catalog)
    assert not stages
    assert len(errors) == 1


def test_import_requires_every_fetched_chapter_and_preserves_empty_ones(builder):
    old = {"formations": [[4, [], "", None, []]], "chapters": [1, 2, 3, 4, 5]}
    with pytest.raises(ValueError, match="Missing Critter"):
        builder.validate_chapters({"formations": old["formations"], "chapters": [1, 2, 3, 4]}, old)
    with pytest.raises(ValueError, match="Missing Critter"):
        builder.validate_chapters({"formations": [], "chapters": old["chapters"]}, old)
    builder.validate_chapters(old, old)
