"""Runtime lifecycle manager for starting, migrating, monitoring, and stopping Flowdow."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any

from launcher.diagnostics import probe_health, read_log_tail
from launcher.exceptions import LauncherError, ServerAlreadyRunningError, ServerStartupError
from launcher.models import LauncherProfile, RuntimeConfig, RuntimeStatus
from launcher.network import build_access_urls, find_available_port, is_port_available
from launcher.process import (
    build_runtime_env,
    is_pid_running,
    read_runtime_state,
    run_django_migrations,
    terminate_managed_process,
    validate_local_sqlite_target,
    write_runtime_state,
)


class FlowdowRuntimeManager:
    """Manages migrations, port binding, Waitress lifecycle, and state persistence."""

    def __init__(self, config: RuntimeConfig) -> None:
        self.config = config
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_handle: IO[bytes] | None = None

    @property
    def data_dir(self) -> Path:
        return self.config.resolved_data_dir()

    @property
    def state_file(self) -> Path:
        return self.data_dir / "runtime_state.json"

    @property
    def server_log_file(self) -> Path:
        return self.data_dir / "logs" / "server.log"

    def _close_log_handle(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None

    def _build_env(self, *, profile: str, port: int | None = None) -> dict[str, str]:
        return build_runtime_env(
            profile=profile,
            data_dir=self.data_dir,
            port=port,
            static_root=self.config.static_root,
            extra_env=self.config.extra_env,
        )

    def run_migrations(self, *, profile: str | None = None, timeout: float = 120.0) -> str:
        """Runs Django database migrations prior to HTTP startup with clear lock diagnostics."""
        target_profile = profile or self.config.profile
        env = self._build_env(profile=target_profile)
        return run_django_migrations(
            python_executable=self.config.python_executable,
            project_root=self.config.project_root,
            data_dir=self.data_dir,
            env=env,
            timeout=timeout,
        )

    def _active_pid(self) -> int | None:
        if self._proc is not None and self._proc.poll() is None:
            return int(self._proc.pid)
        state = read_runtime_state(self.state_file)
        raw_pid = state.get("pid")
        if isinstance(raw_pid, int) and is_pid_running(raw_pid):
            return raw_pid
        return None

    def get_status(self) -> RuntimeStatus:
        """Inspects current runtime process, port health, and setup token state."""
        data_dir = self.data_dir
        state = read_runtime_state(self.state_file)
        pid = self._active_pid()
        token_path = data_dir / ".setup_token"
        setup_token_file = token_path if token_path.is_file() else None

        if pid is None:
            if state.get("pid") is not None:
                write_runtime_state(
                    self.state_file,
                    {
                        "pid": None,
                        "profile": state.get("profile", self.config.profile),
                        "host": None,
                        "port": None,
                        "last_error": state.get("last_error"),
                    },
                )
            return RuntimeStatus(
                state="error" if state.get("last_error") else "stopped",
                profile=str(state.get("profile", self.config.profile)),
                data_dir=data_dir,
                pid=None,
                host=None,
                port=None,
                local_url=None,
                lan_urls=[],
                healthy=False,
                setup_token_file=setup_token_file,
                last_error=state.get("last_error"),
            )

        active_profile = str(state.get("profile", self.config.profile))
        active_host = str(state.get("host", "127.0.0.1"))
        active_port = int(state.get("port") or self.config.preferred_port)
        health = probe_health(active_port, timeout=1.5)
        local_url, lan_urls = build_access_urls(active_profile, active_port)
        return RuntimeStatus(
            state="running",
            profile=active_profile,
            data_dir=data_dir,
            pid=pid,
            host=active_host,
            port=active_port,
            local_url=local_url,
            lan_urls=lan_urls,
            healthy=health.healthy,
            setup_token_file=setup_token_file,
            last_error=None,
        )

    def _spawn_waitress(self, *, profile: LauncherProfile, bind_host: str, port: int) -> Any:
        if self.server_log_file.is_file():
            try:
                shutil.copy2(
                    self.server_log_file, self.server_log_file.with_name("server.prev.log")
                )
            except OSError:
                pass
        self._close_log_handle()
        self.server_log_file.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = open(self.server_log_file, "wb")

        cmd = [
            str(self.config.python_executable),
            "manage.py",
            "run_waitress",
            "--host",
            bind_host,
            "--port",
            str(port),
            "--threads",
            str(self.config.threads),
            "--skip-migrate",
        ]
        popen_kwargs: dict[str, Any] = {
            "cwd": self.config.project_root,
            "env": self._build_env(profile=profile, port=port),
            "stdin": subprocess.DEVNULL,
            "stdout": self._log_handle,
            "stderr": subprocess.STDOUT,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
        else:
            popen_kwargs["start_new_session"] = True
        return subprocess.Popen(cmd, **popen_kwargs)

    def _record_startup_failure(self, *, profile: str, err_msg: str) -> None:
        write_runtime_state(
            self.state_file,
            {"pid": None, "profile": profile, "host": None, "port": None, "last_error": err_msg},
        )
        raise ServerStartupError(err_msg)

    def start(
        self,
        *,
        profile: LauncherProfile | None = None,
        preferred_port: int | None = None,
        run_migrations: bool = True,
    ) -> RuntimeStatus:
        """Starts Flowdow Waitress server cleanly with port discovery, migrations, and health wait."""
        target_profile: LauncherProfile = profile or self.config.profile
        if target_profile not in ("desktop", "lan"):
            raise LauncherError(
                f"Unsupported launcher profile {target_profile!r}. Expected 'desktop' or 'lan'."
            )

        current = self.get_status()
        if current.state == "running" and current.pid is not None:
            if current.profile == target_profile:
                return current
            raise ServerAlreadyRunningError(
                f"Flowdow is already running in '{current.profile}' mode (PID {current.pid}). "
                "Stop or restart the instance before switching profiles."
            )

        self.config.profile = target_profile
        validate_local_sqlite_target(self.data_dir)
        if run_migrations:
            self.run_migrations(profile=target_profile)

        bind_host = "0.0.0.0" if target_profile == "lan" else "127.0.0.1"
        port = find_available_port(
            host=bind_host,
            preferred_port=preferred_port or self.config.preferred_port,
            fallback_start=self.config.fallback_port_start,
            fallback_end=self.config.fallback_port_end,
        )

        proc = self._spawn_waitress(profile=target_profile, bind_host=bind_host, port=port)
        self._proc = proc
        write_runtime_state(
            self.state_file,
            {
                "pid": proc.pid,
                "profile": target_profile,
                "host": bind_host,
                "port": port,
                "started_at": datetime.now(UTC).isoformat(),
                "last_error": None,
            },
        )

        deadline = time.monotonic() + float(self.config.startup_timeout)
        while time.monotonic() < deadline:
            exit_code = proc.poll()
            if exit_code is not None:
                self._close_log_handle()
                self._proc = None
                tail = read_log_tail(self.server_log_file, max_lines=40)
                self._record_startup_failure(
                    profile=target_profile,
                    err_msg=f"Flowdow server exited prematurely (exit code {exit_code}).\n{tail}".strip(),
                )
            if probe_health(port, timeout=1.0).healthy:
                return self.get_status()
            time.sleep(0.2)

        tail = read_log_tail(self.server_log_file, max_lines=40)
        self.stop()
        self._record_startup_failure(
            profile=target_profile,
            err_msg=(
                f"Flowdow server failed health check within {self.config.startup_timeout:.0f}s.\n{tail}"
            ).strip(),
        )
        return self.get_status()  # unreachable

    def stop(self) -> RuntimeStatus:
        """Stops the managed Flowdow Waitress process cleanly and releases port/DB handles."""
        state = read_runtime_state(self.state_file)
        pid = self._active_pid()
        last_port = state.get("port")
        last_host = str(state.get("host") or "127.0.0.1")

        if pid is not None:
            terminate_managed_process(pid, proc=self._proc, stop_timeout=self.config.stop_timeout)
            self._proc = None

        self._close_log_handle()
        if isinstance(last_port, int) and 1 <= last_port <= 65535:
            port_deadline = time.monotonic() + 2.0
            while time.monotonic() < port_deadline and not is_port_available(last_host, last_port):
                time.sleep(0.1)

        write_runtime_state(
            self.state_file,
            {
                "pid": None,
                "profile": state.get("profile", self.config.profile),
                "host": None,
                "port": None,
                "last_error": state.get("last_error"),
            },
        )
        return self.get_status()

    def restart(
        self,
        *,
        profile: LauncherProfile | None = None,
        preferred_port: int | None = None,
        run_migrations: bool = True,
    ) -> RuntimeStatus:
        """Restarts the managed server cleanly, optionally switching runtime profile or port."""
        self.stop()
        return self.start(
            profile=profile,
            preferred_port=preferred_port,
            run_migrations=run_migrations,
        )
