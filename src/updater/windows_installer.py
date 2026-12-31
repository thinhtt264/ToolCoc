from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path


class UpdateLock:
    """Share the update lifetime with other GameTool processes and the installer."""

    def __init__(self, root: Path):
        self.path = root / "updates" / "update.lock"
        self.fd: int | None = None

    def active(self) -> bool:
        try:
            self.path.stat()
        except FileNotFoundError:
            return False
        except PermissionError:
            # Windows can deny access while the last handle is closing.
            return True
        return True

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_EXCL | os.O_RDWR
        if sys.platform == "win32":
            flags |= os.O_TEMPORARY
        self.fd = os.open(self.path, flags, 0o600)

    def release(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None
            if sys.platform != "win32":
                self.path.unlink(missing_ok=True)


def launch_installer(args: list[str], lock: UpdateLock | None = None) -> None:
    if sys.platform == "win32" and lock is not None and lock.fd is not None:
        import msvcrt

        # Keep the delete-on-close file alive until the detached installer exits.
        handle = msvcrt.get_osfhandle(lock.fd)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {"handle_list": [handle]}
        os.set_handle_inheritable(handle, True)
        try:
            subprocess.Popen(
                args, close_fds=True, startupinfo=startup,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            )
        finally:
            os.set_handle_inheritable(handle, False)
        return
    subprocess.Popen(
        args,
        close_fds=True,
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
        | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )


class WindowsInstaller:
    def __init__(
        self, launch: Callable[[list[str]], None] | None = None, *, lock: UpdateLock | None = None
    ):
        self.launch = launch or (lambda args: launch_installer(args, lock))

    def apply(self, setup: Path) -> None:
        if not setup.is_file():
            raise FileNotFoundError(setup)
        self.launch([
            str(setup),
            "/VERYSILENT",
            "/SUPPRESSMSGBOXES",
            "/NORESTART",
            "/CLOSEAPPLICATIONS",
            "/NORESTARTAPPLICATIONS",
            "/UPDATE=1",
        ])
