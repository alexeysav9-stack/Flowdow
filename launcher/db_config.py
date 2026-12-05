"""Database configuration persistence (<FLOWDOW_DATA_DIR>/.env) and connection verification."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from dotenv import dotenv_values

from config.runtime.env import ensure_data_dir_layout
from config.runtime.storage import assert_local_sqlite_storage
from launcher.exceptions import DatabaseConfigError
from launcher.models import DatabaseConfig

SQLITE_ENGINE = "django.db.backends.sqlite3"
POSTGRES_ENGINE = "django.db.backends.postgresql"

INSECURE_DB_PASSWORDS: frozenset[str] = frozenset(
    {
        "",
        "flowdow_secure_password",
        "flowdow",
        "postgres",
        "password",
        "changeme",
        "admin",
    }
)

_MANAGED_DB_KEYS: frozenset[str] = frozenset(
    {
        "DB_ENGINE",
        "DB_NAME",
        "DB_USER",
        "DB_PASSWORD",
        "DB_HOST",
        "DB_PORT",
        "DB_CONN_MAX_AGE",
    }
)


def _format_env_value(value: str) -> str:
    """Formats a value safely for .env parsing, rejecting CR/LF injection."""
    if "\n" in value or "\r" in value:
        raise DatabaseConfigError("Configuration values cannot contain newline characters.")
    if value == "" or any(ch in value for ch in (" ", "\t", "#", '"', "'", "\\", "$")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def validate_database_config(cfg: DatabaseConfig) -> None:
    """Validates SQLite or external PostgreSQL settings before saving or connecting."""
    if cfg.backend not in ("sqlite", "postgresql"):
        raise DatabaseConfigError(f"Unsupported database backend {cfg.backend!r}.")

    if cfg.backend == "sqlite":
        return

    if not cfg.db_host.strip():
        raise DatabaseConfigError("PostgreSQL host cannot be empty.")
    if not (1 <= int(cfg.db_port) <= 65535):
        raise DatabaseConfigError("PostgreSQL port must be between 1 and 65535.")
    if not cfg.db_name.strip():
        raise DatabaseConfigError("PostgreSQL database name cannot be empty.")
    if not cfg.db_user.strip():
        raise DatabaseConfigError("PostgreSQL username cannot be empty.")

    cleaned_pw = cfg.db_password.strip()
    if cleaned_pw in INSECURE_DB_PASSWORDS:
        raise DatabaseConfigError(
            "PostgreSQL password cannot be empty or use a default insecure password."
        )
    if int(cfg.conn_max_age) < 0:
        raise DatabaseConfigError("DB_CONN_MAX_AGE cannot be negative.")

    for field_val in (cfg.db_host, cfg.db_name, cfg.db_user, cfg.db_password):
        if "\n" in field_val or "\r" in field_val:
            raise DatabaseConfigError("Database settings cannot contain newline characters.")


def load_database_config(data_dir: Path) -> DatabaseConfig:
    """Reads database backend settings from <FLOWDOW_DATA_DIR>/.env."""
    env_file = Path(data_dir) / ".env"
    if not env_file.is_file():
        return DatabaseConfig(backend="sqlite")

    values = dotenv_values(env_file)
    engine = str(values.get("DB_ENGINE") or "").strip()
    if "postgresql" not in engine:
        return DatabaseConfig(backend="sqlite")

    try:
        port = int(str(values.get("DB_PORT") or "5432").strip())
    except ValueError:
        port = 5432
    if not (1 <= port <= 65535):
        port = 5432

    try:
        conn_max_age = max(0, int(str(values.get("DB_CONN_MAX_AGE") or "60").strip()))
    except ValueError:
        conn_max_age = 60

    return DatabaseConfig(
        backend="postgresql",
        db_name=str(values.get("DB_NAME") or "flowdow").strip() or "flowdow",
        db_user=str(values.get("DB_USER") or "flowdow").strip() or "flowdow",
        db_password=str(values.get("DB_PASSWORD") or ""),
        db_host=str(values.get("DB_HOST") or "localhost").strip() or "localhost",
        db_port=port,
        conn_max_age=conn_max_age,
    )


def save_database_config(data_dir: Path, cfg: DatabaseConfig) -> Path:
    """Atomically writes database config into <FLOWDOW_DATA_DIR>/.env preserving other keys."""
    validate_database_config(cfg)
    resolved_dir = Path(data_dir)
    ensure_data_dir_layout(resolved_dir)
    env_file = resolved_dir / ".env"

    preserved_lines: list[str] = []
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8").splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                preserved_lines.append(raw_line)
                continue
            key = stripped.split("=", 1)[0].strip()
            if key not in _MANAGED_DB_KEYS:
                preserved_lines.append(raw_line)

    if cfg.backend == "sqlite":
        db_lines = [f"DB_ENGINE={SQLITE_ENGINE}"]
    else:
        db_lines = [
            f"DB_ENGINE={POSTGRES_ENGINE}",
            f"DB_HOST={_format_env_value(cfg.db_host.strip())}",
            f"DB_PORT={int(cfg.db_port)}",
            f"DB_NAME={_format_env_value(cfg.db_name.strip())}",
            f"DB_USER={_format_env_value(cfg.db_user.strip())}",
            f"DB_PASSWORD={_format_env_value(cfg.db_password)}",
            f"DB_CONN_MAX_AGE={int(cfg.conn_max_age)}",
        ]

    lines = [*preserved_lines]
    if lines and lines[-1].strip():
        lines.append("")
    lines.extend(db_lines)
    content = "\n".join(lines).strip() + "\n"

    tmp_path = env_file.with_name(f".env.tmp.{os.getpid()}")
    tmp_path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        try:
            tmp_path.chmod(0o600)
        except OSError:
            pass
    os.replace(tmp_path, env_file)
    return env_file


def _mask_secret(text: str, secret: str) -> str:
    if secret and secret in text:
        return text.replace(secret, "***")
    return text


def check_database_connection(
    cfg: DatabaseConfig,
    *,
    data_dir: Path | None = None,
    timeout: float = 5.0,
) -> tuple[bool, str]:
    """Tests connectivity and basic health for the configured SQLite or PostgreSQL target."""
    validate_database_config(cfg)

    if cfg.backend == "sqlite":
        target_dir = Path(data_dir) if data_dir is not None else Path.cwd()
        db_path = target_dir / "flowdow.sqlite3"
        try:
            assert_local_sqlite_storage(db_path)
            if db_path.is_file():
                db_uri = f"{db_path.resolve().as_uri()}?mode=ro"
                conn = sqlite3.connect(db_uri, uri=True, timeout=min(5.0, timeout))
                try:
                    row = conn.execute("PRAGMA quick_check;").fetchone()
                    if not row or str(row[0]).lower() != "ok":
                        return False, f"SQLite quick_check failed: {row!r}"
                finally:
                    conn.close()
            return True, f"SQLite ({db_path})"
        except Exception as exc:
            return False, str(exc)

    try:
        import psycopg  # noqa: PLC0415
    except ImportError:
        return False, "psycopg driver is not installed."

    try:
        conn = psycopg.connect(
            host=cfg.db_host.strip(),
            port=int(cfg.db_port),
            dbname=cfg.db_name.strip(),
            user=cfg.db_user.strip(),
            password=cfg.db_password,
            connect_timeout=max(1, int(timeout)),
        )
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
                cur.fetchone()
                cur.execute("SHOW server_version;")
                ver_row = cur.fetchone()
                version_str = str(ver_row[0]) if ver_row else "connected"
        finally:
            conn.close()
        return True, f"PostgreSQL {version_str}"
    except Exception as exc:
        return False, _mask_secret(str(exc), cfg.db_password)
