"""Single-instance lock guard for the Flowdow GUI launcher."""

from __future__ import annotations

import ctypes
import os
import socket
from pathlib import Path

WINDOWS_APP_MUTEX = "FlowdowLauncherMutex"


class SingleInstanceGuard:
    """Prevents duplicate GUI launcher windows/tray icons using a local loopback socket."""

    def __init__(self, lock_file: Path) -> None:
        self.lock_file = Path(lock_file)
        self._sock: socket.socket | None = None
        self._win_mutex_handle: int | None = None

    def _acquire_windows_mutex(self) -> None:
        if os.name != "nt":
            return
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.CreateMutexW(None, False, WINDOWS_APP_MUTEX)
            if handle:
                self._win_mutex_handle = int(handle)
        except Exception:
            pass

    def _release_windows_mutex(self) -> None:
        if self._win_mutex_handle is not None and os.name == "nt":
            try:
                ctypes.windll.kernel32.CloseHandle(self._win_mutex_handle)  # type: ignore[attr-defined]
            except Exception:
                pass
            self._win_mutex_handle = None

    def acquire(self) -> bool:
        """Attempts to bind an OS-tracked loopback socket; returns False if already running."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.bind(("127.0.0.1", 0))
            sock.listen(1)
            port = int(sock.getsockname()[1])
        except OSError:
            return False

        if self.lock_file.is_file():
            try:
                existing_port = int(self.lock_file.read_text(encoding="utf-8").strip())
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                    probe.settimeout(0.3)
                    if probe.connect_ex(("127.0.0.1", existing_port)) == 0:
                        sock.close()
                        return False
            except (OSError, ValueError):
                pass

        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        self.lock_file.write_text(str(port), encoding="utf-8")
        self._sock = sock
        self._acquire_windows_mutex()
        return True

    def release(self) -> None:
        self._release_windows_mutex()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        try:
            self.lock_file.unlink(missing_ok=True)
        except OSError:
            pass
