import json
import os
import subprocess
import time
from queue import Queue
from types import SimpleNamespace
from zipfile import ZipFile

import cv2
import numpy as np
import pytest
from gametool.core import Frame
from gametool.desktop import discord_draft
from gametool.desktop.capture_diagnostics import CaptureTrace
from gametool.desktop.ticket import SessionReport
from gametool.features.campaign.ticket import REPORT_RETENTION_S, CampaignReport
from gametool.ui import tickets


@pytest.mark.parametrize("module", ["Phiêu Lưu Cổ Vật", "Câu Cá", "Chiến dịch", "Săn vàng", "Treasure Hunt"])
def test_new_session_replaces_only_generated_logs_and_preserves_latest_after_restart(tmp_path, module):
    output = tmp_path / "output"
    old = SessionReport(output, module)
    old.begin(transient=True)
    old.workdir.mkdir()
    (old.workdir / "aborted.jsonl").write_text("interrupted")
    old.record({"event": "error", "reason": "old incident"})
    old.package()
    for name in ("events.jsonl", "errors.jsonl", "performance.1.jsonl", "battle_after.png"):
        (output / name).write_bytes(b"old")
    (output / "board_state.json").write_text("saved")
    (output / "user.png").write_bytes(b"image")
    (output / "traces" / "keep").mkdir(parents=True)
    (output / "tickets").mkdir()
    (output / "tickets" / "ToolCoc-Chien-dich-0123456789.zip").write_bytes(b"old")
    current = SessionReport(output, module)
    current.begin(transient=True)
    assert not old.workdir.exists()
    assert not list((output / "tickets").glob("*.zip"))
    assert not list(output.glob("*.jsonl"))
    assert not (output / "battle_after.png").exists()
    assert (output / "board_state.json").read_text() == "saved"
    assert (output / "user.png").read_bytes() == b"image"
    assert (output / "traces" / "keep").is_dir()
    current.workdir.mkdir()
    (current.workdir / "events.jsonl").write_text("staged")
    current.record({"event": "ready", "serial": "private", "settings": {"token": "private"}})
    current.observe(np.full((240, 150, 3), 50, np.uint8), "adb", frame_index=17)
    current.finish()
    assert not current.workdir.exists()
    restored = SessionReport(output, module)
    first, _ = restored.package()
    archive, _ = restored.package()
    assert first == archive and list(output.glob("*.zip")) == [archive]
    assert not (output / "ticket.json").exists()
    with ZipFile(archive) as zip_file:
        timeline = json.loads(zip_file.read("timeline.json"))
    assert timeline["run"] == current.run
    assert timeline["module"] == module
    assert timeline["incident"] is None
    assert timeline["images"][0]["frame_index"] == 17
    assert "private" not in str(timeline)
    assert "old incident" not in str(timeline)


