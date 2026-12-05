"""Health probing, log reading, and runtime diagnostics for Flowdow launcher."""

from __future__ import annotations

import json
import platform
import shutil
import sqlite3
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from launcher.db_config import load_database_config

if TYPE_CHECKING:
    from launcher.runtime import RuntimeConfig, RuntimeStatus


@dataclass(frozen=True, slots=True)
class HealthProbeResult:
    """Result of probing Flowdow's /health/ HTTP endpoint."""

    reachable: bool
    healthy: bool
    status_code: int | None
    database_healthy: bool | None
    error: str | None = None


def probe_health(port: int, *, host: str = "127.0.0.1", timeout: float = 2.0) -> HealthProbeResult:
    """Queries http://{host}:{port}/health/ safely without raising socket/HTTP exceptions."""
    url = f"http://{host}:{port}/health/"
    req = urllib.request.Request(url, headers={"Host": f"{host}:{port}"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
            db_ok = bool(payload.get("database", {}).get("healthy", False))
            status_ok = str(payload.get("status", "")).lower() == "healthy"
            return HealthProbeResult(
                reachable=True,
                healthy=(resp.status == 200 and status_ok),
                status_code=int(resp.status),
                database_healthy=db_ok,
            )
    except urllib.error.HTTPError as exc:
        db_healthy: bool | None = None
        try:
            payload = json.loads(exc.read().decode("utf-8", errors="replace"))
            db_healthy = bool(payload.get("database", {}).get("healthy", False))
        except Exception:
            pass
        return HealthProbeResult(
            reachable=True,
            healthy=False,
            status_code=int(exc.code),
            database_healthy=db_healthy,
            error=f"HTTP {exc.code}",
        )
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return HealthProbeResult(
            reachable=False,
            healthy=False,
            status_code=None,
            database_healthy=None,
            error=str(exc),
        )


def read_log_tail(log_path: Path, *, max_lines: int = 200) -> str:
    """Reads up to the last max_lines lines of a UTF-8 log file safely."""
    if not log_path.is_file():
        return ""
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-max(1, max_lines) :])


def read_recent_logs(data_dir: Path, *, max_lines: int = 200) -> dict[str, str]:
    """Reads recent log tails for application and Waitress process logs."""
    logs_dir = data_dir / "logs"
    return {
        "flowdow_log": read_log_tail(logs_dir / "flowdow.log", max_lines=max_lines),
        "server_log": read_log_tail(logs_dir / "server.log", max_lines=max_lines),
        "server_prev_log": read_log_tail(logs_dir / "server.prev.log", max_lines=max_lines),
    }


def _read_sqlite_journal_mode(db_path: Path) -> str | None:
    if not db_path.is_file():
        return None
    try:
        db_uri = f"{db_path.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(db_uri, uri=True, timeout=2.0)
        try:
            row = conn.execute("PRAGMA journal_mode;").fetchone()
            return str(row[0]).lower() if row else None
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _media_stats(media_dir: Path) -> tuple[int, int]:
    if not media_dir.is_dir():
        return 0, 0
    count = 0
    total_bytes = 0
    for item in media_dir.rglob("*"):
        if item.is_file() and not item.is_symlink():
            count += 1
            try:
                total_bytes += item.stat().st_size
            except OSError:
                pass
    return count, total_bytes


def collect_diagnostics(
    config: RuntimeConfig,
    *,
    status: RuntimeStatus | None = None,
    max_log_lines: int = 100,
) -> dict[str, Any]:
    """Collects a structured diagnostics snapshot for GUI troubleshooting and support."""
    data_dir = config.resolved_data_dir()
    db_path = data_dir / "flowdow.sqlite3"
    media_dir = data_dir / "media"
    media_count, media_bytes = _media_stats(media_dir)

    disk_free_bytes: int | None = None
    try:
        disk_free_bytes = int(shutil.disk_usage(data_dir).free)
    except OSError:
        pass

    health_info: dict[str, Any] | None = None
    if status is not None and status.port is not None:
        health_info = asdict(probe_health(status.port))

    db_cfg = load_database_config(data_dir)
    is_pg = db_cfg.backend == "postgresql"

    return {
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "profile": config.profile,
        "data_dir": str(data_dir),
        "disk_free_bytes": disk_free_bytes,
        "database_backend": db_cfg.backend,
        "database_host": db_cfg.db_host if is_pg else None,
        "database_port": db_cfg.db_port if is_pg else None,
        "database_name": db_cfg.db_name if is_pg else None,
        "db_path": str(db_path) if not is_pg else None,
        "db_exists": None if is_pg else db_path.is_file(),
        "db_size_bytes": db_path.stat().st_size if (not is_pg and db_path.is_file()) else 0,
        "sqlite_journal_mode": None if is_pg else _read_sqlite_journal_mode(db_path),
        "media_file_count": media_count,
        "media_total_bytes": media_bytes,
        "setup_token_present": (data_dir / ".setup_token").is_file(),
        "status": asdict(status) if status is not None else None,
        "health": health_info,
        "recent_logs": read_recent_logs(data_dir, max_lines=max_log_lines),
    }
