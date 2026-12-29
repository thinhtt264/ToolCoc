"""Reuse verified campaign card portraits from the same AVD profile."""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from gametool.core import Point
from gametool.features.campaign.metrics import measure
from gametool.tatari_assets import TatariReference


def campaign_card_cache_root(output: Path) -> Path:
    root = output.parent / "card_cache"
    previous = output / "card_cache"
    if previous.is_dir():
        for source in previous.rglob("*"):
            target = root / source.relative_to(previous)
            if source.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            elif source.is_file() and not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
        shutil.rmtree(previous)
    return root


class CampaignCardCache:
    def __init__(self, root: Path, profile: str, asset_root: Path, game_build: str = "offline"):
        self.persistent = True
        catalog = asset_root / "tatari"
        catalog_hash = hashlib.sha256()
        catalog_hash.update(f"recognition-v5:{game_build}".encode())
        for path in sorted(catalog.rglob("*")):
            if path.is_file() and path.suffix.lower() in (".json", ".png"):
                catalog_hash.update(path.relative_to(catalog).as_posix().encode())
                catalog_hash.update(path.read_bytes())
        self.directory = (
            root / hashlib.sha256(profile.encode()).hexdigest()[:16] / catalog_hash.hexdigest()[:16]
        )
        self.samples: dict[tuple[str, int, str, str], list[np.ndarray]] = {}
        self.verified_portraits: dict[tuple[str, int], tuple[np.ndarray, ...]] = {}
        for path in sorted((asset_root / "campaign/roster_verified").glob("*/*/*.png")):
            portrait = cv2.imread(str(path))
            if portrait is None or portrait.shape != (65, 70, 3):
                raise ValueError(f"Invalid verified roster portrait: {path}")
            key = (path.parent.parent.name, int(path.parent.name))
            self.verified_portraits[key] = (*self.verified_portraits.get(key, ()), portrait)
        manifest = self.directory / "index.json"
        if not manifest.is_file():
            return
        try:
            rows = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(rows, list):
            return
        for entry in rows[-384:]:
            if not isinstance(entry, dict):
                continue
            family, tier, state, element = (
                entry.get(k) for k in ("family", "tier", "state", "element")
            )
            filename = entry.get("file")
            if (
                not isinstance(family, str)
                or not isinstance(tier, int)
                or state not in ("available", "checked")
                or not isinstance(element, str)
                or not isinstance(filename, str)
                or Path(filename).name != filename
            ):
                continue
            sample_key = (family, tier, state, element)
            image = cv2.imread(str(self.directory / filename))
            if (
                image is not None
                and image.shape == (83, 70, 3)
                and filename == self._filename(sample_key, image)
                and not self._conflicts_with_verified(image, sample_key)
            ):
                variants = self.samples.setdefault(sample_key, [])
                if len(variants) < 3:
                    variants.append(image)

    @staticmethod
    def _filename(key: tuple[str, int, str, str], image: np.ndarray) -> str:
        return hashlib.sha256(repr(key).encode() + image.tobytes()).hexdigest()[:32] + ".png"

    def _conflicts_with_verified(self, crop: np.ndarray, key: tuple[str, int, str, str]) -> bool:
        if key[2] != "available":
            return False
        return any(
            (family, tier) != key[:2] and float(np.mean(cv2.absdiff(crop[:65], portrait))) < 12
            for (family, tier), portraits in self.verified_portraits.items()
            for portrait in portraits
        )

    def remember(
        self,
        before: np.ndarray,
        after: np.ndarray,
        point: Point,
        tatari: TatariReference,
    ) -> None:
        self._remember(before, point, tatari, "available")
        x, y = point.x, point.y
        if not np.array_equal(
            before[y - 35 : y + 35, x - 35 : x + 35], after[y - 35 : y + 35, x - 35 : x + 35]
        ):
            self._remember(after, point, tatari, "checked")

    def remember_available(self, image: np.ndarray, point: Point, tatari: TatariReference) -> None:
        self._remember(image, point, tatari, "available")

    def discard_available(self, family: str, tier: int, element: str) -> None:
        key = (family, tier, "available", element)
        if self.samples.pop(key, None) is None:
            return
        measure("learning", result="discard", family=family)
        self._write_index()

    def _remember(
        self,
        image: np.ndarray,
        point: Point,
        tatari: TatariReference,
        state: Literal["available", "checked"],
    ) -> None:
        crop = image[point.y - 35 : point.y + 48, point.x - 35 : point.x + 35].copy()
        if crop.shape[:2] != (83, 70):
            return
        key = (tatari.family.casefold(), tatari.tier, state, tatari.element)
        if self._conflicts_with_verified(crop, key):
            measure("learning", result="verified_conflict")
            return
        conflicts = [
            other
            for other, variants in self.samples.items()
            if other != key
            and other[2:] == key[2:]
            and any(float(np.mean(cv2.absdiff(crop[:65], sample[:65]))) < 8 for sample in variants)
        ]
        if conflicts:
            for other in conflicts:
                del self.samples[other]
            self._write_index()
            measure("learning", result="quarantine")
            return
        variants = self.samples.get(key, [])
        if any(
            float(np.mean(cv2.absdiff(crop, sample))) < 2
            and float(np.mean(cv2.absdiff(crop[70:], sample[70:]))) < 4
            for sample in variants
        ):
            return
        filename = self._filename(key, crop)
        if self.persistent:
            self.directory.mkdir(parents=True, exist_ok=True)
            if not cv2.imwrite(str(self.directory / filename), crop):
                raise OSError("Could not save campaign card")
        self.samples.pop(key, None)
        self.samples[key] = [*variants[-2:], crop]
        while sum(map(len, self.samples.values())) > 384:
            self.samples.pop(next(iter(self.samples)))
        self._write_index()
        measure("learning", result="saved", family=key[0], variants=len(self.samples[key]))

    def _write_index(self) -> None:
        if not self.persistent:
            return
        entries = [
            {
                "family": key[0],
                "tier": key[1],
                "state": key[2],
                "element": key[3],
                "file": self._filename(key, crop),
            }
            for key, variants in self.samples.items()
            for crop in variants
        ]
        temporary = self.directory / f"{uuid.uuid4().hex}.tmp"
        temporary.write_text(json.dumps(entries, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.directory / "index.json")
        keep = {item["file"] for item in entries}
        for path in self.directory.glob("*.png"):
            if path.name not in keep:
                path.unlink(missing_ok=True)

    def match(
        self,
        image: np.ndarray,
        point: Point,
        state: Literal["available", "checked"],
        element: str,
    ) -> tuple[str, int] | None:
        region = image[point.y - 42 : point.y + 55, point.x - 42 : point.x + 42]
        if region.shape[:2] != (97, 84):
            return None
        ranked: dict[tuple[str, int], float] = {}
        for (family, tier, sample_state, sample_element), variants in self.samples.items():
            if sample_state != state or sample_element != element:
                continue
            for sample in variants:
                scores = cv2.matchTemplate(region, sample, cv2.TM_CCOEFF_NORMED)
                scores = np.nan_to_num(scores, nan=-1.0, posinf=-1.0, neginf=-1.0)
                _, score, _, location = cv2.minMaxLoc(scores)
                aligned = region[location[1] : location[1] + 83, location[0] : location[0] + 70]
                if (
                    float(np.mean(cv2.absdiff(aligned, sample))) >= 12
                    or float(np.mean(cv2.absdiff(aligned[70:], sample[70:]))) >= 5
                ):
                    continue
                ranked[family, tier] = max(score, ranked.get((family, tier), -1.0))
        if not ranked:
            measure("cache", result="miss", element=element)
            return None
        ordered = sorted(
            ((score, family, tier) for (family, tier), score in ranked.items()), reverse=True
        )
        best = ordered[0]
        second = ordered[1][0] if len(ordered) > 1 else 0.0
        hit = best[0] >= 0.82 and best[0] - second >= 0.08
        measure(
            "cache",
            result="hit" if hit else "ambiguous",
            score=round(best[0], 4),
            gap=round(best[0] - second, 4),
            element=element,
        )
        return (best[1], best[2]) if hit else None
