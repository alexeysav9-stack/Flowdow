"""Cross-platform background service host loop and lazy pywin32 ServiceFramework wrapper."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from launcher.models import LauncherProfile, RuntimeConfig
from launcher.network import DEFAULT_PORT
from launcher.runtime import FlowdowRuntimeManager

SERVICE_NAME = "FlowdowServer"
SERVICE_DISPLAY_NAME = "Flowdow Document Automation Server"
SERVICE_DESCRIPTION = "Runs the Flowdow web server in local network (LAN) mode for team access."
SERVICE_REGISTRY_SUBKEY = rf"SYSTEM\CurrentControlSet\Services\{SERVICE_NAME}\Parameters"


@dataclass(slots=True)
class ServiceConfig:
    """Resolved execution parameters for running Flowdow under Windows SCM or NSSM."""

    project_root: Path
    data_dir: Path
    profile: LauncherProfile = "lan"
    port: int = DEFAULT_PORT
    threads: int = 8
    python_executable: Path | None = None
    static_root: Path | None = None

    def to_runtime_config(self) -> RuntimeConfig:
        return RuntimeConfig(
            project_root=Path(self.project_root),
            profile=self.profile,
            data_dir=Path(self.data_dir),
            preferred_port=int(self.port),
            threads=max(1, int(self.threads)),
            python_executable=Path(self.python_executable or sys.executable),
            static_root=Path(self.static_root) if self.static_root is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["project_root"] = str(self.project_root)
        payload["data_dir"] = str(self.data_dir)
        payload["python_executable"] = (
            str(self.python_executable) if self.python_executable is not None else None
        )
        payload["static_root"] = str(self.static_root) if self.static_root is not None else None
        return payload

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ServiceConfig:
        raw_profile = str(raw.get("profile", "lan")).strip().lower()
        profile: LauncherProfile = "desktop" if raw_profile == "desktop" else "lan"
        port = int(raw.get("port", DEFAULT_PORT))
        threads = max(1, int(raw.get("threads", 8)))
        py_raw = raw.get("python_executable")
        static_raw = raw.get("static_root")
        return cls(
            project_root=Path(str(raw["project_root"])),
            data_dir=Path(str(raw["data_dir"])),
            profile=profile,
            port=port,
            threads=threads,
            python_executable=Path(str(py_raw)) if py_raw else None,
            static_root=Path(str(static_raw)) if static_raw else None,
        )


def resolve_service_config_file(data_dir: Path) -> Path:
    return Path(data_dir) / "service_config.json"


def save_service_config(cfg: ServiceConfig) -> Path:
    """Atomically writes service_config.json into FLOWDOW_DATA_DIR."""
    cfg_file = resolve_service_config_file(cfg.data_dir)
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = cfg_file.with_name(f"{cfg_file.name}.tmp.{os.getpid()}")
    tmp_path.write_text(
        json.dumps(cfg.to_dict(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(tmp_path, cfg_file)
    return cfg_file


def load_service_config(config_path: Path) -> ServiceConfig:
    raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Invalid service_config.json payload.")
    return ServiceConfig.from_dict(raw)


def write_service_registry_config(cfg: ServiceConfig) -> None:
    """Persists service execution parameters in Windows HKLM Parameters registry key."""
    if os.name != "nt":
        return
    import winreg  # type: ignore[import-not-found]

    with winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, SERVICE_REGISTRY_SUBKEY) as key:
        winreg.SetValueEx(
            key, "ConfigPath", 0, winreg.REG_SZ, str(resolve_service_config_file(cfg.data_dir))
        )
        winreg.SetValueEx(key, "ProjectRoot", 0, winreg.REG_SZ, str(cfg.project_root))
        winreg.SetValueEx(key, "DataDir", 0, winreg.REG_SZ, str(cfg.data_dir))
        winreg.SetValueEx(key, "Profile", 0, winreg.REG_SZ, str(cfg.profile))
        winreg.SetValueEx(key, "Port", 0, winreg.REG_DWORD, int(cfg.port))

    svc_env = [
        f"PYTHONPATH={cfg.project_root}",
        f"FLOWDOW_RUNTIME_PROFILE={cfg.profile}",
        f"FLOWDOW_DATA_DIR={cfg.data_dir}",
        f"FLOWDOW_PORT={int(cfg.port)}",
    ]
    if cfg.static_root is not None:
        svc_env.append(f"STATIC_ROOT={cfg.static_root}")

    svc_subkey = rf"SYSTEM\CurrentControlSet\Services\{SERVICE_NAME}"
    with winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, svc_subkey) as svc_key:
        winreg.SetValueEx(svc_key, "Environment", 0, winreg.REG_MULTI_SZ, svc_env)


def read_service_registry_config() -> ServiceConfig | None:
    """Reads service config path/parameters written to Windows HKLM registry."""
    if os.name != "nt":
        return None
    import winreg  # type: ignore[import-not-found]

    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, SERVICE_REGISTRY_SUBKEY) as key:
            cfg_path, _ = winreg.QueryValueEx(key, "ConfigPath")
            if cfg_path and Path(str(cfg_path)).is_file():
                return load_service_config(Path(str(cfg_path)))
    except OSError:
        return None
    return None


class FlowdowServiceRunner:
    """Supervises FlowdowRuntimeManager in a loop, auto-restarting unexpected crashes."""

    def __init__(
        self,
        service_config: ServiceConfig,
        *,
        manager: FlowdowRuntimeManager | None = None,
        stop_event: threading.Event | None = None,
        poll_interval: float = 2.0,
        restart_delay: float = 5.0,
    ) -> None:
        self.service_config = service_config
        self.manager = manager or FlowdowRuntimeManager(service_config.to_runtime_config())
        self.stop_event = stop_event or threading.Event()
        self.poll_interval = max(0.05, float(poll_interval))
        self.restart_delay = max(0.05, float(restart_delay))
        self.restart_count = 0

    def request_stop(self) -> None:
        self.stop_event.set()

    def run_forever(self) -> int:
        """Runs supervised start/watch loop until stop_event is set, then stops cleanly."""
        try:
            started_once = False
            while not self.stop_event.is_set():
                try:
                    status = self.manager.get_status()
                    if status.state != "running":
                        if started_once:
                            self.restart_count += 1
                        self.manager.start(
                            profile=self.service_config.profile,
                            preferred_port=self.service_config.port,
                            run_migrations=True,
                        )
                        started_once = True
                except Exception:
                    started_once = True
                    if self.stop_event.wait(self.restart_delay):
                        break
                    continue

                if self.stop_event.wait(self.poll_interval):
                    break
        finally:
            self.manager.stop()
        return 0


try:
    import servicemanager as _servicemanager  # type: ignore[import-not-found]
    import win32event as _win32event  # type: ignore[import-not-found]
    import win32service as _win32service  # type: ignore[import-not-found]
    import win32serviceutil as _win32serviceutil  # type: ignore[import-not-found]
except ImportError:
    FlowdowWin32Service: type[Any] | None = None
else:

    class FlowdowWin32Service(_win32serviceutil.ServiceFramework):
        """Module-level pywin32 ServiceFramework class importable by pythonservice.exe."""

        _svc_name_ = SERVICE_NAME
        _svc_display_name_ = SERVICE_DISPLAY_NAME
        _svc_description_ = SERVICE_DESCRIPTION

        def __init__(self, args: Any) -> None:
            super().__init__(args)
            self._h_wait_stop = _win32event.CreateEvent(None, 0, 0, None)
            self._runner: FlowdowServiceRunner | None = None

        def SvcStop(self) -> None:  # noqa: N802
            self.ReportServiceStatus(_win32service.SERVICE_STOP_PENDING)
            if self._runner is not None:
                self._runner.request_stop()
            _win32event.SetEvent(self._h_wait_stop)

        def SvcShutdown(self) -> None:  # noqa: N802
            self.SvcStop()

        def SvcDoRun(self) -> None:  # noqa: N802
            cfg = read_service_registry_config()
            if cfg is None:
                _servicemanager.LogErrorMsg(
                    f"{SERVICE_NAME}: missing service configuration in registry."
                )
                self.ReportServiceStatus(_win32service.SERVICE_STOPPED)
                return

            _servicemanager.LogMsg(
                _servicemanager.EVENTLOG_INFORMATION_TYPE,
                _servicemanager.PYS_SERVICE_STARTED,
                (self._svc_name_, ""),
            )
            self._runner = FlowdowServiceRunner(cfg)
            stop_watcher = threading.Thread(target=self._watch_win32_stop_event, daemon=True)
            stop_watcher.start()
            try:
                self._runner.run_forever()
            finally:
                _servicemanager.LogMsg(
                    _servicemanager.EVENTLOG_INFORMATION_TYPE,
                    _servicemanager.PYS_SERVICE_STOPPED,
                    (self._svc_name_, ""),
                )

        def _watch_win32_stop_event(self) -> None:
            _win32event.WaitForSingleObject(self._h_wait_stop, _win32event.INFINITE)
            if self._runner is not None:
                self._runner.request_stop()


def create_win32_service_class() -> type[Any]:
    """Returns module-level FlowdowWin32Service or imports pywin32 to raise cleanly."""
    if FlowdowWin32Service is not None:
        return FlowdowWin32Service
    import win32serviceutil  # noqa: F401

    raise RuntimeError("pywin32 ServiceFramework failed to initialize.")


def _run_foreground_cli(args: argparse.Namespace) -> int:
    if args.config:
        cfg = load_service_config(Path(args.config))
    else:
        if not args.project_root or not args.data_dir:
            raise SystemExit("Either --config or both --project-root and --data-dir are required.")
        cfg = ServiceConfig(
            project_root=Path(args.project_root),
            data_dir=Path(args.data_dir),
            profile=args.profile,
            port=args.port,
        )
    runner = FlowdowServiceRunner(cfg)

    def _on_signal(_signum: int, _frame: Any) -> None:
        runner.request_stop()

    signal.signal(signal.SIGINT, _on_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _on_signal)
    return runner.run_forever()


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "run":
        parser = argparse.ArgumentParser(description="Run Flowdow supervised service loop")
        parser.add_argument("--config", help="Path to service_config.json")
        parser.add_argument("--project-root", help="Flowdow project root directory")
        parser.add_argument("--data-dir", help="FLOWDOW_DATA_DIR path")
        parser.add_argument("--profile", choices=("desktop", "lan"), default="lan")
        parser.add_argument("--port", type=int, default=DEFAULT_PORT)
        parsed = parser.parse_args(args_list[1:])
        return _run_foreground_cli(parsed)

    import win32serviceutil  # type: ignore[import-not-found]

    win32serviceutil.HandleCommandLine(create_win32_service_class(), argv=[sys.argv[0], *args_list])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
