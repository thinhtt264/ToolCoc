import json
import tkinter as tk
from pathlib import Path
from queue import Empty, Queue
from time import monotonic, sleep
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from gametool.core import Frame
from gametool.desktop.windows import WindowGeometryError
from gametool.features.treasure_hunt.solver import solve
from gametool.features.treasure_hunt.vision import (
    BoardTracker,
    _joined_cells,
    read_board,
    stage_reader,
)
from gametool.ui.tabs import treasure_hunt


def board_frame(size, opened=None):
    hsv = np.zeros((800, 500, 3), dtype=np.uint8)
    hsv[200:555, 70:413] = (170, 82, 103)
    for row in range(size):
        for col in range(size):
            if opened and (row, col) in opened:
                if opened[row, col] == "hit":
                    x = round(241.5 + (col - (size - 1) / 2) * 44.25)
                    y = round(377.5 + (row - (size - 1) / 2) * 45.1)
                    hsv[y - 7 : y + 7, x - 10 : x + 10] = (2, 225, 229)
                continue
            x = round(241.5 + (col - (size - 1) / 2) * 44.25)
            y = round(377.5 + (row - (size - 1) / 2) * 45.1)
            hsv[y - 21 : y + 21, x - 21 : x + 21] = (110, 120, 220)
    return cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)


@pytest.mark.parametrize("size", (5, 6, 7))
def test_reads_board_and_rejects_other_grid_sizes(size):
    frame = board_frame(size, {(1, 1): "empty", (2, 2): "hit"})
    expected = ["unknown"] * size**2
    expected[size + 1] = "empty"
    expected[size * 2 + 2] = "hit"
    for candidate in (5, 6, 7):
        observed = BoardTracker(candidate).read(frame)
        assert observed == (tuple(expected) if candidate == size else None)


def test_transient_observation_does_not_replace_confirmed_board():
    tracker = BoardTracker(5)
    covered = ("unknown",) * 25
    changed = ("hit", *covered[1:])
    assert not tracker.observe(covered, 0)
    assert tracker.tick(0.3)
    assert not tracker.observe(changed, 1.0)
    assert not tracker.observe(covered, 1.1)
    assert not tracker.tick(1.5)
    assert tracker.published == covered
    assert not tracker.observe(None, 2)
    assert not tracker.tick(2.3)
    assert tracker.tick(2.7)
    assert tracker.published is None


def recorded_frame(number):
    name = f"photo_{number}.jpg" if isinstance(number, int) else f"{number}.jpg"
    path = Path(__file__).parent / "fixtures" / "treasure_hunt" / name
    return cv2.imread(str(path))


@pytest.mark.parametrize(
    ("number", "stage", "remaining", "hits", "layouts"),
    [
        (2, 2, ((2, 2, 1), (1, 2, 2)), (), 2514),
        (4, 2, ((2, 2, 1), (1, 2, 2)), (24,), 226),
        (5, 2, ((1, 2, 1),), (), 10),
        (7, 3, ((1, 2, 1),), (), 13),
    ],
)
def test_recorded_stage_inventory_and_probabilities(number, stage, remaining, hits, layouts):
    image = recorded_frame(number)
    size = (540, round(image.shape[0] * 540 / image.shape[1]))
    frame = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert (observed.stage, observed.item_set, observed.remaining) == (stage, 0, remaining)
    assert tuple(i for i, _ in observed.patches) == hits
    assert tuple(i for i, state in enumerate(observed.cells) if state == "hit") == hits
    result = solve(5, remaining, observed.cells)
    assert result.total == layouts
    unopened = [
        chance for cell, chance in zip(observed.cells, result.probabilities) if cell == "unknown"
    ]
    assert any(0 < chance < 1 for chance in unopened)
    assert 1.0 not in unopened


def test_partial_item_continues_to_the_right_in_stage_four():
    image = recorded_frame("stage_4_partial")
    size = (540, round(image.shape[0] * 540 / image.shape[1]))
    frame = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert observed.stage == 4
    assert observed.remaining == ((1, 3, 1), (1, 2, 2))
    assert observed.joined == ((34, 35),)
    assert observed.cells[34:36] == ("hit", "unknown")
    result = solve(6, observed.remaining, observed.cells, joined=observed.joined)
    assert result.total == 417
    assert result.probabilities[35] == 1.0
    assert result.probabilities[28] < 1.0


def test_stage_four_reads_inventory_after_the_tv_was_collected():
    image = recorded_frame("stage_4_recovered_tv")
    frame = cv2.resize(image, (540, 929), interpolation=cv2.INTER_AREA)
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert (observed.stage, observed.item_set) == (4, 0)
    assert observed.remaining == ((1, 3, 1), (1, 2, 1))
    assert observed.cells.count("empty") == 11
    assert solve(6, observed.remaining, observed.cells).total == 398


