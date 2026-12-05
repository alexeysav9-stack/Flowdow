"""Database connection signal handlers for SQLite WAL and concurrency tuning."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from django.db.backends.signals import connection_created

_WAL_LOCK = threading.Lock()
_WAL_INITIALIZED_DB_KEYS: set[tuple[str, int, int]] = set()


def reset_wal_cache() -> None:
    """Clears the in-process cache of SQLite files configured for WAL mode (for testing)."""
    with _WAL_LOCK:
        _WAL_INITIALIZED_DB_KEYS.clear()


def _is_in_memory_sqlite(db_name: str) -> bool:
    cleaned = (db_name or "").strip()
    return (
        not cleaned
        or cleaned == ":memory:"
        or "mode=memory" in cleaned
        or cleaned.startswith("file::memory:")
    )


def _resolve_sqlite_file_key(db_name: str) -> tuple[str, int, int]:
    try:
        resolved = Path(db_name).resolve()
    except OSError:
        resolved = Path(os.path.abspath(db_name))
    try:
        st = resolved.stat()
        return (str(resolved), int(st.st_dev), int(st.st_ino))
    except OSError:
        return (str(resolved), 0, 0)


def _resolve_busy_timeout_ms(connection: Any) -> int:
    options = connection.settings_dict.get("OPTIONS") or {}
    raw_timeout = options.get("timeout", 15)
    try:
        timeout_seconds = float(raw_timeout)
    except (TypeError, ValueError):
        timeout_seconds = 15.0
    return max(1000, int(timeout_seconds * 1000))


def configure_sqlite_connection(sender: Any, connection: Any, **kwargs: Any) -> None:
    """Configures SQLite connections with synchronized busy_timeout and single-shot WAL."""
    if getattr(connection, "vendor", None) != "sqlite":
        return

    db_name = str(connection.settings_dict.get("NAME", ""))
    is_memory = _is_in_memory_sqlite(db_name)
    busy_timeout_ms = _resolve_busy_timeout_ms(connection)

    with connection.cursor() as cursor:
        cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms};")
        cursor.execute("PRAGMA temp_store=MEMORY;")

        if not is_memory:
            db_key = _resolve_sqlite_file_key(db_name)
            with _WAL_LOCK:
                if db_key not in _WAL_INITIALIZED_DB_KEYS:
                    cursor.execute("PRAGMA journal_mode;")
                    row = cursor.fetchone()
                    current_mode = str(row[0]).strip().lower() if row else ""
                    if current_mode != "wal":
                        cursor.execute("PRAGMA journal_mode=WAL;")
                    _WAL_INITIALIZED_DB_KEYS.add(_resolve_sqlite_file_key(db_name))
            cursor.execute("PRAGMA synchronous=NORMAL;")


def register_database_signals() -> None:
    """Connects Flowdow database initialization signals idempotently."""
    connection_created.connect(
        configure_sqlite_connection,
        dispatch_uid="flowdow.core.configure_sqlite_connection",
    )
