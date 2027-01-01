from collections.abc import Callable
from dataclasses import replace
from threading import Event
from time import monotonic

import cv2
from gametool.core import FrameSource
from gametool.desktop.session import (
    find_ldplayer_windows,
    resource_root,
    select_ldplayer_window,
)
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import WgcSource, WindowGeometryError, locate_viewport
from gametool.features.treasure_hunt.trace import CaptureLog, Trace, elapsed
from gametool.features.treasure_hunt.vision import (
    BoardObservation,
    StableBoard,
    read_board,
    resolve_yellow_stage,
    same_round,
    stage_reader,
)


def merge_reveals(
    previous: BoardObservation | None,
    current: BoardObservation,
) -> BoardObservation:
    if current.yellow:
        if previous is None:
            return current
        current = resolve_yellow_stage(previous, current)
        if not same_round(previous, current):
            return current
        aims = set(current.aims) | {i for i in previous.aims if current.cells[i] == "unknown"}
        return replace(current, aims=tuple(sorted(aims)))
    if (
        previous is None
        or previous.yellow
        or current.stage is None
        or previous.stage != current.stage
        or len(current.cells) != len(previous.cells)
        or any(
            old != "unknown" and new == "unknown" for old, new in zip(previous.cells, current.cells)
        )
        or (current.item_set is not None and previous.item_set != current.item_set)
        or (current.remaining is not None and previous.remaining != current.remaining)
    ):
        return current
    patches = dict(previous.patches)
    patches.update(current.patches)
    changed_sources = {a for a, b in current.joined if current.cells[b] == "unknown"}
    joined = {
        (a, b)
        for a, b in previous.joined
        if current.cells[b] == "hit" or (current.cells[b] == "unknown" and a not in changed_sources)
    }
    joined.update(current.joined)
    return replace(
        current,
        item_set=current.item_set if current.item_set is not None else previous.item_set,
        remaining=current.remaining if current.remaining is not None else previous.remaining,
        cells=tuple(
            "hit" if old == "hit" else new for old, new in zip(previous.cells, current.cells)
        ),
        patches=tuple(patches.items()),
        joined=tuple(sorted(joined)),
    )


def open_source() -> FrameSource:
    window = select_ldplayer_window(find_ldplayer_windows())
    viewport = locate_viewport(root_hwnd=window.hwnd)
    return WgcSource(
        viewport,
        locator=PinnedViewport(viewport),
        frame_wait_s=0.08,
        restart_after_s=8.0,
    )


def track(
    source: FrameSource,
    size: int,
    stop: Event,
    publish: Callable[[BoardObservation | None], None],
    *,
    reopen: Callable[[], FrameSource] | None = None,
    trace: Trace | None = None,
) -> None:
    tracker = StableBoard[BoardObservation]()
    log = CaptureLog(trace) if trace else None
    digits = stage_reader(resource_root() / "assets")
    seen: BoardObservation | None = None
    last_yellow: BoardObservation | None = None
    recovery_deadline: float | None = None
    try:
        source.start()
        while not stop.is_set():
            try:
                waiting = monotonic()
                frame = source.latest()
            except WindowGeometryError as exc:
                if log:
                    log.trace.error("geometry", exc, frame=log.index)
                    log.publish(None, seen)
                if reopen is None:
                    raise
                now = monotonic()
                if recovery_deadline is None:
                    recovery_deadline = now + 8
                elif now >= recovery_deadline:
                    raise
                source.stop()
                tracker = StableBoard[BoardObservation]()
                seen = None
                publish(None)
                while not stop.wait(0.25):
                    try:
                        source = reopen()
                        source.start()
                    except (ValueError, WindowGeometryError, OSError) as exc:
                        if log:
                            log.trace.error("reopen", exc, frame=log.index)
                        source.stop()
                        if monotonic() >= recovery_deadline:
                            raise
                    else:
                        if log:
                            log.trace.emit("reopened", frame=log.index)
                        break
                continue
            now = monotonic()
            if frame is None:
                if log:
                    log.trace.emit(
                        "no_frame",
                        frame=log.index,
                        wait_ms=elapsed(waiting),
                        reason=getattr(source, "last_capture_reason", None),
                    )
                changed = tracker.tick(now)
            else:
                recovery_deadline = None
                image = frame.image
                if image.shape[1] > 540:
                    image = cv2.resize(
                        image,
                        (540, round(image.shape[0] * 540 / image.shape[1])),
                        interpolation=cv2.INTER_AREA,
                    )
                started = monotonic()
                detection: dict[str, object] = {}
                observation = read_board(
                    image, size, digits, diagnostics=detection if log else None
                )
                raw = observation.aims if observation else ()
                raw_stage = observation.stage if observation else None
                if observation is not None:
                    if (
                        not observation.yellow
                        and observation.stage is None
                        and seen is not None
                        and seen.stage is not None
                    ):
                        detection["reason"] = "missing_stage"
                        observation = None
                    else:
                        if observation.yellow and seen is None and last_yellow is not None:
                            observation = resolve_yellow_stage(last_yellow, observation)
                        observation = merge_reveals(seen, observation)
                if log:
                    log.frame(
                        image,
                        observation,
                        candidate=observation != tracker.pending,
                        captured=frame.timestamp,
                        source_index=frame.index,
                        raw=raw,
                        raw_stage=raw_stage,
                        rejection=detection if observation is None else None,
                        input_shape=frame.image.shape,
                        wait_ms=round((now - waiting) * 1000, 3),
                        age_ms=round((now - frame.timestamp) * 1000, 3),
                        resize_ms=round((started - now) * 1000, 3),
                        vision_ms=elapsed(started),
                    )
                changed = tracker.observe(observation, now)
            if changed:
                if log:
                    stamp = log.publish(tracker.published, seen)
                    if tracker.published:
                        tracker.published = replace(tracker.published, stamp=stamp)
                if tracker.published is not None:
                    seen = tracker.published
                    last_yellow = seen if seen.yellow else None
                    size = int(len(seen.cells) ** 0.5)
                else:
                    seen = None
                publish(tracker.published)
    finally:
        source.stop()
