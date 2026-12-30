# -*- mode: python ; coding: utf-8 -*-
import json
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files

root = Path(SPECPATH).resolve().parent
adb = Path(os.environ["ADB_PATH"])
if not adb.is_file():
    raise FileNotFoundError(f"ADB_PATH does not point to adb.exe: {adb}")

cv2_data, cv2_binaries, cv2_hidden = collect_all("cv2")
capture_data, capture_binaries, capture_hidden = collect_all("windows_capture")
adb_binaries = [
    (str(adb.parent / name), ".")
    for name in ("adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll")
    if (adb.parent / name).is_file()
]
usage_data = []
if token := os.environ.get("POSTHOG_USAGE_PROJECT_TOKEN"):
    config = root / "build" / "posthog_usage.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(
        json.dumps({
            "POSTHOG_USAGE_PROJECT_TOKEN": token,
            "POSTHOG_USAGE_HOST": os.environ.get("POSTHOG_USAGE_HOST", "https://eu.i.posthog.com"),
        }),
        encoding="utf-8",
    )
    usage_data.append((str(config), "."))

a = Analysis(
    [str(root / "src" / "gui.py")],
    pathex=[],
    binaries=[*cv2_binaries, *capture_binaries, *adb_binaries],
    datas=[
        (str(root / "assets"), "assets"),
        (str(root / "config"), "config"),
        *cv2_data,
        *capture_data,
        *collect_data_files("certifi"),
        *usage_data,
    ],
    hiddenimports=[*cv2_hidden, *capture_hidden],
)
if not any(name == "gametool._version" for name, _, _ in a.pure):
    raise RuntimeError("Missing embedded GameTool version. Build with uv run --no-editable.")
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="GameTool",
    console=False,
    icon=str(root / "assets" / "logo.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="GameTool")
