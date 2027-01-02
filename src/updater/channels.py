"""Keep the original 1.x URLs stable for installed clients."""

from pathlib import Path

from packaging.version import Version


def channel_prefix(major: int) -> str:
    if major == 1:
        return ""
    if major == 2:
        return "v2/"
    raise ValueError(f"Unsupported update channel: {major}.x")


def manifest_url(major: int) -> str:
    return f"https://toolcoc.firebaseapp.com/{channel_prefix(major)}version.json"


def channel_root(root: Path, version: str) -> Path:
    return root / channel_prefix(Version(version).major)
