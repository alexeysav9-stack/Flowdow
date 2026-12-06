"""Process liveness, migration execution, termination, and state persistence."""

from __future__ import annotations

import ctypes
import json
import os
import signal
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

from config.runtime.storage import assert_local_sqlite_storage
from launcher.exceptions import DatabaseLockedError, MigrationError


def _get_win32_kernel32() -> Any:
    """Returns a kernel32 WinDLL instance with explicit 64-bit HANDLE/DWORD signatures."""
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel32.TerminateProcess.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    return kernel32


def is_pid_running(pid: int) -> bool:
    """Checks OS-level liveness of a managed Flowdow process, ignoring zombies/reused PIDs."""
    if pid <= 0:
        return False

    if os.name == "nt":
        process_query_limited = 0x1000
        still_active = 259
        try:
            from ctypes import wintypes

            kernel32 = _get_win32_kernel32()
            handle = kernel32.OpenProcess(process_query_limited, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == still_active
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True

    stat_file = Path(f"/proc/{pid}/stat")
    if stat_file.is_file():
        try:
            stat_text = stat_file.read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            if rparen != -1 and stat_text[rparen + 2 : rparen + 3] == "Z":
                return False
        except OSError:
            pass

    cmdline_file = Path(f"/proc/{pid}/cmdline")
    if cmdline_file.is_file():
        try:
            cmdline = cmdline_file.read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
            if cmdline and "run_waitress" not in cmdline and "flowdow" not in cmdline.lower():
                return False
        except OSError:
            pass
    return True


def _terminate_windows_pid(pid: int, *, stop_timeout: float = 10.0) -> None:
    """Terminates a detached Windows PID (and child tree) and waits until the handle exits."""
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=min(10.0, max(2.0, float(stop_timeout))),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        pass

    try:
        kernel32 = _get_win32_kernel32()
        process_terminate_sync = 0x00100001  # PROCESS_TERMINATE | SYNCHRONIZE
        handle = kernel32.OpenProcess(process_terminate_sync, False, int(pid))
        if handle:
            try:
                if is_pid_running(pid):
                    kernel32.TerminateProcess(handle, 1)
                timeout_ms = max(500, int(float(stop_timeout) * 1000))
                kernel32.WaitForSingleObject(handle, timeout_ms)
            finally:
                kernel32.CloseHandle(handle)
    except Exception:
        pass

    deadline = time.monotonic() + min(5.0, float(stop_timeout))
    while time.monotonic() < deadline and is_pid_running(pid):
        time.sleep(0.05)


def terminate_managed_process(
    pid: int,
    *,
    proc: subprocess.Popen[bytes] | None = None,
    stop_timeout: float = 10.0,
) -> None:
    """Gracefully terminates a managed process (either via Popen or OS PID), falling back to kill."""
    if proc is not None and proc.pid == pid:
        try:
            proc.terminate()
            proc.wait(timeout=stop_timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        except OSError:
            pass
        return

    if os.name == "nt":
        _terminate_windows_pid(pid, stop_timeout=stop_timeout)
        return

    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return

    wait_deadline = time.monotonic() + float(stop_timeout)
    while time.monotonic() < wait_deadline and is_pid_running(pid):
        time.sleep(0.1)
    if is_pid_running(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        time.sleep(0.2)


def read_runtime_state(state_file: Path) -> dict[str, Any]:
    """Reads runtime_state.json safely, returning {} on missing or corrupt files."""
    if not state_file.is_file():
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def write_runtime_state(state_file: Path, payload: dict[str, Any]) -> None:
    """Atomically writes runtime_state.json."""
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_file.with_name(f"{state_file.name}.tmp.{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.replace(tmp_path, state_file)


def is_sqlite_lock_output(output: str) -> bool:
    """Returns True when subprocess output indicates an SQLite database lock error."""
    lowered = (output or "").lower()
    return (
        "database is locked" in lowered
        or "database table is locked" in lowered
        or "sqlite_busy" in lowered
    )


def build_runtime_env(
    *,
    profile: str,
    data_dir: Path,
    port: int | None = None,
    static_root: Path | None = None,
    extra_env: dict[str, str] | None = None,
) -> dict[str, str]:
    """Builds a clean isolated subprocess environment for Flowdow Django processes."""
    keep_keys = (
        "PATH",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "APPDATA",
        "SYSTEMROOT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "WINDIR",
        "LANG",
        "LC_ALL",
        "XDG_DATA_HOME",
    )
    env = {k: os.environ[k] for k in keep_keys if k in os.environ}
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "FLOWDOW_RUNTIME_PROFILE": profile,
            "FLOWDOW_DATA_DIR": str(data_dir),
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUNBUFFERED": "1",
        }
    )
    if port is not None:
        env["FLOWDOW_PORT"] = str(port)
    if static_root is not None:
        env["STATIC_ROOT"] = str(static_root)
    if extra_env:
        env.update(extra_env)
    return env


def is_sqlite_configured(data_dir: Path) -> bool:
    """Returns True unless <data_dir>/.env explicitly sets a non-SQLite DB_ENGINE."""
    data_env = data_dir / ".env"
    if not data_env.is_file():
        return True
    db_engine = str(dotenv_values(data_env).get("DB_ENGINE") or "").strip()
    return not db_engine or "sqlite3" in db_engine


def validate_local_sqlite_target(data_dir: Path) -> None:
    """Verifies that SQLite database storage is strictly on a local disk."""
    if is_sqlite_configured(data_dir):
        assert_local_sqlite_storage(data_dir / "flowdow.sqlite3")


def preflight_sqlite_lock_check(data_dir: Path, *, raw_timeout: str = "5") -> None:
    """Detects external SQLite locks before manage.py migrate triggers confusing system checks."""
    if not is_sqlite_configured(data_dir):
        return
    db_path = data_dir / "flowdow.sqlite3"
    if not db_path.is_file():
        return
    try:
        timeout_sec = max(0.5, float(raw_timeout))
    except ValueError:
        timeout_sec = 5.0
    try:
        conn = sqlite3.connect(str(db_path), timeout=timeout_sec, isolation_level=None)
        try:
            conn.execute(f"PRAGMA busy_timeout={int(timeout_sec * 1000)};")
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute("ROLLBACK;")
        finally:
            conn.close()
    except sqlite3.OperationalError as exc:
        if is_sqlite_lock_output(str(exc)):
            raise DatabaseLockedError(
                f"SQLite database '{db_path}' is locked by another process. "
                "Close other Flowdow or database tools and try again."
            ) from exc


def run_django_migrations(
    *,
    python_executable: Path,
    project_root: Path,
    data_dir: Path,
    env: dict[str, str],
    timeout: float = 120.0,
) -> str:
    """Executes manage.py migrate --noinput with lock and failure diagnostics."""
    validate_local_sqlite_target(data_dir)
    preflight_sqlite_lock_check(data_dir, raw_timeout=env.get("SQLITE_TIMEOUT", "5"))
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    try:
        res = subprocess.run(
            [str(python_executable), "manage.py", "migrate", "--noinput"],
            cwd=project_root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=creation_flags,
        )
    except subprocess.TimeoutExpired as exc:
        raise MigrationError(f"Database migration timed out after {timeout:.0f}s.") from exc

    combined = "\n".join(part for part in (res.stdout, res.stderr) if part).strip()
    if res.returncode != 0:
        if is_sqlite_lock_output(combined):
            raise DatabaseLockedError(
                "SQLite database is locked by another process during migration. "
                "Close other Flowdow instances and try again.\n"
                f"Details: {combined[-800:]}"
            )
        raise MigrationError(
            f"Database migration failed with exit code {res.returncode}:\n{combined[-1200:]}"
        )
    return combined
