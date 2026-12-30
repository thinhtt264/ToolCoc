"""Regression for the startup traceback in fixtures/windows_update_missing_metadata.jpg."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import gametool
import pytest


def test_installed_version_matches_release() -> None:
    package = Path(__file__).resolve().parents[1] / "package.json"
    assert gametool.__version__ == json.loads(package.read_text(encoding="utf-8"))["version"]


def isolated_version(path: Path) -> str:
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-S",
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); import gametool; print(gametool.__version__)",
            str(path),
        ],
        check=True,
        text=True,
        stdout=subprocess.PIPE,
    )
    return result.stdout.strip()


def test_source_version_without_installed_metadata(tmp_path: Path) -> None:
    source = Path(__file__).resolve().parents[1] / "src"
    (tmp_path / "gametool").mkdir()
    shutil.copy(source / "__init__.py", tmp_path / "gametool")
    (tmp_path / "package.json").write_text('{"version": "3.2.1"}', encoding="utf-8")
    assert isolated_version(tmp_path) == "3.2.1"


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = Path(__file__).resolve().parents[1]
    project = tmp_path_factory.mktemp("package")
    for name in ("setup.py", "pyproject.toml", "MANIFEST.in"):
        shutil.copy(root / name, project)
    shutil.copytree(root / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__"))
    (project / "package.json").write_text('{"version": "9.8.7"}', encoding="utf-8")
    subprocess.run(["uv", "build", "--wheel"], cwd=project, check=True)
    return next((project / "dist").glob("*.whl"))


@pytest.mark.parametrize("stale_metadata", [False, True], ids=["missing", "stale"])
def test_bundled_version_survives_update(wheel: Path, tmp_path: Path, stale_metadata: bool) -> None:
    # PyInstaller packages the installed modules separately from on-disk metadata.
    with ZipFile(wheel) as archive:
        for name in archive.namelist():
            if name.startswith("gametool/") and name.endswith(".py"):
                archive.extract(name, tmp_path)
    if stale_metadata:
        old = tmp_path / "gametool-1.0.0.dist-info"
        old.mkdir()
        (old / "METADATA").write_text("Name: gametool\nVersion: 1.0.0\n", encoding="utf-8")

    assert isolated_version(tmp_path) == "9.8.7"
