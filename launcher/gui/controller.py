"""Headless-testable application controller backing the Flowdow GUI and tray."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from config.runtime.version import resolve_app_version
from launcher.backup import BackupInfo, BackupService
from launcher.db_config import check_database_connection, load_database_config
from launcher.diagnostics import collect_diagnostics
from launcher.exceptions import LauncherError
from launcher.firewall import WindowsFirewallManager
from launcher.gui.i18n import get_text
from launcher.gui.os_actions import open_path_in_os_explorer
from launcher.gui.service_actions import (
    AdminRunnerFn,
    apply_db_and_port_changes,
    control_service_lifecycle,
    enrich_runtime_status_with_service,
    run_admin_action_with_fallback,
)
from launcher.gui.settings_store import LauncherPreferences, LauncherPrefsStore, OpenMode
from launcher.gui.webview_host import open_flowdow_url
from launcher.models import (
    DatabaseConfig,
    LauncherProfile,
    RuntimeConfig,
    RuntimeStatus,
    ServiceStatus,
)
from launcher.runtime import FlowdowRuntimeManager
from launcher.service import WindowsServiceManager


@dataclass(slots=True)
class ActionResult:
    """Outcome of a user-initiated launcher action."""

    ok: bool
    message: str
    status: RuntimeStatus | None = None
    data: Any = None


class LauncherController:
    """Coordinates FlowdowRuntimeManager, Windows Service, Firewall, DB config, and UI state."""

    def __init__(
        self,
        *,
        project_root: Path,
        prefs_store: LauncherPrefsStore | None = None,
        static_root: Path | None = None,
        url_opener: Callable[[str, bool], str] | None = None,
        folder_opener: Callable[[Path], None] | None = None,
        on_status_changed: Callable[[RuntimeStatus], None] | None = None,
        firewall_manager: WindowsFirewallManager | None = None,
        service_manager: WindowsServiceManager | None = None,
        admin_op_runner: AdminRunnerFn | None = None,
    ) -> None:
        self.project_root = Path(project_root).resolve()
        self.prefs_store = prefs_store or LauncherPrefsStore()
        self.prefs: LauncherPreferences = self.prefs_store.load()
        self.static_root = Path(static_root) if static_root is not None else None
        self._url_opener = url_opener
        self._folder_opener = folder_opener or open_path_in_os_explorer
        self._on_status_changed = on_status_changed
        self._lock = threading.Lock()
        self.manager = FlowdowRuntimeManager(self._build_runtime_config(self.prefs))
        self.firewall_manager = firewall_manager or WindowsFirewallManager()
        self.service_manager = service_manager or WindowsServiceManager(
            self.project_root, firewall_manager=self.firewall_manager
        )
        self._admin_runner = admin_op_runner

    def _build_runtime_config(self, prefs: LauncherPreferences) -> RuntimeConfig:
        data_dir = Path(prefs.custom_data_dir) if prefs.custom_data_dir else None
        return RuntimeConfig(
            project_root=self.project_root,
            profile=prefs.profile,
            data_dir=data_dir,
            preferred_port=prefs.preferred_port,
            static_root=self.static_root,
        )

    def _rebuild_manager(self) -> None:
        self.manager = FlowdowRuntimeManager(self._build_runtime_config(self.prefs))

    def _status_unlocked(self) -> RuntimeStatus:
        raw = self.manager.get_status()
        svc_status = self.service_manager.get_status(include_firewall=False)
        db_cfg = load_database_config(self.manager.data_dir)
        return enrich_runtime_status_with_service(
            raw,
            manager=self.manager,
            service_status=svc_status,
            database_backend=db_cfg.backend,
            preferred_port=self.prefs.preferred_port,
            profile=self.prefs.profile,
        )

    def t(self, key: str, *args: object) -> str:
        return get_text(self.prefs.language, key, *args)

    def _notify(self, status: RuntimeStatus) -> None:
        if self._on_status_changed is not None:
            try:
                self._on_status_changed(status)
            except Exception:
                pass

    def mode_label(self, profile: str | None = None) -> str:
        active = profile or self.prefs.profile
        return self.t("mode_lan_short" if active == "lan" else "mode_desktop_short")

    def set_language(self, language: Literal["ru", "en"]) -> LauncherPreferences:
        self.prefs.language = "en" if language == "en" else "ru"
        self.prefs_store.save(self.prefs)
        return self.prefs

    def set_open_mode(self, open_mode: OpenMode) -> LauncherPreferences:
        self.prefs.open_mode = "webview" if open_mode == "webview" else "browser"
        self.prefs_store.save(self.prefs)
        return self.prefs

    def set_minimize_to_tray(self, enabled: bool) -> LauncherPreferences:
        self.prefs.minimize_to_tray = bool(enabled)
        self.prefs_store.save(self.prefs)
        return self.prefs

    def is_service_managed(self) -> bool:
        return self.service_manager.get_status(include_firewall=False).installed

    def get_service_status(self) -> ServiceStatus:
        return self.service_manager.get_status()

    def refresh_status(self) -> RuntimeStatus:
        status = self._status_unlocked()
        self._notify(status)
        return status

    def select_mode_and_start(
        self, profile: LauncherProfile, *, open_app: bool = False
    ) -> ActionResult:
        """Persists first-run mode choice and starts (or switches to) that runtime profile."""
        with self._lock:
            prev = self.prefs.profile
            self.prefs.profile = profile
            self.prefs.mode_selected = True
            self.prefs_store.save(self.prefs)
            try:
                if self.is_service_managed():
                    control_service_lifecycle(
                        "start",
                        manager=self.manager,
                        service_manager=self.service_manager,
                        preferred_port=self.prefs.preferred_port,
                        admin_runner=self._admin_runner,
                    )
                    status = self._status_unlocked()
                elif self.manager.get_status().state == "running" and prev != profile:
                    status = self.manager.restart(profile=profile)
                else:
                    self._rebuild_manager()
                    status = self.manager.start(profile=profile)
                status.database_backend = load_database_config(self.manager.data_dir).backend
                self._notify(status)
            except LauncherError as exc:
                err_status = self._status_unlocked()
                self._notify(err_status)
                return ActionResult(ok=False, message=str(exc), status=err_status)

        if open_app and status.local_url:
            self.open_app(status=status)
        return ActionResult(
            ok=True, message=self.t("msg_started", self.mode_label(profile)), status=status
        )

    def _run_server_op(self, op: Literal["start", "stop", "restart"], msg_key: str) -> ActionResult:
        with self._lock:
            try:
                if self.is_service_managed():
                    control_service_lifecycle(
                        op,
                        manager=self.manager,
                        service_manager=self.service_manager,
                        preferred_port=self.prefs.preferred_port,
                        admin_runner=self._admin_runner,
                    )
                    status = self._status_unlocked()
                else:
                    fn = getattr(self.manager, op)
                    status = fn() if op == "stop" else fn(profile=self.prefs.profile)
                    status.database_backend = load_database_config(self.manager.data_dir).backend
                self._notify(status)
                msg = (
                    self.t(msg_key)
                    if msg_key == "msg_stopped"
                    else self.t(msg_key, self.mode_label(status.profile))
                )
                return ActionResult(ok=True, message=msg, status=status)
            except LauncherError as exc:
                err_status = self._status_unlocked()
                self._notify(err_status)
                return ActionResult(ok=False, message=str(exc), status=err_status)

    def start_server(self) -> ActionResult:
        return self._run_server_op("start", "msg_started")

    def stop_server(self) -> ActionResult:
        return self._run_server_op("stop", "msg_stopped")

    def restart_server(self) -> ActionResult:
        return self._run_server_op("restart", "msg_restarted")

    def switch_mode(self, new_profile: LauncherProfile) -> ActionResult:
        """Switches between 'desktop' and 'lan' mode, cleaning up LAN service if returning desktop."""
        with self._lock:
            was_service = self.is_service_managed()
            if was_service and new_profile == "desktop":
                res = run_admin_action_with_fallback(
                    "remove-lan",
                    manager=self.manager,
                    service_manager=self.service_manager,
                    preferred_port=self.prefs.preferred_port,
                    admin_runner=self._admin_runner,
                )
                if not res.ok:
                    return ActionResult(
                        ok=False, message=res.message, status=self._status_unlocked()
                    )
            was_running = self._status_unlocked().state == "running"
            self.prefs.profile = new_profile
            self.prefs.mode_selected = True
            self.prefs_store.save(self.prefs)
            try:
                if was_running or (was_service and new_profile == "desktop"):
                    status = self.manager.restart(profile=new_profile)
                else:
                    self._rebuild_manager()
                    status = self._status_unlocked()
                status.database_backend = load_database_config(self.manager.data_dir).backend
                self._notify(status)
                return ActionResult(
                    ok=True,
                    message=self.t("msg_mode_switched", self.mode_label(new_profile)),
                    status=status,
                )
            except LauncherError as exc:
                err_status = self._status_unlocked()
                self._notify(err_status)
                return ActionResult(ok=False, message=str(exc), status=err_status)

    def get_primary_team_url(self, status: RuntimeStatus | None = None) -> str | None:
        current = status or self._status_unlocked()
        return (
            current.lan_urls[0]
            if (current.profile == "lan" and current.lan_urls)
            else current.local_url
        )

    def read_setup_token(self, status: RuntimeStatus | None = None) -> str | None:
        current = status or self._status_unlocked()
        token_file = current.setup_token_file
        if token_file is None or not token_file.is_file():
            return None
        try:
            return token_file.read_text(encoding="utf-8").strip() or None
        except OSError:
            return None

    def open_app(self, *, status: RuntimeStatus | None = None) -> ActionResult:
        current = status or self._status_unlocked()
        if current.state != "running" or not current.local_url:
            res = self.start_server()
            if not res.ok or res.status is None or not res.status.local_url:
                return ActionResult(ok=False, message=res.message or self.t("err_not_running"))
            current = res.status
        prefer_native = self.prefs.profile == "desktop" and self.prefs.open_mode == "webview"
        assert current.local_url is not None
        backend = (
            self._url_opener(current.local_url, prefer_native)
            if self._url_opener is not None
            else open_flowdow_url(
                current.local_url,
                prefer_native=prefer_native,
                python_executable=self.manager.config.python_executable,
                project_root=self.project_root,
            )
        )
        return ActionResult(ok=True, message=current.local_url, status=current, data=backend)

    def create_backup(self, output_path: Path | None = None) -> ActionResult:
        with self._lock:
            try:
                info: BackupInfo = BackupService.create_backup(
                    self.manager.data_dir,
                    output_path=output_path,
                    profile=self.prefs.profile,
                    app_version=resolve_app_version(self.project_root),
                )
                return ActionResult(
                    ok=True,
                    message=self.t("msg_backup_created", str(info.archive_path)),
                    status=self._status_unlocked(),
                    data=info,
                )
            except LauncherError as exc:
                return ActionResult(ok=False, message=str(exc), status=self._status_unlocked())

    def restore_backup(self, archive_path: Path) -> ActionResult:
        with self._lock:
            svc_was_running = (
                self.is_service_managed()
                and self.service_manager.get_status(include_firewall=False).state == "running"
            )
            try:
                if svc_was_running:
                    control_service_lifecycle(
                        "stop",
                        manager=self.manager,
                        service_manager=self.service_manager,
                        preferred_port=self.prefs.preferred_port,
                        admin_runner=self._admin_runner,
                    )
                manifest = BackupService.restore_backup(
                    archive_path,
                    self.manager.data_dir,
                    runtime_manager=None if svc_was_running else self.manager,
                )
                if svc_was_running:
                    control_service_lifecycle(
                        "start",
                        manager=self.manager,
                        service_manager=self.service_manager,
                        preferred_port=self.prefs.preferred_port,
                        admin_runner=self._admin_runner,
                    )
                status = self._status_unlocked()
                self._notify(status)
                return ActionResult(
                    ok=True, message=self.t("msg_backup_restored"), status=status, data=manifest
                )
            except LauncherError as exc:
                status = self._status_unlocked()
                self._notify(status)
                return ActionResult(ok=False, message=str(exc), status=status)

    def load_db_config(self) -> DatabaseConfig:
        return load_database_config(self.manager.data_dir)

    def test_db_config(self, db_config: DatabaseConfig) -> ActionResult:
        try:
            ok, info = check_database_connection(db_config, data_dir=self.manager.data_dir)
            msg = self.t("adv_db_ok", info) if ok else info
            return ActionResult(ok=ok, message=msg, status=self._status_unlocked())
        except LauncherError as exc:
            return ActionResult(ok=False, message=str(exc), status=self._status_unlocked())

    def apply_advanced_settings(
        self, *, preferred_port: int, db_config: DatabaseConfig
    ) -> ActionResult:
        with self._lock:
            try:
                ok, err_msg = apply_db_and_port_changes(
                    db_config=db_config,
                    preferred_port=preferred_port,
                    was_service=self.is_service_managed(),
                    was_running=self._status_unlocked().state == "running",
                    controller=self,
                )
                status = self._status_unlocked()
                self._notify(status)
                if not ok:
                    return ActionResult(ok=False, message=err_msg or "Failed.", status=status)
                return ActionResult(
                    ok=True,
                    message=self.t("adv_db_saved", self.prefs.preferred_port, db_config.backend),
                    status=status,
                )
            except LauncherError as exc:
                status = self._status_unlocked()
                self._notify(status)
                return ActionResult(ok=False, message=str(exc), status=status)

    def provision_lan_service(self) -> ActionResult:
        with self._lock:
            try:
                if not self.is_service_managed() and self.manager.get_status().state == "running":
                    self.manager.stop()
                self.prefs.profile = "lan"
                self.prefs.mode_selected = True
                self.prefs_store.save(self.prefs)
                self._rebuild_manager()
                res = run_admin_action_with_fallback(
                    "provision-lan",
                    manager=self.manager,
                    service_manager=self.service_manager,
                    preferred_port=self.prefs.preferred_port,
                    admin_runner=self._admin_runner,
                )
                status = self._status_unlocked()
                self._notify(status)
                if not res.ok:
                    return ActionResult(ok=False, message=res.message, status=status, data=res)
                return ActionResult(
                    ok=True,
                    message=self.t("msg_service_provisioned", self.prefs.preferred_port),
                    status=status,
                    data=res,
                )
            except LauncherError as exc:
                status = self._status_unlocked()
                self._notify(status)
                return ActionResult(ok=False, message=str(exc), status=status)

    def remove_lan_service(self) -> ActionResult:
        with self._lock:
            try:
                res = run_admin_action_with_fallback(
                    "remove-lan",
                    manager=self.manager,
                    service_manager=self.service_manager,
                    preferred_port=self.prefs.preferred_port,
                    admin_runner=self._admin_runner,
                )
                status = self._status_unlocked()
                self._notify(status)
                if not res.ok:
                    return ActionResult(ok=False, message=res.message, status=status, data=res)
                return ActionResult(
                    ok=True, message=self.t("msg_service_removed"), status=status, data=res
                )
            except LauncherError as exc:
                status = self._status_unlocked()
                self._notify(status)
                return ActionResult(ok=False, message=str(exc), status=status)

    def open_folder(self, which: Literal["data", "logs", "backups"]) -> ActionResult:
        data_dir = self.manager.data_dir
        target = {"data": data_dir, "logs": data_dir / "logs", "backups": data_dir / "backups"}[
            which
        ]
        try:
            self._folder_opener(target)
            return ActionResult(ok=True, message=self.t("msg_folder_opened", str(target)))
        except OSError as exc:
            return ActionResult(ok=False, message=str(exc))

    def collect_diagnostics_report(self) -> str:
        status = self._status_unlocked()
        snapshot = collect_diagnostics(self.manager.config, status=status)
        snapshot["service_status"] = asdict(self.service_manager.get_status())
        return json.dumps(snapshot, indent=2, ensure_ascii=False, default=str)

    def shutdown_on_exit(self) -> RuntimeStatus:
        """Stops standalone server on exit while preserving background Windows Service 24/7."""
        if self.is_service_managed():
            return self.refresh_status()
        return self.stop_server().status or self.refresh_status()
