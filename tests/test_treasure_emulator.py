"""Run against the isolated demo-treasure Emulator Suite only."""

import json
import os
from threading import Event
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

import pytest
from gametool.features.treasure_hunt.library import Library, Sample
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
