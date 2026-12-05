"""Controlled LAN interface discovery, ALLOWED_HOSTS, and CSRF origins helpers."""

from __future__ import annotations

import ipaddress
import socket

from config.runtime.env import RuntimeProfile

_RFC1918_NETWORKS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)


def is_private_lan_ipv4(raw_ip: str) -> bool:
    """Returns True only for RFC 1918 private LAN IPv4 addresses (excluding CGNAT/APIPA/public)."""
    try:
        addr = ipaddress.ip_address(raw_ip.strip())
    except ValueError:
        return False
    if not isinstance(addr, ipaddress.IPv4Address):
        return False
    if addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_unspecified:
        return False
    return any(addr in network for network in _RFC1918_NETWORKS)


def discover_lan_hosts() -> list[str]:
    """Discovers strictly controlled LAN IPv4 (RFC 1918) and local hostnames for lan profile."""
    hosts: list[str] = []

    def _add(item: str) -> None:
        cleaned = (item or "").strip()
        if cleaned and cleaned not in ("*", "0.0.0.0", "::") and cleaned not in hosts:
            hosts.append(cleaned)

    for base_host in ("localhost", "127.0.0.1", "[::1]"):
        _add(base_host)

    for probe_target in ("192.0.2.1", "10.255.255.254"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((probe_target, 80))
                local_ip = sock.getsockname()[0]
                if is_private_lan_ipv4(local_ip):
                    _add(local_ip)
        except OSError:
            continue

    try:
        hostname = socket.gethostname().strip()
    except OSError:
        hostname = ""

    if hostname:
        try:
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                candidate_ip = str(info[4][0])
                if is_private_lan_ipv4(candidate_ip):
                    _add(candidate_ip)
        except OSError:
            pass

        if hostname not in ("*", "0.0.0.0"):
            _add(hostname)
            short_name = hostname.split(".")[0]
            if short_name and short_name not in ("*", "0.0.0.0"):
                _add(short_name)
                if not short_name.lower().endswith(".local"):
                    _add(f"{short_name}.local")

    return hosts


def get_display_lan_ips() -> list[str]:
    """Returns discovered private LAN IPv4 addresses suitable for employee access URLs."""
    return [item for item in discover_lan_hosts() if is_private_lan_ipv4(item)]


def _format_http_origin(host: str, port: int | None) -> list[str]:
    """Builds http:// origins (with and without explicit port) for Django CSRF_TRUSTED_ORIGINS."""
    cleaned = host.strip()
    if not cleaned or cleaned in ("*", "0.0.0.0", "testserver"):
        return []
    if ":" in cleaned and not cleaned.startswith("["):
        netloc_host = f"[{cleaned}]"
    else:
        netloc_host = cleaned

    origins = [f"http://{netloc_host}"]
    if port is not None and port != 80:
        origins.append(f"http://{netloc_host}:{port}")
    return origins


def resolve_hosts_and_csrf(
    *,
    profile: RuntimeProfile,
    debug: bool,
    raw_allowed_hosts: str | None,
    raw_csrf_origins: str | None,
    lan_auto_hosts: bool,
    port: int | None,
) -> tuple[list[str], list[str], str]:
    """Resolves ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, and _default_allowed_hosts."""
    default_hosts_str = "localhost,127.0.0.1" if (debug or profile in ("desktop", "lan")) else ""
    env_hosts_raw = default_hosts_str if raw_allowed_hosts is None else raw_allowed_hosts

    allowed_hosts: list[str] = []
    for host in env_hosts_raw.split(","):
        cleaned = host.strip()
        if cleaned and cleaned not in allowed_hosts:
            allowed_hosts.append(cleaned)

    if profile == "desktop":
        for req in ("localhost", "127.0.0.1", "[::1]"):
            if req not in allowed_hosts:
                allowed_hosts.append(req)
    elif profile == "lan" and lan_auto_hosts:
        for req in discover_lan_hosts():
            if req not in allowed_hosts:
                allowed_hosts.append(req)

    if debug and "testserver" not in allowed_hosts:
        allowed_hosts.append("testserver")

    csrf_origins: list[str] = []
    for origin in (raw_csrf_origins or "").split(","):
        cleaned = origin.strip()
        if cleaned and cleaned not in csrf_origins:
            csrf_origins.append(cleaned)

    if profile in ("desktop", "lan"):
        for host in allowed_hosts:
            for origin in _format_http_origin(host, port):
                if origin not in csrf_origins:
                    csrf_origins.append(origin)

    return allowed_hosts, csrf_origins, default_hosts_str
