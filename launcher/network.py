"""Port allocation and prioritized LAN IP discovery for Flowdow launcher and service."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from config.runtime.network import is_private_lan_ipv4
from launcher.exceptions import PortUnavailableError

DEFAULT_PORT = 8000
FALLBACK_PORT_START = 8001
FALLBACK_PORT_END = 8030

_VIRTUAL_IFACE_PATTERN = re.compile(
    r"(?:docker|veth|br-|virbr|vmnet|vbox|hyper-v|vethernet|wsl|"
    r"tailscale|zerotier|wireguard|^wg\d*|^tun\d*|^tap\d*|hamachi|loopback|isatap|teredo)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class LanInterfaceCandidate:
    """Represents a discovered LAN IPv4 address with gateway and virtual-adapter ranking."""

    ip: str
    interface_name: str = ""
    has_default_gateway: bool = False
    is_virtual: bool = False
    priority_score: int = 0


def is_virtual_interface_name(name: str) -> bool:
    """Returns True if an adapter name belongs to a known VPN, container, or VM switch."""
    cleaned = (name or "").strip()
    if not cleaned:
        return False
    return bool(_VIRTUAL_IFACE_PATTERN.search(cleaned))


def _can_bind_tcp(host: str, port: int) -> bool:
    """Checks whether a TCP port can be bound without shadowing an active listener."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    bind_host = host.strip("[]")
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            if os.name != "nt":
                # POSIX TIME_WAIT sockets can be safely reused, whereas on Windows
                # SO_REUSEADDR permits hijacking an active port; omit it on Windows.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            elif hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((bind_host, port))
        return True
    except OSError:
        return False


def is_port_available(host: str, port: int) -> bool:
    """Returns True when TCP port is free on the target host and not actively accepting loopback."""
    if not (1 <= port <= 65535):
        return False
    if not _can_bind_tcp(host, port):
        return False
    # If binding wildcard 0.0.0.0, ensure nothing is bound specifically on 127.0.0.1.
    if host.strip() in ("0.0.0.0", "::", "[::]") and not _can_bind_tcp("127.0.0.1", port):
        return False
    return True


def find_available_port(
    *,
    host: str = "127.0.0.1",
    preferred_port: int = DEFAULT_PORT,
    fallback_start: int = FALLBACK_PORT_START,
    fallback_end: int = FALLBACK_PORT_END,
) -> int:
    """Selects preferred_port if free, otherwise searches fallback_start..fallback_end."""
    if not (1 <= preferred_port <= 65535):
        raise PortUnavailableError(f"Invalid preferred port: {preferred_port}")

    candidates = [preferred_port]
    for port in range(fallback_start, fallback_end + 1):
        if port != preferred_port and 1 <= port <= 65535:
            candidates.append(port)

    for candidate in candidates:
        if is_port_available(host, candidate):
            return candidate

    raise PortUnavailableError(
        f"No free TCP port available on {host} (tried {preferred_port} and {fallback_start}-{fallback_end})."
    )


