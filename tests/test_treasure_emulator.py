"""Run against the isolated demo-treasure Emulator Suite only."""

import json
import os
import sqlite3
from contextlib import closing
from threading import Event
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from gametool.features.treasure_hunt.firestore import FirestoreExchange
from gametool.features.treasure_hunt.library import Library, Sample
from gametool.features.treasure_hunt.model import Round
from gametool.features.treasure_hunt.sync import Exchange, request


@pytest.mark.skipif(
    os.getenv("TEST_TREASURE_EMULATOR") != "1", reason="Start local Firebase emulators"
)
def test_remote_moderation_and_revocation(tmp_path):
    game = uuid4().hex
    function = f"http://127.0.0.1:5001/demo-treasure/asia-southeast1/treasure?game={game}"
    documents = "http://127.0.0.1:8088/v1/projects/demo-treasure/databases/(default)/documents/"
    header = {"Authorization": "Bearer owner", "Content-Type": "application/json"}
    with pytest.raises(HTTPError) as denied:
        request(function)
    assert denied.value.code == 401
    stop = Event()
    first = Exchange("demo-treasure", "fake")
    second = Exchange("demo-treasure", "fake")
    a = Library(tmp_path / "a" / "local.db", game)
    b = Library(tmp_path / "b" / "local.db", game)
    sample = Sample(
        mask="0f" * 128, width=2, height=1, fragments={"0": "af" * 432}, icon="cc" * 1728
    )
    a.add(sample)
    first.sync(a, stop)
    assert not a.load(pending=True)
    token = first.authenticate(a.path.parent)
    assert (
        json.loads(request(function, sample.model_dump_json().encode(), token))["status"]
        == "duplicate"
    )
    with pytest.raises(HTTPError) as invalid:
        request(function, b'{"status":"verified"}', token)
    assert invalid.value.code == 400
    second.sync(b, stop)
    assert not b.load()
    with urlopen(
        Request(documents + f"treasure_v1/{game}/models", headers=header), timeout=5
    ) as response:
        (doc,) = json.load(response)["documents"]
    assert doc["fields"]["status"]["stringValue"] == "pending"
    assert doc["fields"]["sources"]["integerValue"] == "1"
    url = "http://127.0.0.1:8088/v1/" + doc["name"] + "?updateMask.fieldPaths=status"
    for status in ("verified", "blocked"):
        body = json.dumps({"fields": {"status": {"stringValue": status}}}).encode()
        with urlopen(Request(url, body, headers=header, method="PATCH"), timeout=5) as response:
            assert response.status == 200
        second.sync(b, stop)
        assert b.load() == ([sample] if status == "verified" else [])
        assert not b.load(pending=True)


@pytest.mark.skipif(
    os.getenv("TEST_TREASURE_EMULATOR") != "1", reason="Start local Firebase emulators"
)
def test_round_feed_without_manual_approval(tmp_path):
    game = uuid4().hex
    a = Library(tmp_path / "a" / "local.db", game)
    b = Library(tmp_path / "b" / "local.db", game)
    first = Exchange("demo-treasure", "fake", community=True)
    second = Exchange("demo-treasure", "fake", community=True)
    sample = Sample(
        mask="0f" * 128,
        width=2,
        height=2,
        cells=(0, 1, 2),
        fragments={"0": "aa" * 432, "1": "bb" * 432},
        icon="cc" * 1728,
    )
    batch = Round(
        id=uuid4().hex, samples=[sample], tiles={"3": "00" * 2352}, outcomes={"4": (0.6, True)}
    )
    a.save_round(batch, complete=True)
    stop = Event()
    second.sync(b, stop)
    assert not b.load()
    first.sync(a, stop)
    assert not a.rounds()
    second.sync(b, stop, wait=True)
    assert b.load() == [sample]
    assert b.cursor() == 1
    second.sync(b, stop)
    assert b.load() == [sample]
    assert not b.load(pending=True)


