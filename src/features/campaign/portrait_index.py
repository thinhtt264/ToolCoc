"""CPU portrait retrieval. Only independent game/catalog imagery enters the index."""

from __future__ import annotations

import time
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from gametool.core import Point
from gametool.features.campaign.metrics import measure
from gametool.tatari_assets import TatariReference


class ElementIndex:
    def __init__(self) -> None:
        self.matcher = cv2.FlannBasedMatcher({"algorithm": 1, "trees": 5}, {"checks": 80})
        self.entries: list[tuple[TatariReference, np.ndarray]] = []

    def add(self, ref: TatariReference, points: np.ndarray, descriptors: np.ndarray) -> None:
        self.matcher.add([descriptors])
        self.entries.append((ref, points))

    def resolve(
        self, points: np.ndarray, descriptors: np.ndarray, area: int, origin: str
    ) -> TatariReference | None:
        votes: dict[int, list[cv2.DMatch]] = defaultdict(list)
        for neighbors in self.matcher.knnMatch(descriptors, k=6):
            if len(neighbors) < 2:
                continue
            leader = self.entries[neighbors[0].imgIdx][0]
            rival = next(
                (m for m in neighbors if self.entries[m.imgIdx][0] != leader), neighbors[-1]
            )
            seen: set[int] = set()
            for match in neighbors:
                if match.distance >= 0.77 * rival.distance:
                    break
                if match.imgIdx not in seen:
                    votes[match.imgIdx].append(match)
                    seen.add(match.imgIdx)

        scores: dict[TatariReference, tuple[int, float]] = {}
        for index, matches in votes.items():
            if len(matches) < 4:
                continue
            ref, coords = self.entries[index]
            observed = points[[m.queryIdx for m in matches]]
            reference = coords[[m.trainIdx for m in matches]]
            transform, mask = cv2.estimateAffinePartial2D(
                observed, reference, method=cv2.RANSAC, ransacReprojThreshold=3
            )
            if transform is None:
                continue
            scale = float(np.linalg.norm(transform[0, :2]))
            if not 0.6 <= scale <= 9 or transform[0, 0] < 0.85 * scale:
                continue
            inliers = np.unique(observed[mask.ravel() != 0], axis=0)
            if len(inliers) < 4:
                continue
            coverage = cv2.contourArea(cv2.convexHull(inliers)) / area
            scores[ref] = max(scores.get(ref, (0, 0.0)), (len(inliers), coverage))
        ranked = sorted(scores, key=scores.__getitem__, reverse=True)
        best, spread = scores[ranked[0]] if ranked else (0, 0.0)
        second = scores[ranked[1]][0] if len(ranked) > 1 else 0
        accepted = best >= 10 and spread >= 0.06 and best >= 2 * second
        measure(
            "geometry",
            origin=origin,
            inliers=best,
            coverage=round(spread, 4),
            second=second,
            accepted=accepted,
        )
        return ranked[0] if accepted else None


class PortraitIndex:
    def __init__(self, assets: Path, entries: tuple[TatariReference, ...]):
        self.assets = assets
        self.entries = entries
        self.sift = cv2.SIFT.create(nfeatures=240, contrastThreshold=0.02)
        self.indices: dict[tuple[str, str], ElementIndex | None] = {}
        self.build: str | None = None
        self.native: tuple[np.ndarray, np.ndarray] | None = None

    def _index(self, element: str, origin: str) -> ElementIndex | None:
        key = (element, origin)
        if key in self.indices:
            return self.indices[key]
        started = time.perf_counter()
        index = ElementIndex()
        for ref in self.entries:
            if ref.element != element:
                continue
            if origin == "catalog":
                images = [ref.image_path]
            else:
                # Optional trusted exports, restricted to this exact Android build.
                directory = self.assets / "campaign/apk" / origin / ref.image_path.stem
                images = sorted(directory.glob("*.png"))[:4]
            for path in images:
                image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
                if image is None or image.ndim != 3:
                    continue
                # Composite transparent borders against a midtone close to card backgrounds.
                image = cv2.resize(image, (128, 128), interpolation=cv2.INTER_AREA)
                gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
                mask = image[:, :, 3] if image.shape[2] == 4 else None
                if mask is not None:
                    alpha = mask.astype(np.float32) / 255
                    gray = np.asarray(gray * alpha + 160 * (1 - alpha), dtype=np.uint8)
                keys, descriptors = self.sift.detectAndCompute(gray, mask)
                if descriptors is not None and len(descriptors) >= 10:
                    index.add(ref, np.asarray([p.pt for p in keys], dtype=np.float32), descriptors)
        if index.entries:
            index.matcher.train()
        self.indices[key] = index if index.entries else None
        measure("index", started, element=element, origin=origin, size=len(index.entries))
        return self.indices[key]

    def crop(self, image: np.ndarray, point: Point) -> np.ndarray:
        x, y = point.x, point.y
        if self.native is not None and self.native[0] is image and 596 <= y <= 770:
            strip = self.native[1]
            sx, sy = strip.shape[1] / 540, strip.shape[0] / 250
            return strip[
                round((y - 46 - 550) * sy) : round((y + 13 - 550) * sy),
                round((x - 38) * sx) : round((x + 37) * sx),
            ]
        return image[y - 46 : y + 13, x - 38 : x + 37]

    def identify(self, image: np.ndarray, point: Point, element: str) -> TatariReference | None:
        started = time.perf_counter()
        x, y = point.x, point.y
        result = self.match(image[y - 46 : y + 13, x - 38 : x + 37], element)
        native = False
        if result is None and self.native is not None and self.native[0] is image:
            native = True
            result = self.match(self.crop(image, point), element)
        expanded = False
        if result is None:
            # Include the lower face above the stars and bring small portraits
            # closer to the catalog scale. Require the same geometric evidence.
            portrait = image[y - 36 : y + 30, x - 38 : x + 37]
            if portrait.shape[:2] == (66, 75) and np.ptp(portrait):
                expanded = True
                result = self.match(
                    cv2.resize(portrait, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC),
                    element,
                )
        measure("indexed", started, native=native, expanded=expanded, accepted=result is not None)
        return result

    def match(self, crop: np.ndarray, element: str) -> TatariReference | None:
        if not crop.size:
            return None
        try:
            gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
            keypoints, descriptors = self.sift.detectAndCompute(gray, None)
            if descriptors is None or len(descriptors) < 10:
                return None
            points = np.asarray([p.pt for p in keypoints], dtype=np.float32)
            origins = ["catalog"]
            if self.build and self.build.isdecimal():
                origins.append(self.build)
            for origin in origins:
                index = self._index(element, origin)
                if index is not None:
                    result = index.resolve(points, descriptors, gray.size, origin)
                    if result is not None:
                        return result
        except cv2.error:
            measure("index_error", element=element)
        return None
