from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import cv2
import numpy as np
from gametool.config import FlowConfig, compile_flow, load_flow
from gametool.core import Frame, InputController, Point
from gametool.desktop.adapters import AdbClient, AdbFrameSource, AdbInput
from gametool.desktop.capture_diagnostics import CaptureMonitor, CaptureTrace, explain_runner_frame
from gametool.desktop.session import (
    check_resolution,
    checked_framebuffer,
    data_root,
    discover_ldplayer,
    write_log_event,
)
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import (
    DxcamSource,
    PostMessageInput,
    SendInputInput,
    WgcSource,
    WindowOrAdbInput,
    locate_viewport,
)
from gametool.features.artifact_adventure.engine import ClickGate, GatedInput, RealClock
from gametool.features.fishing.runner import FishingRunner
from gametool.features.treasure_hunt.solver import Piece, solve
from gametool.features.treasure_hunt.stages import STAGES
from gametool.observability import start_usage_session, track_module_started
from gametool.updater.startup import MigrationRequired, cli_migration_check, run_startup_gate
from gametool.vision.templates import FrameNormalizer

PAUSE_FILENAME_FORMAT = "paused_%Y%m%d_%H%M%S.png"
ERROR_FILENAME_FORMAT = "error_%Y%m%d_%H%M%S.png"


def _record_failure(
    output: Path,
    kind: Literal["pause", "error"],
    reason: str,
    frame: Frame | None,
    trace: Path | None = None,
    exception: Exception | None = None,
) -> dict[str, Any]:
    output.mkdir(parents=True, exist_ok=True)
    event: dict[str, Any] = {"event": kind, "reason": reason}
    if trace is not None:
        event["trace"] = str(trace)
    if frame is not None:
        image_path = output / time.strftime(
            PAUSE_FILENAME_FORMAT if kind == "pause" else ERROR_FILENAME_FORMAT
        )
        if not cv2.imwrite(str(image_path), frame.image):
            raise OSError(f"Could not save screenshot: {image_path}")
        event["frame"] = str(image_path)
    write_log_event(output, event, exception)
    return event


class _NoInput:
    def tap(self, point: Point) -> None:
        raise RuntimeError("Diagnostic cannot send input")

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        raise RuntimeError("Diagnostic cannot send input")


class _NoopInput:
    def tap(self, point: Point) -> None:
        pass

    def swipe(self, start: Point, end: Point, duration_ms: int) -> None:
        pass


def diagnose_frame(image: np.ndarray, flow: FlowConfig, asset_root: Path) -> dict[str, Any]:
    clock = RealClock()
    runner = compile_flow(
        flow,
        asset_root,
        GatedInput(_NoInput(), ClickGate(clock)),
        clock,
    )
    frame = Frame(image, clock.now(), 1)
    report: dict[str, Any] = {"screens": {}, "interrupts": {}}
    for name, entry in runner.screens.items():
        started = time.perf_counter()
        results = [detector.explain(frame) for detector in entry["detectors"]]
        found = [result.match for result in results if result.found and result.match is not None]
        if entry.get("match_mode") == "any":
            matches = found[:1] or None
        else:
            matches = found if len(found) == len(results) else None
        candidates = [
            {
                "found": result.found,
                "score": round(result.match.score, 4) if result.match else None,
                "rect": list(vars(result.match.rect).values()) if result.match else None,
                "reason": result.reason,
            }
            for result in results
        ]
        report["screens"][name] = {
            "found": matches is not None,
            "scores": [candidate["score"] for candidate in candidates],
            "candidates": candidates,
            "center": list(vars(matches[0].rect.center).values()) if matches else None,
            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        }
        selected = matches[0] if matches else None
        action = entry.get("action")
        if matches and "decide" in entry:
            decision = entry["decide"]
            anchor_index = decision.get("relative_to")
            rect = None
            if anchor_index is not None:
                anchor = matches[anchor_index].rect
                dx, dy, width, height = decision["rect"]
                rect = (anchor.x + dx, anchor.y + dy, width, height)
            color = decision["classifier"].classify(image, rect)
            report["screens"][name]["color"] = {
                "label": color.label,
                "distance": color.distance,
                "pixels": color.pixel_count,
            }
            target = decision["map"].get(color.label)
            if target is not None:
                selected = matches[target]
                action = {"type": "click"}
            else:
                selected = None
        click = None
        if selected is not None and action is not None:
            if action["type"] == "click":
                center = selected.rect.center
                dx, dy = action.get("offset", [0, 0])
                click = [center.x + dx, center.y + dy]
            elif action["type"] == "click_anywhere":
                x, y = action.get("point", [0.5, 0.5])
                click = [round(image.shape[1] * x), round(image.shape[0] * y)]
        report["screens"][name]["click"] = click
    for item in runner.interrupts:
        result = item["detectors"][0].explain(frame)
        report["interrupts"][item["name"]] = {
            "found": result.found,
            "score": round(result.match.score, 4) if result.match else None,
            "rect": list(vars(result.match.rect).values()) if result.match else None,
            "reason": result.reason,
        }
    if flow.module == "fishing":
        report["fishing"] = explain_runner_frame(runner, frame).get("fishing")
    return report