@pytest.mark.parametrize("width", (460, 500, 540))
def test_stage_four_last_console_is_read_from_a_resized_game_viewport(width):
    image = recorded_frame("stage_4_last_console")[40:1027, 2:557]
    size = (width, round(image.shape[0] * width / image.shape[1]))
    frame = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert (observed.stage, observed.item_set, observed.remaining) == (4, 0, ((1, 2, 1),))
    assert solve(6, observed.remaining, observed.cells).total == 18


@pytest.mark.parametrize("width", (460, 500, 540))
def test_unopened_stage_six_reads_all_four_silhouettes(width):
    image = recorded_frame("stage_6_unopened")[40:1027, 2:557]
    size = (width, round(image.shape[0] * width / image.shape[1]))
    frame = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert (observed.stage, observed.item_set) == (6, 0)
    assert observed.cells == ("unknown",) * 36
    assert observed.remaining == ((1, 3, 2), (2, 2, 1), (2, 3, 1))
    result = solve(6, observed.remaining, observed.cells)
    assert result.total == 133644
    assert all(0 < chance < 1 for chance in result.probabilities)


def test_unrecognized_collected_icon_does_not_block_the_last_console():
    image = recorded_frame("stage_4_last_console")
    # Change the dimensions of the already collected TV without touching any
    # of the other slots. This should not change what remains under the board.
    image[230:289, 243:316] = image[216, 243]
    image[240:279, 258:301] = (25, 90, 230)
    frame = cv2.resize(image, (540, 929), interpolation=cv2.INTER_AREA)
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert observed.remaining == ((1, 2, 1),)
    assert len(observed.icons) == 4
    assert solve(6, observed.remaining, observed.cells).total == 18


@pytest.mark.parametrize(
    ("rotations", "neighbor"),
    [(0, 13), (1, 7), (2, 11), (3, 17)],
)
def test_direction_follows_connected_shape_and_ignores_detached_glints(rotations, neighbor):
    # A separate white shape near another edge must not create a connection.
    tile = np.zeros((50, 50, 3), dtype=np.uint8)
    tile[13:37, 18:47, 2] = 220
    tile[2:24, 3:10, 2] = 220
    hsv = np.zeros((250, 250, 3), dtype=np.uint8)
    hsv[100:150, 100:150] = np.rot90(tile, rotations)
    cells = ["unknown"] * 25
    cells[12] = "hit"
    assert _joined_cells(hsv, cells, 5, 25, 25, 50, 50) == ((12, neighbor),)


def test_joined_cells_must_belong_to_the_same_piece():
    cells = ["empty"] * 25
    for index in (0, 1, 5, 6):
        cells[index] = "unknown"
    cells[0] = "hit"
    assert solve(5, ((1, 2, 2),), cells).total == 2
    assert solve(5, ((1, 2, 2),), cells, joined=((0, 1),)).total == 1


@pytest.mark.parametrize("width", (460, 500, 540))
def test_stage_four_keeps_tracking_when_a_tv_fills_multiple_opened_tiles(width):
    image = recorded_frame("stage_4_exposed_tv")[40:1027, 2:557]
    frame = cv2.resize(
        image,
        (width, round(image.shape[0] * width / image.shape[1])),
        interpolation=cv2.INTER_AREA,
    )
    observed = read_board(frame, 5, stage_reader(Path(__file__).parents[1] / "assets"))
    assert observed is not None
    assert observed.stage == 4
    assert observed.remaining == ((1, 3, 1), (1, 2, 2), (2, 3, 1))
    assert {index for index, _ in observed.patches} == {14, 15, 21}
    assert {(14, 15), (15, 21)} <= set(observed.joined)
    result = solve(6, observed.remaining, observed.cells, joined=observed.joined)
    assert result.total == 16026
    assert {i for i in range(36) if result.revealed & (1 << i)} == {14, 15, 16, 20, 21, 22}


def test_adjacent_opened_items_with_a_gap_are_not_joined():
    hsv = np.zeros((250, 250, 3), dtype=np.uint8)
    hsv[112:138, 110:145, 2] = 220
    hsv[112:138, 155:190, 2] = 220
    cells = ["unknown"] * 25
    cells[12] = cells[13] = "hit"
    assert _joined_cells(hsv, cells, 5, 25, 25, 50, 50) == ()


