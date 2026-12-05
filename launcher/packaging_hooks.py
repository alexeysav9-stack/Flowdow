"""Installer lifecycle hooks invoked by Inno Setup before upgrade/uninstall and after update."""

from __future__ import annotations

import argparse
from pathlib import Path

from launcher.admin_ops import is_user_admin
from launcher.gui.settings_store import LauncherPrefsStore
from launcher.models import RuntimeConfig
from launcher.runtime import FlowdowRuntimeManager
from launcher.service import WindowsServiceManager


def stop_running_instances(*, project_root: Path) -> None:
    """Cleanly stops user-mode Flowdow Waitress and (when elevated) the Windows Service."""
    resolved_root = Path(project_root).resolve()
    prefs = LauncherPrefsStore().load()

    svc_mgr = WindowsServiceManager(resolved_root)
    svc_status = svc_mgr.get_status(include_firewall=False)
    if svc_status.installed and svc_status.state in ("running", "starting") and is_user_admin():
        try:
            svc_mgr.stop()
        except Exception:
            pass

    data_dir = Path(prefs.custom_data_dir) if prefs.custom_data_dir else None
    try:
        mgr = FlowdowRuntimeManager(
            RuntimeConfig(project_root=resolved_root, profile=prefs.profile, data_dir=data_dir)
        )
        if mgr.get_status().state == "running":
            mgr.stop()
    except Exception:
        pass


def restart_service_if_installed(*, project_root: Path) -> None:
    """Restarts an already-installed Automatic Windows Service cleanly after bundle upgrade."""
    resolved_root = Path(project_root).resolve()
    svc_mgr = WindowsServiceManager(resolved_root)
    svc_status = svc_mgr.get_status(include_firewall=False)
    if svc_status.installed and svc_status.start_type == "auto" and is_user_admin():
        try:
            svc_mgr.start()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Flowdow Windows Installer hooks")
    parser.add_argument("hook", choices=("stop-before-update", "post-update"))
    parser.add_argument("--project-root", required=True)
    args = parser.parse_args(argv)

    root = Path(args.project_root)
    if args.hook == "stop-before-update":
        stop_running_instances(project_root=root)
    elif args.hook == "post-update":
        restart_service_if_installed(project_root=root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