def _read_frame(path: Path) -> np.ndarray:
    image = cv2.imread(str(path))
    if image is None:
        raise FileNotFoundError(path)
    return FrameNormalizer().normalize(image)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gametool")
    parser.add_argument("--config", type=Path, default=Path("config/artifact_adventure.yaml"))
    parser.add_argument("--assets", type=Path, default=Path("assets"))
    command = parser.add_subparsers(dest="command", required=True)
    treasure = command.add_parser("treasure-hunt", help="Calculate Treasure Hunt probabilities")
    treasure.add_argument("--stage", type=int, choices=range(1, len(STAGES) + 1), required=True)
    treasure.add_argument("--set", dest="item_set", type=int, default=1)
    treasure.add_argument("--cells", help="JSON array of cell states in row-major order")
    treasure.add_argument(
        "--fixed",
        type=int,
        nargs=4,
        action="append",
        default=[],
        metavar=("ROW", "COL", "WIDTH", "HEIGHT"),
        help="Known item placement (zero-based row and column). Repeat for each item.",
    )
    for name in ("run", "capture"):
        sub = command.add_parser(name)
        sub.add_argument("--config", type=Path, default=argparse.SUPPRESS)
        sub.add_argument("--assets", type=Path, default=argparse.SUPPRESS)
        sub.add_argument("--adb")
        sub.add_argument("--serial")
        sub.add_argument("--backend", choices=("adb", "dxcam", "wgc", "mac"), default="adb")
        sub.add_argument("--input", choices=("postmessage", "sendinput"), default="postmessage")
        sub.add_argument("--window-title", default="LDPlayer")
        if name == "run":
            sub.add_argument("--output", type=Path, default=Path("output"))
            sub.add_argument("--max-frames", type=int)
            sub.add_argument("--forever", action="store_true")
        else:
            sub.add_argument("--output", type=Path, required=True)
    for name in ("diagnose", "bench"):
        sub = command.add_parser(name)
        sub.add_argument("--config", type=Path, default=argparse.SUPPRESS)
        sub.add_argument("--assets", type=Path, default=argparse.SUPPRESS)
        sub.add_argument("--image", type=Path, required=True)
        if name == "bench":
            sub.add_argument("--iterations", type=int, default=30)
    trace = command.add_parser("diagnose-trace")
    trace.add_argument("--config", type=Path, default=argparse.SUPPRESS)
    trace.add_argument("--assets", type=Path, default=argparse.SUPPRESS)
    trace.add_argument("--trace", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            if not run_startup_gate():
                return 0
        except MigrationRequired as error:
            print(error, file=sys.stderr)
            return 1
        except Exception as error:  # noqa: BLE001 - block every terminal command until verified
            print(f"Không thể xác minh phiên bản hoặc cập nhật GameTool: {error}", file=sys.stderr)
            return 1
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "treasure-hunt":
        stage = STAGES[args.stage - 1]
        if not 1 <= args.item_set <= len(stage.sets):
            parser.error(f"Stage {args.stage} has {len(stage.sets)} item sets")
        try:
            cells = json.loads(args.cells) if args.cells else ["unknown"] * stage.size**2
            if not isinstance(cells, list) or not all(isinstance(cell, str) for cell in cells):
                raise ValueError("--cells must be a JSON array of strings")
            result = solve(
                stage.size,
                stage.sets[args.item_set - 1],
                cells,
                [Piece(*item) for item in args.fixed],
            )
        except ValueError as error:
            parser.error(str(error))
        print(
            json.dumps(
                {
                    "stage": args.stage,
                    "set": args.item_set,
                    "size": stage.size,
                    "cost": stage.cost,
                    "total": result.total,
                    "counts": result.counts,
                    "probabilities": result.probabilities,
                }
            )
        )
        return 0
    if args.command == "run":
        start_usage_session(data_root(), "cli")
    last_frame: Frame | None = None
    capture_monitor: CaptureMonitor | None = None
    diagnostic_runner: Any | None = None
    try:
        flow = load_flow(args.config, args.assets)
        if args.command == "diagnose-trace":
            saved = json.loads((args.trace / "trace.json").read_text(encoding="utf-8"))
            frames = [
                {
                    **item,
                    "detection": diagnose_frame(
                        _read_frame(args.trace / Path(item["image"]).name), flow, args.assets
                    ),
                }
                for item in saved["frames"]
            ]
            print(
                json.dumps(
                    {"reason": saved["reason"], "frames": frames}, ensure_ascii=False, indent=2
                )
            )
            return 0
        if args.command == "diagnose":
            print(
                json.dumps(
                    diagnose_frame(_read_frame(args.image), flow, args.assets),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.command == "bench":
            if args.iterations < 1:
                raise ValueError("Iterations must be positive")
            image = _read_frame(args.image)
            clock = RealClock()
            runner = compile_flow(
                flow, args.assets, GatedInput(_NoInput(), ClickGate(clock)), clock
            )
            exhaustive = []
            for index in range(args.iterations):
                frame = Frame(image, clock.now(), index)
                started = time.perf_counter()
                for entry in runner.interrupts + list(runner.screens.values()):
                    runner._matches(entry, frame)
                exhaustive.append((time.perf_counter() - started) * 1000)
            routed = compile_flow(
                flow, args.assets, GatedInput(_NoopInput(), ClickGate(clock)), clock
            )
            runtime = []
            for index in range(args.iterations):
                frame = Frame(image, clock.now(), index + 1)
                started = time.perf_counter()
                routed.process(frame)
                runtime.append((time.perf_counter() - started) * 1000)
            print(
                json.dumps(
                    {
                        "iterations": args.iterations,
                        "exhaustive_mean_ms": round(statistics.mean(exhaustive), 3),
                        "runtime_route_mean_ms": round(statistics.mean(runtime), 3),
                        "runtime_first_ms": round(runtime[0], 3),
                        "runtime_max_ms": round(max(runtime), 3),
                    },
                    indent=2,
                )
            )
            return 0
        if args.command == "run" and args.forever and flow.module != "fishing":
            raise ValueError("Continuous terminal runs are available for fishing")
        controller: InputController
        source: AdbFrameSource | DxcamSource | WgcSource
        if args.backend in ("adb", "mac"):
            adb = AdbClient(args.adb, args.serial)
            if args.backend == "mac":
                from gametool.desktop.macos import MacFrameSource

                source = MacFrameSource(adb)
            else:
                source = AdbFrameSource(adb)
            controller = AdbInput(adb, source, zoom_out=adb.zoom_out)
        else:
            viewport = locate_viewport(args.window_title)
            locator = lambda: locate_viewport(args.window_title)
            window_controller = (
                PostMessageInput(viewport, delay_s=0.01)
                if args.input == "postmessage"
                else SendInputInput(viewport)
            )
            window_only = args.command == "capture" and (
                args.backend == "dxcam" or flow.module == "fishing"
            )
            if not window_only:
                if args.adb is None or args.serial is None:
                    adb_path, serial, _ = discover_ldplayer()
                    adb = AdbClient(args.adb or str(adb_path), args.serial or serial)
                else:
                    adb = AdbClient(args.adb, args.serial)
                if args.command == "run":
                    checked_framebuffer(adb, adb.display_density())
            if args.backend == "wgc":
                if args.input == "postmessage":
                    locator = PinnedViewport(viewport)
                if window_only:
                    source = WgcSource(viewport, locator=locator)
                    controller = window_controller
                else:
                    fallback = AdbFrameSource(adb)
                    source = WgcSource(viewport, locator=locator, fallback=fallback)
                    controller = WindowOrAdbInput(
                        source, window_controller, AdbInput(adb, fallback)
                    )
            else:
                source = DxcamSource(viewport, locator=locator)
                controller = window_controller
        source.start()
        try:
            if args.command == "run":
                track_module_started(flow.module)
            if args.command == "capture":
                captured = source.latest()
                deadline = time.monotonic() + 5
                while captured is None and time.monotonic() < deadline:
                    time.sleep(0.01)
                    captured = source.latest()
                if captured is None:
                    raise RuntimeError("LDPlayer window capture did not return a frame")
                args.output.parent.mkdir(parents=True, exist_ok=True)
                cv2.imwrite(str(args.output), captured.image)
                print(args.output.resolve())
                return 0
            clock = RealClock()
            safety = flow.safety
            gate = ClickGate(
                clock,
                safety.min_click_interval_ms / 1000,
                (safety.click_jitter_ms[0] / 1000, safety.click_jitter_ms[1] / 1000),
            )
            runner = compile_flow(flow, args.assets, GatedInput(controller, gate), clock)
            diagnostic_runner = runner
            args.output.mkdir(parents=True, exist_ok=True)
            capture_monitor = CaptureMonitor(CaptureTrace(args.output))
            durations = []
            checked_display = False
            frame_count = 0
            check_migration = cli_migration_check() if sys.platform == "win32" else None
            while not runner.paused_reason and (args.forever or not runner.finished):
                if check_migration and (reason := check_migration()):
                    print(reason, file=sys.stderr)
                    return 1
                if args.max_frames is not None and frame_count >= args.max_frames:
                    break
                capture_started = time.monotonic()
                last_frame = source.latest()
                if last_frame is None:
                    continue
                capture_monitor.observe(
                    last_frame, source, (time.monotonic() - capture_started) * 1000
                )
                frame_count += 1
                if runner.finished:
                    if runner.screens["init"]["detectors"][0].detect(last_frame) is None:
                        continue
                    assert isinstance(runner, FishingRunner)
                    runner = runner.new_round()
                    diagnostic_runner = runner
                if isinstance(source, AdbFrameSource) and not checked_display:
                    check_resolution(source.raw_width, source.raw_height, adb.display_density())
                    checked_display = True
                started = time.perf_counter()
                runner.process(last_frame)
                durations.append((time.perf_counter() - started) * 1000)
                while runner.events:
                    event = runner.events.pop(0)
                    capture_monitor.record_event(event)
                    if event["event"] == "pause":
                        continue
                    write_log_event(args.output, event)
                    print(json.dumps(event, ensure_ascii=False))
            if runner.paused_reason and last_frame is not None:
                trace_path = capture_monitor.trace.save(runner.paused_reason, runner)
                event = _record_failure(
                    args.output, "pause", runner.paused_reason, last_frame, trace_path
                )
                print(
                    f"Paused: {runner.paused_reason}; frame: {event['frame']}; trace: {trace_path}"
                )
            if durations:
                print(
                    f"Detection mean={statistics.mean(durations):.2f}ms max={max(durations):.2f}ms"
                )
            return 2 if runner.paused_reason else 0
        finally:
            source.stop()
    except Exception as error:  # noqa: BLE001 - persist terminal run failures with the last frame
        if args.command == "run":
            trace_path = None
            if capture_monitor is not None and capture_monitor.trace.frames:
                try:
                    trace_path = capture_monitor.trace.save(str(error), diagnostic_runner)
                except OSError:
                    pass
            _record_failure(args.output, "error", str(error), last_frame, trace_path, error)
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
