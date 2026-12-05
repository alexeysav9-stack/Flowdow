"""Environment, runtime profile, data directory, secret, and logging helpers."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Any, Literal

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key
from dotenv import load_dotenv

RuntimeProfile = Literal["prod", "desktop", "lan"]

VALID_RUNTIME_PROFILES: frozenset[str] = frozenset({"prod", "desktop", "lan"})
VALID_LAN_REMOTE_SETUP_MODES: frozenset[str] = frozenset({"token", "localhost_only"})


def parse_env_bool(name: str, default: bool = False) -> bool:
    """Parses a boolean environment variable safely."""
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("true", "1", "yes", "on")


def parse_env_port(default: int = 8000) -> int | None:
    """Parses FLOWDOW_PORT or PORT if present and valid (1..65535)."""
    for key in ("FLOWDOW_PORT", "PORT"):
        raw = os.getenv(key, "").strip()
        if not raw:
            continue
        try:
            port = int(raw)
        except ValueError:
            continue
        if 1 <= port <= 65535:
            return port
    return default


def resolve_runtime_profile() -> RuntimeProfile:
    """Resolves and validates FLOWDOW_RUNTIME_PROFILE ('prod', 'desktop', or 'lan')."""
    raw = os.getenv("FLOWDOW_RUNTIME_PROFILE", "prod").strip().lower() or "prod"
    if raw not in VALID_RUNTIME_PROFILES:
        raise ImproperlyConfigured(
            f"Unsupported FLOWDOW_RUNTIME_PROFILE={raw!r}. Expected 'prod', 'desktop', or 'lan'."
        )
    return raw  # type: ignore[return-value]


def resolve_lan_remote_setup_mode() -> str:
    """Resolves FLOWDOW_LAN_REMOTE_SETUP ('token' or 'localhost_only')."""
    raw = os.getenv("FLOWDOW_LAN_REMOTE_SETUP", "token").strip().lower() or "token"
    if raw not in VALID_LAN_REMOTE_SETUP_MODES:
        raise ImproperlyConfigured(
            f"Unsupported FLOWDOW_LAN_REMOTE_SETUP={raw!r}. Expected 'token' or 'localhost_only'."
        )
    return raw


def _is_directory_writable(path: Path) -> bool:
    """Checks whether a directory exists or can be created and written to by current user."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / f".flowdow_write_probe_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def ensure_data_dir_layout(data_dir: Path) -> None:
    """Creates standard subdirectories inside FLOWDOW_DATA_DIR."""
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "media").mkdir(parents=True, exist_ok=True)
    (data_dir / "logs").mkdir(parents=True, exist_ok=True)


def resolve_data_dir(profile: RuntimeProfile, base_dir: Path) -> Path | None:
    """Resolves the isolated runtime data directory for desktop/lan (or explicit env override)."""
    raw = os.getenv("FLOWDOW_DATA_DIR", "").strip()
    if raw:
        if raw.startswith("\\\\") or raw.startswith("//"):
            raise ImproperlyConfigured(
                "FLOWDOW_DATA_DIR cannot point to a UNC/network share path (SMB/NFS). "
                "Use a local directory on the server host."
            )
        candidate = Path(raw)
        data_dir = candidate if candidate.is_absolute() else (base_dir / candidate)
        ensure_data_dir_layout(data_dir)
        return data_dir

    if profile == "prod":
        return None

    if os.name == "nt":
        local_base = Path(os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        local_dir = local_base / "Flowdow"
        if profile == "lan":
            program_base = Path(os.getenv("PROGRAMDATA") or r"C:\ProgramData")
            program_dir = program_base / "Flowdow"
            data_dir = program_dir if _is_directory_writable(program_dir) else local_dir
        else:
            data_dir = local_dir
    else:
        xdg_data = Path(os.getenv("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        data_dir = xdg_data / "flowdow"

    ensure_data_dir_layout(data_dir)
    return data_dir


def load_profile_dotenv(profile: RuntimeProfile, base_dir: Path, data_dir: Path | None) -> None:
    """Loads .env strictly appropriate to the active runtime profile."""
    if profile == "prod":
        load_dotenv(base_dir / ".env")
        return

    if data_dir is not None:
        data_env = data_dir / ".env"
        if data_env.is_file():
            load_dotenv(data_env, override=False)


def _is_valid_secret(value: str, insecure_keys: frozenset[str]) -> bool:
    cleaned = (value or "").strip()
    return bool(
        cleaned
        and cleaned not in insecure_keys
        and not cleaned.startswith("django-insecure-")
        and len(cleaned) >= 50
        and len(set(cleaned)) >= 5
    )


def resolve_secret_key(
    *,
    profile: RuntimeProfile,
    debug: bool,
    data_dir: Path | None,
    explicit_secret: str,
    insecure_keys: frozenset[str],
) -> str:
    """Resolves SECRET_KEY, persisting a generated key in FLOWDOW_DATA_DIR for desktop/lan."""
    cleaned = (explicit_secret or "").strip()
    if cleaned:
        return cleaned

    if profile in ("desktop", "lan") and data_dir is not None:
        secret_file = data_dir / ".secret_key"
        if secret_file.is_file():
            existing = secret_file.read_text(encoding="utf-8").strip()
            if _is_valid_secret(existing, insecure_keys):
                return existing

        generated = secrets.token_urlsafe(48)
        try:
            fd = os.open(secret_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, generated.encode("ascii"))
            finally:
                os.close(fd)
            return generated
        except FileExistsError:
            existing = secret_file.read_text(encoding="utf-8").strip()
            if _is_valid_secret(existing, insecure_keys):
                return existing
            tmp_file = data_dir / f".secret_key.tmp.{os.getpid()}"
            tmp_file.write_text(generated, encoding="ascii")
            os.replace(tmp_file, secret_file)
            if os.name != "nt":
                os.chmod(secret_file, 0o600)
            return generated

    if debug:
        return get_random_secret_key()
    return ""


def build_logging_config(
    *,
    profile: RuntimeProfile,
    debug: bool,
    data_dir: Path | None,
) -> dict[str, Any]:
    """Builds Django LOGGING dictionary with rotating file output for desktop/lan."""
    log_level = os.getenv("LOG_LEVEL", "INFO" if not debug else "WARNING").upper()
    log_format = os.getenv("FLOWDOW_LOG_FORMAT", "standard").strip().lower()
    active_formatter = "json" if log_format == "json" else "standard"

    handlers: dict[str, Any] = {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": active_formatter,
        },
    }
    handler_names = ["console"]
    if data_dir is not None and profile in ("desktop", "lan"):
        handlers["file"] = {
            "class": "logging.handlers.RotatingFileHandler",
            "filename": str(data_dir / "logs" / "flowdow.log"),
            "maxBytes": 5 * 1024 * 1024,
            "backupCount": 5,
            "encoding": "utf-8",
            "formatter": active_formatter,
        }
        handler_names.append("file")

    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "standard": {
                "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
            },
            "json": {
                "()": "apps.core.logging.JsonLogFormatter",
            },
        },
        "handlers": handlers,
        "root": {
            "handlers": handler_names,
            "level": log_level,
        },
        "loggers": {
            "django": {
                "handlers": handler_names,
                "level": log_level,
                "propagate": False,
            },
            "django.db.backends": {
                "handlers": handler_names,
                "level": "WARNING",
                "propagate": False,
            },
            "django.security": {
                "handlers": handler_names,
                "level": "INFO",
                "propagate": False,
            },
        },
    }
