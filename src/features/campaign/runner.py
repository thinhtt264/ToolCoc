from __future__ import annotations

import sys
import threading
import time
import traceback
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import cv2
from gametool.core import InputController, Point
from gametool.desktop.adapters import AdbClient, AdbFrameSource, AdbInput
from gametool.desktop.session import (
    DesktopControl,
    DisplayConfigurationError,
    check_resolution,
    checked_framebuffer,
    data_root,
    discover_ldplayer,
    find_ldplayer_windows,
    publish_worker_event,
    resource_root,
    select_ldplayer_window,
    write_log_event,
)
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import (
    PostMessageInput,
    WgcSource,
    WindowOrAdbInput,
    locate_viewport,
)
from gametool.features.campaign.capture import CampaignCapture
from gametool.features.campaign.card_cache import CampaignCardCache, campaign_card_cache_root
from gametool.features.campaign.deployment.arrange import start_auto_battle
from gametool.features.campaign.deployment.direct import (
    DirectDeploymentError,
    MissingTatariError,
    deploy_formation_direct,
    formation_signature,
    should_rebuild_formation,
)
from gametool.features.campaign.frame_log import CampaignFrameLog
from gametool.features.campaign.metrics import CampaignMetrics, active_metrics, measure
from gametool.features.campaign.retry import CampaignLossTracker, retry_if_defeated
from gametool.features.campaign.runtime import CampaignRuntimeCache
from gametool.features.campaign.selection import CampaignFormationSelection
from gametool.features.campaign.transitions import TransitionHints, game_build


