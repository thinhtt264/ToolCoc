"""Summarize Campaign performance.jsonl and its rotated predecessor, offline."""

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path


def percentile(values, p):
    ordered = sorted(values)
    at = (len(ordered) - 1) * p
    lo = int(at)
    return round(ordered[lo] + (ordered[math.ceil(at)] - ordered[lo]) * (at - lo), 3)


def summarize(rows):
    samples = defaultdict(list)
    counts = Counter()
    previous = {}
    sessions = {}
    for row in rows:
        phase = row["phase"]
        counts[phase] += 1
        if phase == "run_end":
            sessions[row["run"]] = {"outcome": row["outcome"], "totals": row["totals"]}
        if phase == "simulation":
            counts[f"simulation.{row['cache']}"] += 1
        if phase == "action":
            counts[f"action.{row['name']}"] += 1
        for field in (
            "ms",
            "wgc_ms",
            "adb_ms",
            "age_ms",
            "duration_ms",
            "hold_ms",
            "miss_check_ms",
            "polls",
            "inliers",
            "coverage",
            "gap",
        ):
            value = row.get(field)
            if isinstance(value, (int, float)) and math.isfinite(value):
                samples[f"{phase}.{field}"].append(value)
        if phase == "capture":
            backend = row.get("backend")
            key = row.get("run")
            counts[f"capture.{backend}"] += 1
            if previous.get(key, backend) != backend:
                counts["backend_changes"] += 1
            previous[key] = backend
            if "ms" in row:
                samples[f"capture.{backend}.ms"].append(row["ms"])
        for key in (
            "reason",
            "rejected",
            "result",
            "accepted",
            "stable_miss",
            "completed",
            "fallback",
            "redirected",
            "identity",
            "position",
            "native",
        ):
            if row.get(key) is not None:
                counts[f"{phase}.{key}.{row[key]}"] += 1
    return {
        "runs": sessions,
        "counts": dict(sorted(counts.items())),
        "distributions": {
            name: {
                "n": len(values),
                "p50": percentile(values, 0.5),
                "p95": percentile(values, 0.95),
            }
            for name, values in sorted(samples.items())
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Campaign output directory or JSONL file")
    parser.add_argument("--run")
    parser.add_argument("--stage")
    parser.add_argument("--by-turn", action="store_true")
    args = parser.parse_args()
    files = (
        [args.path / "performance.1.jsonl", args.path / "performance.jsonl"]
        if args.path.is_dir()
        else [args.path]
    )
    groups = defaultdict(list)
    skipped = 0
    for path in files:
        if not path.is_file():
            continue
        with path.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    skipped += 1
                    continue
                if not isinstance(row, dict) or not isinstance(row.get("phase"), str):
                    skipped += 1
                    continue
                if (
                    args.run
                    and row.get("run") != args.run
                    or args.stage
                    and row.get("stage") != args.stage
                ):
                    continue
                key = (
                    f"{row.get('run')}/{row.get('stage')}/{row.get('turn')}"
                    if args.by_turn
                    else "all"
                )
                groups[key].append(row)
    if not groups:
        parser.error("No matching performance events")
    print(
        json.dumps(
            {"skipped": skipped, "groups": {k: summarize(v) for k, v in groups.items()}}, indent=2
        )
    )


if __name__ == "__main__":
    main()
