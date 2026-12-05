"""Tests for Stage 4: Windows Service, Windows Firewall, single-UAC helper, and external PostgreSQL config."""

from __future__ import annotations

import base64
import json
import threading
import time
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from launcher import admin_ops
from launcher.backup import BackupService
from launcher.db_config import (
    check_database_connection,
    load_database_config,
    save_database_config,
    validate_database_config,
)
from launcher.diagnostics import collect_diagnostics
from launcher.exceptions import (
    DatabaseConfigError,
    FirewallError,
    ServiceBackendUnavailableError,
    ServicePermissionError,
)
from launcher.firewall import FIREWALL_RULE_NAME, FirewallRuleStatus, WindowsFirewallManager
from launcher.gui.controller import LauncherController
from launcher.gui.i18n import MESSAGES
from launcher.gui.service_actions import format_service_summary
from launcher.gui.settings_store import LauncherPreferences, LauncherPrefsStore
from launcher.models import DatabaseConfig, RuntimeConfig, RuntimeStatus, ServiceStatus
from launcher.service import WindowsServiceManager, parse_sc_qc_start_type, parse_sc_query_state
from launcher.service_runner import (
    SERVICE_NAME,
    FlowdowServiceRunner,
    ServiceConfig,
    load_service_config,
    save_service_config,
)

BASE_DIR = Path(__file__).resolve().parent.parent


