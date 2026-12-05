"""Management command to serve Flowdow via production-grade Waitress WSGI server."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from waitress import serve

from apps.core.setup import SetupService
from config.runtime import _format_http_origin, get_display_lan_ips, parse_env_port

logger = logging.getLogger("flowdow.server")


def _is_loopback_host(host: str) -> bool:
    return (host or "").strip().lower() in ("127.0.0.1", "localhost", "::1", "[::1]")


def _ensure_port_csrf_origins(port: int) -> None:
    if getattr(settings, "FLOWDOW_RUNTIME_PROFILE", "prod") not in ("desktop", "lan"):
        return
    origins = list(getattr(settings, "CSRF_TRUSTED_ORIGINS", []))
    for host in getattr(settings, "ALLOWED_HOSTS", []):
        for origin in _format_http_origin(host, port):
            if origin not in origins:
                origins.append(origin)
    settings.CSRF_TRUSTED_ORIGINS = origins


class Command(BaseCommand):
    """Serves Flowdow with Waitress, WhiteNoise static assets, and profile-aware safety guards."""

    help = "Run Flowdow using Waitress WSGI server (recommended for Windows desktop/LAN mode)."

    def add_arguments(self, parser: Any) -> None:
        profile = getattr(settings, "FLOWDOW_RUNTIME_PROFILE", "prod")
        default_host = "0.0.0.0" if profile == "lan" else "127.0.0.1"
        default_port = parse_env_port(default=8000) or 8000
        try:
            default_threads = max(1, int(os.getenv("WAITRESS_THREADS", "8")))
        except ValueError:
            default_threads = 8

        parser.add_argument(
            "--host",
            default=default_host,
            help=f"Bind address (default: {default_host} for active profile '{profile}').",
        )
        parser.add_argument(
            "--port",
            type=int,
            default=default_port,
            help=f"TCP port to listen on (default: {default_port}).",
        )
        parser.add_argument(
            "--threads",
            type=int,
            default=default_threads,
            help=f"Number of Waitress worker threads (default: {default_threads}).",
        )
        parser.add_argument(
            "--allow-network",
            action="store_true",
            help="Explicitly allow non-loopback host binding outside 'lan' profile.",
        )
        parser.add_argument(
            "--migrate",
            action="store_true",
            help="Run pending database migrations before starting (automatic in desktop/lan).",
        )
        parser.add_argument(
            "--skip-migrate",
            action="store_true",
            help="Skip automatic migrations in desktop/lan profiles.",
        )
        parser.add_argument(
            "--skip-collectstatic",
            action="store_true",
            help="Skip automatic collectstatic check in desktop/lan profiles.",
        )

    def _prepare_runtime(self, *, profile: str, options: dict[str, Any]) -> None:
        should_migrate = bool(options["migrate"]) or (
            profile in ("desktop", "lan") and not bool(options["skip_migrate"])
        )
        if should_migrate:
            self.stdout.write("Applying database migrations...")
            call_command("migrate", interactive=False, stdout=self.stdout, stderr=self.stderr)

        should_collectstatic = (
            profile in ("desktop", "lan")
            and not bool(options["skip_collectstatic"])
            and not settings.DEBUG
        )
        if should_collectstatic:
            static_root = Path(settings.STATIC_ROOT)
            needs_collect = not static_root.exists() or not any(static_root.iterdir())
            if needs_collect:
                self.stdout.write(f"Collecting static assets into {static_root}...")
                try:
                    call_command("collectstatic", interactive=False, verbosity=0)
                except PermissionError as exc:
                    raise CommandError(
                        f"STATIC_ROOT '{static_root}' is not writable and contains no pre-collected assets."
                    ) from exc

    def _print_startup_notices(self, *, profile: str, host: str, port: int) -> None:
        local_url = f"http://127.0.0.1:{port}"
        self.stdout.write(
            self.style.SUCCESS(
                f"Flowdow Waitress server starting (profile={profile}, bind={host}:{port})"
            )
        )
        self.stdout.write(f"Local URL: {local_url}")

        if not _is_loopback_host(host):
            lan_ips = get_display_lan_ips()
            lan_urls = [f"http://{ip}:{port}" for ip in lan_ips]
            warning_msg = (
                f"WARNING: Flowdow is listening on the network over UNENCRYPTED HTTP ({host}:{port}). "
                "Use strictly inside a trusted Private/Domain LAN; do not expose port directly to the internet "
                "without an HTTPS reverse proxy. Windows Firewall rule: allow inbound TCP port "
                f"{port} for Private,Domain profiles only."
            )
            logger.warning(warning_msg)
            self.stdout.write(self.style.WARNING(warning_msg))
            if lan_urls:
                self.stdout.write("LAN URLs: " + ", ".join(lan_urls))
            self.stdout.write("Allowed hosts: " + ", ".join(settings.ALLOWED_HOSTS))

        if SetupService.is_setup_required():
            if profile == "lan" and not SetupService.is_remote_setup_allowed():
                self.stdout.write(
                    f"Initial setup pending: open {local_url}/setup/ locally on this server."
                )
            elif profile in ("lan", "prod"):
                token = SetupService.ensure_setup_token()
                token_file = SetupService._token_file_path()
                self.stdout.write(
                    self.style.WARNING(
                        f"Initial setup pending. Localhost opens {local_url}/setup/ directly "
                        f"(in lan); remote setup requires one-time token: {token} "
                        f"(saved at {token_file})"
                    )
                )
            else:
                self.stdout.write(f"Initial setup pending: open {local_url}/setup/ in browser.")

    def handle(self, *args: Any, **options: Any) -> None:
        profile = getattr(settings, "FLOWDOW_RUNTIME_PROFILE", "prod")
        host = str(options["host"]).strip()
        port = int(options["port"])
        threads = int(options["threads"])

        if not (1 <= port <= 65535):
            raise CommandError(f"Invalid --port {port}. Expected 1..65535.")
        if threads < 1:
            raise CommandError(f"Invalid --threads {threads}. Expected >= 1.")

        if not _is_loopback_host(host) and profile != "lan" and not bool(options["allow_network"]):
            raise CommandError(
                f"Refusing to bind non-loopback address '{host}' under profile '{profile}'. "
                "Set FLOWDOW_RUNTIME_PROFILE=lan (or pass --allow-network explicitly)."
            )

        _ensure_port_csrf_origins(port)
        self._prepare_runtime(profile=profile, options=options)
        self._print_startup_notices(profile=profile, host=host, port=port)

        # Import WSGI application after migrate/collectstatic so WhiteNoise sees collected assets.
        from config.wsgi import application

        serve(
            application,
            host=host,
            port=port,
            threads=threads,
            ident="Flowdow",
        )
