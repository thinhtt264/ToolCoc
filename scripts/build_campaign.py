"""Build the campaign asset locally. Supply --snapshot to reproduce a previous download."""

import argparse
import gzip
import json
import re
import struct
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from campaign_sources import critter, tatatool
from gametool.features.campaign.formations import BundledFormationProvider
from gametool.tatari_assets import TatariCatalog

LEVEL_PATTERN = re.compile(r"(?:Lv\.\s*)?(\d+)")


def tatatool_name(unit, catalog):
    family = unit["family"]
    if family == "lullely":
        family = "lullelly"
    local = catalog.get(family, unit["tier"])
    name = unit["name"]
    if (unit["id"], name) == ("flametail", "Flametail"):
        name = "Firefox"
    elif (unit["id"], name) == ("lullely", "Lullely"):
        name = "Lullelly"
    return local.name if local and local.name.casefold() == name.casefold() else None


def records(data, catalog):
    source = data["tatatool"]
    rows = source["formations"]
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate TaTaTool page")
    coverage = {r["chapter"]: (r["teams"], set(r["stages"])) for r in source["coverage"]}
    counts = Counter(row["chapter"] for row in rows)
    stages = defaultdict(set)
    for row in rows:
        stages[row["chapter"]].update(row["stages"])
    if not rows or coverage != {i: (n, stages[i]) for i, n in counts.items()}:
        raise ValueError("Incomplete TaTaTool coverage")
    units = {unit["id"]: tatatool_name(unit, catalog) for unit in source["tatari"]}
    for row in rows:
        cells = [
            (cell["r"], cell["c"], units.get(cell["t"]) or f"unresolved:{cell['t']}")
            for cell in row["cells"]
        ]
        yield "tatatool", row["id"], row["chapter"], row["stages"], row["level"], cells
    for chapter, numbers, article, level, board in data["critter"]["formations"]:
        yield "critter", article, chapter, numbers, level, grid(board)
    for row in data["bundled"]:
        yield (
            "local",
            row["source_url"],
            row["chapter"],
            row["stages"],
            row["level"],
            grid([cell for line in row["board"] for cell in line]),
        )