def test_db_config_roundtrip_validation_and_diagnostics_masking(tmp_path: Path):
    """External PostgreSQL .env settings preserve unrelated keys, validate secrets, and never leak passwords."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    env_file = data_dir / ".env"
    env_file.write_text(
        "# Operator notes\nFLOWDOW_LAN_REMOTE_SETUP=localhost_only\nCUSTOM_FLAG=keep_me\n",
        encoding="utf-8",
    )

    assert load_database_config(data_dir).backend == "sqlite"

    # Reject insecure or malformed PostgreSQL parameters
    for bad_pw in ("", "flowdow", "flowdow_secure_password", "postgres", "password", "admin"):
        with pytest.raises(DatabaseConfigError):
            validate_database_config(DatabaseConfig(backend="postgresql", db_password=bad_pw))
    with pytest.raises(DatabaseConfigError):
        validate_database_config(
            DatabaseConfig(backend="postgresql", db_port=70000, db_password="Str0ng#Password!1")
        )
    with pytest.raises(DatabaseConfigError):
        save_database_config(
            data_dir,
            DatabaseConfig(
                backend="postgresql",
                db_host="pg.local\nMALICIOUS=1",
                db_password="Str0ng#Password!1",
            ),
        )

    special_pw = 'S3cr#t"Pass$ with spaces!'
    pg_cfg = DatabaseConfig(
        backend="postgresql",
        db_host="db.corp.local",
        db_port=5433,
        db_name="flowdow_prod",
        db_user="flowdow_svc",
        db_password=special_pw,
        conn_max_age=120,
    )
    save_database_config(data_dir, pg_cfg)
    reloaded = load_database_config(data_dir)
    assert reloaded == pg_cfg

    env_text = env_file.read_text(encoding="utf-8")
    assert "# Operator notes" in env_text
    assert "FLOWDOW_LAN_REMOTE_SETUP=localhost_only" in env_text
    assert "CUSTOM_FLAG=keep_me" in env_text

    # Test connection against mocked psycopg (success + secret masking on error)
    fake_cursor = MagicMock()
    fake_cursor.fetchone.side_effect = [(1,), ("16.4 (Debian)",)]
    fake_cursor.__enter__ = lambda s: s
    fake_cursor.__exit__ = lambda s, *a: None
    fake_conn = MagicMock()
    fake_conn.cursor.return_value = fake_cursor

    with patch.dict(
        "sys.modules", {"psycopg": SimpleNamespace(connect=MagicMock(return_value=fake_conn))}
    ):
        ok, info = check_database_connection(pg_cfg, data_dir=data_dir)
        assert ok is True
        assert "16.4" in info

    failing_connect = MagicMock(side_effect=RuntimeError(f"auth failed using {special_pw}"))
    with patch.dict("sys.modules", {"psycopg": SimpleNamespace(connect=failing_connect)}):
        ok, msg = check_database_connection(pg_cfg, data_dir=data_dir)
        assert ok is False
        assert special_pw not in msg
        assert "***" in msg

    # Diagnostics report PostgreSQL metadata safely without DB_PASSWORD or missing SQLite error
    diag = collect_diagnostics(
        RuntimeConfig(project_root=BASE_DIR, profile="lan", data_dir=data_dir)
    )
    assert diag["database_backend"] == "postgresql"
    assert diag["database_host"] == "db.corp.local"
    assert diag["database_port"] == 5433
    assert diag["database_name"] == "flowdow_prod"
    assert diag["sqlite_journal_mode"] is None
    assert diag["db_exists"] is None
    assert special_pw not in json.dumps(diag)

    # Switching back to SQLite clears PG keys while keeping unrelated keys
    save_database_config(data_dir, DatabaseConfig(backend="sqlite"))
    assert load_database_config(data_dir).backend == "sqlite"
    after_env = env_file.read_text(encoding="utf-8")
    assert "DB_PASSWORD" not in after_env
    assert "CUSTOM_FLAG=keep_me" in after_env


def test_windows_firewall_manager_powershell_netsh_and_permissions():
    """Firewall manager enforces Private,Domain TCP rules, supports netsh fallback, and catches UAC denials."""
    non_win = WindowsFirewallManager(os_name="posix")
    assert non_win.is_supported is False
    assert non_win.ensure_lan_rule(8000).supported is False

    # Decode PowerShell script and inspect Private,Domain parameters
    calls: list[list[str]] = []

    def ps_ok_runner(cmd: list[str]) -> tuple[int, str, str]:
        calls.append(cmd)
        if "-EncodedCommand" in cmd:
            script = base64.b64decode(cmd[cmd.index("-EncodedCommand") + 1]).decode("utf-16-le")
            if "ConvertTo-Json" in script:
                payload = json.dumps(
                    {
                        "Enabled": "True",
                        "Profile": "Private, Domain",
                        "LocalPort": "8443",
                        "Direction": "Inbound",
                        "Action": "Allow",
                    }
                )
                return 0, payload, ""
        return 0, "", ""

    mgr = WindowsFirewallManager(cmd_runner=ps_ok_runner, os_name="nt")
    res = mgr.ensure_lan_rule(8443)
    assert res.configured is True
    assert res.port == 8443
    assert res.backend == "powershell"
    assert res.profiles == ("Private", "Domain")
    decoded = base64.b64decode(calls[0][calls[0].index("-EncodedCommand") + 1]).decode("utf-16-le")
    assert f"-DisplayName '{FIREWALL_RULE_NAME}'" in decoded
    assert "-LocalPort 8443" in decoded
    assert "-Profile Private,Domain" in decoded
    assert "Public" not in decoded

    status = mgr.get_rule_status()
    assert status.configured is True
    assert status.port == 8443

    # Rule exposed to Public profile is rejected as improperly configured
    def public_profile_runner(cmd: list[str]) -> tuple[int, str, str]:
        return (
            0,
            json.dumps(
                {
                    "Enabled": "True",
                    "Profile": "Public",
                    "LocalPort": "8443",
                    "Direction": "Inbound",
                    "Action": "Allow",
                }
            ),
            "",
        )

    assert (
        WindowsFirewallManager(cmd_runner=public_profile_runner, os_name="nt")
        .get_rule_status()
        .configured
        is False
    )

    # Fallback to netsh when PowerShell NetSecurity cmdlets fail (non-permission error)
    fallback_cmds: list[list[str]] = []

    def netsh_fallback_runner(cmd: list[str]) -> tuple[int, str, str]:
        fallback_cmds.append(cmd)
        if cmd[0] == "powershell.exe":
            return 1, "", "Get-NetFirewallRule : term not recognized"
        return 0, "Ok.", ""

    fb_res = WindowsFirewallManager(cmd_runner=netsh_fallback_runner, os_name="nt").ensure_lan_rule(
        8008
    )
    assert fb_res.backend == "netsh"
    assert fb_res.port == 8008
    assert any(
        c[:4] == ["netsh", "advfirewall", "firewall", "add"]
        and "localport=8008" in c
        and "profile=private,domain" in c
        for c in fallback_cmds
    )

    # RU/EN elevation denial raises ServicePermissionError without hitting fallback
    def denied_runner(cmd: list[str]) -> tuple[int, str, str]:
        return 1, "", "Запрошенная операция требует повышения (Access is denied)."

    with pytest.raises(ServicePermissionError):
        WindowsFirewallManager(cmd_runner=denied_runner, os_name="nt").ensure_lan_rule(8000)

    with pytest.raises(FirewallError):
        mgr.ensure_lan_rule(99999)


def test_windows_service_manager_backends_parsers_and_runner_loop(tmp_path: Path):
    """Covers locale-independent sc.exe parsing, NSSM/pywin32 install/recovery, and supervised loop restart."""
    assert (
        parse_sc_query_state("[SC] EnumQueryServicesStatus:OpenService FAILED 1060", 1060)
        == "not_installed"
    )
    assert parse_sc_query_state("        STATE              : 4  РАБОТАЕТ", 0) == "running"
    assert parse_sc_query_state("        STATE              : 1  STOPPED", 0) == "stopped"
    assert parse_sc_qc_start_type("        START_TYPE         : 2   AUTO_START") == "auto"
    assert parse_sc_qc_start_type("        START_TYPE         : 3   DEMAND_START") == "manual"

    data_dir = tmp_path / "svc_data"
    cfg = ServiceConfig(
        project_root=BASE_DIR,
        data_dir=data_dir,
        profile="lan",
        port=8015,
        python_executable=tmp_path / "python.exe",
    )
    cfg_file = save_service_config(cfg)
    assert load_service_config(cfg_file) == cfg

    # Backend unavailable error
    no_backend = WindowsServiceManager(
        BASE_DIR,
        os_name="nt",
        cmd_runner=lambda c: (0, "", ""),
        nssm_path=None,
        pywin32_available=False,
    )
    with patch("launcher.service.detect_nssm_binary", return_value=None):
        assert no_backend.detect_backend() == "none"
        with pytest.raises(ServiceBackendUnavailableError):
            no_backend.install_or_update(cfg)

    # NSSM install + auto-start + failure recovery + start transition
    cmds: list[list[str]] = []
    service_state = {"installed": False, "running": False}

    def fake_nssm_runner(cmd: list[str]) -> tuple[int, str, str]:
        cmds.append(cmd)
        if cmd[:2] == ["sc.exe", "query"]:
            if not service_state["installed"]:
                return 1060, "", "FAILED 1060"
            code = "4  RUNNING" if service_state["running"] else "1  STOPPED"
            return 0, f"SERVICE_NAME: {SERVICE_NAME}\n        STATE              : {code}", ""
        if cmd[:2] == ["sc.exe", "qc"]:
            return 0, "        START_TYPE         : 2   AUTO_START", ""
        if len(cmd) >= 2 and cmd[1] == "install":
            service_state["installed"] = True
            return 0, "installed", ""
        if cmd[:2] == ["sc.exe", "start"]:
            service_state["running"] = True
            return 0, "started", ""
        if cmd[:2] == ["sc.exe", "stop"]:
            service_state["running"] = False
            return 0, "stopped", ""
        if cmd[:2] == ["sc.exe", "delete"]:
            service_state["installed"] = False
            return 0, "deleted", ""
        return 0, "", ""

    nssm_exe = tmp_path / "tools" / "nssm.exe"
    nssm_mgr = WindowsServiceManager(
        BASE_DIR,
        os_name="nt",
        cmd_runner=fake_nssm_runner,
        nssm_path=nssm_exe,
        pywin32_available=False,
    )
    svc_status = nssm_mgr.install_or_update(cfg, start_now=True)
    assert svc_status.installed is True
    assert svc_status.state == "running"
    assert svc_status.start_type == "auto"
    assert svc_status.backend == "nssm"
    assert any("SERVICE_AUTO_START" in c for c in cmds)
    assert any("Restart" in c for c in cmds)
    assert any(c[:3] == ["sc.exe", "failure", SERVICE_NAME] for c in cmds)

    # Uninstall stops and deletes cleanly
    after_del = nssm_mgr.uninstall()
    assert after_del.installed is False
    assert after_del.state == "not_installed"

    # pywin32 backend + registry config + UAC error check
    pywin_cmds: list[list[str]] = []

    def fake_pywin_runner(cmd: list[str]) -> tuple[int, str, str]:
        pywin_cmds.append(cmd)
        if cmd[:2] == ["sc.exe", "query"]:
            return (
                (0, "STATE : 4 RUNNING", "") if service_state["installed"] else (1060, "", "1060")
            )
        if cmd[:2] == ["sc.exe", "qc"]:
            return 0, "START_TYPE : 2 AUTO_START", ""
        if "install" in cmd:
            service_state["installed"] = True
            return 0, "", ""
        if cmd[:2] == ["sc.exe", "start"]:
            return 0, "", ""
        return 0, "", ""

    service_state["installed"] = False
    pywin_mgr = WindowsServiceManager(
        BASE_DIR,
        os_name="nt",
        cmd_runner=fake_pywin_runner,
        nssm_path=None,
        pywin32_available=True,
    )
    with (
        patch("launcher.service.detect_nssm_binary", return_value=None),
        patch("launcher.service.write_service_registry_config") as mock_reg,
    ):
        st = pywin_mgr.install_or_update(cfg, start_now=True)
        assert st.backend == "pywin32"
        mock_reg.assert_called_once()
        assert any("launcher.service_runner" in " ".join(c) for c in pywin_cmds)

    # Access denied raises ServicePermissionError
    denied_mgr = WindowsServiceManager(
        BASE_DIR,
        os_name="nt",
        cmd_runner=lambda c: (5, "", "OpenSCManager FAILED 5: Access is denied."),
    )
    with pytest.raises(ServicePermissionError):
        denied_mgr._run_checked(["sc.exe", "start", SERVICE_NAME], error_prefix="start")

    # FlowdowServiceRunner restarts crashed runtime and stops cleanly on request_stop()
    fake_manager = MagicMock()
    calls_seq = iter(
        [
            RuntimeStatus("stopped", "lan", data_dir, None, None, None, None, [], False, None),
            RuntimeStatus("error", "lan", data_dir, None, None, None, None, [], False, None),
            RuntimeStatus("running", "lan", data_dir, 1234, "0.0.0.0", 8015, None, [], True, None),
        ]
    )
    fake_manager.get_status.side_effect = lambda: next(
        calls_seq,
        RuntimeStatus("running", "lan", data_dir, 1234, "0.0.0.0", 8015, None, [], True, None),
    )
    runner = FlowdowServiceRunner(
        cfg,
        manager=fake_manager,
        stop_event=threading.Event(),
        poll_interval=0.05,
        restart_delay=0.05,
    )
    t = threading.Thread(target=runner.run_forever, daemon=True)
    t.start()
    time.sleep(0.25)
    runner.request_stop()
    t.join(timeout=3.0)
    assert runner.restart_count >= 1
    assert fake_manager.start.call_count >= 2
    fake_manager.stop.assert_called_once()


def test_admin_ops_direct_single_uac_and_cancel(tmp_path: Path):
    """Single-UAC helper executes directly when elevated, passes args once when not, and handles cancel."""
    data_dir = tmp_path / "admin_data"
    fake_fw = MagicMock()
    fake_fw.ensure_lan_rule.return_value = FirewallRuleStatus(
        supported=True,
        configured=True,
        enabled=True,
        port=8020,
        profiles=("Private", "Domain"),
        backend="powershell",
    )
    fake_fw.get_rule_status.return_value = FirewallRuleStatus(
        supported=True,
        configured=False,
        enabled=False,
        port=None,
        profiles=(),
        backend="powershell",
    )
    fake_svc = MagicMock()
    svc_running = ServiceStatus(
        True, "running", "auto", "nssm", SERVICE_NAME, "Flowdow", True, 8020
    )
    svc_removed = ServiceStatus(
        False, "not_installed", "unknown", "nssm", SERVICE_NAME, "Flowdow", False, None
    )
    fake_svc.install_or_update.return_value = svc_running
    fake_svc.uninstall.return_value = svc_removed

    # Direct admin execution (0 UAC prompts)
    uac_fn = MagicMock()
    direct = admin_ops.run_elevated_admin_op(
        "provision-lan",
        project_root=BASE_DIR,
        data_dir=data_dir,
        port=8020,
        is_admin_fn=lambda: True,
        elevated_runner=uac_fn,
        service_manager=fake_svc,
        firewall_manager=fake_fw,
    )
    assert direct.ok is True
    assert direct.service["state"] == "running"
    assert direct.firewall["port"] == 8020
    fake_fw.ensure_lan_rule.assert_called_once_with(8020)
    fake_svc.install_or_update.assert_called_once()
    uac_fn.assert_not_called()

    # Non-admin single UAC execution writing JSON result file
    def fake_uac_success(py_exe: Path, args: list[str], timeout: float) -> tuple[int, int]:
        res_file = Path(args[args.index("--result-file") + 1])
        assert args[:2] == ["-m", "launcher.admin_ops"]
        assert args[2] == "provision-lan"
        res_file.write_text(
            json.dumps({"ok": True, "message": "done", "service": asdict(svc_running)}),
            encoding="utf-8",
        )
        return 0, 0

    elevated = admin_ops.run_elevated_admin_op(
        "provision-lan",
        project_root=BASE_DIR,
        data_dir=data_dir,
        port=8020,
        is_admin_fn=lambda: False,
        elevated_runner=fake_uac_success,
    )
    assert elevated.ok is True
    assert elevated.service["state"] == "running"

    # Cancelled UAC (Win32 ERROR_CANCELLED = 1223)
    cancelled = admin_ops.run_elevated_admin_op(
        "provision-lan",
        project_root=BASE_DIR,
        data_dir=data_dir,
        port=8020,
        is_admin_fn=lambda: False,
        elevated_runner=lambda *_: (1, 1223),
    )
    assert cancelled.ok is False
    assert cancelled.error_code == "uac_cancelled"


def test_controller_service_managed_lifecycle_and_settings(tmp_path: Path):
    """LauncherController leaves running Windows Service alive on GUI exit and delegates control cleanly."""
    assert set(MESSAGES["ru"]) == set(MESSAGES["en"])
    data_dir = tmp_path / "ctrl_data"
    store = LauncherPrefsStore(tmp_path / "prefs.json")
    store.save(
        LauncherPreferences(
            mode_selected=True,
            profile="lan",
            language="ru",
            preferred_port=8050,
            custom_data_dir=str(data_dir),
        )
    )

    svc_running = ServiceStatus(
        True, "running", "auto", "nssm", SERVICE_NAME, "Flowdow", True, 8050
    )
    svc_stopped = ServiceStatus(
        True, "stopped", "auto", "nssm", SERVICE_NAME, "Flowdow", True, 8050
    )
    fake_svc = MagicMock()
    fake_svc.get_status.return_value = svc_running
    fake_svc.firewall = MagicMock()
    fake_admin_runner = MagicMock(
        return_value=admin_ops.AdminOpResult(ok=True, message="ok", service=asdict(svc_running))
    )

    controller = LauncherController(
        project_root=BASE_DIR,
        prefs_store=store,
        static_root=tmp_path / "static",
        service_manager=fake_svc,
        firewall_manager=fake_svc.firewall,
        admin_op_runner=fake_admin_runner,
    )

    assert "Порт 8050" in format_service_summary(svc_running, controller.t)

    # Exiting GUI MUST NOT stop the 24/7 Windows Service!
    controller.shutdown_on_exit()
    fake_svc.stop.assert_not_called()

    # Stop raises permission denied -> transparent fallback to single UAC helper
    fake_svc.stop.side_effect = ServicePermissionError("Access is denied")
    stop_res = controller.stop_server()
    assert stop_res.ok is True
    fake_admin_runner.assert_called_once()
    assert fake_admin_runner.call_args.args[0] == "service-stop"
    fake_svc.stop.side_effect = None

    # Restore backup when Windows service runs: stops service cleanly before restore & starts after
    fake_svc.get_status.return_value = svc_running
    with patch.object(BackupService, "restore_backup") as mock_restore:
        fake_svc.stop.reset_mock()
        fake_svc.start.reset_mock()
        archive = tmp_path / "backup.zip"
        archive.write_bytes(b"zip")
        res = controller.restore_backup(archive)
        assert res.ok is True
        fake_svc.stop.assert_called_once()
        mock_restore.assert_called_once_with(
            archive, controller.manager.data_dir, runtime_manager=None
        )
        fake_svc.start.assert_called_once()

    # Applying PostgreSQL & port update stops service, saves .env, updates prefs, and re-provisions service
    fake_admin_runner.reset_mock()
    fake_svc.stop.reset_mock()
    pg_cfg = DatabaseConfig(
        backend="postgresql",
        db_host="pg.internal",
        db_port=5432,
        db_name="flowdow",
        db_user="flowdow_app",
        db_password="Strong!Password99",
    )
    adv_res = controller.apply_advanced_settings(preferred_port=9090, db_config=pg_cfg)
    assert adv_res.ok is True
    assert controller.prefs.preferred_port == 9090
    assert load_database_config(controller.manager.data_dir) == pg_cfg
    assert controller.collect_diagnostics_report()  # reports PG without password leak
    assert "Strong!Password99" not in controller.collect_diagnostics_report()
    assert fake_admin_runner.call_args.args[0] == "provision-lan"
    assert fake_admin_runner.call_args.kwargs["port"] == 9090

    # Switching back from LAN to Desktop when service is installed removes LAN service cleanly
    fake_svc.get_status.return_value = svc_stopped
    fake_admin_runner.reset_mock()
    with patch.object(
        controller.manager,
        "restart",
        return_value=RuntimeStatus(
            "running",
            "desktop",
            data_dir,
            999,
            "127.0.0.1",
            9090,
            "http://127.0.0.1:9090",
            [],
            True,
            None,
        ),
    ):
        sw_res = controller.switch_mode("desktop")
        assert sw_res.ok is True
        assert fake_admin_runner.call_args.args[0] == "remove-lan"
