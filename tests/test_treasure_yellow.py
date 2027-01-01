from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path
from threading import Event

import cv2
import numpy as np
import pytest
from gametool.features.treasure_hunt.assistant import Assistant
from gametool.features.treasure_hunt.inference import estimate
from gametool.features.treasure_hunt.library import Library, learn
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
    monkeypatch.delenv("TOOLCOC_TREASURE_SHARE", raising=False)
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
