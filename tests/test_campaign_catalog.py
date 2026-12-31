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


@pytest.fixture
def guide():
    return {
        "characters": {
            "charflutter": {"family": "Ashlarva", "tier": 3, "name": "Charflutter"},
            "hellhound": {"family": "Pyropup", "tier": 3, "name": "Hellhound"},
        },
        "stages": {
            "34-21": [
                {"board": {"0": "charflutter:glitter"}, "level": 900},
                {"reviewedBoard": {"24": "hellhound"}, "capturedStage": "34-25", "level": 800},
                {"screenshot": "image"},
            ],
            "34-23": [{"board": {"6": "charflutter"}}],
        },
        "campaignRangeStages": {"34-22": "34-21", "34-23": "34-21"},
        "members": {"34-21": [{"id": "player", "board": {"12": "hellhound"}}]},
    }


def test_stageguidehub_merges_layouts_and_keeps_original_recommendations(builder, guide):
    from gametool.tatari_assets import TatariCatalog

    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    original = ("critter", "id", 34, [21], 700, [(1, 1, "Firecoil")])
    rows = [original, *builder.stageguide_records(guide, catalog)]
    stages, rejected = builder.merge(rows, catalog)
    assert not rejected
    assert set(stages) == {(34, 21), (34, 22), (34, 23)}
    assert [level for _, level in stages[34, 21]] == [700, 800, 0]
    assert stages[34, 21][1][0][24] == ("Pyropup", 3)
    assert stages[34, 21][2][0][12] == ("Pyropup", 3)
    assert [level for _, level in stages[34, 22]] == [900, 800]
    assert stages[34, 22][0][0][0] == ("Ashlarva", 3)
    assert len(stages[34, 23]) == 1
    assert stages[34, 23][0][0][6] == ("Ashlarva", 3)
    assert builder.merge(reversed(rows), catalog)[0] == stages


def test_stageguidehub_quarantines_whole_unknown_or_inconsistent_boards(builder, guide):
    from gametool.tatari_assets import TatariCatalog

    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    guide["characters"]["hellhound"]["tier"] = 1
    guide["stages"]["34-21"].append({"board": {"0": "charflutter", "1": "unknown"}})
    guide["stages"]["34-21"].append({"board": {"25": "charflutter"}})
    stages, rejected = builder.merge(builder.stageguide_records(guide, catalog), catalog)
    assert len(stages[34, 21]) == 1
    assert len(rejected) == 7
    assert all(row[0] == "stageguidehub" for row in rejected)


def test_stageguidehub_conditional_download_preserves_members(builder, guide, monkeypatch):
    import json
    from urllib.error import HTTPError

    import campaign_sources

    class Response:
        def __init__(self):
            self.headers = {"ETag": '"first"'}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def read(self):
            return json.dumps({**guide, "dojo": {"other": []}}).encode()

    def download(request, **kwargs):
        if request.get_header("If-none-match") == '"first"':
            raise HTTPError(request.full_url, 304, "", {}, None)
        return Response()

    monkeypatch.setattr(campaign_sources, "urlopen", download)
    first = campaign_sources.stageguidehub({})
    assert "dojo" not in first
    first["members"] = guide["members"]
    assert campaign_sources.stageguidehub(first) == first
    assert campaign_sources.stageguidehub(guide)["members"] == guide["members"]


def test_stageguidehub_members_page_resume_and_ignore_profile_data(builder, tmp_path, monkeypatch):
    import json
    from urllib.parse import parse_qs, urlsplit

    import campaign_sources

    def fetch(url):
        query = parse_qs(urlsplit(url).query)
        page = int(query["page"][0])
        stage = query["stage"][0]
        if stage == "campaign/34/22":
            raise OSError("offline")
        item = {"id": "ref", "evidence": "post_clear"}
        if page == 2:
            item = {"id": "x", "evidence": "member", "board": {"1": "hellhound"}, "avatar": "url"}
        return json.dumps(
            {"page": page, "offset": page - 1, "hasNext": page == 1, "lineups": [item]}
        )

    monkeypatch.setattr(campaign_sources.time, "sleep", lambda _: None)
    monkeypatch.setattr(campaign_sources, "fetch", fetch)
    checkpoint = tmp_path / "progress.json"
    with pytest.raises(OSError, match="offline"):
        campaign_sources.stageguide_members(["34-21", "34-22"], checkpoint)
    empty = '{"page":1,"offset":0,"hasNext":false,"lineups":[]}'
    monkeypatch.setattr(campaign_sources, "fetch", lambda url: empty)
    members = campaign_sources.stageguide_members(["34-21", "34-22"], checkpoint)
    assert members == {"34-21": [{"id": "x", "board": {"1": "hellhound"}}], "34-22": []}


