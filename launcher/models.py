"""Configuration and status dataclasses for Flowdow launcher runtime."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from config.runtime.env import ensure_data_dir_layout, resolve_data_dir
from config.runtime.storage import assert_local_sqlite_storage
from launcher.exceptions import LauncherError
from launcher.network import DEFAULT_PORT, FALLBACK_PORT_END, FALLBACK_PORT_START

LauncherProfile = Literal["desktop", "lan"]


@dataclass(slots=True)
class RuntimeConfig:
    """Configuration describing a Flowdow runtime instance."""

    project_root: Path
    profile: LauncherProfile = "desktop"
    data_dir: Path | None = None
    preferred_port: int = DEFAULT_PORT
    fallback_port_start: int = FALLBACK_PORT_START
    fallback_port_end: int = FALLBACK_PORT_END
    threads: int = 8
    python_executable: Path = field(default_factory=lambda: Path(sys.executable))
    startup_timeout: float = 30.0
    stop_timeout: float = 10.0
    static_root: Path | None = None
    extra_env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.project_root = Path(self.project_root).resolve()
        if self.profile not in ("desktop", "lan"):
            raise LauncherError(
                f"Unsupported launcher profile {self.profile!r}. Expected 'desktop' or 'lan'."
            )
        if self.data_dir is not None:
            self.data_dir = Path(self.data_dir)
        if self.static_root is not None:
            self.static_root = Path(self.static_root)
        self.python_executable = Path(self.python_executable)

    def resolved_data_dir(self) -> Path:
        """Resolves and initializes the data directory for the active profile."""
        if self.data_dir is not None:
            raw_str = str(self.data_dir)
            if raw_str.startswith("\\\\") or raw_str.startswith("//"):
                assert_local_sqlite_storage(raw_str)
            ensure_data_dir_layout(self.data_dir)
            return self.data_dir
        prev_env = os.environ.get("FLOWDOW_DATA_DIR")
        try:
            if "FLOWDOW_DATA_DIR" in os.environ:
                del os.environ["FLOWDOW_DATA_DIR"]
            resolved = resolve_data_dir(self.profile, self.project_root)
        finally:
            if prev_env is not None:
                os.environ["FLOWDOW_DATA_DIR"] = prev_env
        if resolved is None:
            raise LauncherError("Could not resolve FLOWDOW_DATA_DIR for runtime profile.")
        return resolved


@dataclass(slots=True)
class RuntimeStatus:
    """Current operational status of the Flowdow server instance."""

    state: Literal["stopped", "running", "error"]
    profile: str
    data_dir: Path
    pid: int | None
    host: str | None
    port: int | None
    local_url: str | None
    lan_urls: list[str]
    healthy: bool
    setup_token_file: Path | None
    last_error: str | None = None
    service_active: bool = False
    database_backend: Literal["sqlite", "postgresql"] = "sqlite"


@dataclass(slots=True)
class DatabaseConfig:
    """Database engine connection settings persisted inside <FLOWDOW_DATA_DIR>/.env."""

    backend: Literal["sqlite", "postgresql"] = "sqlite"
    db_name: str = "flowdow"
    db_user: str = "flowdow"
    db_password: str = ""
    db_host: str = "localhost"
    db_port: int = 5432
    conn_max_age: int = 60


@dataclass(frozen=True, slots=True)
class ServiceStatus:
    """Operational state of the Flowdow Windows background service and firewall rule."""

    installed: bool
    state: Literal["not_installed", "stopped", "running", "starting", "stopping", "error"]
    start_type: Literal["auto", "manual", "disabled", "unknown"]
    backend: Literal["nssm", "pywin32", "none"]
    service_name: str
    display_name: str
    firewall_configured: bool | None = None
    firewall_port: int | None = None
    detail: str | None = None
