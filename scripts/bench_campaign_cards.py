"""Offline Campaign family replay with one warm-up. No learned cache, input or network."""

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np
from gametool.core import Point
from gametool.features.campaign.deployment.deploy import _identify_roster_card
from gametool.features.campaign.runtime import CampaignRuntime

# None requires abstention on the ambiguous or clipped card.
cases = (
    ("campaign_roster_pandaroot.png", 98, 645, "grass", "Sackling"),
    ("campaign_roster_pandaroot.png", 187, 645, "grass", "Lollama"),
    ("campaign_roster_pandaroot.png", 276, 645, "grass", "Pandaroo"),
    ("campaign_roster_pandaroot.png", 365, 645, "grass", "Goonbug"),
    ("campaign_roster_pandaroot.png", 454, 645, "grass", "Clucky"),
    ("roster_31_66_rockwu.png", 55, 645, "rock", "Rubblet"),
    ("roster_31_66_rockwu.png", 144, 645, "rock", "Gopher"),
    ("roster_31_66_rockwu.png", 233, 645, "rock", "Humbug"),
    ("roster_31_66_rockwu.png", 411, 645, "rock", "Drilleroo"),
    ("roster_31_66_rockwu.png", 55, 745, "rock", "Punchimp"),
    ("roster_lightning_36_2_avd.png", 54, 645, "lightning", "Zapuni"),
    ("roster_lightning_36_2_avd.png", 143, 645, "lightning", "Cheerling"),
    ("roster_lightning_36_2_avd.png", 232, 645, "lightning", "Zaplet"),
    ("roster_lightning_36_2_avd.png", 321, 645, "lightning", "Kittazap"),
    ("roster_lightning_36_2_avd.png", 410, 645, "lightning", "Cavyzap"),
    ("campaign_17-43_water_roster.jpg", 54, 645, "water", "Dewgrub"),
    ("campaign_17-43_water_roster.jpg", 143, 645, "water", "Frostnip"),
    ("campaign_17-43_water_roster.jpg", 54, 745, "water", "Droppit"),
    ("campaign_29-5_lightning_roster_after_scroll.jpg", 454, 745, "lightning", "Zapup"),
    ("campaign_29-5_lightning_roster_after_scroll.jpg", 454, 645, "lightning", "Wobbler"),
    ("campaign_32-55_water_scrolled_armorjaw.jpg", 362, 745, "water", "Maskfry"),
    ("deployment_35-75.png", 499, 645, "water", "Sealing"),
    ("roster_grass_capobeetle_visible.png", 364, 645, "grass", "Goonbug"),
    ("campaign_water_sealoon.png", 352, 645, "water", "Sealing"),
    ("campaign_water_frostique_equipped.png", 143, 745, "water", "Frostnip"),
    ("campaign_grass_frugagon_equipped.png", 143, 645, "grass", "Frugling"),
    ("campaign_lightning_left.png", 54, 745, "lightning", "Voltfawn"),
    ("campaign_lightning_left.png", 143, 745, "lightning", "Zappur"),
    ("campaign_lightning_left.png", 321, 745, "lightning", "Voltkit"),
    ("campaign_lightning_right.png", 453, 645, "lightning", "Zapup"),
    ("campaign_water_right.png", 453, 745, "water", "Capywata"),
    ("campaign_17-29_cobbledon_roster.jpg", 54, 645, "rock", "Rubblet"),
    ("campaign_14-50_cobbledon_roster.png", 232, 645, "rock", "Rubblet"),
    ("campaign_15-60_ospisces_roster.png", 143, 745, "water", "Maskfry"),
    ("campaign_roster_zenscarab_984.jpg", 144, 745, "rock", "Humbug"),
    ("campaign_roster_zenscarab_966.jpg", 144, 745, "rock", "Humbug"),
    ("campaign_32-55_before_wrong_slot.jpg", 233, 645, "water", None),
    ("roster_grass_capobeetle_cutoff.png", 499, 645, "grass", None),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be positive")
    cv2.setNumThreads(1)
    cv2.ocl.setUseOpenCL(False)
    cv2.setRNGSeed(4729)
    root = Path(__file__).resolve().parents[1]
    board = CampaignRuntime(root / "assets").board
    frames = {}
    for name, *_ in cases:
        if name in frames:
            continue
        path = root / "tests/fixtures" / name
        if not path.is_file():
            path = root / "tests/campaign_captures" / name
        frames[name] = cv2.imread(str(path))
        if frames[name] is None:
            raise FileNotFoundError(path)
    timings = []
    for _ in range(args.runs + 1):
        elapsed = []
        for name, x, y, element, expected in cases:
            started = time.perf_counter()
            result = _identify_roster_card(frames[name], Point(x, y), board, element)
            elapsed.append(1000 * (time.perf_counter() - started))
            observed = result.family if result else None
            if observed != expected:
                raise AssertionError((name, x, y, expected, observed))
        timings.append(elapsed)
    print(
        json.dumps(
            {
                "positions": len(cases),
                "families": sum(row[-1] is not None for row in cases),
                "abstentions": sum(row[-1] is None for row in cases),
                "first_pass_ms": round(sum(timings[0]), 2),
                "total_ms": [round(sum(row), 2) for row in timings[1:]],
                "per_card_p50_p95_ms": np.percentile(timings[1:], [50, 95]).round(2).tolist(),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
