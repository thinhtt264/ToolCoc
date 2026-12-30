import json
from pathlib import Path

import pytest


def test_legacy_campaign_commands_are_not_exposed():
    from gametool.cli import _parser

    for command in ("campaign-recall", "campaign-arrange"):
        with pytest.raises(SystemExit):
            _parser().parse_args([command])


def test_campaign_avd_entrypoint_continues_until_three_losses(tmp_path, monkeypatch, capsys):
    from gametool import campaign_cli

    calls = []

    def worker(control, publish, *, device, output):
        calls.append((device, output))
        publish({"event": "campaign_deploy", "deployed": ("Cheerspring",)})
        for losses in range(1, 4):
            publish({"event": "campaign_battle", "started": True})
            publish({
                "event": "campaign_retry",
                "stage": "36-5",
                "losses": losses,
                "reason": "loss_limit" if losses == 3 else "retry",
            })

    monkeypatch.setattr(campaign_cli, "find_adb", lambda: Path("/tmp/adb"))
    monkeypatch.setattr(campaign_cli, "run_campaign", worker)
    dialogs = []
    monkeypatch.setattr(campaign_cli, "_show_loss_limit_dialog", dialogs.append)

    result = campaign_cli.main(["emulator-5554", "--output", str(tmp_path)])

    assert result == 1
    assert calls == [((Path("/tmp/adb"), "emulator-5554", "AVD"), tmp_path)]
    assert dialogs == ["36-5"]
    events = [json.loads(line)["event"] for line in capsys.readouterr().out.splitlines()]
    assert events == ["campaign_deploy"] + ["campaign_battle", "campaign_retry"] * 3


def test_campaign_avd_shows_display_alert_on_preflight_failure(tmp_path, monkeypatch):
    from gametool import campaign_cli

    def worker(control, publish, *, device, output):
        publish({"event": "preflight_error", "reason": "Màn hình ngang", "alert": "720×1280 · 320 DPI"})
        publish({"event": "worker_done"})

    alerts = []
    monkeypatch.setattr(campaign_cli, "run_campaign", worker)
    monkeypatch.setattr(campaign_cli, "_show_alert", alerts.append)
    assert campaign_cli.main(["--adb", "adb", "--output", str(tmp_path)]) == 1
    assert alerts == ["720×1280 · 320 DPI"]


def test_campaign_avd_entrypoint_reports_worker_error(tmp_path, monkeypatch, capsys):
    from gametool import campaign_cli

    def worker(control, publish, *, device, output):
        publish({"event": "error", "reason": "Sonarbat T3 unavailable"})

    monkeypatch.setattr(campaign_cli, "find_adb", lambda: Path("/tmp/adb"))
    monkeypatch.setattr(campaign_cli, "run_campaign", worker)

    result = campaign_cli.main(["emulator-5554", "--output", str(tmp_path), "--timeout", "2"])

    assert result == 1
    assert "Sonarbat T3 unavailable" in capsys.readouterr().out
