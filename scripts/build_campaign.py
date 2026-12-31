"""Build the campaign asset locally. Supply --snapshot to reproduce a previous download."""

import argparse
import gzip
import json
import re
import struct
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from campaign_sources import critter, stageguide_members, stageguidehub, tatatool
from gametool.features.campaign.formations import BundledFormationProvider
from gametool.tatari_assets import TatariCatalog

LEVEL_PATTERN = re.compile(r"(?:Lv\.\s*)?(\d+)")
GUIDE_STAGE_PATTERN = re.compile(r"([1-9]\d{0,2})-([1-9]\d?)")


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


def guide_stage(code):
    match = GUIDE_STAGE_PATTERN.fullmatch(code)
    if not match or int(match[2]) > 80:
        raise ValueError(f"Invalid StageGuideHub stage {code}")
    return int(match[1]), int(match[2])


def stageguide_records(guide, catalog):
    names = {}
    for slug, unit in guide["characters"].items():
        local = catalog.get(unit["family"], unit["tier"])
        if local and local.name.casefold() == unit["name"].casefold():
            names[slug] = local.name

    stages = guide["stages"]
    aliases = guide["campaignRangeStages"]
    members = guide.get("members", {})
    for code in sorted(stages.keys() | aliases.keys() | members.keys()):
        chapter, stage = guide_stage(code)
        # Explicit stages override range references. Never expand member submissions.
        target = code if code in stages else aliases.get(code, code)
        if target not in stages and code in aliases:
            raise ValueError(f"Missing StageGuideHub range target {target}")
        rows = stages.get(target, []) + members.get(code, [])
        for index, row in enumerate(rows):
            item = f"{code}/{row.get('id') or row.get('source') or index}"
            board = row.get("board")
            if board is None:
                board = row.get("reviewedBoard")
            if board is None and row.get("screenshot"):
                continue
            if not isinstance(board, dict) or (row.get("rows", 5), row.get("columns", 5)) != (5, 5):
                raise ValueError(f"Invalid StageGuideHub board {item}")
            cells = []
            for position, token in board.items():
                r, c = divmod(int(position), 5)
                name = names.get(token.removesuffix(":glitter"))
                cells.append((r + 1, c + 1, name or f"unresolved:{token}"))
            yield "stageguidehub", item, chapter, [stage], row.get("level"), cells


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
    if "stageguidehub" in data:
        yield from stageguide_records(data["stageguidehub"], catalog)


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
            # Append new layouts without changing the original team's tier, level or order.
            value = (source == "stageguidehub", not level, board, level)
            choices[key] = min(choices.get(key, value), value)
    return {
        stage: [
            (v[2], v[3])
            for _, v in sorted(options.items(), key=lambda pair: (pair[1][0], -pair[1][3], pair[0]))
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


def reduced_stages(stages, assets, catalog):
    if not (assets / "campaign/formations.bin").exists():
        return []
    previous = BundledFormationProvider(assets, catalog)
    try:
        previous.preload()
        return [
            (c, s)
            for c in range(1, previous.chapters + 1)
            for s in range(1, previous.width + 1)
            if (prior := previous.get(c, s)) and len(stages.get((c, s), ())) < prior.variants
        ]
    finally:
        previous.close()


def publish(stages, assets, catalog, *, allow_fewer_variants=False):
    target = assets / "campaign/formations.bin"
    for c, s in reduced_stages(stages, assets, catalog):
        if not stages.get((c, s)):
            raise ValueError(f"Lost coverage for {c}-{s}")
        if not allow_fewer_variants:
            raise ValueError(f"Lost variants for {c}-{s}. Check the source snapshot.")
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--snapshot", type=Path)
    mode.add_argument(
        "--stageguide-stage",
        action="append",
        metavar="CHAPTER-STAGE",
        help="Refresh member submissions for one stage (repeatable)",
    )
    mode.add_argument(
        "--full",
        action="store_true",
        help="Also refresh StageGuideHub member submissions for every stage (slow, resumable)",
    )
    parser.add_argument(
        "--allow-fewer-variants",
        action="store_true",
        help="Accept a reviewed reduction in variant count without dropping any stage",
    )
    args = parser.parse_args()
    for code in args.stageguide_stage or ():
        try:
            guide_stage(code)
        except ValueError as error:
            parser.error(str(error))
    root = Path(__file__).resolve().parents[1]
    assets = root / "assets"
    output = root / "output/campaign-research"
    output.mkdir(parents=True, exist_ok=True)
    snapshot = output / "snapshot.json.gz"
    checkpoint = output / "stageguidehub-progress.json"
    if args.snapshot:
        data = json.loads(gzip.decompress(args.snapshot.read_bytes()))
    else:
        previous = json.loads(gzip.decompress(snapshot.read_bytes())) if snapshot.exists() else {}
        guide = stageguidehub(previous.get("stageguidehub", {}))
        if args.full:
            # The Campaign picker includes 80 x 80 stages, even those without references.
            codes = [f"{c}-{s}" for c in range(1, 81) for s in range(1, 81)]
            guide["members"].update(stageguide_members(codes, checkpoint))
        elif args.stageguide_stage:
            guide["members"].update(stageguide_members(args.stageguide_stage))
        guide["members"] = {k: v for k, v in guide["members"].items() if v}
        data = {
            "tatatool": tatatool(),
            "critter": critter(),
            "stageguidehub": guide,
            "bundled": json.loads(
                (root / "scripts/campaign_seed.json").read_text(encoding="utf-8")
            ),
        }
        if previous:
            validate_chapters(data["critter"], previous["critter"])
    catalog = TatariCatalog(assets)
    stages, rejected = merge(records(data, catalog), catalog)
    if not args.snapshot and not args.full and not previous.get("stageguidehub"):
        # A fresh checkout has the published boards but no local cache of member submissions.
        missing = [
            f"{c}-{s}"
            for c, s in reduced_stages(stages, assets, catalog)
            if f"{c}-{s}" not in (args.stageguide_stage or ())
        ]
        if missing:
            guide["members"].update(stageguide_members(missing))
            stages, rejected = merge(records(data, catalog), catalog)
    if "stageguidehub" in data:
        guide = data["stageguidehub"]
        print(
            "StageGuideHub:",
            len(guide["stages"]),
            "stages,",
            sum(map(len, guide.get("members", {}).values())),
            "member submissions",
        )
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
        if args.full:
            checkpoint.unlink(missing_ok=True)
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