def grid(board):
    if len(board) != 25:
        raise ValueError("Invalid grid size")
    return [(i // 5 + 1, i % 5 + 1, name) for i, name in enumerate(board) if name is not None]


def normalize(cells, catalog):
    board = [None] * 25
    families = set()
    if not 1 <= len(cells) <= 15:
        raise ValueError("invalid unit count")
    for row, col, name in cells:
        if not 1 <= row <= 5 or not 1 <= col <= 5:
            raise ValueError("invalid position")
        slot = (row - 1) * 5 + col - 1
        if board[slot]:
            raise ValueError("duplicate position")
        matches = catalog.find_name((name or "").removesuffix("-glitter"))
        if len(matches) != 1:
            raise ValueError(f"unknown Tatari {name}")
        unit = matches[0]
        if unit.family in families:
            raise ValueError("duplicate family")
        families.add(unit.family)
        board[slot] = (unit.family, unit.tier)
    key = tuple((i, unit[0].casefold()) for i, unit in enumerate(board) if unit)
    return key, tuple(board)


def merge(rows, catalog):
    by_stage = defaultdict(dict)
    rejected = []
    for source, item, chapter, stages, raw_level, cells in rows:
        if not stages or not 1 <= chapter <= 999 or any(not 1 <= s <= 80 for s in stages):
            raise ValueError(f"Invalid stage in {item}")
        try:
            key, board = normalize(cells, catalog)
        except ValueError as error:
            rejected.append([source, item, str(error)])
            continue
        match = LEVEL_PATTERN.fullmatch(str(raw_level))
        level = int(match[1]) if match else 0
        for stage in stages:
            choices = by_stage[chapter, stage]
            # Keep one complete source board. Compare tiers only within identical layouts.
            value = (not level, board, level)
            choices[key] = min(choices.get(key, value), value)
    return {
        stage: [
            (v[1], v[2])
            for _, v in sorted(options.items(), key=lambda pair: (-pair[1][2], pair[0]))
        ]
        for stage, options in by_stage.items()
    }, rejected


def encode(stages):
    units = sorted(
        {unit for options in stages.values() for board, _ in options for unit in board if unit}
    )
    dictionary = json.dumps(units, separators=(",", ":")).encode()
    ids = {unit: i for i, unit in enumerate(units, 1)}
    chapters = max(c for c, s in stages)
    offsets, boards, links = [0], {}, bytearray()
    for chapter in range(1, chapters + 1):
        for stage in range(1, 81):
            options = stages.get((chapter, stage), ())
            for board, level in options:
                index = boards.setdefault(board, len(boards))
                links.extend(BundledFormationProvider.link.pack(index, level))
            offsets.append(offsets[-1] + len(options))
    header = BundledFormationProvider.header.pack(
        b"TCFM", 1, chapters, 80, len(dictionary), offsets[-1], len(boards)
    )
    pool = b"".join(
        BundledFormationProvider.board.pack(*(ids[unit] if unit else 0 for unit in board))
        for board in boards
    )
    return header + dictionary + struct.pack(f"<{len(offsets)}I", *offsets) + links + pool


def validate_chapters(current, previous):
    # Older snapshots recorded only chapters with at least one formation.
    known = set(previous.get("chapters", ()))
    fetched = set(current.get("chapters", ()))
    before = {row[0] for row in previous["formations"]}
    now = {row[0] for row in current["formations"]}
    if not before <= now or (known and not known <= fetched) or (fetched and not now <= fetched):
        raise ValueError("Missing Critter chapter in download")


def publish(stages, assets, catalog, *, allow_fewer_variants=False):
    target = assets / "campaign/formations.bin"
    if target.exists():
        previous = BundledFormationProvider(assets, catalog)
        try:
            previous.preload()
            for c in range(1, previous.chapters + 1):
                for s in range(1, previous.width + 1):
                    prior = previous.get(c, s)
                    if prior is None:
                        continue
                    if (c, s) not in stages:
                        raise ValueError(f"Lost coverage for {c}-{s}")
                    if not allow_fewer_variants and len(stages[c, s]) < prior.variants:
                        raise ValueError(f"Lost variants for {c}-{s}. Check the source snapshot.")
        finally:
            previous.close()
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        root = Path(directory)
        draft = root / "campaign/formations.bin"
        draft.parent.mkdir()
        draft.write_bytes(encode(stages))
        reader = BundledFormationProvider(root, catalog)
        try:
            for (c, s), options in stages.items():
                for i, (board, level) in enumerate(options):
                    actual = reader.get(c, s, i)
                    if (
                        not actual
                        or actual.variants != len(options)
                        or actual.level != (f"Lv.{level}" if level else "")
                        or tuple(
                            (u.family, u.tier) if u else None for row in actual.board for u in row
                        )
                        != board
                    ):
                        raise ValueError(f"Verification failed for {c}-{s} variant {i}")
        finally:
            reader.close()
        draft.replace(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument(
        "--allow-fewer-variants",
        action="store_true",
        help="Accept a reviewed reduction in variant count without dropping any stage",
    )
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    assets = root / "assets"
    output = root / "output/campaign-research"
    output.mkdir(parents=True, exist_ok=True)
    snapshot = output / "snapshot.json.gz"
    if args.snapshot:
        data = json.loads(gzip.decompress(args.snapshot.read_bytes()))
    else:
        data = {
            "tatatool": tatatool(),
            "critter": critter(),
            "bundled": json.loads(
                (root / "scripts/campaign_seed.json").read_text(encoding="utf-8")
            ),
        }
        if snapshot.exists():
            previous = json.loads(gzip.decompress(snapshot.read_bytes()))
            validate_chapters(data["critter"], previous["critter"])
    catalog = TatariCatalog(assets)
    stages, rejected = merge(records(data, catalog), catalog)
    (output / "rejected.json").write_text(json.dumps(rejected, indent=2), encoding="utf-8")
    if not data["critter"]["formations"] or any(
        (row["chapter"], stage) not in stages
        for row in data["tatatool"]["coverage"]
        for stage in row["stages"]
    ):
        raise ValueError("Incomplete campaign import")
    publish(stages, assets, catalog, allow_fewer_variants=args.allow_fewer_variants)
    if not args.snapshot:
        with tempfile.TemporaryDirectory(dir=output) as folder:
            draft = Path(folder) / snapshot.name
            draft.write_bytes(gzip.compress(json.dumps(data).encode(), mtime=0))
            draft.replace(snapshot)
    print(
        len(stages),
        "stages,",
        sum(map(len, stages.values())),
        "variants,",
        len(rejected),
        "rejected",
    )


if __name__ == "__main__":
    main()
