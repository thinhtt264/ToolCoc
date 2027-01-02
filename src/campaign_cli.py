"""Run campaign automation on an AVD until it stops or exhausts retries."""

from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
import tkinter as tk
from collections.abc import Sequence
from pathlib import Path
from tkinter import messagebox
from typing import cast

from gametool.desktop.session import DesktopControl, find_adb
from gametool.features.campaign.runner import run_campaign
from gametool.updater.startup import MigrationRequired, cli_migration_check, run_startup_gate


def _show_loss_limit_dialog(stage: str | None) -> None:
    _show_alert(f"Ải {stage or 'hiện tại'} đã thua 3 lần. Tool đã dừng.")


def _show_alert(message: str) -> None:
    try:
        root = tk.Tk()
        root.withdraw()
        try:
            messagebox.showerror("Chiến dịch đã dừng", message, parent=root)
        finally:
            root.destroy()
    except tk.TclError:
        pass


def main(argv: Sequence[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            if not run_startup_gate():
                return 0
        except MigrationRequired as error:
            print(error, file=sys.stderr)
            return 1
        except Exception as error:  # noqa: BLE001 - block campaign before any worker starts
            print(f"Không thể xác minh phiên bản hoặc cập nhật GameTool: {error}", file=sys.stderr)
            return 1
    parser = argparse.ArgumentParser(description="Run the campaign worker on an AVD")
    parser.add_argument("serial", nargs="?", default="emulator-5554")
    parser.add_argument("--adb", type=Path)
    parser.add_argument("--output", type=Path, default=Path("output/campaign_e2e"))
    parser.add_argument("--timeout", type=float)
    args = parser.parse_args(argv)

    messages: queue.Queue[dict[str, object]] = queue.Queue()
    control = DesktopControl()
    thread = threading.Thread(
        target=run_campaign,
        args=(control, messages.put),
        kwargs={"device": (args.adb or find_adb(), args.serial, "AVD"), "output": args.output},
        daemon=True,
    )
    thread.start()
    deadline = time.monotonic() + args.timeout if args.timeout is not None else None
    result = 1
    loss_limit_stage: str | None = None
    alert = None
    check_migration = cli_migration_check() if sys.platform == "win32" else None
    try:
        while deadline is None or time.monotonic() < deadline:
            if check_migration and (reason := check_migration()):
                print(reason, file=sys.stderr)
                break
            try:
                event = messages.get(timeout=0.5)
            except queue.Empty:
                if not thread.is_alive():
                    break
                continue
            print(json.dumps(event, ensure_ascii=False, default=str), flush=True)
            if event["event"] == "campaign_battle":
                if not event["started"]:
                    break
                continue
            if event["event"] == "campaign_retry" and event["reason"] == "loss_limit":
                total = event.get("variants")
                if isinstance(total, int) and total > 1:
                    alert = f"Ải {event['stage']} · Cả {total} đội đều đã thua 3 lần."
                else:
                    loss_limit_stage = cast(str | None, event["stage"])
                break
            if event["event"] == "preflight_error" and event.get("alert"):
                alert = str(event["alert"])
                break
            if event["event"] == "campaign_missing_tatari":
                alert = str(event["reason"])
                break
            if event["event"] in (
                "error",
                "campaign_formation_missing",
                "campaign_stage_unknown",
                "campaign_deployment_timeout",
                "campaign_battle_timeout",
                "worker_done",
            ):
                break
        else:
            print(json.dumps({"event": "error", "reason": "Campaign AVD test timed out"}))
    finally:
        control.stop_event.set()
        thread.join(timeout=5)
    if alert:
        _show_alert(alert)
    elif loss_limit_stage is not None:
        _show_loss_limit_dialog(loss_limit_stage)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