def _probe_outbound_ipv4() -> str | None:
    """Queries OS routing table via zero-packet UDP connect to find primary source IPv4."""
    for target in ("192.0.2.1", "10.255.255.254", "172.16.0.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((target, 80))
                local_ip = str(sock.getsockname()[0])
                if is_private_lan_ipv4(local_ip):
                    return local_ip
        except OSError:
            continue
    return None


def _linux_default_gateway_interfaces() -> set[str]:
    """Reads /proc/net/route to identify Linux interfaces carrying a default IPv4 route."""
    route_file = Path("/proc/net/route")
    if not route_file.is_file():
        return set()
    ifaces: set[str] = set()
    try:
        lines = route_file.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ifaces
    for line in lines[1:]:
        cols = line.split()
        if len(cols) >= 8 and cols[1] == "00000000":
            ifaces.add(cols[0])
    return ifaces


def _linux_interface_ipv4s() -> list[tuple[str, str]]:
    """Collects (interface_name, ipv4) pairs on Linux using `ip -j -4 addr show` if present."""
    try:
        import json

        res = subprocess.run(
            ["ip", "-j", "-4", "addr", "show"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        data = json.loads(res.stdout)
        pairs: list[tuple[str, str]] = []
        for iface in data:
            name = str(iface.get("ifname", ""))
            for addr_info in iface.get("addr_info", []):
                if addr_info.get("family") == "inet" and addr_info.get("local"):
                    pairs.append((name, str(addr_info["local"])))
        return pairs
    except Exception:
        return []


def _windows_interface_candidates() -> list[LanInterfaceCandidate]:
    """Collects Windows IPv4 candidates with gateway and virtual-adapter classification."""
    if os.name != "nt":
        return []
    ps_cmd = (
        "Get-NetIPConfiguration | ForEach-Object { "
        "$gw = ($_.IPv4DefaultGateway | Select-Object -First 1).NextHop; "
        "$alias = $_.InterfaceAlias; "
        "$desc = $_.InterfaceDescription; "
        "foreach ($ip in $_.IPv4Address) { "
        "[PSCustomObject]@{IP=$ip.IPAddress; Alias=$alias; Desc=$desc; HasGw=[bool]$gw} "
        "} } | ConvertTo-Json -Compress"
    )
    try:
        import json

        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
            creationflags=creation_flags,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        raw = json.loads(res.stdout)
        items = raw if isinstance(raw, list) else [raw]
        result: list[LanInterfaceCandidate] = []
        for item in items:
            ip = str(item.get("IP", "")).strip()
            if not is_private_lan_ipv4(ip):
                continue
            alias = str(item.get("Alias", ""))
            desc = str(item.get("Desc", ""))
            has_gw = bool(item.get("HasGw", False))
            virtual = is_virtual_interface_name(f"{alias} {desc}")
            score = (100 if has_gw else 0) + (50 if not virtual else -100)
            result.append(
                LanInterfaceCandidate(
                    ip=ip,
                    interface_name=alias or desc,
                    has_default_gateway=has_gw,
                    is_virtual=virtual,
                    priority_score=score,
                )
            )
        return result
    except Exception:
        return []


def list_lan_candidates() -> list[LanInterfaceCandidate]:
    """Discovers and ranks private RFC 1918 LAN IPv4 addresses, deprioritizing virtual adapters."""
    by_ip: dict[str, LanInterfaceCandidate] = {}

    def _register(candidate: LanInterfaceCandidate) -> None:
        existing = by_ip.get(candidate.ip)
        if existing is None or candidate.priority_score > existing.priority_score:
            by_ip[candidate.ip] = candidate

    if os.name == "nt":
        for cand in _windows_interface_candidates():
            _register(cand)
    elif sys.platform.startswith("linux"):
        gw_ifaces = _linux_default_gateway_interfaces()
        for iface_name, ip in _linux_interface_ipv4s():
            if not is_private_lan_ipv4(ip):
                continue
            has_gw = iface_name in gw_ifaces
            virtual = is_virtual_interface_name(iface_name)
            score = (100 if has_gw else 0) + (50 if not virtual else -100)
            _register(
                LanInterfaceCandidate(
                    ip=ip,
                    interface_name=iface_name,
                    has_default_gateway=has_gw,
                    is_virtual=virtual,
                    priority_score=score,
                )
            )

    outbound_ip = _probe_outbound_ipv4()
    if outbound_ip:
        existing = by_ip.get(outbound_ip)
        if existing is not None:
            _register(
                LanInterfaceCandidate(
                    ip=outbound_ip,
                    interface_name=existing.interface_name,
                    has_default_gateway=True,
                    is_virtual=existing.is_virtual,
                    priority_score=existing.priority_score + 40,
                )
            )
        else:
            _register(
                LanInterfaceCandidate(
                    ip=outbound_ip,
                    interface_name="default-route",
                    has_default_gateway=True,
                    is_virtual=False,
                    priority_score=140,
                )
            )

    try:
        hostname = socket.gethostname().strip()
        if hostname:
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                cand_ip = str(info[4][0])
                if is_private_lan_ipv4(cand_ip) and cand_ip not in by_ip:
                    _register(LanInterfaceCandidate(ip=cand_ip, priority_score=10))
    except OSError:
        pass

    ranked = sorted(by_ip.values(), key=lambda c: (-c.priority_score, c.ip))
    non_virtual = [c for c in ranked if not c.is_virtual]
    return non_virtual if non_virtual else ranked


def get_primary_lan_ip() -> str | None:
    """Returns the highest-priority private LAN IPv4 address for employee access links."""
    candidates = list_lan_candidates()
    return candidates[0].ip if candidates else None


def build_access_urls(profile: str, port: int) -> tuple[str, list[str]]:
    """Returns (local_url, lan_urls) for the active runtime profile and port."""
    local_url = f"http://127.0.0.1:{port}"
    if profile != "lan":
        return local_url, []
    lan_urls = [f"http://{cand.ip}:{port}" for cand in list_lan_candidates()]
    return local_url, lan_urls
