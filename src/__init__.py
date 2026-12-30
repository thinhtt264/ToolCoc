"""Template-driven Android emulator automation."""

try:
    from ._version import __version__ as __version__
except ModuleNotFoundError:
    # Editable installs use the source tree without the wheel's generated module.
    import json
    from pathlib import Path

    _package = Path(__file__).resolve().parents[1] / "package.json"
    __version__ = json.loads(_package.read_text(encoding="utf-8"))["version"]
