import json
import os
import subprocess
import time
from types import SimpleNamespace
from zipfile import ZipFile

import cv2
import numpy as np
import pytest
from gametool.desktop import discord_draft
from gametool.features.campaign.ticket import REPORT_RETENTION_S, CampaignReport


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