def test_stageguidehub_fails_closed_on_repeated_page_or_broken_range(builder, guide, monkeypatch):
    import campaign_sources
    from gametool.tatari_assets import TatariCatalog

    catalog = TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    guide["campaignRangeStages"]["34-24"] = "34-99"
    with pytest.raises(ValueError, match="34-99"):
        list(builder.stageguide_records(guide, catalog))
    monkeypatch.setattr(campaign_sources.time, "sleep", lambda _: None)
    page = '{"page":1,"offset":0,"hasNext":true,"lineups":[{"id":"ref","evidence":"post_clear"}]}'
    monkeypatch.setattr(campaign_sources, "fetch", lambda url: page)
    with pytest.raises(ValueError, match="34-21"):
        campaign_sources.stageguide_members(["34-21"])


def test_sync_includes_guide_and_replays_old_and_new_snapshots_offline(
    builder, guide, monkeypatch, tmp_path
):
    import gzip
    import json
    import sys

    assets = tmp_path / "assets"
    (assets / "campaign").mkdir(parents=True)
    catalog = builder.TatariCatalog(Path(__file__).resolve().parents[1] / "assets")
    monkeypatch.setattr(builder, "TatariCatalog", lambda _: catalog)
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    (scripts / "campaign_seed.json").write_text("[]")
    monkeypatch.setattr(builder, "__file__", str(scripts / "build_campaign.py"))
    data = {
        "tatatool": {
            "coverage": [{"chapter": 1, "stages": [1], "teams": 1}],
            "formations": [
                {
                    "chapter": 1,
                    "stages": [1],
                    "level": 8,
                    "id": "a",
                    "cells": [{"r": 1, "c": 1, "t": "a"}],
                },
            ],
            "tatari": [{"id": "a", "family": "Ashlarva", "name": "Charflutter", "tier": 3}],
        },
        "critter": {"formations": [[1, [1], "b", None, ["Charflutter"] + [None] * 24]]},
        "bundled": [],
    }
    old = tmp_path / "old.gz"
    old.write_bytes(gzip.compress(json.dumps(data).encode()))
    monkeypatch.setattr(sys, "argv", ["sync", "--snapshot", str(old)])
    builder.main()
    monkeypatch.setattr(builder, "tatatool", lambda: data["tatatool"])
    monkeypatch.setattr(builder, "critter", lambda: data["critter"])
    monkeypatch.setattr(builder, "stageguidehub", lambda prev: {**guide, "members": {}})
    monkeypatch.setattr(builder, "stageguide_members", lambda stages: guide["members"])
    monkeypatch.setattr(sys, "argv", ["sync", "--stageguide-stage", "34-21"])
    builder.main()
    target = assets / "campaign/formations.bin"
    expected = target.read_bytes()
    provider = BundledFormationProvider(assets, catalog)
    try:
        assert provider.get(34, 21).variants == 3
        assert provider.get(34, 22).variants == 2
    finally:
        provider.close()
    snapshot = tmp_path / "output/campaign-research/snapshot.json.gz"
    snapshot.unlink()
    monkeypatch.setattr(sys, "argv", ["sync"])
    builder.main()
    assert target.read_bytes() == expected
    monkeypatch.setattr(builder, "stageguidehub", lambda prev: pytest.fail("unexpected network"))
    monkeypatch.setattr(sys, "argv", ["sync", "--snapshot", str(snapshot)])
    builder.main()
    assert target.read_bytes() == expected
