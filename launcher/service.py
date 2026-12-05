"""Windows Service registration and lifecycle manager (NSSM or pywin32 backend)."""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Literal

from launcher.exceptions import (
    ServiceBackendUnavailableError,
    ServiceError,
    ServicePermissionError,
)
from launcher.firewall import (
    CommandRunner,
    WindowsFirewallManager,
    default_command_runner,
    is_permission_denied_output,
)
from launcher.models import ServiceStatus
from launcher.process import validate_local_sqlite_target
from launcher.service_runner import (
    SERVICE_DESCRIPTION,
    SERVICE_DISPLAY_NAME,
    SERVICE_NAME,
    ServiceConfig,
    save_service_config,
    write_service_registry_config,
)

ServiceBackend = Literal["nssm", "pywin32", "none"]
ServiceStateLiteral = Literal[
    "not_installed", "stopped", "running", "starting", "stopping", "error"
]
ServiceStartTypeLiteral = Literal["auto", "manual", "disabled", "unknown"]

_SC_STATE_MAP: dict[int, ServiceStateLiteral] = {
    1: "stopped",
    2: "starting",
    3: "stopping",
    4: "running",
}
_SC_START_TYPE_MAP: dict[int, ServiceStartTypeLiteral] = {
    2: "auto",
    3: "manual",
    4: "disabled",
}


def detect_nssm_binary(project_root: Path) -> Path | None:
    """Finds bundled or system NSSM executable for zero-dependency Windows service wrapping."""
    explicit = os.getenv("FLOWDOW_NSSM_PATH", "").strip()
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return candidate

    for rel in ("nssm.exe", "tools/nssm.exe", "tools/win64/nssm.exe"):
        candidate = Path(project_root) / rel
        if candidate.is_file():
            return candidate

    found = shutil.which("nssm")
    return Path(found) if found else None


def is_pywin32_available() -> bool:
    """Returns True when pywin32 service modules are importable."""
    return (
        importlib.util.find_spec("win32serviceutil") is not None
        and importlib.util.find_spec("servicemanager") is not None
    )


def parse_sc_query_state(output: str, returncode: int) -> ServiceStateLiteral:
    """Parses sc.exe query output using locale-independent numeric Windows service states."""
    if returncode == 1060 or "1060" in output:
        return "not_installed"
    match = re.search(r"STATE\s*:\s*(\d)", output, flags=re.IGNORECASE)
    if match:
        return _SC_STATE_MAP.get(int(match.group(1)), "error")
    lowered = output.lower()
    if "running" in lowered:
        return "running"
    if "stopped" in lowered:
        return "stopped"
    return "error" if returncode != 0 else "stopped"


def parse_sc_qc_start_type(output: str) -> ServiceStartTypeLiteral:
    """Parses sc.exe qc START_TYPE using locale-independent numeric codes (2/3/4)."""
    match = re.search(r"START_TYPE\s*:\s*(\d)", output, flags=re.IGNORECASE)
    if match:
        return _SC_START_TYPE_MAP.get(int(match.group(1)), "unknown")
    lowered = output.lower()
    if "auto_start" in lowered:
        return "auto"
    if "demand_start" in lowered:
        return "manual"
    if "disabled" in lowered:
        return "disabled"
    return "unknown"