@pytest.mark.skipif(
    os.getenv("TEST_TREASURE_EMULATOR") != "1", reason="Start local Firebase emulators"
)
def test_restore_private_history_and_legacy_scores(tmp_path):
    game = uuid4().hex
    path = tmp_path / "a" / "old.sqlite3"
    path.parent.mkdir()
    key = "a" * 64
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(
            "CREATE TABLE evidence(game TEXT,id TEXT,count INTEGER,improvement REAL,PRIMARY KEY(game,id))"
        )
        db.execute("INSERT INTO evidence VALUES(?,?,?,?)", (game, key, 5, 1.5))
    source = Library(path, game)
    first = Exchange("demo-treasure", "fake", community=True)
    stop = Event()
    sample = Sample(
        mask="0f" * 128, width=2, height=1, fragments={"0": "aa" * 432}, icon="cc" * 1728
    )
    for i in range(11):
        source.save_round(
            Round(id=uuid4().hex, samples=[sample], tiles={}, outcomes={}),
            complete=True,
            sample=sample,
            changes={key: 0.25},
        )
    first.sync(source, stop)
    assert not source.pending_baselines()
    assert not source.rounds()
    other = Library(tmp_path / "other" / "data", game)
    stranger = Exchange("demo-treasure", "fake", community=True)
    with pytest.raises(ValueError, match="Missing Firebase identity"):
        stranger.restore(other, stop)
    stranger.authenticate(other.path.parent)
    assert stranger.restore(other, stop) == 0
    assert not other.evidence()
    target = Library(tmp_path / "b" / "new.sqlite3", game)
    token = "treasure-demo-treasure.refresh"
    (target.path.parent / token).write_text((source.path.parent / token).read_text())
    second = Exchange("demo-treasure", "fake", community=True, restore_requested=True)
    second.sync(target, stop)
    assert not second.restore_requested
    assert len(target.rounds(1)) == 11
    assert not target.rounds()
    assert target.load() == [sample, sample]
    assert target.evidence()[key] == source.evidence()[key]
    assert target.evidence()[key].count == 16
    assert second.restore(target, stop) == 0
    assert target.evidence()[key].count == 16
    assert not target.resume()
    assert not target.load(pending=True)
    assert second.restore(Library(target.path, uuid4().hex), stop) == 0


@pytest.mark.skipif(
    os.getenv("TEST_TREASURE_EMULATOR") != "1", reason="Start local Firebase emulators"
)
def test_direct_firestore_sync_without_auth(tmp_path):
    game = uuid4().hex
    a = Library(tmp_path / "a" / "local.db", game)
    b = Library(tmp_path / "b" / "local.db", game)
    first = FirestoreExchange("demo-treasure", "", community=True)
    second = FirestoreExchange("demo-treasure", "", community=True)
    root = f"/treasure_v1/{game}"
    url = "http://127.0.0.1:8088/v1/" + first.database + root
    with urlopen(
        Request(
            url,
            method="PATCH",
            data=b'{"fields":{"revision":{"integerValue":"1"}}}',
            headers={"Authorization": "Bearer owner", "Content-Type": "application/json"},
        ),
        timeout=5,
    ) as response:
        assert response.status == 200
    sample = Sample(
        mask="0f" * 128, width=2, height=1, fragments={"0": "af" * 432}, icon="cc" * 1728
    )
    batches = [
        Round(
            id=uuid4().hex,
            samples=[sample],
            tiles={"3": "00" * 2352},
            outcomes={},
            scores={sample.key: (1, 0.25)},
        )
        for _ in range(21)
    ]
    for batch in batches:
        a.save_round(batch, complete=True, sample=sample, changes={sample.key: 0.25})
    stop = Event()
    first.publish(root, batches[0].id, [sample])
    assert len(a.rounds()) == 21
    first.sync(a, stop)
    assert not a.rounds()
    assert a.evidence()[sample.key].count == 21
    assert not list(tmp_path.rglob("*.refresh"))

    second.sync(b, stop)
    assert b.load() == [sample]
    cursor = b.firestore_cursor()
    assert cursor
    third = FirestoreExchange("demo-treasure", "", community=True)
    third.sync(b, stop)
    assert b.firestore_cursor() != cursor and b.load() == [sample]
    assert not b.rounds(1)
    contribution = f"{root}/contributions/{batches[0].id}"
    doc = second.call(contribution)
    assert set(doc["fields"]) == {"payload", "createdAt"}
    assert "tiles" not in doc["fields"]["payload"]["stringValue"]
    with pytest.raises(HTTPError) as denied:
        first.call(":commit", {"writes": [{"delete": first.database + contribution}]})
    assert denied.value.code == 403
    with pytest.raises(HTTPError) as denied:
        first.call(
            ":commit",
            {
                "writes": [
                    {
                        "update": {
                            "name": first.database + contribution,
                            "fields": {"payload": {"stringValue": "[]"}},
                        }
                    }
                ]
            },
        )
    assert denied.value.code == 403
    with pytest.raises(HTTPError) as denied:
        first.publish(f"/treasure_v1/{uuid4().hex}", uuid4().hex, [sample])
    assert denied.value.code == 403
    with pytest.raises(HTTPError) as denied:
        second.call(f"{root}/profiles/test/rounds/{batches[0].id}")
    assert denied.value.code == 403
    with pytest.raises(ValueError, match="Conflicting contribution"):
        first.publish(root, batches[0].id, [])
