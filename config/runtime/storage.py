"""Local-disk SQLite verification and storage path resolution helpers."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

_NETWORK_FILESYSTEM_TYPES: frozenset[str] = frozenset(
    {"cifs", "smbfs", "smb3", "nfs", "nfs4", "ncpfs", "afs", "sshfs", "fuse.sshfs", "fuse.cifs"}
)
_WINDOWS_DRIVE_REMOTE = 4


def _unescape_proc_mount_path(raw: str) -> str:
    """Decodes octal escape sequences used in /proc/mounts (e.g. \\040 for spaces)."""
    return (
        raw.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _detect_linux_mount_fstype(resolved_path: Path) -> str | None:
    """Returns the filesystem type hosting resolved_path from /proc/mounts, if readable."""
    mounts_file = Path("/proc/mounts")
    if not mounts_file.is_file():
        return None
    try:
        lines = mounts_file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    best_len = -1
    best_fstype: str | None = None
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mount_point = Path(_unescape_proc_mount_path(parts[1]))
        fstype = parts[2].lower()
        if resolved_path == mount_point or resolved_path.is_relative_to(mount_point):
            mp_len = len(str(mount_point))
            if mp_len > best_len:
                best_len = mp_len
                best_fstype = fstype
    return best_fstype


def _is_windows_remote_drive(path: Path) -> bool:
    """Returns True when a Windows path resides on a mapped network drive (DRIVE_REMOTE)."""
    if os.name != "nt":
        return False
    drive, _ = os.path.splitdrive(str(path))
    if not drive:
        return False
    root = drive if drive.endswith("\\") else f"{drive}\\"
    try:
        drive_type = ctypes.windll.kernel32.GetDriveTypeW(root)  # type: ignore[attr-defined]
        return int(drive_type) == _WINDOWS_DRIVE_REMOTE
    except Exception:
        return False


def assert_local_sqlite_storage(db_path: str | Path) -> None:
    """Rejects UNC, Windows mapped network drives, and SMB/NFS mounts for SQLite files."""
    raw_str = str(db_path).strip()
    if (
        not raw_str
        or raw_str == ":memory:"
        or "mode=memory" in raw_str
        or raw_str.startswith("file::memory:")
    ):
        return

    if raw_str.startswith("\\\\") or raw_str.startswith("//"):
        raise ImproperlyConfigured(
            "SQLite database must reside on a local physical disk of the server host, "
            "not a network/UNC share (SMB/NFS). Clients must connect via HTTP/HTTPS."
        )

    try:
        resolved = Path(raw_str).resolve()
    except OSError:
        resolved = Path(os.path.abspath(raw_str))

    resolved_str = str(resolved)
    if resolved_str.startswith("\\\\") or resolved_str.startswith("//"):
        raise ImproperlyConfigured(
            "SQLite database must reside on a local physical disk of the server host, "
            "not a network/UNC share (SMB/NFS). Clients must connect via HTTP/HTTPS."
        )

    if _is_windows_remote_drive(resolved):
        raise ImproperlyConfigured(
            f"SQLite database path '{resolved}' is on a network drive (SMB). "
            "Store SQLite strictly on a local server drive; clients must connect via HTTP/HTTPS."
        )

    if sys.platform.startswith("linux"):
        fstype = _detect_linux_mount_fstype(resolved)
        if fstype and fstype in _NETWORK_FILESYSTEM_TYPES:
            raise ImproperlyConfigured(
                f"SQLite database path '{resolved}' resides on network filesystem '{fstype}'. "
                "Store SQLite strictly on a local server drive; clients must connect via HTTP/HTTPS."
            )


def resolve_sqlite_db_name(
    db_name_env: str,
    base_dir: Path,
    data_dir: Path | None,
) -> str | Path:
    """Resolves the SQLite database path and verifies it sits on local storage."""
    raw = (db_name_env or "").strip()
    if raw == ":memory:" or "mode=memory" in raw or raw.startswith("file::memory:"):
        return raw

    if raw:
        if raw.startswith("\\\\") or raw.startswith("//"):
            assert_local_sqlite_storage(raw)
        filename = raw if raw.endswith(".sqlite3") else f"{raw}.sqlite3"
        candidate = Path(filename)
        if candidate.is_absolute():
            target = candidate
        elif data_dir is not None:
            target = data_dir / filename
        else:
            target = base_dir / filename
    elif data_dir is not None:
        target = data_dir / "flowdow.sqlite3"
    else:
        target = base_dir / "flowdow.sqlite3"

    assert_local_sqlite_storage(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target