@pytest.mark.usefixtures("collect_tk_cycles")
def test_start_tracks_frames_and_refreshes_grid(monkeypatch, tmp_path):
    monkeypatch.setattr(treasure_hunt, "data_root", lambda: tmp_path)
    monkeypatch.delenv("TOOLCOC_TREASURE_SHARE", raising=False)
    monkeypatch.setenv("TOOLCOC_TREASURE_IMAGES", "1")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk display unavailable")

    frames = Queue()

    class Source:
        stopped = False
        starts = 0

        def start(self):
            self.starts += 1
            self.stopped = False

        def latest(self):
            try:
                image = frames.get(timeout=0.03)
                if image is None:
                    raise WindowGeometryError("viewport changed")
                return Frame(image, monotonic(), 1)
            except Empty:
                return None

        def stop(self):
            self.stopped = True

    source = Source()
    monkeypatch.setattr(treasure_hunt, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(treasure_hunt, "open_source", lambda: source)
    try:
        tab = tk.ttk.Frame(root)
        tab.pack()
        treasure_hunt.build(tab)
        board = next(widget for widget in tab.winfo_children() if isinstance(widget, tk.Canvas))
        controls = tab.winfo_children()[0]
        toggle = next(
            widget for widget in controls.winfo_children() if isinstance(widget, tk.ttk.Button)
        )
        stage_picker = next(
            widget for widget in controls.winfo_children() if isinstance(widget, tk.ttk.Combobox)
        )

        def wait_until(condition):
            deadline = monotonic() + 3
            while monotonic() < deadline:
                root.update()
                if condition():
                    return
                sleep(0.01)
            assert condition()

        def texts():
            return [
                board.itemcget(item, "text")
                for item in board.find_withtag("all")
                if board.type(item) == "text"
            ]

        initial_frame = board.find_all()[0]
        toggle.invoke()
        frames.put(recorded_frame(2))
        wait_until(lambda: stage_picker.get() == "2" and bool(board.find_withtag("recommended")))
        frames.put(recorded_frame(4))
        wait_until(
            lambda: any(board.type(item) == "image" for item in board.find_withtag("cell-24"))
        )
        assert board.find_all()[0] == initial_frame
        frames.put(recorded_frame(5))
        wait_until(
            lambda: (
                "%" in "".join(texts())
                and all(board.type(item) != "image" for item in board.find_withtag("cell-24"))
            )
        )
        frames.put(recorded_frame(7))
        wait_until(lambda: stage_picker.get() == "3" and bool(board.find_withtag("recommended")))
        assert "100%" not in texts()
        frames.put(recorded_frame("stage_4_partial"))
        wait_until(lambda: stage_picker.get() == "4" and "100%" in texts())
        assert any(
            board.type(item) == "text" and board.itemcget(item, "text") == "100%"
            for item in board.find_withtag("cell-35")
        )
        frames.put(None)
        wait_until(lambda: source.starts == 2)
        frames.put(recorded_frame("stage_4_recovered_tv"))
        wait_until(
            lambda: (
                stage_picker.get() == "4"
                and texts().count("×") == 11
                and "%" in "".join(texts())
                and "100%" not in texts()
            )
        )
        assert toggle.cget("text") == "Dừng"
        frames.put(recorded_frame("stage_4_exposed_tv"))
        wait_until(lambda: texts().count("100%") == 3)
        for index in (14, 15, 21):
            assert any(board.type(item) == "image" for item in board.find_withtag(f"cell-{index}"))
        folder = Path(__file__).parent / "fixtures/treasure_hunt"
        frames.put(cv2.imread(str(folder / "yellow_26.png")))
        wait_until(lambda: board.find_withtag("cell-48") and texts().count("100%") == 3)
        for index in (27, 29, 32):
            assert any(
                board.type(item) == "text" and board.itemcget(item, "text") == "100%"
                for item in board.find_withtag(f"cell-{index}")
            )
        frames.put(cv2.imread(str(folder / "yellow_36.png")))
        wait_until(lambda: "100%" not in texts() and "%" in "".join(texts()))
        assert not any(board.type(item) == "text" for item in board.find_withtag("cell-0"))
        frames.put(recorded_frame(2))
        wait_until(lambda: stage_picker.get() == "2" and not board.find_withtag("cell-48"))
        toggle.invoke()
        wait_until(lambda: source.stopped)
        assert "%" not in "".join(texts())
        (run,) = (tmp_path / "treasure_hunt/output").iterdir()
        summary = run / "summary.json"
        wait_until(
            lambda: summary.exists() and json.loads(summary.read_text())["counts"].get("stop")
        )
        rows = [
            json.loads(line)
            for line in (run / "events.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert {r["run"] for r in rows} == {run.name}
        assert rows[0]["event"] == "start" and rows[-1]["outcome"] == "stopped"
        assert any(r["event"] == "reopened" for r in rows)
        radar = next(r for r in rows if r.get("raw_aims") == [27, 29, 32] and r["event"] == "board")
        assert radar["aims"] == radar["raw_aims"]
        assert len(radar["cells"]) == 49
        assert all((run / file).exists() for file in radar["images"].values())
        preview = next(r for r in rows if r["event"] == "preview" and r["frame"] == radar["frame"])
        assert preview["recommended"] == radar["aims"]
        assert preview["radar_ms"] >= radar["stable_ms"]
        opened = next(r for r in rows if r["event"] == "board" and r.get("patches") == [27, 29, 32])
        logged = {r["event"]: r for r in rows if r.get("frame") == opened["frame"]}
        assert logged["solve"]["job"] == logged["render"]["job"]
        assert logged["solve"]["method"] == "sample"
        assert logged["solve"]["valid"] > 0
        assert logged["render"]["end_to_end_ms"] >= logged["solve"]["solve_ms"]
        assert len(logged["solve"]["probabilities"]) == 49
        assert json.loads(summary.read_text())["metrics_ms"]["render.end_to_end"]["p95"] > 0
    finally:
        root.destroy()
