import json
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path
from threading import Event

import cv2
import numpy as np
import pytest
from gametool.features.treasure_hunt.assistant import Assistant
from gametool.features.treasure_hunt.inference import estimate
from gametool.features.treasure_hunt.library import Journal, Library, learn
from gametool.features.treasure_hunt.session import merge_reveals
from gametool.features.treasure_hunt.sync import Exchange
from gametool.features.treasure_hunt.vision import _ppm, read_board, stage_reader


def frame(n):
    return cv2.imread(str(Path(__file__).parent / "fixtures/treasure_hunt" / f"yellow_{n}.png"))


def observe(n):
    board = read_board(frame(n), 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert board and board.yellow
    assert board.stage == (1 if n < 3 else 4)
    return board


@pytest.mark.parametrize(
    "n, yellow, radar, hits, shadows",
    [
        (2, 13, (17, 23, 30), (), 3),
        (1, 9, (), (), 1),
        (26, 30, (27, 29, 32), (), 4),
        (36, 27, (), (27, 29, 32), 4),
    ],
)
def test_yellow_board(n, yellow, radar, hits, shadows):
    board = observe(n)
    assert len(board.cells) == 49 and board.cells.count("unknown") == yellow
    assert board.aims == radar
    assert tuple(i for i, _ in board.patches) == hits
    assert len(board.shadows) == shadows
    assert board.cells.count("blocked") == (36 if n < 3 else 19)


@pytest.mark.parametrize("width", [460, 540, 1080])
def test_rescaled_soil_and_aims(width):
    for n, expected in ((1, ()), (26, (27, 29, 32))):
        image = cv2.resize(frame(n), (width, round(width * 960 / 540)))
        board = read_board(image, 5)
        assert board and board.aims == expected and not board.patches


def test_sweep_and_reveals():
    assert read_board(frame(22), 5) is None
    first = observe(26)
    assert merge_reveals(first, replace(first, aims=())).aims == first.aims
    assert not merge_reveals(first, observe(36)).aims
    assert not merge_reveals(first, observe(1)).aims


@pytest.mark.parametrize("n", [1, 2, 26, 36])
def test_heatmap_uses_only_open_or_playable_cells(n):
    board = observe(n)
    result = estimate(board, [], Event())
    assert result.total and result == estimate(board, [], Event())
    for i, prob in enumerate(result.probabilities):
        if board.cells[i] in ("empty", "blocked"):
            assert prob == 0.0
        if board.cells[i] == "hit" or i in board.aims:
            assert prob == 1.0
    stop = Event()
    stop.set()
    with pytest.raises(CancelledError):
        estimate(board, [], stop)


def example():
    initial = observe(26)
    slot = initial.shadows[0]
    cells = ["unknown"] * 49
    cells[24] = "hit"
    image = np.zeros((28, 28, 3), np.uint8)
    image[:14] = [240, 10, 10]
    image[14:] = [10, 240, 10]
    before = replace(
        initial, slots=(slot,), cells=tuple(cells), aims=(), patches=((24, _ppm(image)),)
    )
    cells[24] = cells[25] = "empty"
    after = replace(
        before,
        slots=(replace(slot, shadow=False, icon=observe(1).slots[0].icon),),
        cells=tuple(cells),
        patches=(),
    )
    return before, after, image


@pytest.mark.parametrize("turn,expected", [(0, 25), (1, 17), (2, 23), (3, 31)])
def test_learned_partial_piece_rotates_with_image(tmp_path, monkeypatch, turn, expected):
    monkeypatch.setenv("TOOLCOC_TREASURE_SHARE", "0")
    old, new, image = example()
    assistant = Assistant(tmp_path)
    assistant.observe(old)
    assistant.observe(new)
    assistant.close()
    replay = Assistant(tmp_path)
    board = replace(old, patches=((24, _ppm(np.rot90(image, turn))),))
    replay.observe(board)
    assert len(replay.models()) == 1
    assert list(replay.models()[0].fragments) == ["0"]
    scores = replay.predict(board, Event()).probabilities
    assert max((p, i) for i, p in enumerate(scores) if i != 24)[1] == expected
    assert 0.5 < scores[expected] < 1
    replay.close()


def test_do_not_learn_from_ambiguous_observations():
    old, new, _ = example()
    assert not learn(None, new)
    assert not learn(old, replace(new, stage=7))
    assert not learn(old, replace(new, slots=old.slots))
    assert not learn(replace(old, patches=()), new)
    cells = list(new.cells)
    cells[20] = "empty"
    assert not learn(old, replace(new, cells=tuple(cells)))
    assert not learn(old, replace(new, slots=(replace(new.slots[0], x=0),)))


def test_pending_sync_dedup_revoke_and_isolation(tmp_path, monkeypatch):
    old, new, _ = example()
    sample = learn(old, new)
    lib = Library(tmp_path / "data", "4437")
    lib.add(sample)
    lib.add(sample)
    assert lib.load(pending=True) == [sample]
    assert Library(lib.path, "4624").load() == []
    exchange = Exchange("demo-treasure", "fake")
    monkeypatch.setattr(exchange, "authenticate", lambda path: "token")

    def down(*args, **kwargs):
        raise OSError()

    monkeypatch.setattr("gametool.features.treasure_hunt.sync.request", down)
    with pytest.raises(OSError):
        exchange.sync(lib, Event())
    assert lib.load(pending=True) == [sample]
    shared = sample.model_copy(update={"icon": "11" * 1728})
    from gametool.features.treasure_hunt.sync import Snapshot

    answers = iter(
        [
            b'{"status":"duplicate"}',
            Snapshot(revision="a" * 64, samples=[shared]).model_dump_json().encode(),
            b"{}",
            Snapshot(revision="b" * 64, samples=[]).model_dump_json().encode(),
        ]
    )
    monkeypatch.setattr(
        "gametool.features.treasure_hunt.sync.request", lambda *a, **kw: next(answers)
    )
    exchange.sync(lib, Event())
    assert not lib.load(pending=True)
    assert len(lib.load()) == 2
    with pytest.raises(ValueError):
        exchange.sync(lib, Event())
    assert len(lib.load()) == 2
    exchange.sync(lib, Event())
    assert lib.load() == [sample]


def test_irregular_shape_and_round_upload(tmp_path, monkeypatch):
    old, new, img = example()
    cells = list(old.cells)
    cells[31] = "hit"
    cells[26] = "blocked"
    old = replace(old, cells=tuple(cells), patches=(*old.patches, (31, _ppm(img))))
    cells[24] = cells[25] = cells[31] = "empty"
    new = replace(new, cells=tuple(cells))
    library = Library(tmp_path / "data", "game")
    journal = Journal(library)
    journal.observe(old)
    assert not library.rounds()
    journal = Journal(Library(library.path, "game"))
    sample, _ = journal.observe(new)
    assert sample.footprint == (0, 1, 2)
    assert set(sample.fragments) == {"0", "2"}
    journal.observe(new)
    assert len(library.rounds()) == 1
    (batch,) = library.rounds()
    assert batch.origins == [24]
    assert batch.sprite(0).shape == (56, 56, 4)
    assert batch.sprite(0)[0, 0, 3] == 255
    assert batch.sprite(0)[0, 28, 3] == 0
    assert len(batch.tiles["24"]) == 28 * 28 * 3 * 2
    assert not library.load(pending=True)
    exchange = Exchange("demo-treasure", "fake", community=True)
    monkeypatch.setattr(exchange, "authenticate", lambda path: "token")
    uploads = []

    def respond(url, body=None, token=""):
        if body:
            uploads.append(json.loads(body))
            if len(uploads) == 1:
                raise OSError()
            return b'{"status":"duplicate"}'
        if "cursor=" in url:
            return b'{"cursor":0,"samples":[],"removed":[]}'
        return json.dumps({"revision": "a" * 64, "samples": []}).encode()

    monkeypatch.setattr("gametool.features.treasure_hunt.sync.request", respond)
    with pytest.raises(OSError):
        exchange.sync(library, Event())
    exchange.sync(library, Event())
    exchange.sync(library, Event())
    assert uploads == [batch.model_dump(mode="json")] * 2
    assert not library.rounds()


def test_forecast_feedback_is_persistent_and_skips_ambiguous_changes(tmp_path):
    old, new, _ = example()
    sample = learn(old, new)
    library = Library(tmp_path / "data", "game")
    journal = Journal(library)
    journal.observe(old)
    journal.forecast = (old, (0.5,) * 49, {sample.key: (0.9,) * 49})
    cells = list(old.cells)
    cells[25] = "empty"
    current = replace(old, cells=tuple(cells))
    journal.observe(current)
    evidence = Library(library.path, "game").evidence()[sample.key]
    assert evidence.count == 1 and evidence.confidence < 0.5
    journal.forecast = (current, (0.5,) * 49, {sample.key: (0.9,) * 49})
    cells[26] = cells[27] = "empty"
    journal.observe(replace(old, cells=tuple(cells)))
    assert library.evidence()[sample.key] == evidence
    assert not library.rounds()
    journal.observe(replace(old, stage=old.stage + 1))
    assert len(library.rounds()) == 1


def test_irregular_resolver_excludes_hole():
    from gametool.features.treasure_hunt.inference import placements

    old, new, _ = example()
    sample = learn(old, new).model_copy(
        update={"height": 2, "cells": (0, 1, 2), "fragments": {"0": "aa" * 432, "2": "bb" * 432}}
    )
    weights = placements(old.shadows[0].mask, [sample], 0, {})
    assert 1 | 2 | 128 in weights
    assert 1 | 2 | 256 in weights


def test_restore_preserves_offline_journal_and_rejects_conflicting_replay(tmp_path):
    from gametool.features.treasure_hunt.model import Round

    library = Library(tmp_path / "data", "game")
    old, new, _ = example()
    journal = Journal(library)
    journal.observe(old)
    key = learn(old, new).key
    batch = Round(id="a" * 32, samples=[], tiles={}, outcomes={}, scores={key: (2, 0.5)})
    assert library.restore([batch], []) == 1
    assert library.restore([batch], []) == 0
    assert library.evidence()[key].count == 2
    with pytest.raises(ValueError):
        library.restore(
            [batch.model_copy(update={"id": "b" * 32}), batch.model_copy(update={"scores": {}})], []
        )
    assert len(library.rounds(1)) == 1
    assert library.evidence()[key].count == 2
    assert not library.rounds()
    restored = Journal(library)
    assert restored.previous == old
    restored.observe(new)
    assert len(library.rounds()) == 1


def test_default_sync_discovers_public_config_only_on_background_auth(tmp_path, monkeypatch):
    for name in ("SHARE", "BUILD", "PROJECT", "API_KEY"):
        monkeypatch.delenv(f"TOOLCOC_TREASURE_{name}", raising=False)
    calls = []

    def respond(url, body=None, token="", **kwargs):
        calls.append(url)
        if url.endswith("/__/firebase/init.json"):
            return b'{"projectId":"toolcoc","apiKey":"test-key"}'
        assert "identitytoolkit.googleapis.com" in url
        assert "key=test-key" in url
        return b'{"idToken":"id","refreshToken":"refresh"}'

    monkeypatch.setattr("gametool.features.treasure_hunt.sync.request", respond)
    exchange = Exchange.configured()
    assert exchange and exchange.community and exchange.project == "toolcoc"
    assert not calls
    assert exchange.authenticate(tmp_path) == "id"
    assert calls[0] == "https://toolcoc.firebaseapp.com/__/firebase/init.json"
    monkeypatch.setenv("TOOLCOC_TREASURE_SHARE", "0")
    assert Exchange.configured() is None


def test_custom_project_uses_configured_key_without_opt_in(monkeypatch):
    monkeypatch.delenv("TOOLCOC_TREASURE_SHARE", raising=False)
    monkeypatch.setenv("TOOLCOC_TREASURE_PROJECT", "demo-treasure")
    monkeypatch.delenv("TOOLCOC_TREASURE_API_KEY", raising=False)
    assert Exchange.configured() is None
    monkeypatch.setenv("TOOLCOC_TREASURE_API_KEY", "fake")
    exchange = Exchange.configured()
    assert exchange and exchange.project == "demo-treasure" and exchange.community


def test_completed_board_then_new_tray_after_gap(tmp_path, monkeypatch):
    from gametool.core import Frame
    from gametool.features.treasure_hunt import session

    def replay(name):
        # Log exports the board and tray only. Replay the measured header result separately.
        crop = cv2.imread(str(Path(__file__).parent / "fixtures" / "treasure_hunt" / name))
        image = np.zeros((960, 540, 3), np.uint8)
        image[163:309, 73:465] = crop[:146]
        image[423:829, 73:465] = crop[146:]
        return image

    completed = replay("yellow_7_complete.png")
    fresh = replay("yellow_8_new.png")
    frames = [completed] * 2 + [np.zeros_like(fresh)] * 2 + [fresh] * 2
    times = iter(np.arange(0, 10, 0.25))
    monkeypatch.setattr(session, "monotonic", lambda: next(times))
    monkeypatch.setattr(session, "stage_reader", lambda _: None)

    def read(image, size, digits, **kwargs):
        board = read_board(image, size)
        return replace(board, stage=7 if image is completed else 6) if board else None

    monkeypatch.setattr(session, "read_board", read)
    stop = Event()

    class Source:
        def start(self):
            pass

        def stop(self):
            pass

        def latest(self):
            image = frames.pop(0)
            if not frames:
                stop.set()
            return Frame(image, 0.0, 1)

    boards = []
    session.track(Source(), 5, stop, boards.append)
    old, gap, new = boards
    assert gap is None and not old.shadows
    assert new.stage == 8 and new.stage_estimated and len(new.shadows) == 5
    assert merge_reveals(new, replace(new, stage=6, stage_estimated=False)) == new
    corrected = merge_reveals(new, replace(new, stage=8, stage_estimated=False))
    assert not corrected.stage_estimated
    assert merge_reveals(old, replace(new, stage=10, stage_estimated=False)).stage == 10
    assert merge_reveals(old, replace(new, stage=1, stage_estimated=False)).stage == 1
    assert merge_reveals(replace(old, slots=new.slots), replace(new, stage=6)).stage == 6


def test_auth_failure_defers_retry_even_when_round_is_ready(tmp_path, monkeypatch):
    from urllib.error import HTTPError

    exchange = Exchange("demo-treasure", "fake", community=True)
    library = Library(tmp_path / "data", "game")
    wake = Event()
    stop = Event()
    delays = []

    def fail(*args, **kwargs):
        wake.set()
        raise HTTPError("https://example.org", 400, "Bad request", {}, None)

    def wait(seconds):
        delays.append(seconds)
        stop.set()
        return True

    monkeypatch.setattr(exchange, "authenticate", fail)
    monkeypatch.setattr(stop, "wait", wait)
    monkeypatch.setattr(wake, "wait", lambda _: pytest.fail("Retry bypassed"))
    exchange.run(library, stop, wake)
    assert delays == [30]
    assert "Firebase (400)" in exchange.status