class WindowsServiceManager:
    """Installs, configures auto-start/recovery, starts, stops, and inspects FlowdowServer."""

    def __init__(
        self,
        project_root: Path,
        *,
        service_name: str = SERVICE_NAME,
        display_name: str = SERVICE_DISPLAY_NAME,
        cmd_runner: CommandRunner | None = None,
        firewall_manager: WindowsFirewallManager | None = None,
        os_name: str | None = None,
        nssm_path: Path | None = None,
        pywin32_available: bool | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.service_name = service_name
        self.display_name = display_name
        self._run = cmd_runner or default_command_runner
        self._os_name = os.name if os_name is None else os_name
        self.firewall = firewall_manager or WindowsFirewallManager(
            cmd_runner=self._run, os_name=self._os_name
        )
        self._nssm_override = nssm_path
        self._pywin32_override = pywin32_available

    @property
    def is_supported(self) -> bool:
        return self._os_name == "nt"

    def detect_backend(self) -> ServiceBackend:
        """Selects NSSM when bundled/on PATH, otherwise pywin32 ServiceFramework."""
        nssm = (
            self._nssm_override
            if self._nssm_override is not None
            else detect_nssm_binary(self.project_root)
        )
        if nssm is not None:
            return "nssm"
        has_pywin32 = (
            is_pywin32_available() if self._pywin32_override is None else self._pywin32_override
        )
        if has_pywin32:
            return "pywin32"
        return "none"

    def _run_checked(self, cmd: list[str], *, error_prefix: str) -> str:
        rc, out, err = self._run(cmd)
        if rc == 0:
            return out
        if is_permission_denied_output(rc, out, err):
            raise ServicePermissionError(
                "Administrator rights (UAC) are required for Windows service management."
            )
        detail = "\n".join(p for p in (err, out) if p.strip()).strip()
        raise ServiceError(f"{error_prefix}: {detail}")

    def get_status(self, *, include_firewall: bool = True) -> ServiceStatus:
        """Inspects installed state, SCM start type, and firewall status."""
        backend = self.detect_backend()
        fw_configured: bool | None = None
        fw_port: int | None = None
        if include_firewall and self.is_supported:
            fw = self.firewall.get_rule_status()
            fw_configured = fw.configured
            fw_port = fw.port

        if not self.is_supported:
            return ServiceStatus(
                installed=False,
                state="not_installed",
                start_type="unknown",
                backend=backend,
                service_name=self.service_name,
                display_name=self.display_name,
                firewall_configured=fw_configured,
                firewall_port=fw_port,
            )

        rc, out, err = self._run(["sc.exe", "query", self.service_name])
        state = parse_sc_query_state(f"{out}\n{err}", rc)
        installed = state != "not_installed"
        start_type: ServiceStartTypeLiteral = "unknown"
        if installed:
            rc_qc, out_qc, _ = self._run(["sc.exe", "qc", self.service_name])
            if rc_qc == 0:
                start_type = parse_sc_qc_start_type(out_qc)

        return ServiceStatus(
            installed=installed,
            state=state,
            start_type=start_type,
            backend=backend,
            service_name=self.service_name,
            display_name=self.display_name,
            firewall_configured=fw_configured,
            firewall_port=fw_port,
        )

    def _configure_scm_recovery(self) -> None:
        """Configures Automatic start and crash restart policy via Windows sc.exe."""
        self._run_checked(
            ["sc.exe", "config", self.service_name, "start=", "auto"],
            error_prefix="Failed to set service auto-start",
        )
        self._run(
            ["sc.exe", "description", self.service_name, SERVICE_DESCRIPTION],
        )
        self._run(
            [
                "sc.exe",
                "failure",
                self.service_name,
                "reset=",
                "86400",
                "actions=",
                "restart/5000/restart/15000/restart/60000",
            ]
        )
        self._run(["sc.exe", "failureflag", self.service_name, "1"])

    def _install_with_nssm(self, nssm_exe: Path, cfg: ServiceConfig, cfg_file: Path) -> None:
        py_exe = str(cfg.python_executable or sys.executable)
        logs_dir = cfg.data_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        svc_log = str(logs_dir / "service.log")
        nssm = str(nssm_exe)

        rc_q, _, _ = self._run(["sc.exe", "query", self.service_name])
        if rc_q == 1060:
            self._run_checked(
                [
                    nssm,
                    "install",
                    self.service_name,
                    py_exe,
                    "-m",
                    "launcher.service_runner",
                    "run",
                    "--config",
                    str(cfg_file),
                ],
                error_prefix="Failed to install NSSM service",
            )
        else:
            self._run_checked(
                [nssm, "set", self.service_name, "Application", py_exe],
                error_prefix="Failed to update NSSM Application",
            )
            self._run_checked(
                [
                    nssm,
                    "set",
                    self.service_name,
                    "AppParameters",
                    f'-m launcher.service_runner run --config "{cfg_file}"',
                ],
                error_prefix="Failed to update NSSM AppParameters",
            )

        settings_cmds = [
            [nssm, "set", self.service_name, "AppDirectory", str(cfg.project_root)],
            [nssm, "set", self.service_name, "DisplayName", self.display_name],
            [nssm, "set", self.service_name, "Description", SERVICE_DESCRIPTION],
            [nssm, "set", self.service_name, "Start", "SERVICE_AUTO_START"],
            [nssm, "set", self.service_name, "AppExit", "Default", "Restart"],
            [nssm, "set", self.service_name, "AppRestartDelay", "5000"],
            [nssm, "set", self.service_name, "AppStdout", svc_log],
            [nssm, "set", self.service_name, "AppStderr", svc_log],
            [nssm, "set", self.service_name, "AppRotateFiles", "1"],
        ]
        for cmd in settings_cmds:
            self._run_checked(cmd, error_prefix="Failed to configure NSSM parameter")
        self._configure_scm_recovery()

    def _install_with_pywin32(self, cfg: ServiceConfig) -> None:
        py_exe = str(cfg.python_executable or sys.executable)
        rc_q, _, _ = self._run(["sc.exe", "query", self.service_name])
        if rc_q == 1060:
            self._run_checked(
                [py_exe, "-m", "launcher.service_runner", "--startup=auto", "install"],
                error_prefix="Failed to install pywin32 service",
            )
        else:
            self._run_checked(
                [py_exe, "-m", "launcher.service_runner", "--startup=auto", "update"],
                error_prefix="Failed to update pywin32 service",
            )
        try:
            write_service_registry_config(cfg)
        except PermissionError as exc:
            raise ServicePermissionError(
                "Administrator rights (UAC) are required to write Windows service registry settings."
            ) from exc
        self._configure_scm_recovery()

    def install_or_update(self, cfg: ServiceConfig, *, start_now: bool = True) -> ServiceStatus:
        """Installs or updates FlowdowServer with Automatic start and failure recovery."""
        if not self.is_supported:
            raise ServiceError("Windows services can only be installed on Windows hosts.")

        validate_local_sqlite_target(cfg.data_dir)
        cfg_file = save_service_config(cfg)
        backend = self.detect_backend()
        if backend == "none":
            raise ServiceBackendUnavailableError(
                "Neither NSSM nor pywin32 is available. Install 'flowdow[windows]' (pywin32) "
                "or bundle nssm.exe."
            )

        current = self.get_status(include_firewall=False)
        if current.installed and current.state in ("running", "starting"):
            self.stop()

        if backend == "nssm":
            nssm_exe = self._nssm_override or detect_nssm_binary(self.project_root)
            assert nssm_exe is not None
            self._install_with_nssm(nssm_exe, cfg, cfg_file)
        else:
            self._install_with_pywin32(cfg)

        if start_now:
            return self.start()
        return self.get_status()

    def _wait_for_state(
        self, targets: tuple[ServiceStateLiteral, ...], timeout: float
    ) -> ServiceStatus:
        deadline = time.monotonic() + max(0.5, float(timeout))
        status = self.get_status(include_firewall=False)
        while status.state not in targets and time.monotonic() < deadline:
            time.sleep(0.25)
            status = self.get_status(include_firewall=False)
        return self.get_status()

    def start(self, timeout: float = 30.0) -> ServiceStatus:
        if not self.is_supported:
            raise ServiceError("Windows services are only supported on Windows.")
        current = self.get_status(include_firewall=False)
        if not current.installed:
            raise ServiceError("FlowdowServer service is not installed.")
        if current.state == "running":
            return self.get_status()
        self._run_checked(
            ["sc.exe", "start", self.service_name], error_prefix="Failed to start service"
        )
        status = self._wait_for_state(("running", "error", "stopped"), timeout)
        if status.state != "running":
            raise ServiceError(
                f"Service did not reach 'running' state cleanly (state={status.state})."
            )
        return status

    def stop(self, timeout: float = 20.0) -> ServiceStatus:
        if not self.is_supported:
            return self.get_status(include_firewall=False)
        current = self.get_status(include_firewall=False)
        if not current.installed or current.state == "stopped":
            return self.get_status()
        self._run_checked(
            ["sc.exe", "stop", self.service_name], error_prefix="Failed to stop service"
        )
        return self._wait_for_state(("stopped", "not_installed"), timeout)

    def restart(self, timeout: float = 30.0) -> ServiceStatus:
        self.stop(timeout=min(20.0, timeout))
        return self.start(timeout=timeout)

    def uninstall(self) -> ServiceStatus:
        if not self.is_supported:
            return self.get_status(include_firewall=False)
        current = self.get_status(include_firewall=False)
        if not current.installed:
            return self.get_status()
        if current.state in ("running", "starting"):
            self.stop()
        self._run_checked(
            ["sc.exe", "delete", self.service_name], error_prefix="Failed to delete service"
        )
        return self._wait_for_state(("not_installed",), timeout=10.0)
