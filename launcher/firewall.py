"""Windows Firewall management helpers strictly scoped to Private/Domain LAN access."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from launcher.exceptions import FirewallError, ServicePermissionError

FIREWALL_RULE_NAME = "Flowdow Server"
FIREWALL_PROFILES = ("Private", "Domain")

CommandRunner = Callable[[list[str]], tuple[int, str, str]]

_PERMISSION_DENIED_PATTERNS = (
    "access is denied",
    "requires elevation",
    "permissiondenied",
    "unauthorizedaccessexception",
    "0x80070005",
    "отказано в доступе",
    "требует повышения",
    "запрошенная операция требует повышения",
)


@dataclass(frozen=True, slots=True)
class FirewallRuleStatus:
    """Observed state of the Flowdow Windows Firewall inbound TCP rule."""

    supported: bool
    configured: bool
    enabled: bool
    port: int | None
    profiles: tuple[str, ...]
    backend: Literal["powershell", "netsh", "none"]
    detail: str | None = None


def encode_powershell_command(script: str) -> str:
    """Encodes a PowerShell script as UTF-16LE base64 for locale-safe -EncodedCommand execution."""
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def default_command_runner(cmd: list[str], *, timeout: float = 20.0) -> tuple[int, str, str]:
    """Executes an OS administration command without spawning a visible console window."""
    popen_kwargs: dict[str, object] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = subprocess.run(cmd, **popen_kwargs)  # type: ignore[arg-type]
        return int(res.returncode), res.stdout or "", res.stderr or ""
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def is_permission_denied_output(returncode: int, stdout: str, stderr: str) -> bool:
    """Detects Windows UAC / SCM / NetFirewall permission errors across EN and RU locales."""
    combined = f"{stdout}\n{stderr}".lower()
    if returncode == 5 and ("open" in combined or "sc " in combined or "denied" in combined):
        return True
    return any(marker in combined for marker in _PERMISSION_DENIED_PATTERNS)


def _validate_port(port: int) -> int:
    try:
        numeric = int(port)
    except (TypeError, ValueError) as exc:
        raise FirewallError(f"Invalid TCP port: {port!r}") from exc
    if not (1 <= numeric <= 65535):
        raise FirewallError(f"TCP port must be in range 1..65535, got {numeric}.")
    return numeric


class WindowsFirewallManager:
    """Manages Flowdow's inbound TCP Windows Firewall rule for Private and Domain profiles."""

    def __init__(
        self,
        *,
        rule_name: str = FIREWALL_RULE_NAME,
        cmd_runner: CommandRunner | None = None,
        os_name: str | None = None,
    ) -> None:
        self.rule_name = rule_name
        self._run = cmd_runner or default_command_runner
        self._os_name = os.name if os_name is None else os_name

    @property
    def is_supported(self) -> bool:
        return self._os_name == "nt"

    def _run_ps(self, script: str) -> tuple[int, str, str]:
        encoded = encode_powershell_command(script)
        return self._run(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ]
        )

    def ensure_lan_rule(self, port: int) -> FirewallRuleStatus:
        """Creates or updates the inbound TCP allow rule strictly for Private,Domain profiles."""
        valid_port = _validate_port(port)
        if not self.is_supported:
            return FirewallRuleStatus(
                supported=False,
                configured=False,
                enabled=False,
                port=None,
                profiles=(),
                backend="none",
                detail="Windows Firewall is only applicable on Windows hosts.",
            )

        ps_script = (
            "$ErrorActionPreference = 'Stop'\n"
            f"Get-NetFirewallRule -DisplayName '{self.rule_name}' -ErrorAction SilentlyContinue "
            "| Remove-NetFirewallRule\n"
            f"New-NetFirewallRule -DisplayName '{self.rule_name}' "
            f"-Direction Inbound -Action Allow -Protocol TCP -LocalPort {valid_port} "
            "-Profile Private,Domain -Enabled True | Out-Null\n"
        )
        rc, out, err = self._run_ps(ps_script)
        if rc == 0:
            return FirewallRuleStatus(
                supported=True,
                configured=True,
                enabled=True,
                port=valid_port,
                profiles=FIREWALL_PROFILES,
                backend="powershell",
            )
        if is_permission_denied_output(rc, out, err):
            raise ServicePermissionError(
                "Administrator rights (UAC) are required to configure Windows Firewall."
            )

        # Fallback to netsh advfirewall if PowerShell NetSecurity cmdlets are unavailable.
        self._run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={self.rule_name}"])
        rc2, out2, err2 = self._run(
            [
                "netsh",
                "advfirewall",
                "firewall",
                "add",
                "rule",
                f"name={self.rule_name}",
                "dir=in",
                "action=allow",
                "protocol=TCP",
                f"localport={valid_port}",
                "profile=private,domain",
                "enable=yes",
            ]
        )
        if rc2 == 0:
            return FirewallRuleStatus(
                supported=True,
                configured=True,
                enabled=True,
                port=valid_port,
                profiles=FIREWALL_PROFILES,
                backend="netsh",
            )
        if is_permission_denied_output(rc2, out2, err2):
            raise ServicePermissionError(
                "Administrator rights (UAC) are required to configure Windows Firewall."
            )
        detail = "\n".join(p for p in (err, out, err2, out2) if p.strip()).strip()
        raise FirewallError(f"Failed to configure Windows Firewall rule: {detail}")

    def remove_rule(self) -> bool:
        """Removes the Flowdow Windows Firewall rule if present."""
        if not self.is_supported:
            return False

        ps_script = (
            "$ErrorActionPreference = 'Stop'\n"
            f"Get-NetFirewallRule -DisplayName '{self.rule_name}' -ErrorAction SilentlyContinue "
            "| Remove-NetFirewallRule\n"
        )
        rc, out, err = self._run_ps(ps_script)
        if rc == 0:
            return True
        if is_permission_denied_output(rc, out, err):
            raise ServicePermissionError(
                "Administrator rights (UAC) are required to remove the Windows Firewall rule."
            )

        rc2, out2, err2 = self._run(
            ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={self.rule_name}"]
        )
        if is_permission_denied_output(rc2, out2, err2):
            raise ServicePermissionError(
                "Administrator rights (UAC) are required to remove the Windows Firewall rule."
            )
        return rc2 == 0

    def get_rule_status(self) -> FirewallRuleStatus:
        """Queries current Windows Firewall state using locale-independent NetSecurity JSON output."""
        if not self.is_supported:
            return FirewallRuleStatus(
                supported=False,
                configured=False,
                enabled=False,
                port=None,
                profiles=(),
                backend="none",
            )

        ps_script = (
            f"$r = Get-NetFirewallRule -DisplayName '{self.rule_name}' "
            "-ErrorAction SilentlyContinue | Select-Object -First 1\n"
            "if (-not $r) { Write-Output '{}'; exit 0 }\n"
            "$pf = $r | Get-NetFirewallPortFilter | Select-Object -First 1\n"
            "[PSCustomObject]@{\n"
            "  Enabled = [string]$r.Enabled;\n"
            "  Profile = [string]$r.Profile;\n"
            "  LocalPort = [string]$pf.LocalPort;\n"
            "  Direction = [string]$r.Direction;\n"
            "  Action = [string]$r.Action;\n"
            "} | ConvertTo-Json -Compress\n"
        )
        rc, out, err = self._run_ps(ps_script)
        if rc == 0 and out.strip():
            try:
                data = json.loads(out.strip().splitlines()[-1])
            except ValueError:
                data = {}
            if isinstance(data, dict) and data:
                enabled = str(data.get("Enabled", "")).lower() in ("true", "1", "yes")
                raw_port = str(data.get("LocalPort", "")).strip()
                port = int(raw_port) if raw_port.isdigit() else None
                raw_profiles = str(data.get("Profile", ""))
                profiles = tuple(
                    p.strip()
                    for p in re.split(r"[,;\s]+", raw_profiles)
                    if p.strip() in ("Private", "Domain", "Public", "Any")
                )
                direction = str(data.get("Direction", "")).lower()
                action = str(data.get("Action", "")).lower()
                configured = bool(
                    enabled
                    and port is not None
                    and direction == "inbound"
                    and action == "allow"
                    and "public" not in {p.lower() for p in profiles}
                    and "any" not in {p.lower() for p in profiles}
                )
                return FirewallRuleStatus(
                    supported=True,
                    configured=configured,
                    enabled=enabled,
                    port=port,
                    profiles=profiles,
                    backend="powershell",
                )
            return FirewallRuleStatus(
                supported=True,
                configured=False,
                enabled=False,
                port=None,
                profiles=(),
                backend="powershell",
            )

        return FirewallRuleStatus(
            supported=True,
            configured=False,
            enabled=False,
            port=None,
            profiles=(),
            backend="none",
            detail=(err or out).strip() or None,
        )
