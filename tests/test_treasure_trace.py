import json
from concurrent.futures import CancelledError
from time import monotonic, sleep

import numpy as np
import pytest
from gametool.features.treasure_hunt.trace import Calculation, CaptureLog, Snapshot, Trace
from gametool.features.treasure_hunt.vision import BoardObservation, read_board


def finish(log):
    log.close("stopped")
    log.close("destroyed")
    log.worker.join(3)
    assert not log.worker.is_alive() and not log.failed.is_set()
    events = [
        json.loads(s)
        for s in (log.folder / "events.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert events[-1]["outcome"] == "stopped"
    return events, json.loads((log.folder / "summary.json").read_text())


def test_bounded_crops_and_frame_linkage(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLCOC_TREASURE_IMAGES", "1")
    image = np.zeros((180, 140, 3), np.uint8)
    image[:, :20] = 255
    image[:60, 100:] = 255
    board = BoardObservation(("unknown",) * 49, 1, None, bounds=(20, 70, 100, 100))
    assert not Snapshot(1, image, board.bounds).crop().any()
    log = Trace(tmp_path)
    tracker = CaptureLog(log)
    for i in range(20):
        for start in (True, False):
            tracker.frame(
                image,
                board,
                candidate=start,
                captured=monotonic(),
                source_index=i,
                raw=(),
                vision_ms=i,
            )
        stamp = tracker.publish(board, None)
        assert stamp.frame == i * 2 + 1
        if i % 2 == 1:
            deadline = monotonic() + 2
            while log.pending.qsize() > 4 and monotonic() < deadline:
                sleep(0.005)
    events, summary = finish(log)
    assert len(list(log.folder.glob("*.png"))) == 48
    assert any(set(e.get("images", {})) == {"before", "first", "stable"} for e in events)
    assert summary["metrics_ms"]["frame.vision"] == {"n": 40, "p50": 9, "p95": 18, "max": 19}


def test_error_does_not_expose_token_and_refresh_is_not_latency(tmp_path, monkeypatch):
    monkeypatch.setenv("TOOLCOC_TREASURE_IMAGES", "0")
    log = Trace(tmp_path)
    calc = Calculation(log, 42, None, monotonic(), True)

    def fail(_):
        raise ValueError("https://example.org?key=NEVER_LOG")

    with pytest.raises(ValueError):
        calc.run(fail)
    calc.drawn(monotonic(), pending=False)

    def cancel(_):
        raise CancelledError()

    with pytest.raises(CancelledError):
        calc.run(cancel)
    image = np.zeros((100, 100, 3), np.uint8)
    log.enqueue("board", {"first": Snapshot(1, image, (0, 0, 50, 50))}, frame=1)
    events, summary = finish(log)
    assert "NEVER_LOG" not in str(events)
    assert any(e.get("kind") == "ValueError" and e["stack"] and e["job"] == 42 for e in events)
    assert summary["counts"]["cancelled"] == 1
    assert "render.end_to_end" not in summary["metrics_ms"]
    assert not list(log.folder.glob("*.png"))


def test_frame_rejection_is_counted_and_invalid_output_is_nonfatal(tmp_path):
    details = {}
    image = np.zeros((100, 100, 3), np.uint8)
    assert read_board(image, 5, diagnostics=details) is None
    trace = Trace(tmp_path)
    trace.emit("frame", rejection=details)
    _, summary = finish(trace)
    assert summary["counts"]["rejected.no_tray"] == 1
    invalid = tmp_path / "file"
    invalid.touch()
    log = Trace(invalid)
    log.worker.join(2)
    assert log.failed.is_set()
    log.emit("unavailable")
    log.close("stopped")


def test_yellow_diagnostics_include_only_stage_header_tray_and_board():
    image = np.zeros((960, 540, 3), np.uint8)
    image[49:78, 136:257] = 250
    image[49:78, :136] = 120
    image[49:78, 257:] = 120
    crop = Snapshot(1, image, (73, 423, 392, 406), yellow=True).crop()
    assert crop.shape == (581, 392, 3)
    assert (crop[:29, 63:184] == 250).all()
    assert not (crop == 120).any()
