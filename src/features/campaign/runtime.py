"""Preloaded campaign assets reused across detection and recall passes."""

from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from gametool.features.campaign.deployment.recall import (
    CampaignBoardDetector,
    CampaignDeploymentCountReader,
    CampaignSlot,
    recall_slot_reason,
)
from gametool.features.campaign.formations import (
    BundledFormationProvider,
    CampaignFormationResolver,
    FormationLookup,
    resolve_campaign_positions,
)
from gametool.features.campaign.pinball_vision import PinballDetector
from gametool.features.campaign.vision import (
    CampaignAutoBattleDetector,
    CampaignBossEntryDetector,
    CampaignContinueDetector,
    CampaignHomeDetector,
    CampaignRetryDetector,
    CampaignStageReader,
    CampaignUnlockDetector,
    GameHomeBattleDetector,
)
from gametool.tatari_assets import TatariCatalog
from gametool.vision.templates import TemplateMatcher

CAMPAIGN_DIAGNOSIS_DATE_FORMAT = "%Y%m%d_%H%M%S"


def _explain_campaign_template(matcher: TemplateMatcher, image: np.ndarray) -> dict[str, Any]:
    best = matcher.best(image)
    rect = best.rect if best is not None else None
    return {
        "score": round(best.score, 4) if best is not None else None,
        "threshold": matcher.threshold,
        "reason": "matched"
        if best is not None and best.score >= matcher.threshold
        else "below_threshold"
        if best is not None
        else "no_match",
        "rect": [rect.x, rect.y, rect.w, rect.h] if rect is not None else None,
    }


class CampaignRuntime:
    def __init__(self, asset_root: Path):
        self.asset_root = asset_root
        self.catalog = TatariCatalog(asset_root)
        self.bundled = BundledFormationProvider(asset_root, self.catalog)
        self.bundled.preload()
        self.resolver = CampaignFormationResolver(self.bundled)
        self.retry_button = CampaignRetryDetector(asset_root / "campaign/retry_button.png")
        self.home = CampaignHomeDetector(
            asset_root / "campaign/home_reference.png", self.retry_button.report_visible
        )
        self.game_home_battle = GameHomeBattleDetector(
            asset_root / "campaign/game_home_swords.png"
        )
        self.auto_battle = CampaignAutoBattleDetector(
            asset_root / "campaign/auto_battle_x4.png"
        )
        self.pinball = PinballDetector(asset_root)
        self.boss = CampaignBossEntryDetector(asset_root / "campaign/boss_button.png")
        self.continue_button = CampaignContinueDetector(asset_root / "campaign/continue_button.png")
        self.unlock = CampaignUnlockDetector(asset_root / "campaign")
        self.stage = CampaignStageReader(asset_root)
        self.board = CampaignBoardDetector(asset_root, self.catalog)
        self.count = CampaignDeploymentCountReader(asset_root)

    def formation(self, stage_code: str, variant: int = 0) -> FormationLookup:
        return resolve_campaign_positions(stage_code, self.asset_root, self.resolver, variant)

    def diagnose(
        self,
        image: np.ndarray,
        slots: tuple[CampaignSlot, ...] | None = None,
        recommended: set[str] | None = None,
        handled_slots: set[tuple[int, int]] | None = None,
    ) -> dict[str, Any]:
        """Explain a campaign frame with the same preloaded templates used at runtime."""
        stage = self.stage.read(image)
        report: dict[str, Any] = {
            "frame_size": [image.shape[1], image.shape[0]],
            "home": {
                "found": self.home.detect(image) is not None,
                "anchors": [
                    _explain_campaign_template(matcher, image) for matcher in self.home.anchors
                ],
            },
            "stage": {
                "selected": f"{stage[0]}-{stage[1]}" if stage is not None else None,
                "samples": [
                    {"code": f"{code[0]}-{code[1]}", **_explain_campaign_template(matcher, image)}
                    for code, matcher in self.stage.samples
                ],
            },
            "count": {"value": self.count.read(image), "glyphs": self.count.diagnose(image)},
        }
        if slots is not None:
            report["board"] = [
                {
                    "row": slot.row,
                    "column": slot.column,
                    "badge_pixels": slot.badge_pixels,
                    "reason": recall_slot_reason(slot, recommended or set(), handled_slots),
                    "candidates": [
                        {"name": item.tatari.name, "score": round(item.score, 4)}
                        for item in slot.candidates
                    ],
                }
                for slot in slots
            ]
        return report

    def save_diagnosis(
        self,
        output: Path,
        image: np.ndarray,
        reason: str,
        slots: tuple[CampaignSlot, ...] | None = None,
        recommended: set[str] | None = None,
        handled_slots: set[tuple[int, int]] | None = None,
    ) -> Path:
        output.mkdir(parents=True, exist_ok=True)
        stem = f"diagnosis_{time.strftime(CAMPAIGN_DIAGNOSIS_DATE_FORMAT)}_{uuid.uuid4().hex[:8]}"
        frame_path = output / f"{stem}.png"
        if not cv2.imwrite(str(frame_path), image):
            raise OSError(f"Could not save campaign diagnosis frame: {frame_path}")
        report = {
            "reason": reason,
            "frame": str(frame_path.resolve()),
            **self.diagnose(image, slots, recommended, handled_slots),
        }
        path = output / f"{stem}.json"
        path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
        return path


class CampaignRuntimeCache:
    def __init__(self, asset_root: Path):
        self.asset_root = asset_root
        self._lock = threading.Lock()
        self._runtime: CampaignRuntime | None = None

    def get(self) -> CampaignRuntime:
        with self._lock:
            if self._runtime is None:
                self._runtime = CampaignRuntime(self.asset_root)
            return self._runtime
