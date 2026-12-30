# Campaign Formation Rotation Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans. Track steps below.

**Goal:** Rotate offline formations every three verified losses within a single run.

**Architecture:** Import both websites and existing local boards in a developer command. Store indexed board references and use a read-only mapping. Keep rotation isolated from the runtime cache.

**Tech Stack:** Python 3.11+, struct, mmap, pytest, Tk.

**Spec:** ../specs/2026-12-30-campaign-formation-rotation-design.md

## Global Constraints

Use RTK. Preserve staged work. No Git history or index operations. No online fallback or persisted losses. Keep current deployment behavior.

## Review Focus

- Overlapping stage ranges must retain alternatives.
- An invalid stage cannot address the next chapter.
- An unconfirmed retry cannot consume an attempt.
- A worker retry must retain rotation while a new run resets it.
- Missing cards must stop before worker retry without confusing drag failure with absence.

### Task 1: Offline data
- [x] In tests/test_campaign_catalog.py test `assert lookup.variants == 3` at 64-67, bounds, corrupted files and overlap. Run with `rtk uv run pytest -q tests/test_campaign_catalog.py` and expect failure.
- [x] In scripts/build_campaign.py and scripts/campaign_sources.py normalize two adapters plus the seed. Validate and write assets/campaign/formations.bin atomically. In src/features/campaign/formations.py and runtime.py implement `formation(stage_code: str, variant: int = 0) -> FormationLookup`. Move live parser tests to import tests. Verify full asset and repeat the targeted command.

### Task 2: Rotation
- [x] Test `assert battles == 9` for three variants, restart, stage changes, manual and unverified retries in tests/test_campaign_gui_session.py and tests/test_campaign_retry.py. Run both with `rtk uv run pytest -q` and observe old behavior.
- [x] Implement per-run CampaignLossTracker in src/features/campaign/retry.py and runner.py. Record confirmed losses for the exact battle and resolve the next option before publishing. Rerun both files.

### Task 3: User feedback
- [x] Test missing roster and technical failures separately in tests/test_campaign_gui_session.py. Expect one alert and no retries only for missing Tatari.
- [x] Change src/features/campaign/deployment/direct.py, runner.py, src/ui/tabs/campaign/tab.py and src/campaign_cli.py. Show index, total and errors. Verify GUI, CLI, deployment tests and document refresh.
- [x] Run rtk bun run test, rtk bun run lint and rtk bun run typecheck. Review diff and status.

## Verification record

- Task 1. Verified offline and live imports on 2026-12-30. The second download included 384 more TaTaTool entries. Final snapshot has 6,143 TaTaTool boards and 1,876 Critter boards before validation. Dropped 70 duplicate-family entries and one 16-unit entry. Merged 5,491 identical stage–layout pairs across websites. All 16,744 remaining variants round-trip on 6,080 stages, with byte-for-byte identical output after reversing inputs.
- Ruling: Preserve the existing default for captured stages by ordering on descending recommended level then layout, independent of provider. Equivalent layouts still count as one team. This ordering does not predict performance on a particular account.
- Task 2. Session tests verify a fresh start from a defeat screen despite old on-disk losses, manual stop after three, automatic stop after nine and preservation of the second team across a transient deployment failure.
- Task 3. The final readable scan triggers one missing-roster alert. Unreadable cards keep the technical failure path. Manual and automatic selection retain the original family and tier handling.

## Final review

- A fresh review identified stale manual confirmation, incomplete chapter downloads and the risk of treating a scan with only clipped cards as a missing roster. Regression tests failed before the fixes and passed afterward. Every manual prompt now requires its own confirmation. Import checks chapter coverage and per-stage variant counts before replacing files. A scan must identify a card before it can report missing units.
- The importer also cross-checks the source name, family and tier against the catalog. This prevents contradictory provider data from changing which Tatari is selected.
- The final binary contains 5,853 board representations for 5,527 unique family layouts and occupies 420,771 bytes. Median warm lookup including construction of one Python formation was about 2.8 microseconds for stage 64-67 on the development machine. Windows packaging and a real device were not exercised.
- Final verification passed with 935 Python tests, 13 packaging tests, lint and strict type checking.
