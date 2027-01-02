from __future__ import annotations

import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from gametool.core import Frame, InputController, Point
from gametool.desktop.adapters import AdbClient, AdbDeviceOffline, AdbFrameSource, AdbInput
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
from gametool.desktop.ticket import REPORT_PRUNE_INTERVAL_S, SessionReport
from gametool.desktop.window_binding import PinnedViewport
from gametool.desktop.windows import (
    PostMessageInput,
    WgcSource,
    WindowOrAdbInput,
    locate_viewport,
)
from gametool.features.campaign.capture import (
    CampaignCapture,
    CampaignCaptureTimeout,
    CaptureObservation,
)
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
from gametool.features.campaign.pinball import PinballSession
from gametool.features.campaign.retry import (
    CampaignLossTracker,
    CampaignRetry,
    CampaignRetryTimeout,
)
from gametool.features.campaign.runtime import CampaignRuntimeCache
from gametool.features.campaign.selection import CampaignFormationSelection
from gametool.features.campaign.ticket import CampaignReport
from gametool.features.campaign.transitions import TransitionHints, TransitionTap, game_build


def run_campaign(
    control: DesktopControl,
    publish: Callable[[dict[str, Any]], None],
    *,
    cache: CampaignRuntimeCache | None = None,
    editor: CampaignFormationSelection | None = None,
    return_to_pinball: bool = False,
    device: tuple[Path, str, str] | None = None,
    output: Path | None = None,
    retry_after_error: bool = True,
    report: SessionReport | None = None,
    _metrics: CampaignMetrics | None = None,
    _tracker: CampaignLossTracker | None = None,
    _pinball: PinballSession | None = None,
) -> None:
    if report is None:
        report = CampaignReport(output or data_root() / "campaign/output")
        report.begin()
    output = report.workdir
    persist = output == report.output
    metrics = _metrics or CampaignMetrics(output)
    if _metrics is None:
        metrics.run = report.run
        metrics.report = report
        report.prune()
    next_prune = time.monotonic() + REPORT_PRUNE_INTERVAL_S
    token = active_metrics.set(metrics)
    runtime = None
    loss_tracker = _tracker
    pinball = _pinball
    hints: TransitionHints | None = None
    last_frame = None
    frame_log: CampaignFrameLog | None = None

    def emit(event: dict[str, Any], exception: Exception | None = None) -> None:
        nonlocal next_prune
        name = event["event"]
        measure("action", name=name)
        if pinball and hints and (exception is not None or name.endswith("_timeout")):
            hints.poll(force=True)
            event = {**event, "logcat": hints.popup_diagnostics()}
        report.record({"stage": metrics.stage, "turn": metrics.turn, **event}, exception)
        if name.startswith("campaign_"):
            write_log_event(output, event, exception, persist=persist)
        publish_worker_event(publish, output, event, exception, persist=persist)
        if event.get("diagnosis") or time.monotonic() >= next_prune:
            report.prune()
            next_prune = time.monotonic() + REPORT_PRUNE_INTERVAL_S

    try:
        adb_path, serial, title = device or discover_ldplayer()
        adb = AdbClient(str(adb_path), serial)
        density = adb.display_density()
        fast_capture = sys.platform == "win32" and device is None
        emit({
            "event": "device", "title": title, "serial": serial, "density": density,
            "capture_backend": "wgc" if fast_capture else "adb",
            "return_to_pinball": return_to_pinball,
        })
        source: AdbFrameSource | WgcSource
        controller: InputController
        fallback_source: AdbFrameSource | None = None
        fallback_input: AdbInput | None = None
        rebind_window: Callable[[], None] | None = None
        framebuffer_size = checked_framebuffer(adb, density) if fast_capture else None
        if fast_capture:
            window = select_ldplayer_window(find_ldplayer_windows())
            viewport = locate_viewport(root_hwnd=window.hwnd)
            window_input = PostMessageInput(viewport, delay_s=0.01)
            fallback_source = AdbFrameSource(adb)
            fallback_input = AdbInput(adb, fallback_source)
            window_source = WgcSource(
                viewport, locator=PinnedViewport(viewport), fallback=fallback_source
            )
            source = window_source
            controller = WindowOrAdbInput(window_source, window_input, fallback_input)

            def refresh_window() -> None:
                try:
                    current = locate_viewport(root_hwnd=window.hwnd)
                except ValueError:
                    measure("capture_window", rebound=False)
                    return
                window_source.viewport = window_input.viewport = current
                window_source.locator = PinnedViewport(current)
                window_source.raw_width, window_source.raw_height = current.w, current.h
                measure("capture_window", rebound=True)

            rebind_window = refresh_window
        else:
            source = AdbFrameSource(adb)
            controller = AdbInput(adb, source)
        if cache is None:
            cache = CampaignRuntimeCache(resource_root() / "assets")
        runtime = cache.get()
        build = game_build(adb)
        hints = TransitionHints(adb)
        capture = CampaignCapture(source, report=report)
        if hasattr(runtime, "board") and hasattr(runtime.board, "portraits"):
            runtime.board.portraits.build = build
        cache_root = campaign_card_cache_root(report.output)
        if build:
            card_cache = CampaignCardCache(cache_root, serial, resource_root() / "assets", build)
        else:
            card_cache = CampaignCardCache(cache_root, serial, resource_root() / "assets")
            if hasattr(card_cache, "persistent"):
                card_cache.persistent = False
                card_cache.samples.clear()
        measure("session", mode="pinball" if return_to_pinball else "auto", build=build)
        report.record({
            "event": "campaign_session", "mode": "pinball" if return_to_pinball else "auto",
            "game_build": build,
        })
        detector = runtime.home
        stage_reader = runtime.stage
        if loss_tracker is None or loss_tracker.serial != serial:
            if loss_tracker is not None and editor is not None:
                editor.reset()
            loss_tracker = CampaignLossTracker(serial)
            pinball = PinballSession(loss_tracker) if return_to_pinball else None
        if pinball:
            pinball.last_index = -1  # Frame indices restart with the capture source.
        retry = CampaignRetry()
        source.start()
        try:
            last_observed_at = time.monotonic()
            next_capture_restart = last_observed_at + 5
            capture_restarts = 0
            slow_tv = None
            pending_observation: CaptureObservation | None = None
            transition_deadline: float | None = None
            battle_started_at: float | None = None
            last_battle_evidence_at: float | None = None
            stage_read_deadline: float | None = None
            next_wait_notice = 0.0
            boss_tap = TransitionTap()
            game_home_clicked = False
            continue_tap = TransitionTap()
            chapter_battle_tap = TransitionTap()
            unlock_clicked_at: float | None = None
            unlock_attempts = 0
            reward_dismissed = False
            battle_stage: str | None = None
            last_started_stage: str | None = None
            deployed_signature: tuple[tuple[int, int, str], ...] | None = None
            after_defeat = False

            def tap_transition(
                state: TransitionTap,
                event: str,
                frame: Frame,
                point: Point,
                detect: Callable[[np.ndarray], Point | None],
            ) -> bool:
                nonlocal pending_observation, transition_deadline
                now = time.monotonic()
                if not state.ready(now) or (
                    transition_deadline is not None and now >= transition_deadline
                ):
                    return False
                state.checked_at = now
                if state.attempts and fallback_source is not None and fallback_input is not None:
                    started_fallback = not fallback_source.running
                    try:
                        if started_fallback:
                            fallback_source.start()
                    except (AdbDeviceOffline, subprocess.TimeoutExpired) as error:
                        measure("transition_recheck", action=event, error=type(error).__name__)
                        return True
                    try:
                        observed = CampaignCapture(fallback_source).observe()
                        if observed is None or observed.frame.timestamp <= frame.timestamp:
                            return True
                        capture.last_timestamp = observed.frame.timestamp
                        confirmed = detect(observed.frame.image) if observed.input_ready else None
                        if confirmed is None:
                            pending_observation = observed
                            measure(
                                "transition_recheck", action=event, input_ready=observed.input_ready
                            )
                            return True
                        fallback_input.tap(confirmed)
                    finally:
                        if started_fallback:
                            fallback_source.stop()
                    backend = "adb"
                else:
                    controller.tap(point)
                    backend = getattr(source, "last_input_backend", "adb")
                state.checked_at = time.monotonic()
                state.attempts += 1
                if transition_deadline is None:
                    transition_deadline = now + 60
                emit({"event": event, "attempt": state.attempts, "input": backend})
                return True

            while not control.stop_event.is_set():
                observation = pending_observation or capture.observe()
                pending_observation = None
                now = time.monotonic()
                if observation is not None:
                    last_frame = observation.frame
                    last_observed_at = now
                if observation is None or not observation.input_ready:
                    if observation is not None and pinball is not None:
                        tv = runtime.pinball.television(observation.frame.image)
                        screen = tv[0] if tv is not None else None
                        if screen != slow_tv:
                            measure("capture_observation", pinball_tv=screen)
                            slow_tv = screen
                    if now >= next_capture_restart and capture_restarts < 2:
                        capture.restart(rebind_window)
                        capture_restarts += 1
                        next_capture_restart = time.monotonic() + 3
                        continue
                    if now - last_observed_at >= 10:
                        raise CampaignCaptureTimeout("Không nhận được khung hình mới từ LDPlayer")
                    control.stop_event.wait(0.05)
                    continue
                capture_restarts = 0
                next_capture_restart = now + 5
                slow_tv = None
                frame = observation.frame
                # WGC reports the window dimensions, not the Android display.
                size = framebuffer_size or (source.raw_width, source.raw_height)
                profile = check_resolution(*size, density)
                now = time.monotonic()
                if pinball and pinball.step(frame, now, runtime, hints, controller, emit):
                    if pinball.last_tv is not None:
                        battle_started_at = None
                        transition_deadline = None
                    control.stop_event.wait(0.5)
                    continue
                if not pinball:
                    retry_pending, destination = retry.step(frame, now, runtime, controller)
                    if retry_pending:
                        battle_started_at = None
                        control.stop_event.wait(0.5)
                        continue
                    if destination is not None:
                        battle_stage = destination
                        after_defeat = True
                        loss_tracker.defeated(destination)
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
                if unlock is not None and chapter_battle_point is not None and tap_transition(
                    chapter_battle_tap, "campaign_chapter_battle_entry", frame,
                    chapter_battle_point, unlock.battle_button,
                ):
                    if pending_observation is None:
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
                if not detector.deployment_ready(frame.image):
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
                        and not (pinball and pinball.protect_home)
                        and (
                            battle_started_at is None
                            or (
                                last_battle_evidence_at is not None
                                and now - last_battle_evidence_at >= 3
                            )
                        )
                        else None
                    )
                    if pinball:
                        home_point = pinball.confirm_home(home_point, now)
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
                    continue_point = runtime.continue_button.detect(frame.image)
                    if continue_point is not None and tap_transition(
                        continue_tap, "campaign_continue", frame,
                        continue_point, runtime.continue_button.detect,
                    ):
                        battle_started_at = None
                        if pending_observation is None:
                            control.stop_event.wait(0.5)
                        continue
                    boss_point = runtime.boss.detect(frame.image)
                    if continue_point is None and boss_point is not None and tap_transition(
                        boss_tap, "campaign_boss_entry", frame, boss_point, runtime.boss.detect,
                    ):
                        battle_started_at = None
                        if pending_observation is None:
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
                        emit({
                            "event": "campaign_waiting_for_bar",
                            "auto_battle_visible": auto_battle_visible,
                            "battle_visible": battle_visible,
                            "observed_stage": (
                                f"{observed_stage[0]}-{observed_stage[1]}" if observed_stage else None
                            ),
                            "battle_elapsed_s": (
                                round(now - battle_started_at, 2) if battle_started_at is not None
                                else None
                            ),
                            "capture_backend": capture.last_backend,
                            "frame_index": frame.index,
                        })
                        next_wait_notice = now + 10
                    waiting = time.monotonic()
                    hinted = transition_deadline is not None and hints.poll()
                    control.stop_event.wait(
                        max(0, (0.9 if hinted else 0.5) - (time.monotonic() - waiting))
                    )
                    continue
                transition_deadline = None
                battle_started_at = None
                last_battle_evidence_at = None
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
                    if continue_tap.attempts:
                        emit({
                            "event": "campaign_continue_confirmed", "attempts": continue_tap.attempts,
                        })
                    continue_tap = TransitionTap()
                    boss_tap = TransitionTap()
                    chapter_battle_tap = TransitionTap()
                    chapter, stage = stage_code
                    code = f"{chapter}-{stage}"
                    metrics.stage = code
                    metrics.turn += 1
                    loading = time.perf_counter()
                    if editor is None:
                        editor = CampaignFormationSelection()
                    if pinball:
                        after_defeat = pinball.tracker.awaiting_retry or after_defeat
                        pinball.deployment(code, runtime)
                    loss_tracker.enter(code)
                    pending_losses = loss_tracker.pending_losses
                    after_defeat = after_defeat or pending_losses is not None
                    previous_variant = editor.variant_for(code)
                    editor.begin_turn(code, runtime, rotate_after=loss_tracker.rotate_after)
                    loss_tracker.rotate_after = None
                    variant = editor.variant_for(code)
                    lookup = editor.active_lookup()
                    checked = 0
                    while True:
                        selected = formation_signature(lookup) if lookup.formation else None
                        if lookup.errors and lookup.formation is None:
                            break
                        if loss_tracker.count(selected) < 3:
                            break
                        checked += 1
                        if checked >= lookup.variants:
                            emit({
                                "event": "campaign_retry", "stage": code, "losses": 3,
                                "reason": "loss_limit",
                                "variants": lookup.variants,
                            })
                            return
                        variant = (variant + 1) % lookup.variants
                        lookup = runtime.formation(code, variant) if variant else runtime.formation(code)
                    if checked:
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
                        loss_tracker.pending_losses = None
                    measure("formation", loading, found=lookup.formation is not None)
                    formation = lookup.formation
                    if formation is None and (
                        lookup.errors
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
                    if frame.timestamp:
                        # A stage can change while resolving the recommended team.
                        latest = capture.latest()
                        if (
                            latest is None
                            or not detector.deployment_ready(latest.image)
                            or stage_reader.read(latest.image) != stage_code
                        ):
                            measure("rescan", reason="stage_changed")
                            continue
                        frame = latest
                    signature = selected
                    if signature is None:
                        deployed_signature = None
                        emit({"event": "campaign_existing_lineup", "stage": code})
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
                    if control.stop_event.is_set():
                        emit({"event": "stopped"})
                        return
                    observed_count = None
                    if frame.timestamp:
                        ready = capture.latest()
                        if ready is None:
                            measure("rescan", reason="capture_unavailable_before_battle")
                            continue
                        ready_bar = detector.deployment_ready(ready.image)
                        ready_stage = stage_reader.read(ready.image) if ready_bar else None
                        if ready_stage == stage_code:
                            observed_count = runtime.count.read(ready.image)
                        if observed_count != (len(signature) if signature is not None else 15):
                            report.record({
                                "event": "campaign_board_changed", "stage": code,
                                "deployment_ready": ready_bar, "observed_stage": ready_stage,
                                "expected_count": len(signature) if signature is not None else 15,
                                "observed_count": observed_count, "frame_index": ready.index,
                            })
                            raise RuntimeError("Campaign board changed before battle")
                    emit({
                        "event": "campaign_battle_progress",
                        "expected_count": len(signature) if signature is not None else 15,
                        "observed_count": observed_count,
                    })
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
                        if pinball:
                            pinball.protect_home = True
                    last_frame = battle.frame
                    battle_frame = output / "battle_after.png"
                    output.mkdir(parents=True, exist_ok=True)
                    if not cv2.imwrite(str(battle_frame), battle.frame.image):
                        raise OSError(f"Could not save screenshot: {battle_frame}")
                    emit(
                        {
                            "event": "campaign_battle",
                            "started": battle.started,
                            "frame_index": battle.frame.index,
                            "elapsed_ms": round((time.perf_counter() - starting) * 1000),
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
        event = error.event()
        report.record(event, error)
        publish(event)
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
            team = f"Đội {variant + 1}/{lookup.variants}"
            emit({
                "event": "campaign_missing_tatari",
                "stage": code,
                "reason": error.describe(code, team),
                "drag_diagnostics": error.diagnostics,
                **({"diagnosis": str(diagnosis)} if diagnosis else {}),
                **({"frame_log": str(saved_frame_log)} if saved_frame_log else {}),
            }, error)
        elif isinstance(error, CampaignRetryTimeout):
            metrics.outcome = "error"
            retry_frame = None
            if last_frame is not None:
                screenshot = output / "retry_unverified.png"
                output.mkdir(parents=True, exist_ok=True)
                if cv2.imwrite(str(screenshot), last_frame.image):
                    retry_frame = str(screenshot)
            last_known_stage = loss_tracker.stage if loss_tracker is not None else None
            emit({
                "event": "campaign_retry",
                "stage": None,
                "last_known_stage": last_known_stage,
                "losses": loss_tracker.count(loss_tracker.last) if loss_tracker is not None else 0,
                "reason": "retry_unverified",
                "detail": str(error),
                **({"frame": retry_frame} if retry_frame is not None else {}),
                **({"diagnosis": str(diagnosis)} if diagnosis is not None else {}),
            }, error)
        elif (
            retry_after_error
            and not isinstance(error, CampaignCaptureTimeout)
            and not control.stop_event.is_set()
        ):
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
                return_to_pinball=return_to_pinball,
                _pinball=pinball,
                device=device,
                output=output,
                retry_after_error=False,
                report=report,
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
            report.finish()
            report.prune()
            publish({"event": "campaign_monitor", "saved": saved, "run": metrics.run})
            publish({"event": "worker_done"})
