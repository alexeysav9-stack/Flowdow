"""Single-UAC elevated administration entrypoint for Windows Service & Firewall provisioning."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from launcher.exceptions import (
    FirewallError,
    LauncherError,
    ServiceBackendUnavailableError,
    ServicePermissionError,
)
from launcher.firewall import WindowsFirewallManager
from launcher.network import DEFAULT_PORT
from launcher.service import WindowsServiceManager
from launcher.service_runner import ServiceConfig

AdminAction = Literal[
    "provision-lan",
    "remove-lan",
    "service-start",
    "service-stop",
    "service-restart",
    "update-firewall",
]

ElevatedRunnerFn = Callable[[Path, list[str], float], tuple[int, int]]


@dataclass(frozen=True, slots=True)
class AdminOpResult:
    """Structured outcome returned from privileged service or firewall operations."""

    ok: bool
    message: str
    service: dict[str, Any] | None = None
    firewall: dict[str, Any] | None = None
    error_code: str | None = None


def is_user_admin() -> bool:
    """Returns True if the current process already holds elevated administrator privileges."""
    if os.name == "nt":
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except Exception:
            return False
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid() == 0) if callable(geteuid) else False


def execute_admin_action(
    action: AdminAction,
    *,
    project_root: Path,
    data_dir: Path,
    port: int = DEFAULT_PORT,
    python_executable: Path | None = None,
    static_root: Path | None = None,
    service_manager: WindowsServiceManager | None = None,
    firewall_manager: WindowsFirewallManager | None = None,
) -> AdminOpResult:
    """Executes a service/firewall administration action directly inside the current process."""
    resolved_root = Path(project_root).resolve()
    fw_mgr = firewall_manager or WindowsFirewallManager()
    svc_mgr = service_manager or WindowsServiceManager(resolved_root, firewall_manager=fw_mgr)
    py_exe = Path(python_executable or sys.executable)

    try:
        if action == "provision-lan":
            svc_cfg = ServiceConfig(
                project_root=resolved_root,
                data_dir=Path(data_dir),
                profile="lan",
                port=int(port),
                python_executable=py_exe,
                static_root=Path(static_root) if static_root is not None else None,
            )
            fw_status = fw_mgr.ensure_lan_rule(int(port))
            svc_status = svc_mgr.install_or_update(svc_cfg, start_now=True)
            return AdminOpResult(
                ok=True,
                message="LAN service and Windows Firewall configured.",
                service=asdict(svc_status),
                firewall=asdict(fw_status),
            )

        if action == "remove-lan":
            svc_status = svc_mgr.uninstall()
            fw_mgr.remove_rule()
            fw_status = fw_mgr.get_rule_status()
            return AdminOpResult(
                ok=True,
                message="Flowdow service and Windows Firewall rule removed.",
                service=asdict(svc_status),
                firewall=asdict(fw_status),
            )

        if action == "service-start":
            svc_status = svc_mgr.start()
            return AdminOpResult(
                ok=True, message="Flowdow service started.", service=asdict(svc_status)
            )

        if action == "service-stop":
            svc_status = svc_mgr.stop()
            return AdminOpResult(
                ok=True, message="Flowdow service stopped.", service=asdict(svc_status)
            )

        if action == "service-restart":
            svc_status = svc_mgr.restart()
            return AdminOpResult(
                ok=True, message="Flowdow service restarted.", service=asdict(svc_status)
            )

        if action == "update-firewall":
            fw_status = fw_mgr.ensure_lan_rule(int(port))
            return AdminOpResult(
                ok=True, message="Windows Firewall rule updated.", firewall=asdict(fw_status)
            )

        return AdminOpResult(ok=False, message=f"Unsupported action: {action}", error_code="error")
    except ServicePermissionError as exc:
        return AdminOpResult(ok=False, message=str(exc), error_code="permission_denied")
    except ServiceBackendUnavailableError as exc:
        return AdminOpResult(ok=False, message=str(exc), error_code="backend_unavailable")
    except (FirewallError, LauncherError, OSError) as exc:
        return AdminOpResult(ok=False, message=str(exc), error_code="error")


def _windows_shell_execute_runas(
    python_exe: Path,
    args: list[str],
    timeout_seconds: float,
) -> tuple[int, int]:
    """Launches a hidden elevated Python helper once via ShellExecuteExW and waits for exit."""
    from ctypes import wintypes  # noqa: PLC0415

    class _ShellExecuteInfoW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", wintypes.LPVOID),
            ("lpClass", wintypes.LPCWSTR),
            ("hkeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIconOrMonitor", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    see_mask_nocloseprocess = 0x00000040
    see_mask_flag_no_ui = 0x00000400
    params = subprocess.list2cmdline(args)

    info = _ShellExecuteInfoW()
    info.cbSize = ctypes.sizeof(_ShellExecuteInfoW)
    info.fMask = see_mask_nocloseprocess | see_mask_flag_no_ui
    info.lpVerb = "runas"
    info.lpFile = str(python_exe)
    info.lpParameters = params
    info.nShow = 0  # SW_HIDE

    shell32 = ctypes.windll.shell32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    ctypes.set_last_error(0)
    ok = shell32.ShellExecuteExW(ctypes.byref(info))
    if not ok:
        err = ctypes.get_last_error() or ctypes.GetLastError()  # type: ignore[attr-defined]
        return 1, int(err)

    if not info.hProcess:
        return 0, 0
    try:
        timeout_ms = max(1000, int(timeout_seconds * 1000))
        wait_res = kernel32.WaitForSingleObject(info.hProcess, timeout_ms)
        if wait_res != 0:
            return 1, 1460  # WAIT_TIMEOUT
        exit_code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(exit_code))
        return int(exit_code.value), 0
    finally:
        kernel32.CloseHandle(info.hProcess)


def run_elevated_admin_op(
    action: AdminAction,
    *,
    project_root: Path,
    data_dir: Path,
    port: int = DEFAULT_PORT,
    python_executable: Path | None = None,
    static_root: Path | None = None,
    timeout: float = 90.0,
    is_admin_fn: Callable[[], bool] | None = None,
    elevated_runner: ElevatedRunnerFn | None = None,
    service_manager: WindowsServiceManager | None = None,
    firewall_manager: WindowsFirewallManager | None = None,
) -> AdminOpResult:
    """Runs an admin operation directly if elevated, or once via Windows UAC prompt."""
    check_admin = is_admin_fn or is_user_admin
    if check_admin():
        return execute_admin_action(
            action,
            project_root=project_root,
            data_dir=data_dir,
            port=port,
            python_executable=python_executable,
            static_root=static_root,
            service_manager=service_manager,
            firewall_manager=firewall_manager,
        )

    if elevated_runner is None and os.name != "nt":
        return AdminOpResult(
            ok=False,
            message="Windows Service and Firewall elevation is supported on Windows hosts only.",
            error_code="error",
        )

    py_exe = Path(python_executable or sys.executable)
    resolved_root = Path(project_root).resolve()
    fd, result_path_str = tempfile.mkstemp(prefix="flowdow_admin_", suffix=".json")
    os.close(fd)
    result_path = Path(result_path_str)

    try:
        cli_args = [
            "-m",
            "launcher.admin_ops",
            action,
            "--project-root",
            str(resolved_root),
            "--data-dir",
            str(data_dir),
            "--port",
            str(int(port)),
            "--python-executable",
            str(py_exe),
            "--result-file",
            str(result_path),
        ]
        if static_root is not None:
            cli_args.extend(["--static-root", str(static_root)])

        runner = elevated_runner or _windows_shell_execute_runas
        exit_code, win32_err = runner(py_exe, cli_args, timeout)
        if win32_err == 1223:
            return AdminOpResult(
                ok=False,
                message="UAC elevation was cancelled by the user.",
                error_code="uac_cancelled",
            )
        if result_path.is_file() and result_path.stat().st_size > 0:
            raw = json.loads(result_path.read_text(encoding="utf-8"))
            return AdminOpResult(
                ok=bool(raw.get("ok", False)),
                message=str(raw.get("message", "")),
                service=raw.get("service"),
                firewall=raw.get("firewall"),
                error_code=raw.get("error_code"),
            )
        return AdminOpResult(
            ok=exit_code == 0,
            message=(
                f"Elevated operation finished with exit code {exit_code} (win32={win32_err})."
            ),
            error_code=None if exit_code == 0 else "error",
        )
    except Exception as exc:
        return AdminOpResult(ok=False, message=str(exc), error_code="error")
    finally:
        result_path.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Flowdow elevated admin helper")
    parser.add_argument(
        "action",
        choices=(
            "provision-lan",
            "remove-lan",
            "service-start",
            "service-stop",
            "service-restart",
            "update-firewall",
        ),
    )
    parser.add_argument("--project-root", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--python-executable", default=None)
    parser.add_argument("--static-root", default=None)
    parser.add_argument("--result-file", default=None)
    args = parser.parse_args(argv)

    result = execute_admin_action(
        args.action,
        project_root=Path(args.project_root),
        data_dir=Path(args.data_dir),
        port=args.port,
        python_executable=Path(args.python_executable) if args.python_executable else None,
        static_root=Path(args.static_root) if args.static_root else None,
    )
    payload = json.dumps(asdict(result), indent=2, ensure_ascii=False)
    if args.result_file:
        out_path = Path(args.result_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