def test_ticket_uses_selected_tab_even_when_another_module_is_running(tmp_path, monkeypatch):
    fishing = SessionReport(tmp_path / "fishing", "Câu Cá")
    fishing.begin()
    fishing.record({"event": "ready", "bait_stop_at": 10})
    campaign = CampaignReport(tmp_path / "campaign")
    campaign.begin()
    campaign.record({"event": "campaign_battle", "stage": "49-40"})
    drafts = []
    monkeypatch.setattr(tickets, "prepare_draft", lambda archive, body: drafts.append((archive, body)))
    monkeypatch.setattr(tickets, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    window = SimpleNamespace(
        notebook=SimpleNamespace(select=lambda: "tab2"),
        _log_modules={"tab2": "fishing"},
        _reports={"fishing": fishing, "campaign": campaign},
        ticket_button=SimpleNamespace(configure=lambda **kw: None),
        active_module="campaign", messages=Queue(),
    )
    tickets.prepare(window)
    assert window.messages.get_nowait()["event"] == "ticket_ready"
    (archive, body), = drafts
    assert "Câu Cá" in body
    with ZipFile(archive) as zip_file:
        timeline = json.loads(zip_file.read("timeline.json"))
    assert timeline["run"] == fishing.run
    assert timeline["events"][-1]["bait_stop_at"] == 10
    assert "49-40" not in str(timeline)


def test_capture_links_click_to_before_and_after_frames(tmp_path):
    report = SessionReport.for_module(tmp_path, "fishing")
    report.begin()
    capture = CaptureTrace(report.output, report=report)
    source = SimpleNamespace(last_backend="adb")
    capture.record(Frame(np.full((100, 100, 3), 50, np.uint8), 1, 11), source, 8)
    report.record({"event": "click", "screen": "reel", "score": 0.9})
    capture.record(Frame(np.full((100, 100, 3), 80, np.uint8), 2, 12), source, 10)
    report.finish()
    with ZipFile(SessionReport.for_module(tmp_path, "fishing").package()[0]) as archive:
        timeline = json.loads(archive.read("timeline.json"))
    assert [(item["event"], item["frame_index"]) for item in timeline["images"]] == [
        ("latest_observation", 12), ("click", 11),
    ]
    assert timeline["images"][1]["action_at"] == timeline["events"][-1]["at"]


def test_manual_ticket_links_formation_battle_and_latest_observation(tmp_path):
    report = CampaignReport(tmp_path)
    board = tmp_path / "deployment_after.png"
    battle = tmp_path / "battle_after.png"
    assert cv2.imwrite(str(board), np.full((240, 150, 3), 40, np.uint8))
    assert cv2.imwrite(str(battle), np.full((240, 150, 3), 100, np.uint8))
    report.record({
        "event": "campaign_formation", "chapter": 49, "stage": 40,
        "board": [["Stormlion T3"]], "variant": 1, "variants": 2,
    })
    report.record({
        "event": "campaign_deploy", "stage": "49-40", "frame": str(board),
        "deployed": ("Stormlion",), "substitutions": [{"requested": "A", "used": "B"}],
    })
    report.record({"event": "campaign_battle", "started": True, "frame": str(battle)})
    report.record({
        "event": "campaign_waiting_for_bar", "auto_battle_visible": True,
        "observed_stage": "49-40", "battle_elapsed_s": 1.5,
    })
    report.observe(np.full((240, 150, 3), 180, np.uint8), "wgc")
    archive, _ = report.package()
    with ZipFile(archive) as zip_file:
        timeline = json.loads(zip_file.read("timeline.json"))
        images = {
            item["event"]: cv2.imdecode(
                np.frombuffer(zip_file.read(item["file"]), np.uint8), cv2.IMREAD_COLOR
            ).mean()
            for item in timeline["images"]
        }
    assert images == pytest.approx({
        "campaign_deploy": 40, "campaign_battle": 100, "latest_observation": 180,
    }, abs=3)
    formation, deployment, _, waiting = timeline["events"]
    assert formation["board"] == [["Stormlion T3"]]
    assert formation["variant"] == 1
    assert deployment["deployed"] == ["Stormlion"]
    assert deployment["substitutions"] == [{"requested": "A", "used": "B"}]
    assert waiting["auto_battle_visible"] is True
    assert waiting["observed_stage"] == "49-40"
    assert waiting["battle_elapsed_s"] == 1.5
    assert str(tmp_path) not in str(timeline)


def test_incident_keeps_original_board_after_retry_overwrites_screenshot(tmp_path):
    report = CampaignReport(tmp_path)
    board = tmp_path / "deployment_after.png"
    assert cv2.imwrite(str(board), np.full((240, 150, 3), 40, np.uint8))
    report.record({"event": "campaign_deploy", "frame": str(board)})
    report.record({"event": "campaign_worker_retry"}, RuntimeError())
    assert cv2.imwrite(str(board), np.full((240, 150, 3), 200, np.uint8))
    report.record({"event": "campaign_deploy", "frame": str(board)})
    report.finish()
    for current in (report, CampaignReport(tmp_path)):
        with ZipFile(current.package()[0]) as zip_file:
            timeline = json.loads(zip_file.read("timeline.json"))
            assert timeline["images_included"] == 2
            boards = [
                cv2.imdecode(
                    np.frombuffer(zip_file.read(item["file"]), np.uint8), cv2.IMREAD_COLOR
                ).mean()
                for item in timeline["images"]
            ]
            assert boards == pytest.approx([40, 200], abs=3)
            assert timeline["images"][0]["at"] <= timeline["incident"]["at"]
            assert timeline["images"][1]["at"] >= timeline["incident"]["at"]


def test_ticket_reuses_the_incident_after_retry_and_restart(tmp_path):
    report = CampaignReport(tmp_path)
    report.record({"event": "campaign_home", "title": "private window"})
    report.record({"event": "campaign_home"})
    frame = tmp_path / "diagnosis_20261201_121314_012abcde.png"
    assert cv2.imwrite(str(frame), np.full((240, 150, 3), 120, np.uint8))
    report.record(
        {
            "event": "campaign_worker_retry",
            "stage": "2-3",
            "reason": "token=secret-value at C:\\Users\\Someone\\private",
            "diagnosis": str(frame.with_suffix(".json")),
        },
        RuntimeError("private exception"),
    )
    report.record({"event": "campaign_battle", "started": True})

    archive, summary = CampaignReport(tmp_path).package()

    assert archive.stat().st_size < 8 * 1024 * 1024
    assert report.run in summary and "2-3" in summary
    with ZipFile(archive) as zip_file:
        assert zip_file.namelist() == ["Anh/01.webp", "timeline.json"]
        timeline = json.loads(zip_file.read("timeline.json"))
    assert timeline["incident"]["error_type"] == "RuntimeError"
    assert [row["event"] for row in timeline["events"]] == [
        "campaign_home",
        "campaign_worker_retry",
    ]
    assert timeline["events"][0]["count"] == 2
    for private in (
        "secret-value",
        "Someone",
        "private window",
        "private exception",
        str(tmp_path),
    ):
        assert private not in str(timeline)


def test_ticket_does_not_collect_an_old_incident_for_a_new_run(tmp_path):
    previous = CampaignReport(tmp_path)
    previous.record({"event": "preflight_error", "reason": "old run"}, ValueError())
    current = CampaignReport(tmp_path)
    current.record({"event": "start"})

    archive, summary = current.package()

    assert current.run in summary
    with ZipFile(archive) as zip_file:
        timeline = json.loads(zip_file.read("timeline.json"))
    assert timeline["incident"] is None
    assert [row["event"] for row in timeline["events"]] == ["start"]


def test_retention_prunes_large_old_campaign_logs_and_leaves_other_data(tmp_path):
    old = tmp_path / "events.jsonl"
    with old.open("wb") as log:
        log.truncate(65 * 1024 * 1024)
    recent = tmp_path / "errors.jsonl"
    recent.write_text("recent")
    user_data = tmp_path / "losses.json"
    user_data.write_text("keep")
    expired = tmp_path / "diagnosis_20261201_121314_012abcde.png"
    expired.touch()
    os.utime(expired, (time.time() - REPORT_RETENTION_S - 100,) * 2)

    CampaignReport(tmp_path).prune()

    assert not old.exists()
    assert not expired.exists()
    assert recent.read_text() == "recent"
    assert user_data.read_text() == "keep"


def test_discord_handoff_uses_the_native_forum_and_passes_the_archive(monkeypatch, tmp_path):
    archive = tmp_path / "ToolCoc.zip"
    archive.touch()
    started = []
    monkeypatch.setattr(discord_draft, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(os, "startfile", started.append, raising=False)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0, raising=False)

    def run(args, **kwargs):
        assert "powershell.exe" in args[0]
        assert kwargs["env"]["TOOLCOC_REPORT_FILE"] == str(archive)
        assert kwargs["env"]["TOOLCOC_REPORT_BODY"] == "Tóm tắt"
        return subprocess.CompletedProcess(args, 0, stdout="OK\n")

    monkeypatch.setattr(subprocess, "run", run)

    discord_draft.prepare_campaign_draft(archive, "Tóm tắt")

    assert started == ["discord://-/channels/1588754830988673240/1588761651946201160"]


def test_no_campaign_log_returns_an_actionable_error(tmp_path):
    with pytest.raises(ValueError, match="Chưa có log Chiến dịch"):
        CampaignReport(tmp_path).package()
