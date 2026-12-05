"""Helpers coordinating Windows Service, Firewall, UAC escalation, and DB settings."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Literal

from launcher.admin_ops import AdminAction, AdminOpResult, run_elevated_admin_op
from launcher.db_config import save_database_config, validate_database_config
from launcher.diagnostics import probe_health
from launcher.exceptions import LauncherError, ServicePermissionError
from launcher.models import DatabaseConfig, RuntimeStatus, ServiceStatus
from launcher.network import build_access_urls
from launcher.process import read_runtime_state
from launcher.runtime import FlowdowRuntimeManager
from launcher.service import WindowsServiceManager

AdminRunnerFn = Callable[..., AdminOpResult]


def run_admin_action_with_fallback(
    action: AdminAction,
    *,
    manager: FlowdowRuntimeManager,
    service_manager: WindowsServiceManager,
    preferred_port: int,
    admin_runner: AdminRunnerFn | None = None,
) -> AdminOpResult:
    """Runs an admin operation using injected runner or single-UAC Windows elevation."""
    runner = admin_runner or run_elevated_admin_op
    kwargs: dict[str, Any] = {
        "project_root": manager.config.project_root,
        "data_dir": manager.data_dir,
        "port": int(preferred_port),
        "python_executable": manager.config.python_executable,
        "static_root": manager.config.static_root,
    }
    if admin_runner is None:
        kwargs["service_manager"] = service_manager
        kwargs["firewall_manager"] = service_manager.firewall
    return runner(action, **kwargs)


def control_service_lifecycle(
    op: Literal["start", "stop", "restart"],
    *,
    manager: FlowdowRuntimeManager,
    service_manager: WindowsServiceManager,
    preferred_port: int,
    admin_runner: AdminRunnerFn | None = None,
) -> None:
    """Starts, stops, or restarts the installed Windows Service, elevating cleanly if denied."""
    try:
        if op == "start":
            service_manager.start()
        elif op == "stop":
            service_manager.stop()
        else:
            service_manager.restart()
    except ServicePermissionError as exc:
        action: AdminAction = (
            "service-start"
            if op == "start"
            else "service-stop"
            if op == "stop"
            else "service-restart"
        )
        res = run_admin_action_with_fallback(
            action,
            manager=manager,
            service_manager=service_manager,
            preferred_port=preferred_port,
            admin_runner=admin_runner,
        )
        if not res.ok:
            raise LauncherError(res.message) from exc


def enrich_runtime_status_with_service(
    status: RuntimeStatus,
    *,
    manager: FlowdowRuntimeManager,
    service_status: ServiceStatus,
    database_backend: Literal["sqlite", "postgresql"],
    preferred_port: int,
    profile: Literal["desktop", "lan"],
) -> RuntimeStatus:
    """Merges active Windows Service & DB backend state into RuntimeStatus for GUI/diagnostics."""
    status.database_backend = database_backend
    status.service_active = service_status.installed and service_status.state in (
        "running",
        "starting",
    )

    if service_status.installed and service_status.state == "running" and status.state != "running":
        state_data = read_runtime_state(manager.state_file)
        active_port = int(state_data.get("port") or service_status.firewall_port or preferred_port)
        active_profile = str(state_data.get("profile") or profile)
        local_url, lan_urls = build_access_urls(active_profile, active_port)
        health = probe_health(active_port, timeout=1.0)
        status.state = "running"
        status.profile = active_profile
        status.host = "0.0.0.0" if active_profile == "lan" else "127.0.0.1"
        status.port = active_port
        status.local_url = local_url
        status.lan_urls = lan_urls
        status.healthy = health.healthy
        status.last_error = None
    return status


def apply_db_and_port_changes(
    *,
    db_config: DatabaseConfig,
    preferred_port: int,
    was_service: bool,
    was_running: bool,
    controller: Any,
) -> tuple[bool, str | None]:
    """Stops active server, persists DB + port settings, and restarts/re-provisions cleanly."""
    validate_database_config(db_config)
    if was_running:
        if was_service:
            control_service_lifecycle(
                "stop",
                manager=controller.manager,
                service_manager=controller.service_manager,
                preferred_port=controller.prefs.preferred_port,
                admin_runner=controller._admin_runner,
            )
        else:
            controller.manager.stop()

    save_database_config(controller.manager.data_dir, db_config)
    controller.prefs.preferred_port = int(preferred_port)
    controller.prefs_store.save(controller.prefs)
    controller._rebuild_manager()

    if was_service:
        admin_res = run_admin_action_with_fallback(
            "provision-lan",
            manager=controller.manager,
            service_manager=controller.service_manager,
            preferred_port=controller.prefs.preferred_port,
            admin_runner=controller._admin_runner,
        )
        if not admin_res.ok:
            return False, admin_res.message
    elif was_running:
        controller.manager.start(profile=controller.prefs.profile)

    return True, None


def format_service_summary(service_status: ServiceStatus, t_fn: Callable[..., str]) -> str:
    """Formats concise human-readable service and firewall summary for ControlPanelView."""
    if not service_status.installed:
        return t_fn("svc_not_installed")
    if service_status.state == "running":
        svc_part = (
            t_fn("svc_running_auto")
            if service_status.start_type == "auto"
            else t_fn("svc_running_manual")
        )
    else:
        svc_part = t_fn("svc_stopped")
    if service_status.firewall_configured and service_status.firewall_port:
        fw_part = t_fn("svc_firewall_ok", service_status.firewall_port)
        return f"{svc_part} | {fw_part}"
    if service_status.firewall_port is not None:
        return f"{svc_part} | {t_fn('svc_firewall_missing', service_status.firewall_port)}"
    return svc_part