def run_campaign(
    control: DesktopControl,
    publish: Callable[[dict[str, Any]], None],
    *,
    cache: CampaignRuntimeCache | None = None,
    editor: CampaignFormationSelection | None = None,
    resume: threading.Event | None = None,
    device: tuple[Path, str, str] | None = None,
    output: Path | None = None,
    retry_after_error: bool = True,
    _metrics: CampaignMetrics | None = None,
    _tracker: CampaignLossTracker | None = None,
) -> None:
    output = output or data_root() / "campaign/output"
    metrics = _metrics or CampaignMetrics(output)
    token = active_metrics.set(metrics)
    runtime = None
    loss_tracker = _tracker
    last_frame = None
    frame_log: CampaignFrameLog | None = None

    def emit(event: dict[str, Any], exception: Exception | None = None) -> None:
        measure("action", name=event["event"])
        if event["event"].startswith("campaign_"):
            write_log_event(output, event, exception)
        publish_worker_event(publish, output, event, exception)

    try:
        adb_path, serial, title = device or discover_ldplayer()
        emit({"event": "device", "title": title, "serial": serial})
        adb = AdbClient(str(adb_path), serial)
        density = adb.display_density()
        fast_capture = sys.platform == "win32" and device is None
        source: AdbFrameSource | WgcSource
        controller: InputController
        fallback_source: AdbFrameSource | None = None
        fallback_input: AdbInput | None = None
        framebuffer_size = checked_framebuffer(adb, density) if fast_capture else None
        if fast_capture:
            window = select_ldplayer_window(find_ldplayer_windows())
            viewport = locate_viewport(root_hwnd=window.hwnd)
            window_input = PostMessageInput(viewport, delay_s=0.01)
            fallback_source = AdbFrameSource(adb)
            fallback_input = AdbInput(adb, fallback_source)
            source = WgcSource(viewport, locator=PinnedViewport(viewport), fallback=fallback_source)
            controller = WindowOrAdbInput(source, window_input, fallback_input)
        else:
            source = AdbFrameSource(adb)
            controller = AdbInput(adb, source)
        if cache is None:
            cache = CampaignRuntimeCache(resource_root() / "assets")
        runtime = cache.get()
        build = game_build(adb)
        hints = TransitionHints(adb)
        capture = CampaignCapture(source)
        if hasattr(runtime, "board") and hasattr(runtime.board, "portraits"):
            runtime.board.portraits.build = build
        cache_root = campaign_card_cache_root(output)
        if build:
            card_cache = CampaignCardCache(cache_root, serial, resource_root() / "assets", build)
        else:
            card_cache = CampaignCardCache(cache_root, serial, resource_root() / "assets")
            if hasattr(card_cache, "persistent"):
                card_cache.persistent = False
                card_cache.samples.clear()
        measure("session", mode="auto", build=build)
        detector = runtime.home
        stage_reader = runtime.stage
        if loss_tracker is None or loss_tracker.serial != serial:
            loss_tracker = CampaignLossTracker(serial)
        source.start()
        try:
            capture_deadline = time.monotonic() + 10
            transition_deadline: float | None = None
            battle_started_at: float | None = None
            last_battle_evidence_at: float | None = None
            stage_read_deadline: float | None = None
            next_wait_notice = 0.0
            boss_clicked_at: float | None = None
            boss_click_attempts = 0
            game_home_clicked = False
            continue_clicked_at: float | None = None
            continue_attempts = 0
            chapter_battle_clicked_at: float | None = None
            chapter_battle_attempts = 0
            unlock_clicked_at: float | None = None
            unlock_attempts = 0
            reward_dismissed = False
            battle_stage: str | None = None
            last_started_stage: str | None = None
            deployed_signature: tuple[tuple[int, int, str], ...] | None = None
            after_defeat = False
            boss_pending = False
            pending_losses: int | None = None
            while not control.stop_event.is_set():
                frame = capture.latest()
                if frame is None:
                    if time.monotonic() >= capture_deadline:
                        break
                    control.stop_event.wait(0.05)
                    continue
                capture_deadline = time.monotonic() + 10
                last_frame = frame
                # WGC reports the window dimensions, not the Android display.
                size = framebuffer_size or (source.raw_width, source.raw_height)
                profile = check_resolution(*size, density)
                now = time.monotonic()
                unlock = getattr(runtime, "unlock", None)
                reward_received = (
                    unlock.reward_received(frame.image) if unlock is not None else False
                )
                if reward_received:
                    if not reward_dismissed:
                        emit({"event": "campaign_unlock"})
                        controller.tap(Point(450, 690))
                        emit({"event": "campaign_reward_dismiss"})
                        reward_dismissed = True
                    control.stop_event.wait(0.1)
                    continue
                if reward_dismissed:
                    reward_dismissed = False
                    unlock_clicked_at = None
                    unlock_attempts = 0
                unlock_point = unlock.unlock_button(frame.image) if unlock is not None else None
                if unlock_clicked_at is not None and now - unlock_clicked_at >= 3:
                    settled_close = unlock.close_button(frame.image) if unlock is not None else None
                    if (
                        settled_close is not None
                        and runtime.retry_button.detect(frame.image) is None
                    ):
                        emit({"event": "campaign_unlock", "confirmation": "reward_map"})
                        unlock_clicked_at = None
                        unlock_attempts = 0
                        controller.tap(settled_close)
                        emit({"event": "campaign_reward_close"})
                        transition_deadline = now + 60
                        control.stop_event.wait(0.5)
                        continue
                if unlock_clicked_at is not None and now - unlock_clicked_at >= 10:
                    screenshot = output / "unlock_timeout.png"
                    output.mkdir(parents=True, exist_ok=True)
                    if not cv2.imwrite(str(screenshot), frame.image):
                        raise OSError(f"Could not save screenshot: {screenshot}")
                    diagnosis = runtime.save_diagnosis(output, frame.image, "unlock_timeout")
                    emit(
                        {
                            "event": "campaign_unlock_timeout",
                            "frame": str(screenshot),
                            "diagnosis": str(diagnosis),
                        }
                    )
                    return
                if unlock_point is not None and (
                    unlock_clicked_at is None
                    or (unlock_attempts < 3 and now - unlock_clicked_at >= 2)
                ):
                    controller.tap(unlock_point)
                    unlock_attempts += 1
                    unlock_clicked_at = now
                    emit({"event": "campaign_unlock_tap", "attempt": unlock_attempts})
                    transition_deadline = now + 60
                    control.stop_event.wait(0.1)
                    continue
                if unlock_clicked_at is not None:
                    control.stop_event.wait(0.1)
                    continue
                chapter_battle_point = (
                    unlock.battle_button(frame.image) if unlock is not None else None
                )
                if chapter_battle_point is None:
                    chapter_battle_clicked_at = None
                    chapter_battle_attempts = 0
                elif chapter_battle_attempts < 3 and (
                    chapter_battle_clicked_at is None or now - chapter_battle_clicked_at >= 2
                ):
                    use_adb = chapter_battle_attempts > 0 and fallback_input is not None
                    if use_adb:
                        assert fallback_source is not None
                        assert fallback_input is not None
                        started_fallback = not fallback_source.running
                        if started_fallback:
                            fallback_source.start()
                        try:
                            retry_image = CampaignCapture(fallback_source).latest()
                            if retry_image is None or unlock is None:
                                raise RuntimeError("ADB screenshot unavailable for campaign click")
                            confirmed_point = unlock.battle_button(retry_image.image)
                            if confirmed_point is None:
                                raise RuntimeError("Campaign button changed on ADB retry")
                            fallback_input.tap(confirmed_point)
                        finally:
                            if started_fallback:
                                fallback_source.stop()
                    else:
                        controller.tap(chapter_battle_point)
                    chapter_battle_attempts += 1
                    chapter_battle_clicked_at = now
                    emit(
                        {
                            "event": "campaign_chapter_battle_entry",
                            "attempt": chapter_battle_attempts,
                            "input": "adb" if use_adb else "window" if fast_capture else "adb",
                        }
                    )
                    transition_deadline = now + 60
                    control.stop_event.wait(0.5)
                    continue
                close_point = (
                    unlock.close_button(frame.image)
                    if unlock is not None and chapter_battle_point is None
                    else None
                )
                if close_point is not None and runtime.retry_button.detect(frame.image) is None:
                    controller.tap(close_point)
                    emit({"event": "campaign_reward_close"})
                    transition_deadline = now + 60
                    control.stop_event.wait(0.5)
                    continue
                if not detector.deployment_bar_visible(frame.image):
                    stage_read_deadline = None
                    now = time.monotonic()
                    observed_stage = stage_reader.read(frame.image)
                    auto_battle = getattr(runtime, "auto_battle", None)
                    auto_battle_visible = auto_battle is not None and auto_battle.detect(
                        frame.image
                    )
                    if auto_battle_visible and battle_started_at is None:
                        battle_started_at = now
                        transition_deadline = None
                    battle_visible = battle_started_at is not None and (
                        auto_battle_visible
                        or (
                            observed_stage is not None
                            and f"{observed_stage[0]}-{observed_stage[1]}" == battle_stage
                        )
                    )
                    if battle_visible:
                        last_battle_evidence_at = now
                    game_home_battle = getattr(runtime, "game_home_battle", None)
                    home_point = (
                        game_home_battle.detect(frame.image)
                        if game_home_battle is not None
                        and (
                            battle_started_at is None
                            or (
                                last_battle_evidence_at is not None
                                and now - last_battle_evidence_at >= 3
                            )
                        )
                        else None
                    )
                    if home_point is None:
                        game_home_clicked = False
                    elif not game_home_clicked:
                        controller.tap(home_point)
                        emit({"event": "campaign_game_home_entry"})
                        game_home_clicked = True
                        battle_started_at = None
                        transition_deadline = time.monotonic() + 60
                        control.stop_event.wait(0.5)
                        continue
                    if observed_stage is not None:
                        observed = f"{observed_stage[0]}-{observed_stage[1]}"
                        battle_stage = observed
                    retry = retry_if_defeated(
                        frame,
                        capture,
                        controller,
                        runtime.retry_button.detect,
                        detector.deployment_bar_visible,
                        stage_reader.read,
                    )
                    if retry is not None:
                        battle_started_at = None
                        if retry.reason != "retry":
                            screenshot = output / "retry_unverified.png"
                            output.mkdir(parents=True, exist_ok=True)
                            if not cv2.imwrite(str(screenshot), retry.frame.image):
                                raise OSError(f"Could not save screenshot: {screenshot}")
                            diagnosis = runtime.save_diagnosis(
                                output, retry.frame.image, retry.reason
                            )
                            emit(
                                {
                                    "event": "campaign_retry",
                                    "stage": None,
                                    "last_known_stage": battle_stage,
                                    "losses": loss_tracker.count(loss_tracker.last),
                                    "reason": retry.reason,
                                    "frame": str(screenshot),
                                    "diagnosis": str(diagnosis),
                                }
                            )
                            return
                        battle_stage = retry.stage
                        after_defeat = True
                        pending_losses = loss_tracker.defeated(retry.stage)
                        transition_deadline = time.monotonic() + 60
                        continue
                    continue_point = runtime.continue_button.detect(frame.image)
                    if continue_point is None:
                        if continue_clicked_at is not None:
                            emit(
                                {
                                    "event": "campaign_continue_confirmed",
                                    "attempts": continue_attempts,
                                }
                            )
                        continue_clicked_at = None
                        continue_attempts = 0
                    elif continue_attempts < 3 and (
                        continue_clicked_at is None or now - continue_clicked_at >= 2
                    ):
                        use_adb = continue_attempts > 0 and fallback_input is not None
                        if use_adb:
                            assert fallback_source is not None
                            assert fallback_input is not None
                            started_fallback = not fallback_source.running
                            if started_fallback:
                                fallback_source.start()
                            try:
                                retry_image = CampaignCapture(fallback_source).latest()
                                if retry_image is None:
                                    raise RuntimeError(
                                        "ADB screenshot unavailable for campaign click"
                                    )
                                confirmed_point = runtime.continue_button.detect(retry_image.image)
                                if confirmed_point is None:
                                    raise RuntimeError("Campaign button changed on ADB retry")
                                fallback_input.tap(confirmed_point)
                            finally:
                                if started_fallback:
                                    fallback_source.stop()
                        else:
                            controller.tap(continue_point)
                        battle_started_at = None
                        if continue_clicked_at is None:
                            transition_deadline = now + 60
                        continue_clicked_at = now
                        continue_attempts += 1
                        emit(
                            {
                                "event": "campaign_continue",
                                "attempt": continue_attempts,
                                "input": "adb" if use_adb else "window" if fast_capture else "adb",
                            }
                        )
                        control.stop_event.wait(0.5)
                        continue
                    boss_point = runtime.boss.detect(frame.image)
                    if boss_point is None:
                        boss_clicked_at = None
                        boss_click_attempts = 0
                    elif (
                        continue_point is None
                        and boss_click_attempts < 3
                        and (boss_clicked_at is None or now - boss_clicked_at >= 2)
                    ):
                        use_adb = boss_click_attempts > 0 and fallback_input is not None
                        if use_adb:
                            assert fallback_source is not None
                            assert fallback_input is not None
                            started_fallback = not fallback_source.running
                            if started_fallback:
                                fallback_source.start()
                            try:
                                retry_image = CampaignCapture(fallback_source).latest()
                                if retry_image is None:
                                    raise RuntimeError(
                                        "ADB screenshot unavailable for campaign click"
                                    )
                                confirmed_point = runtime.boss.detect(retry_image.image)
                                if confirmed_point is None:
                                    raise RuntimeError("Campaign button changed on ADB retry")
                                fallback_input.tap(confirmed_point)
                            finally:
                                if started_fallback:
                                    fallback_source.stop()
                        else:
                            controller.tap(boss_point)
                        battle_started_at = None
                        boss_pending = True
                        boss_click_attempts += 1
                        boss_clicked_at = now
                        emit(
                            {
                                "event": "campaign_boss_entry",
                                "attempt": boss_click_attempts,
                                "input": "adb" if use_adb else "window" if fast_capture else "adb",
                            }
                        )
                        transition_deadline = now + 60
                        control.stop_event.wait(0.5)
                        continue
                    now = time.monotonic()
                    if battle_started_at is not None and now - battle_started_at >= 600:
                        screenshot = output / "battle_timeout.png"
                        output.mkdir(parents=True, exist_ok=True)
                        if not cv2.imwrite(str(screenshot), frame.image):
                            raise OSError(f"Could not save screenshot: {screenshot}")
                        diagnosis = runtime.save_diagnosis(output, frame.image, "battle_timeout")
                        emit(
                            {
                                "event": "campaign_battle_timeout",
                                "frame": str(screenshot),
                                "diagnosis": str(diagnosis),
                            }
                        )
                        return
                    if (
                        battle_started_at is None
                        and transition_deadline is not None
                        and now >= transition_deadline
                    ):
                        screenshot = output / "deployment_timeout.png"
                        output.mkdir(parents=True, exist_ok=True)
                        if not cv2.imwrite(str(screenshot), frame.image):
                            raise OSError(f"Could not save screenshot: {screenshot}")
                        diagnosis = runtime.save_diagnosis(
                            output, frame.image, "deployment_timeout"
                        )
                        emit(
                            {
                                "event": "campaign_deployment_timeout",
                                "frame": str(screenshot),
                                "diagnosis": str(diagnosis),
                            }
                        )
                        return
                    if now >= next_wait_notice:
                        emit({"event": "campaign_waiting_for_bar"})
                        next_wait_notice = now + 10
                    waiting = time.monotonic()
                    hinted = transition_deadline is not None and hints.poll()
                    control.stop_event.wait(
                        max(0, (0.9 if hinted else 0.5) - (time.monotonic() - waiting))
                    )
                    continue
                if continue_clicked_at is not None:
                    emit(
                        {
                            "event": "campaign_continue_confirmed",
                            "attempts": continue_attempts,
                        }
                    )
                    continue_clicked_at = None
                    continue_attempts = 0
                transition_deadline = None
                battle_started_at = None
                last_battle_evidence_at = None
                boss_clicked_at = None
                boss_click_attempts = 0
                score = detector.detect(frame.image)
                if score is not None:
                    emit({"event": "campaign_home", "score": score})
                    stage_code = stage_reader.read(frame.image)
                    if stage_code is None:
                        if stage_read_deadline is None:
                            stage_read_deadline = time.monotonic() + 10
                        if time.monotonic() < stage_read_deadline:
                            control.stop_event.wait(0.5)
                            continue
                        screenshot = output / "unknown_stage.png"
                        output.mkdir(parents=True, exist_ok=True)
                        if not cv2.imwrite(str(screenshot), frame.image):
                            raise OSError(f"Could not save screenshot: {screenshot}")
                        diagnosis = runtime.save_diagnosis(output, frame.image, "stage_unknown")
                        emit(
                            {
                                "event": "campaign_stage_unknown",
                                "frame": str(screenshot),
                                "diagnosis": str(diagnosis),
                            }
                        )
                        return
                    stage_read_deadline = None
                    chapter, stage = stage_code
                    code = f"{chapter}-{stage}"
                    metrics.stage = code
                    metrics.turn += 1
                    loading = time.perf_counter()
                    if editor is None:
                        editor = CampaignFormationSelection()
                    if code != loss_tracker.stage:
                        pending_losses = None
                    loss_tracker.enter(code)
                    previous_variant = editor.variant_for(code)
                    variant = previous_variant
                    checked = 0
                    while True:
                        lookup = runtime.formation(code, variant) if variant else runtime.formation(code)
                        if editor.manual_enabled:
                            editor.load(code, lookup, variant)
                            active = editor.active_lookup()
                        else:
                            active = lookup
                        selected = formation_signature(active) if active.formation else None
                        if lookup.errors or loss_tracker.count(selected) < 3:
                            break
                        checked += 1
                        if editor.manual_enabled or checked >= lookup.variants:
                            emit({
                                "event": "campaign_retry", "stage": code, "losses": 3,
                                "reason": "loss_limit",
                                "variants": 1 if editor.manual_enabled else lookup.variants,
                            })
                            return
                        variant = (variant + 1) % lookup.variants
                    if not editor.manual_enabled:
                        editor.load(code, lookup, variant)
                    if pending_losses is not None:
                        reason = "retry"
                        if previous_variant != variant:
                            reason = "rotate"
                        elif loss_tracker.last != selected:
                            reason = "formation_changed"
                        emit({
                            "event": "campaign_retry", "stage": code, "losses": pending_losses,
                            "reason": reason, "variant": variant + 1, "variants": lookup.variants,
                        })
                        pending_losses = None
                    measure("formation", loading, found=lookup.formation is not None)
                    formation = lookup.formation
                    if formation is None and (
                        editor.manual_enabled
                        or lookup.errors
                        or (last_started_stage == code and not after_defeat)
                        or runtime.count.read(frame.image) != 15
                    ):
                        diagnosis = runtime.save_diagnosis(output, frame.image, "formation_missing")
                        emit(
                            {
                                "event": "campaign_formation_missing",
                                "chapter": chapter,
                                "stage": stage,
                                "errors": lookup.errors,
                                "diagnosis": str(diagnosis),
                            }
                        )
                        return
                    if formation is not None:
                        emit(
                            {
                                "event": "campaign_formation",
                                "chapter": chapter,
                                "stage": stage,
                                "level": formation.level,
                                "variant": variant + 1,
                                "variants": lookup.variants,
                                "source_url": formation.source_url,
                                "provider": lookup.provider,
                                "errors": lookup.errors,
                                "board": [
                                    [f"{unit.name} T{unit.tier}" if unit else "" for unit in row]
                                    for row in formation.board
                                ],
                            }
                        )
                    if editor.manual_enabled:
                        if resume is None:
                            resume = threading.Event()
                        resume.clear()
                        emit({"event": "campaign_manual_ready", "stage": code})
                        while not control.stop_event.is_set():
                            if resume.wait(0.1):
                                break
                        if control.stop_event.is_set():
                            emit({"event": "stopped"})
                            return
                    if frame.timestamp:
                        # Manual editing can outlive the source frame.
                        latest = capture.latest()
                        if (
                            latest is None
                            or not detector.deployment_bar_visible(latest.image)
                            or stage_reader.read(latest.image) != stage_code
                        ):
                            measure("rescan", reason="stage_changed")
                            continue
                        frame = latest
                    lookup = editor.active_lookup()
                    variant = editor.variant_for(code)
                    signature = formation_signature(lookup) if formation is not None else None
                    if loss_tracker.count(signature) >= 3:
                        # Manual edits may select a previously exhausted team.
                        emit({
                            "event": "campaign_retry", "stage": code,
                            "losses": 3, "reason": "loss_limit",
                        })
                        return
                    if signature is None:
                        deployed_signature = None
                        emit({"event": "campaign_existing_lineup", "stage": code})
                    elif (
                        deployed_signature is not None
                        and len(deployed_signature) == 15
                        and len(signature) == 15
                        and editor.can_keep_winning(
                            last_started_stage,
                            chapter,
                            stage,
                            defeat=after_defeat,
                            boss=boss_pending,
                        )
                        and runtime.count.read(frame.image) == 15
                    ):
                        emit({"event": "campaign_keep_winning", "stage": code})
                        measure("keep_winning")
                    elif should_rebuild_formation(deployed_signature, signature):
                        emit(
                            {
                                "event": "campaign_deploy_progress",
                                "message": "Đang thu hồi và đặt đội hình trực tiếp",
                            }
                        )
                        frame_log = CampaignFrameLog()
                        frame_log.capture(frame.image, time.monotonic())
                        if isinstance(source, WgcSource):
                            source.frame_observer = partial(
                                frame_log.capture, normalize=source.normalizer.normalize
                            )
                        for backend in (source, fallback_source):
                            if backend is not None and hasattr(backend, "normalizer"):
                                backend.normalizer.retain_roster = True
                        deploying = time.perf_counter()
                        completed = False
                        try:
                            deployment = deploy_formation_direct(
                                frame,
                                lookup,
                                capture,
                                controller,
                                runtime.board,
                                runtime.count,
                                should_stop=control.stop_event.is_set,
                                on_progress=lambda message: emit(
                                    {"event": "campaign_deploy_progress", "message": message}
                                ),
                                card_cache=card_cache,
                                layout=profile.roster,
                            )
                            completed = True
                        except InterruptedError:
                            emit({"event": "stopped"})
                            return
                        finally:
                            measure("deployment", deploying, completed=completed)
                            for backend in (source, fallback_source):
                                if backend is not None and hasattr(backend, "normalizer"):
                                    backend.normalizer.retain_roster = False
                            if isinstance(source, WgcSource):
                                source.frame_observer = None
                        frame_log = None
                        frame = deployment.frame
                        last_frame = frame
                        deployed_signature = signature
                        screenshot = output / "deployment_after.png"
                        output.mkdir(parents=True, exist_ok=True)
                        if not cv2.imwrite(str(screenshot), frame.image):
                            raise OSError(f"Could not save screenshot: {screenshot}")
                        emit(
                            {
                                "event": "campaign_deploy",
                                "deployed": deployment.deployed,
                                "substitutions": [
                                    {"requested": requested, "used": used}
                                    for requested, used in getattr(deployment, "substitutions", ())
                                ],
                                "missing": (),
                                "reason": "complete",
                                "attempts": len(deployment.deployed),
                                "frame": str(screenshot),
                            }
                        )
                    elif after_defeat:
                        emit(
                            {
                                "event": "campaign_formation_reused",
                                "stage": code,
                            }
                        )
                    after_defeat = False
                    boss_pending = False
                    if control.stop_event.is_set():
                        emit({"event": "stopped"})
                        return
                    if frame.timestamp:
                        ready = capture.latest()
                        if (
                            ready is None
                            or not detector.deployment_bar_visible(ready.image)
                            or stage_reader.read(ready.image) != stage_code
                            or runtime.count.read(ready.image)
                            != (len(signature) if signature is not None else 15)
                        ):
                            raise RuntimeError("Campaign board changed before battle")
                    emit({"event": "campaign_battle_progress"})
                    battle_stage = code
                    starting = time.perf_counter()
                    battle = start_auto_battle(
                        capture,
                        controller,
                        runtime.home.deployment_bar_visible,
                    )
                    measure("battle_start", starting, started_battle=battle.started)
                    if battle.started:
                        loss_tracker.started(deployed_signature)
                    last_frame = battle.frame
                    battle_frame = output / "battle_after.png"
                    output.mkdir(parents=True, exist_ok=True)
                    if not cv2.imwrite(str(battle_frame), battle.frame.image):
                        raise OSError(f"Could not save screenshot: {battle_frame}")
                    emit(
                        {
                            "event": "campaign_battle",
                            "started": battle.started,
                            "frame": str(battle_frame),
                        }
                    )
                    if battle.started:
                        last_started_stage = code
                        battle_started_at = time.monotonic()
                        last_battle_evidence_at = battle_started_at
                        transition_deadline = None
                        continue
                    return
            if control.stop_event.is_set():
                emit({"event": "stopped"})
            else:
                if last_frame is None:
                    raise RuntimeError("LDPlayer did not provide a screenshot")
                screenshot = output / "unrecognized_home.png"
                output.mkdir(parents=True, exist_ok=True)
                if not cv2.imwrite(str(screenshot), last_frame.image):
                    raise OSError(f"Could not save screenshot: {screenshot}")
                diagnosis = runtime.save_diagnosis(output, last_frame.image, "home_unrecognized")
                emit(
                    {
                        "event": "campaign_unrecognized",
                        "frame": str(screenshot),
                        "diagnosis": str(diagnosis),
                    }
                )
        finally:
            if hasattr(runtime, "board") and hasattr(runtime.board, "portraits"):
                runtime.board.portraits.native = None
            source.stop()
    except DisplayConfigurationError as error:
        metrics.outcome = "preflight_error"
        publish(error.event())
    except Exception as error:  # noqa: BLE001 - surface worker failures in the GUI
        if isinstance(error, DirectDeploymentError):
            last_frame = error.frame
        saved_frame_log = None
        if frame_log is not None:
            if last_frame is not None:
                frame_log.capture(last_frame.image, time.monotonic(), force=True)
            try:
                saved_frame_log = frame_log.save(output)
            except OSError:
                pass
        diagnosis = None
        if runtime is not None and last_frame is not None:
            try:
                diagnosis = runtime.save_diagnosis(output, last_frame.image, str(error))
            except OSError:
                pass
        if isinstance(error, MissingTatariError):
            metrics.outcome = "error"
            team = "Đội tùy chỉnh" if editor and editor.manual_enabled else (
                f"Đội {variant + 1}/{lookup.variants}"
            )
            emit({
                "event": "campaign_missing_tatari",
                "stage": code,
                "reason": error.describe(code, team),
                "drag_diagnostics": error.diagnostics,
                **({"diagnosis": str(diagnosis)} if diagnosis else {}),
                **({"frame_log": str(saved_frame_log)} if saved_frame_log else {}),
            }, error)
        elif retry_after_error and not control.stop_event.is_set():
            emit(
                {
                    "event": "campaign_worker_retry",
                    "reason": str(error),
                    "traceback": traceback.format_exc(),
                    **({"diagnosis": str(diagnosis)} if diagnosis is not None else {}),
                    **({"frame_log": str(saved_frame_log)} if saved_frame_log is not None else {}),
                    **(
                        {"drag_diagnostics": error.diagnostics}
                        if isinstance(error, DirectDeploymentError)
                        else {}
                    ),
                },
                error,
            )
            measure("worker_retry")
            run_campaign(
                control,
                publish,
                cache=cache,
                editor=editor,
                resume=resume,
                device=device,
                output=output,
                retry_after_error=False,
                _metrics=metrics,
                _tracker=loss_tracker,
            )
        else:
            metrics.outcome = "error"
            emit(
                {
                    "event": "error",
                    "reason": str(error),
                    "traceback": traceback.format_exc(),
                    **({"diagnosis": str(diagnosis)} if diagnosis is not None else {}),
                    **({"frame_log": str(saved_frame_log)} if saved_frame_log is not None else {}),
                    **(
                        {"drag_diagnostics": error.diagnostics}
                        if isinstance(error, DirectDeploymentError)
                        else {}
                    ),
                },
                error,
            )
    finally:
        active_metrics.reset(token)
        if _metrics is None:
            if control.stop_event.is_set():
                metrics.outcome = "stopped"
            saved = metrics.finish()
            publish({"event": "campaign_monitor", "saved": saved, "run": metrics.run})
            publish({"event": "worker_done"})
