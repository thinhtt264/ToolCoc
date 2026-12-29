"""Benchmark a 15-card campaign deployment with captured roster images.

The source, count reader, board identity, and input are simulated. Roster recognition,
deployment control flow, cache behavior, and timing waits use the production code.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np
from gametool.core import Frame, Point, Rect
from gametool.features.campaign.card_cache import CampaignCardCache
from gametool.features.campaign.deployment.direct import deploy_formation_direct as current_deploy
from gametool.features.campaign.deployment.recall import (
    CampaignSlot,
    DeployedTatari,
    campaign_board_grid,
)
from gametool.features.campaign.formations import CampaignFormation, FormationLookup
from gametool.features.campaign.metrics import CampaignMetrics, active_metrics, measure
from gametool.features.campaign.runtime import CampaignRuntime

root = Path(__file__).resolve().parents[1]
runtime = CampaignRuntime(root / "assets")
names = {
    "grass": ("Jarachnid", "Slobberlama", "Pandaroot", "Capobeetle", "Cluckeroo"),
    "rock": ("Rockzilla", "Bastogard", "Zenscarab", "Cragolin", "Rockwu"),
    "lightning": ("Voltmare", "Cheerspring", "Synthhog", "Nekowatt", "Hippiehog"),
}
paths = {
    "grass": root / "tests/fixtures/campaign_roster_pandaroot.png",
    "rock": root / "tests/campaign_captures/roster_31_66_rockwu.png",
    "lightning": root / "tests/campaign_captures/roster_lightning_36_2_avd.png",
}
screens = {element: cv2.imread(str(path)) for element, path in paths.items()}
assert all(image is not None and image.shape == (960, 540, 3) for image in screens.values())
points = {
    "grass": {
        "Jarachnid": Point(98, 645),
        "Slobberlama": Point(187, 645),
        "Pandaroot": Point(276, 645),
        "Capobeetle": Point(365, 645),
        "Cluckeroo": Point(454, 645),
    },
    "rock": {
        "Rockzilla": Point(55, 645),
        "Bastogard": Point(144, 645),
        "Zenscarab": Point(233, 645),
        "Cragolin": Point(411, 645),
        "Rockwu": Point(55, 745),
    },
    "lightning": {
        "Voltmare": Point(54, 645),
        "Cheerspring": Point(143, 645),
        "Synthhog": Point(232, 645),
        "Nekowatt": Point(321, 645),
        "Hippiehog": Point(410, 645),
    },
}
refs = {
    element: {name: runtime.catalog.find_name(name)[0] for name in group}
    for element, group in names.items()
}
rows = [[None] * 5 for _ in range(5)]
for row, element in enumerate(("grass", "rock", "lightning")):
    for column, name in enumerate(names[element]):
        rows[row][column] = refs[element][name]
lookup = FormationLookup(
    CampaignFormation(35, (55,), "Lv.768", "15-card-benchmark", tuple(map(tuple, rows))),
    "benchmark",
    (),
)
target_by_family = {
    ref.family: (row + 1, column + 1)
    for row, family_rows in enumerate(rows)
    for column, ref in enumerate(family_rows)
    if ref is not None
}
point_to_ref = {
    element: {point: refs[element][name] for name, point in points[element].items()}
    for element in names
}


def run(deploy, cache=None):
    board = CampaignRuntime(root / "assets").board
    active = [lookup.groups[0].element]
    count = [15]
    index = [0]
    deployed_points = {element: set() for element in names}
    board_pixels = np.full((336, 330, 3), 50, dtype=np.uint8)
    placed = []

    def picture():
        image = screens[active[0]].copy()
        image[194:530, 105:435] = board_pixels
        for point in deployed_points[active[0]]:
            image[point.y - 35 : point.y + 35, point.x - 35 : point.x + 35] //= 2
            image[point.y - 20 : point.y + 20, point.x - 20 : point.x + 20] = (0, 255, 0)
        return image

    class Source:
        def latest(self):
            index[0] += 1
            return Frame(picture(), time.monotonic(), index[0])

    class Controller:
        def tap(self, point):
            if point == Point(505, 443):
                count[0] = 0
                board_pixels[:] = 50
                placed.clear()
                for used in deployed_points.values():
                    used.clear()
            else:
                for element, x in (("grass", 240), ("rock", 300), ("lightning", 360)):
                    if point == Point(x, 835):
                        active[0] = element

        def swipe(self, start, end, duration_ms):
            raise AssertionError("The 15 chosen cards are visible without scrolling")

        def drag(self, start, end, duration_ms):
            ref = point_to_ref[active[0]].get(start)
            if ref is None:
                raise AssertionError(("Unexpected source card", active[0], start))
            if start in deployed_points[active[0]]:
                raise AssertionError(("Card dragged twice", ref.name))
            target = target_by_family[ref.family]
            grid = campaign_board_grid(picture())
            # Check the actual input against the target cell, independently of the simulated reader.
            center = grid.center(*target)
            assert abs(center.x - end.x) < (grid.center(1, 2).x - grid.center(1, 1).x) / 2, (
                ref.name,
                target,
                center,
                end,
            )
            assert abs(center.y - end.y) < (grid.center(2, 1).y - grid.center(1, 1).y) / 2, (
                ref.name,
                target,
                center,
                end,
            )
            count[0] += 1
            deployed_points[active[0]].add(start)
            placed.append((ref.name, target, end))
            x, y = end.x - 105, end.y - 194
            board_pixels[max(0, y - 40) : min(336, y + 10), max(0, x - 25) : min(330, x + 25)] = (
                255,
                0,
                0,
            )

    class CountReader:
        def read(self, image):
            return count[0]

    def identify_slot(image, row, column, element, *, require_badge=True):
        if not placed or (row, column) != placed[-1][1]:
            return CampaignSlot(row, column, ())
        ref = refs[active[0]][placed[-1][0]]
        center = campaign_board_grid(image).center(row, column)
        return CampaignSlot(
            row,
            column,
            (DeployedTatari(ref, 0.95, Rect(center.x - 20, center.y - 20, 40, 40)),),
            100,
        )

    board.identify_slot = identify_slot
    first = Frame(picture(), time.monotonic(), 0)
    metrics = active_metrics.get()
    if metrics:
        metrics.stage = "35-55"
        metrics.turn += 1
        measure(
            "simulation", cache="none" if cache is None else "warm" if cache.samples else "cold"
        )
    start = time.perf_counter()
    result = deploy(first, lookup, Source(), Controller(), board, CountReader(), card_cache=cache)
    elapsed = (time.perf_counter() - start) * 1000
    measure("deployment", start, completed=True)
    expected = {name for group in names.values() for name in group}
    assert len(result.deployed) == len(placed) == count[0] == 15, (result.deployed, placed, count)
    assert set(result.deployed) == expected, result.deployed
    assert {target for _, target, _ in placed} == set(target_by_family.values())
    return elapsed


def deploy_from_git_ref(reference: str):
    path = "src/features/campaign/deployment/direct.py"
    result = subprocess.run(
        ["git", "show", f"{reference}:{path}"], check=False, cwd=root, capture_output=True, text=True
    )
    if result.returncode == 0:
        source = result.stdout
    else:
        legacy_path = "src/gametool/campaign_direct_deploy.py"
        source = subprocess.run(
            ["git", "show", f"{reference}:{legacy_path}"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        legacy_imports = {
            "campaign_arrange": "deployment.arrange",
            "campaign_board_assignment": "board.assignment",
            "campaign_card_cache": "card_cache",
            "campaign_deploy": "deployment.deploy",
            "campaign_formations": "formations",
            "campaign_recall": "deployment.recall",
        }
        for old, new in legacy_imports.items():
            source = source.replace(
                f"from gametool.{old} import ", f"from gametool.features.campaign.{new} import "
            )
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "campaign_direct_deploy.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location("gametool._benchmark_baseline", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("Could not load baseline deployment code")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return module.deploy_formation_direct


def summarize(values: list[float]) -> dict[str, float]:
    return {
        "median_s": round(statistics.median(values) / 1000, 3),
        "p95_s": round(float(np.percentile(values, 95)) / 1000, 3),
        "min_s": round(min(values) / 1000, 3),
        "max_s": round(max(values) / 1000, 3),
    }


def benchmark_deployment(deploy, runs: int, label: str) -> dict[str, dict[str, float]]:
    timings: dict[str, list[float]] = {"no_cache": [], "cache_cold": [], "cache_warm": []}
    for iteration in range(1, runs + 1):
        timings["no_cache"].append(run(deploy))
        with tempfile.TemporaryDirectory() as directory:
            cache = CampaignCardCache(Path(directory), "15-card-benchmark", root / "assets")
            timings["cache_cold"].append(run(deploy, cache))
            timings["cache_warm"].append(run(deploy, cache))
        print(
            f"{label} {iteration}/{runs}: "
            + ", ".join(f"{mode}={timings[mode][-1] / 1000:.3f}s" for mode in timings),
            flush=True,
        )
    return {mode: summarize(values) for mode, values in timings.items()}


def benchmark_board_detector(runs: int) -> dict[str, float]:
    board = CampaignRuntime(root / "assets").board

    def scan():
        for row, element in enumerate(("grass", "rock", "lightning"), 1):
            for column in range(1, 6):
                board.identify_slot(screens[element], row, column, element, require_badge=False)

    scan()
    timings = []
    for _ in range(runs):
        started = time.perf_counter()
        scan()
        timings.append((time.perf_counter() - started) * 1000)
    return summarize(timings)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3, help="Repeat each deployment mode")
    parser.add_argument(
        "--baseline-ref",
        help="Only compare direct.py from a Git ref. All imported detectors and caches remain current",
    )
    parser.add_argument(
        "--metrics", type=Path, help="Write simulation metrics in a separate directory"
    )
    args = parser.parse_args(argv)
    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    if args.runs < 1:
        parser.error("--runs must be positive")
    deployments = [("current", current_deploy)]
    if args.baseline_ref:
        try:
            baseline = deploy_from_git_ref(args.baseline_ref)
        except (OSError, subprocess.CalledProcessError) as error:
            parser.error(f"Cannot load baseline ref {args.baseline_ref}: {error}")
        deployments.insert(0, (args.baseline_ref, baseline))

    print(
        "15-card offline deployment: real roster captures; simulated input, count, "
        "and board identity. Runtime setup is excluded. Lazy index builds are included.",
        flush=True,
    )
    metrics = CampaignMetrics(args.metrics) if args.metrics else None
    token = active_metrics.set(metrics)
    try:
        results = {
            label: benchmark_deployment(deploy, args.runs, label) for label, deploy in deployments
        }
        results["real_board_detector_15"] = benchmark_board_detector(args.runs)
        print(json.dumps(results, indent=2), flush=True)
    except Exception:
        if metrics:
            metrics.outcome = "error"
        raise
    finally:
        active_metrics.reset(token)
        if metrics and not metrics.finish():
            print("Cannot save simulation metrics", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
