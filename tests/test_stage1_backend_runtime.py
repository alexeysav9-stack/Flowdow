"""Tests for Stage 1 desktop/LAN backend readiness, SQLite WAL, /setup/ security, and Waitress."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.db.backends.sqlite3.base import DatabaseWrapper
from django.urls import reverse

from apps.accounts.models import User, UserRole
from apps.audit.models import AuditLog
from apps.core import db as core_db
from apps.core.models import SetupCompletion
from apps.core.setup import (
    SetupAlreadyCompletedError,
    SetupService,
    SetupTokenRateLimitError,
    reset_setup_token_rate_limit,
)
from apps.organizations.models import Organization
from config import runtime as runtime_cfg
from config.runtime import network as runtime_network
from config.runtime import storage as runtime_storage

BASE_DIR = Path(__file__).resolve().parent.parent


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _clean_subprocess_env(extra: dict[str, str]) -> dict[str, str]:
    """Builds a minimal env preserving OS runtime vars without inherited .env/pytest DB overrides."""
    keep_keys = (
        "PATH",
        "HOME",
        "USERPROFILE",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "APPDATA",
        "SYSTEMROOT",
        "COMSPEC",
        "TEMP",
        "TMP",
        "WINDIR",
        "LANG",
        "LC_ALL",
    )
    base = {k: os.environ[k] for k in keep_keys if k in os.environ}
    base.setdefault("PATH", "/usr/bin:/bin")
    base.setdefault("HOME", "/tmp")
    base["DJANGO_SETTINGS_MODULE"] = "config.settings"
    base["PYTHONUTF8"] = "1"
    base["PYTHONIOENCODING"] = "utf-8"
    base.update(extra)
    return base


def test_runtime_profile_desktop_isolates_data_dir_secret_and_ignores_dev_env(tmp_path: Path):
    """desktop profile ignores repo .env, isolates SQLite/media/logs/secret in FLOWDOW_DATA_DIR."""
    data_dir = tmp_path / "user_data"
    env = _clean_subprocess_env(
        {
            "FLOWDOW_RUNTIME_PROFILE": "desktop",
            "FLOWDOW_DATA_DIR": str(data_dir),
        }
    )
    probe = (
        "import json, logging; import django; django.setup(); from django.conf import settings; "
        "logging.getLogger('flowdow.test').warning('desktop-log-probe'); "
        "print(json.dumps({"
        "'profile': settings.FLOWDOW_RUNTIME_PROFILE, "
        "'debug': settings.DEBUG, "
        "'web_setup': settings.FLOWDOW_ENABLE_WEB_SETUP, "
        "'db_engine': settings.DATABASES['default']['ENGINE'], "
        "'db_name': str(settings.DATABASES['default']['NAME']), "
        "'db_options': settings.DATABASES['default']['OPTIONS'], "
        "'media_root': str(settings.MEDIA_ROOT), "
        "'static_root': str(settings.STATIC_ROOT), "
        "'secret_len': len(settings.SECRET_KEY), "
        "'secret': settings.SECRET_KEY, "
        "'ssl_redirect': settings.SECURE_SSL_REDIRECT, "
        "'session_secure': settings.SESSION_COOKIE_SECURE, "
        "'csrf_secure': settings.CSRF_COOKIE_SECURE, "
        "'hsts': settings.SECURE_HSTS_SECONDS, "
        "'coop': settings.SECURE_CROSS_ORIGIN_OPENER_POLICY, "
        "'hosts': settings.ALLOWED_HOSTS"
        "}))"
    )
    import json

    res1 = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=BASE_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    info1 = json.loads(res1.stdout.strip())
    assert info1["profile"] == "desktop"
    assert info1["debug"] is False
    assert info1["web_setup"] is True
    assert info1["db_engine"] == "django.db.backends.sqlite3"
    assert Path(info1["db_name"]) == data_dir / "flowdow.sqlite3"
    assert info1["db_options"]["timeout"] == 15
    assert info1["db_options"]["transaction_mode"] == "IMMEDIATE"
    assert Path(info1["media_root"]) == data_dir / "media"
    assert Path(info1["static_root"]) == BASE_DIR / "staticfiles"
    assert info1["secret_len"] >= 50
    assert info1["ssl_redirect"] is False
    assert info1["session_secure"] is False
    assert info1["csrf_secure"] is False
    assert info1["hsts"] == 0
    assert info1["coop"] is None
    assert "127.0.0.1" in info1["hosts"]
    assert "*" not in info1["hosts"] and "0.0.0.0" not in info1["hosts"]
    assert (data_dir / ".secret_key").is_file()
    assert (data_dir / "logs" / "flowdow.log").is_file()
    assert "desktop-log-probe" in (data_dir / "logs" / "flowdow.log").read_text(encoding="utf-8")

    # Data-dir .env works without exposing dev .env, and .secret_key persists across restarts
    (data_dir / ".env").write_text("FLOWDOW_ORGANIZATION_NAME=DataDir Org\n", encoding="utf-8")
    res2 = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json; from django.conf import settings; print(json.dumps({'secret': settings.SECRET_KEY, 'org': settings.FLOWDOW_ORGANIZATION_NAME}))",
        ],
        cwd=BASE_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    info2 = json.loads(res2.stdout.strip())
    assert info2["secret"] == info1["secret"]
    assert info2["org"] == "DataDir Org"


def test_runtime_profile_prod_preserves_strict_defaults_and_rejects_invalid(tmp_path: Path):
    """prod profile preserves strict validation, HTTPS defaults, and disables web setup by default."""
    bad_env = _clean_subprocess_env(
        {
            "FLOWDOW_RUNTIME_PROFILE": "prod",
            "DEBUG": "False",
            "SECRET_KEY": "",
            "ALLOWED_HOSTS": "flowdow.corp.local",
        }
    )
    # Run from tmp_path or ensure explicit empty SECRET_KEY triggers ImproperlyConfigured
    fail_res = subprocess.run(
        [sys.executable, "-c", "from django.conf import settings; _ = settings.DEBUG"],
        cwd=BASE_DIR,
        env=bad_env,
        capture_output=True,
        text=True,
    )
    assert fail_res.returncode != 0
    assert "ImproperlyConfigured" in fail_res.stderr

    good_env = _clean_subprocess_env(
        {
            "FLOWDOW_RUNTIME_PROFILE": "prod",
            "DEBUG": "False",
            "SECRET_KEY": "P9#kR4!vT2$zL7^mW5&xQ8*cB1(nY6)jF3+sD0=hA9_uE2-gM4",
            "ALLOWED_HOSTS": "flowdow.corp.local",
            "DB_ENGINE": "django.db.backends.postgresql",
            "DB_PASSWORD": "StrongUniqueProdPassword!2026",
        }
    )
    import json

    ok_res = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json; from django.conf import settings; print(json.dumps({'web_setup': settings.FLOWDOW_ENABLE_WEB_SETUP, 'ssl': settings.SECURE_SSL_REDIRECT, 'cookie': settings.SESSION_COOKIE_SECURE, 'hsts': settings.SECURE_HSTS_SECONDS}))",
        ],
        cwd=BASE_DIR,
        env=good_env,
        check=True,
        capture_output=True,
        text=True,
    )
    prod_info = json.loads(ok_res.stdout.strip())
    assert prod_info["web_setup"] is False
    assert prod_info["ssl"] is True
    assert prod_info["cookie"] is True
    assert prod_info["hsts"] == 31536000


def test_runtime_profile_invalid_raises(monkeypatch):
    monkeypatch.setenv("FLOWDOW_RUNTIME_PROFILE", "cloud_unknown")
    with pytest.raises(ImproperlyConfigured):
        runtime_cfg.resolve_runtime_profile()


def test_sqlite_rejects_unc_windows_remote_drive_and_linux_network_mounts(
    monkeypatch, tmp_path: Path
):
    """SQLite paths on UNC, mapped SMB drives, or Linux SMB/NFS mounts are rejected."""
    for unc in (
        r"\\fileserver\share\flowdow.sqlite3",
        "//fileserver/share/flowdow.sqlite3",
        r"\\?\UNC\fileserver\share\flowdow.sqlite3",
    ):
        with pytest.raises(ImproperlyConfigured):
            runtime_cfg.assert_local_sqlite_storage(unc)

    monkeypatch.setenv("FLOWDOW_DATA_DIR", r"\\fileserver\share\flowdow")
    with pytest.raises(ImproperlyConfigured):
        runtime_cfg.resolve_data_dir("lan", BASE_DIR)
    monkeypatch.delenv("FLOWDOW_DATA_DIR", raising=False)

    with patch.object(runtime_storage, "_is_windows_remote_drive", return_value=True):
        with pytest.raises(ImproperlyConfigured):
            runtime_cfg.assert_local_sqlite_storage(tmp_path / "flowdow.sqlite3")

    for net_fs in ("cifs", "smbfs", "nfs", "nfs4", "sshfs"):
        with (
            patch.object(runtime_storage.sys, "platform", "linux"),
            patch.object(runtime_storage, "_detect_linux_mount_fstype", return_value=net_fs),
        ):
            with pytest.raises(ImproperlyConfigured):
                runtime_cfg.assert_local_sqlite_storage(tmp_path / "flowdow.sqlite3")

    # Local disk succeeds cleanly
    with patch.object(runtime_storage, "_detect_linux_mount_fstype", return_value="ext4"):
        runtime_cfg.assert_local_sqlite_storage(tmp_path / "flowdow.sqlite3")


def test_lan_host_discovery_filters_cgnat_apipa_and_public_ips(monkeypatch):
    """LAN discovery includes only RFC 1918 private IPv4 and local hostnames, never CGNAT/public."""
    assert runtime_cfg.is_private_lan_ipv4("192.168.10.25") is True
    assert runtime_cfg.is_private_lan_ipv4("10.0.1.5") is True
    assert runtime_cfg.is_private_lan_ipv4("172.16.0.10") is True
    assert runtime_cfg.is_private_lan_ipv4("172.31.255.20") is True
    assert runtime_cfg.is_private_lan_ipv4("100.64.0.12") is False
    assert runtime_cfg.is_private_lan_ipv4("169.254.10.20") is False
    assert runtime_cfg.is_private_lan_ipv4("8.8.8.8") is False
    assert runtime_cfg.is_private_lan_ipv4("127.0.0.1") is False

    class _FakeUdpSocket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def connect(self, addr):
            return None

        def getsockname(self):
            return ("192.168.50.10", 54321)

    monkeypatch.setattr(runtime_network.socket, "socket", lambda *a, **kw: _FakeUdpSocket())
    monkeypatch.setattr(runtime_network.socket, "gethostname", lambda: "office-srv.corp")
    monkeypatch.setattr(
        runtime_network.socket,
        "getaddrinfo",
        lambda *a, **kw: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.50.10", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.12.3", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.44.5", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("203.0.113.99", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.20.30.40", 0)),
        ],
    )

    hosts, csrf_origins, _default_str = runtime_cfg.resolve_hosts_and_csrf(
        profile="lan",
        debug=False,
        raw_allowed_hosts=None,
        raw_csrf_origins=None,
        lan_auto_hosts=True,
        port=8010,
    )
    assert "192.168.50.10" in hosts
    assert "10.20.30.40" in hosts
    assert "office-srv.corp" in hosts
    assert "office-srv.local" in hosts
    assert "100.64.12.3" not in hosts
    assert "169.254.44.5" not in hosts
    assert "203.0.113.99" not in hosts
    assert "*" not in hosts and "0.0.0.0" not in hosts
    assert "http://192.168.50.10:8010" in csrf_origins
    assert "http://[::1]:8010" in csrf_origins


def test_run_waitress_guards_network_bind_and_prod_migrations(settings, monkeypatch, capsys):
    """run_waitress blocks accidental 0.0.0.0 in desktop/prod and does not auto-migrate prod."""
    called_commands: list[str] = []
    served: list[dict] = []

    monkeypatch.setattr(
        "apps.core.management.commands.run_waitress.call_command",
        lambda name, *a, **kw: called_commands.append(name),
    )
    monkeypatch.setattr(
        "apps.core.management.commands.run_waitress.serve",
        lambda app, **kw: served.append(kw),
    )

    settings.FLOWDOW_RUNTIME_PROFILE = "desktop"
    with pytest.raises(CommandError):
        call_command("run_waitress", host="0.0.0.0", port=8011)
    assert not served

    # In prod, run_waitress must NOT auto-run migrate or collectstatic
    settings.FLOWDOW_RUNTIME_PROFILE = "prod"
    settings.FLOWDOW_ENABLE_WEB_SETUP = False
    call_command("run_waitress", host="127.0.0.1", port=8011)
    assert called_commands == []
    assert served and served[-1]["host"] == "127.0.0.1"

    # In lan, run_waitress runs migrate, warns about unencrypted HTTP & firewall, and prints URLs
    settings.FLOWDOW_RUNTIME_PROFILE = "lan"
    settings.FLOWDOW_ENABLE_WEB_SETUP = False
    call_command("run_waitress", host="0.0.0.0", port=8012, skip_collectstatic=True)
    assert "migrate" in called_commands
    out = capsys.readouterr().out
    assert "UNENCRYPTED HTTP" in out
    assert "Windows Firewall" in out


def test_sqlite_wal_single_shot_timeout_sync_and_concurrent_writes(
    tmp_path: Path, django_db_blocker
):
    """SQLite configures busy_timeout from OPTIONS, sets WAL once per file, and handles concurrent writes."""
    db_file = tmp_path / "wal_concurrency.sqlite3"
    core_db.reset_wal_cache()

    executed_pragmas: list[str] = []

    def _new_wrapper() -> DatabaseWrapper:
        wrapper = DatabaseWrapper(
            {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": str(db_file),
                "OPTIONS": {"timeout": 15, "transaction_mode": "IMMEDIATE"},
                "TIME_ZONE": "UTC",
                "CONN_HEALTH_CHECKS": False,
                "CONN_MAX_AGE": 0,
                "AUTOCOMMIT": True,
                "ATOMIC_REQUESTS": False,
            }
        )
        return wrapper

    # Intercept cursor.execute on 3 sequential connections to verify single-shot WAL setup
    orig_create_cursor = DatabaseWrapper.create_cursor

    def _recording_cursor(self, name=None):
        cur = orig_create_cursor(self, name=name)
        orig_execute = cur.execute

        def _wrapped_execute(sql, params=None):
            if "PRAGMA" in sql:
                executed_pragmas.append(sql.strip())
            return orig_execute(sql) if params is None else orig_execute(sql, params)

        cur.execute = _wrapped_execute
        return cur

    with django_db_blocker.unblock():
        with patch.object(DatabaseWrapper, "create_cursor", _recording_cursor):
            for idx in range(3):
                w = _new_wrapper()
                w.ensure_connection()
                if idx == 0:
                    with w.cursor() as cur:
                        cur.execute(
                            "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, val TEXT)"
                        )
                        assert cur.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"
                        assert cur.execute("PRAGMA busy_timeout;").fetchone()[0] == 15000
                        assert cur.execute("PRAGMA synchronous;").fetchone()[0] == 1
                w.close()

        wal_set_calls = [s for s in executed_pragmas if s.upper() == "PRAGMA JOURNAL_MODE=WAL;"]
        wal_check_calls = [s for s in executed_pragmas if s.upper() == "PRAGMA JOURNAL_MODE;"]
        assert len(wal_set_calls) == 1
        # Connection 1 reads PRAGMA journal_mode twice (inside signal + test assert);
        # Connections 2 and 3 skip both checking and setting WAL completely.
        assert len(wal_check_calls) == 2

        # Concurrent multi-threaded writes using BEGIN IMMEDIATE + WAL + 15000ms busy_timeout
        barrier = threading.Barrier(8)

        def _writer(worker_id: int) -> int:
            w = _new_wrapper()
            try:
                w.ensure_connection()
                barrier.wait(timeout=10)
                for step in range(5):
                    with w.cursor() as cur:
                        cur.execute("BEGIN IMMEDIATE")
                        cur.execute(
                            "INSERT INTO items (val) VALUES (?)",
                            [f"w{worker_id}_s{step}"],
                        )
                        cur.execute("COMMIT")
                return 5
            finally:
                w.close()

        with ThreadPoolExecutor(max_workers=8) as pool:
            counts = [f.result() for f in [pool.submit(_writer, idx) for idx in range(8)]]
        assert sum(counts) == 40

        check_w = _new_wrapper()
        try:
            with check_w.cursor() as cur:
                assert cur.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 40
        finally:
            check_w.close()


@pytest.mark.django_db
def test_setup_middleware_and_wizard_desktop_flow_ru_and_en(client, settings, tmp_path: Path):
    """Desktop profile redirects uninitialized app to /setup/, switches locale, logs in admin, then returns 404."""
    settings.FLOWDOW_RUNTIME_PROFILE = "desktop"
    settings.FLOWDOW_ENABLE_WEB_SETUP = True
    settings.FLOWDOW_SETUP_TOKEN_FILE = tmp_path / ".setup_token"

    assert User.objects.count() == 0

    # Redirects to /setup/ across normal pages while keeping /health/ accessible
    assert client.get(reverse("core:dashboard")).url == reverse("core:setup")
    assert client.get(reverse("accounts:login")).url == reverse("core:setup")
    assert client.get(reverse("documents:list")).url == reverse("core:setup")

    health_res = client.get(reverse("core:health"))
    assert health_res.status_code == 200
    assert health_res.json()["status"] == "healthy"

    # RU & EN locale switch on /setup/
    setup_url = reverse("core:setup")
    ru_res = client.get(setup_url)
    assert ru_res.status_code == 200
    assert "Первичная настройка Flowdow" in ru_res.content.decode("utf-8")

    lang_res = client.post(
        reverse("set_language"),
        {"language": "en", "next": setup_url},
        follow=True,
    )
    assert lang_res.status_code == 200
    assert "Flowdow Initial Setup" in lang_res.content.decode("utf-8")

    # Weak password validation renders inline without creating admin
    weak_res = client.post(
        setup_url,
        {
            "organization_name": "Test Org",
            "username": "firstadmin",
            "email": "",
            "password1": "12345",
            "password2": "12345",
        },
    )
    assert weak_res.status_code == 200
    assert User.objects.count() == 0

    # Valid setup creates superuser ADMIN + Organization, logs in, writes audit, and locks /setup/ with 404
    ok_res = client.post(
        setup_url,
        {
            "organization_name": "ООО «Поток»",
            "username": "firstadmin",
            "email": "boss@potok.local",
            "password1": "StrongAdminPass!2026",
            "password2": "StrongAdminPass!2026",
        },
        follow=True,
    )
    assert ok_res.status_code == 200
    assert ok_res.context["user"].is_authenticated
    assert ok_res.context["user"].username == "firstadmin"
    assert "ООО «Поток»" in ok_res.content.decode("utf-8")

    admin = User.objects.get(username="firstadmin")
    assert admin.role == UserRole.ADMIN
    assert admin.is_superuser is True
    assert admin.is_staff is True
    assert Organization.objects.get().name == "ООО «Поток»"
    assert SetupCompletion.objects.filter(singleton_key="default", initialized_by=admin).exists()
    assert AuditLog.objects.filter(action="SYSTEM_INITIALIZED", user=admin).exists()

    # /setup/ is permanently 404 once initialized
    assert client.get(setup_url).status_code == 404
    assert client.post(setup_url, {"organization_name": "Evil"}).status_code == 404


@pytest.mark.django_db
def test_setup_disabled_in_prod_returns_404_and_no_redirect(client, settings):
    """When FLOWDOW_ENABLE_WEB_SETUP=False (prod default), empty DB serves login and /setup/ returns 404."""
    settings.FLOWDOW_RUNTIME_PROFILE = "prod"
    settings.FLOWDOW_ENABLE_WEB_SETUP = False

    assert client.get(reverse("accounts:login")).status_code == 200
    assert client.get(reverse("core:setup")).status_code == 404


@pytest.mark.django_db
def test_setup_prod_with_web_setup_enabled_always_requires_token_even_on_localhost(
    client, settings, tmp_path: Path
):
    """When FLOWDOW_WEB_SETUP=True in prod, even 127.0.0.1 requires the one-time setup token."""
    reset_setup_token_rate_limit()
    token_file = tmp_path / ".setup_token"
    settings.FLOWDOW_RUNTIME_PROFILE = "prod"
    settings.FLOWDOW_ENABLE_WEB_SETUP = True
    settings.FLOWDOW_SETUP_TOKEN = ""
    settings.FLOWDOW_SETUP_TOKEN_FILE = token_file
    setup_url = reverse("core:setup")

    res_blocked = client.get(setup_url, REMOTE_ADDR="127.0.0.1")
    assert res_blocked.status_code == 403
    assert token_file.is_file()
    token_val = token_file.read_text(encoding="utf-8").strip()

    unlock_res = client.post(setup_url, {"setup_token": token_val}, REMOTE_ADDR="127.0.0.1")
    assert unlock_res.status_code == 302
    assert unlock_res["Location"] == setup_url
    assert client.get(setup_url, REMOTE_ADDR="127.0.0.1").status_code == 200


@pytest.mark.django_db
def test_setup_lan_protects_remote_requests_with_token_and_rate_limit(
    client, settings, tmp_path: Path
):
    """LAN mode allows direct localhost without token, blocks remote/proxied requests with 403 until token verified."""
    reset_setup_token_rate_limit()
    token_file = tmp_path / ".setup_token"
    settings.FLOWDOW_RUNTIME_PROFILE = "lan"
    settings.FLOWDOW_ENABLE_WEB_SETUP = True
    settings.FLOWDOW_LAN_REMOTE_SETUP = "token"
    settings.FLOWDOW_SETUP_TOKEN = ""
    settings.FLOWDOW_SETUP_TOKEN_FILE = token_file
    setup_url = reverse("core:setup")

    # Spoofed localhost via X-Forwarded-For is NOT trusted as direct localhost -> 403 token gate
    proxied_res = client.get(setup_url, HTTP_X_FORWARDED_FOR="192.168.1.77")
    assert proxied_res.status_code == 403
    assert token_file.is_file()
    token_val = token_file.read_text(encoding="utf-8").strip()
    assert len(token_val) >= 20

    # Remote LAN client gets 403 and CANNOT submit admin creation payload directly
    remote_client = client.__class__()
    remote_get = remote_client.get(setup_url, REMOTE_ADDR="192.168.1.77")
    assert remote_get.status_code == 403
    assert "Одноразовый токен настройки" in remote_get.content.decode("utf-8")

    bypass_post = remote_client.post(
        setup_url,
        {
            "organization_name": "Attacker",
            "username": "attacker",
            "password1": "StrongPass!2026",
            "password2": "StrongPass!2026",
        },
        REMOTE_ADDR="192.168.1.77",
    )
    assert bypass_post.status_code == 403
    assert User.objects.count() == 0

    # Wrong token is rejected and rate-limited after 10 attempts
    for _ in range(10):
        bad_tok = remote_client.post(
            setup_url,
            {"setup_token": "wrong-token-value"},
            REMOTE_ADDR="192.168.1.77",
        )
        assert bad_tok.status_code == 403

    with pytest.raises(SetupTokenRateLimitError):
        SetupService.verify_setup_token("wrong-token-value", client_ip="192.168.1.77")

    # Remote client from another IP can unlock via ?token=... (PRG strips token from URL)
    unlocked_res = remote_client.get(
        f"{setup_url}?token={urllib.parse.quote(token_val)}",
        REMOTE_ADDR="192.168.1.88",
    )
    assert unlocked_res.status_code == 302
    assert unlocked_res["Location"] == setup_url

    form_res = remote_client.get(setup_url, REMOTE_ADDR="192.168.1.88")
    assert form_res.status_code == 200
    assert "Логин администратора" in form_res.content.decode("utf-8")

    # Complete setup and verify one-time .setup_token file is removed from disk
    done_res = remote_client.post(
        setup_url,
        {
            "organization_name": "Офис ЛВС",
            "username": "lan_admin",
            "email": "",
            "password1": "LanAdminStrong!2026",
            "password2": "LanAdminStrong!2026",
        },
        REMOTE_ADDR="192.168.1.88",
    )
    assert done_res.status_code == 302
    assert done_res["Location"] == reverse("core:dashboard")
    assert not token_file.exists()
    assert remote_client.get(setup_url, REMOTE_ADDR="192.168.1.88").status_code == 404


@pytest.mark.django_db
def test_setup_lan_localhost_only_blocks_remote_even_with_token(client, settings, tmp_path: Path):
    """When FLOWDOW_LAN_REMOTE_SETUP=localhost_only, remote requests cannot unlock even with token."""
    settings.FLOWDOW_RUNTIME_PROFILE = "lan"
    settings.FLOWDOW_ENABLE_WEB_SETUP = True
    settings.FLOWDOW_LAN_REMOTE_SETUP = "localhost_only"
    settings.FLOWDOW_SETUP_TOKEN = "valid-secret-token-1234567890"
    settings.FLOWDOW_SETUP_TOKEN_FILE = tmp_path / ".setup_token"
    setup_url = reverse("core:setup")

    remote_res = client.get(
        f"{setup_url}?token=valid-secret-token-1234567890",
        REMOTE_ADDR="192.168.1.50",
    )
    assert remote_res.status_code == 403
    assert "Доступ с сетевого адреса ограничен" in remote_res.content.decode("utf-8")

    # Direct localhost still works immediately
    local_res = client.get(setup_url, REMOTE_ADDR="127.0.0.1")
    assert local_res.status_code == 200


@pytest.mark.parametrize("tx_mode", ["IMMEDIATE", "DEFERRED"])
def test_setup_concurrency_atomicity_on_sqlite_wal(tmp_path: Path, tx_mode: str):
    """Proves at most 1 ADMIN can be created concurrently on SQLite WAL in both IMMEDIATE and DEFERRED modes."""
    data_dir = tmp_path / f"race_{tx_mode.lower()}"
    env = _clean_subprocess_env(
        {
            "FLOWDOW_RUNTIME_PROFILE": "lan",
            "FLOWDOW_DATA_DIR": str(data_dir),
            "SQLITE_TRANSACTION_MODE": tx_mode,
            "SQLITE_TIMEOUT": "15",
        }
    )
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"],
        cwd=BASE_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    import json
    import textwrap

    race_script = textwrap.dedent(
        """
        import json
        import threading
        from concurrent.futures import ThreadPoolExecutor

        import django

        django.setup()
        from django.db import connections
        from apps.accounts.models import User
        from apps.core.models import SetupCompletion
        from apps.core.setup import SetupAlreadyCompletedError, SetupService
        from apps.organizations.models import Organization

        barrier = threading.Barrier(6)

        def worker(idx):
            try:
                barrier.wait(timeout=10)
                SetupService.complete_initial_setup(
                    organization_name=f"Org {idx}",
                    username=f"admin_{idx}",
                    password="StrongRacePassword!2026",
                )
                return "created"
            except SetupAlreadyCompletedError:
                return "already_completed"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = [f.result() for f in [pool.submit(worker, i) for i in range(6)]]

        print(
            json.dumps(
                {
                    "results": results,
                    "users": User.objects.count(),
                    "completions": SetupCompletion.objects.count(),
                    "orgs": Organization.objects.count(),
                }
            )
        )
        """
    )

    res = subprocess.run(
        [sys.executable, "-c", race_script],
        cwd=BASE_DIR,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"Race subprocess failed:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"
    payload = json.loads(res.stdout.strip())
    assert payload["results"].count("created") == 1
    assert payload["results"].count("already_completed") == 5
    assert payload["users"] == 1
    assert payload["completions"] == 1
    assert payload["orgs"] == 1


@pytest.mark.django_db(transaction=True)
def test_setup_concurrency_atomicity_on_postgresql():
    """PostgreSQL concurrency proof: racing initial setup calls create exactly 1 admin & organization."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL concurrency test requires PostgreSQL backend")

    barrier = threading.Barrier(5)

    def _worker(idx: int) -> str:
        try:
            barrier.wait(timeout=10)
            SetupService.complete_initial_setup(
                organization_name=f"PG Org {idx}",
                username=f"pg_admin_{idx}",
                password="StrongPgPassword!2026",
            )
            return "created"
        except SetupAlreadyCompletedError:
            return "already_completed"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = [f.result() for f in [pool.submit(_worker, i) for i in range(5)]]

    assert results.count("created") == 1
    assert results.count("already_completed") == 4
    assert User.objects.count() == 1
    assert SetupCompletion.objects.count() == 1
    assert Organization.objects.count() == 1


def test_waitress_desktop_e2e_setup_whitenoise_and_restart_persistence(tmp_path: Path):
    """E2E: starts run_waitress (DEBUG=False, desktop), completes /setup/ over HTTP, verifies restart."""
    data_dir = tmp_path / "e2e_desktop_data"
    static_dir = tmp_path / "staticfiles"
    port1 = _find_free_port()
    env = _clean_subprocess_env(
        {
            "FLOWDOW_RUNTIME_PROFILE": "desktop",
            "FLOWDOW_DATA_DIR": str(data_dir),
            "STATIC_ROOT": str(static_dir),
            "FLOWDOW_PORT": str(port1),
        }
    )

    def _start_waitress(listen_port: int, run_env: dict[str, str]) -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            [sys.executable, "manage.py", "run_waitress", "--port", str(listen_port)],
            cwd=BASE_DIR,
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.monotonic() + 20.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                raise AssertionError(f"Waitress exited early ({proc.returncode}):\n{out}")
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{listen_port}/health/", timeout=1
                ) as resp:
                    if resp.status == 200:
                        return proc
            except (urllib.error.URLError, TimeoutError, OSError):
                time.sleep(0.2)
        proc.terminate()
        out = proc.stdout.read() if proc.stdout else ""
        raise AssertionError(f"Waitress failed to become healthy within 20s:\n{out}")

    proc1 = _start_waitress(port1, env)
    try:
        # 1. WhiteNoise serves static assets under DEBUG=False with nosniff
        static_req = urllib.request.Request(
            f"http://127.0.0.1:{port1}/static/vendor/bootstrap/css/bootstrap.min.css",
            headers={"Accept-Encoding": "gzip"},
        )
        with urllib.request.urlopen(static_req, timeout=3) as sresp:
            assert sresp.status == 200
            assert sresp.headers.get("X-Content-Type-Options") == "nosniff"
            assert len(sresp.read()) > 100

        # 2. First visit redirects to /setup/
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        with opener.open(f"http://127.0.0.1:{port1}/", timeout=5) as setup_resp:
            assert setup_resp.status == 200
            assert setup_resp.geturl().endswith("/setup/")
            setup_html = setup_resp.read().decode("utf-8")
            assert "Первичная настройка Flowdow" in setup_html

        csrf_match = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', setup_html)
        assert csrf_match is not None

        form_body = urllib.parse.urlencode(
            {
                "csrfmiddlewaretoken": csrf_match.group(1),
                "organization_name": "Тест Бизнес",
                "username": "desktop_boss",
                "email": "boss@desktop.local",
                "password1": "DesktopBossPass!2026",
                "password2": "DesktopBossPass!2026",
            }
        ).encode("utf-8")
        post_req = urllib.request.Request(
            f"http://127.0.0.1:{port1}/setup/",
            data=form_body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"http://127.0.0.1:{port1}/setup/",
            },
        )
        with opener.open(post_req, timeout=5) as dash_resp:
            assert dash_resp.status == 200
            dash_html = dash_resp.read().decode("utf-8")
            assert "Тест Бизнес" in dash_html

        # 3. /setup/ now returns 404
        with pytest.raises(urllib.error.HTTPError) as exc_404:
            opener.open(f"http://127.0.0.1:{port1}/setup/", timeout=3)
        assert exc_404.value.code == 404
    finally:
        proc1.terminate()
        proc1.wait(timeout=10)

    # 4. Restart Waitress on a new port with same FLOWDOW_DATA_DIR and verify persistence
    port2 = _find_free_port()
    env["FLOWDOW_PORT"] = str(port2)
    proc2 = _start_waitress(port2, env)
    try:
        with pytest.raises(urllib.error.HTTPError) as exc_404_after:
            urllib.request.urlopen(f"http://127.0.0.1:{port2}/setup/", timeout=3)
        assert exc_404_after.value.code == 404

        opener2 = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        with opener2.open(f"http://127.0.0.1:{port2}/accounts/login/", timeout=5) as lresp:
            login_html = lresp.read().decode("utf-8")
        csrf_login = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', login_html)
        assert csrf_login is not None

        login_body = urllib.parse.urlencode(
            {
                "csrfmiddlewaretoken": csrf_login.group(1),
                "username": "desktop_boss",
                "password": "DesktopBossPass!2026",
            }
        ).encode("utf-8")
        login_req = urllib.request.Request(
            f"http://127.0.0.1:{port2}/accounts/login/",
            data=login_body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"http://127.0.0.1:{port2}/accounts/login/",
            },
        )
        with opener2.open(login_req, timeout=5) as logged_resp:
            assert logged_resp.status == 200
            assert "Тест Бизнес" in logged_resp.read().decode("utf-8")

        assert (data_dir / ".secret_key").is_file()
        assert (data_dir / "flowdow.sqlite3").is_file()
        assert (data_dir / "logs" / "flowdow.log").is_file()
    finally:
        proc2.terminate()
        proc2.wait(timeout=10)


@pytest.mark.django_db
def test_app_version_resolved_from_pyproject_and_bundle_manifest(client, tmp_path: Path, settings):
    """Footer/context APP_VERSION reads pyproject.toml and prefers bundle_manifest.json."""
    import json

    from apps.core.context_processors import global_context
    from config.runtime import read_pyproject_version, resolve_app_version

    expected_repo_version = read_pyproject_version(settings.BASE_DIR)
    assert expected_repo_version == "0.3.0"
    assert resolve_app_version(settings.BASE_DIR) == expected_repo_version
    assert settings.APP_VERSION == expected_repo_version

    # Portable/installed bundle prefers bundle_manifest.json over pyproject.toml
    bundle_dir = tmp_path / "bundle"
    app_dir = bundle_dir / "app"
    app_dir.mkdir(parents=True)
    (app_dir / "pyproject.toml").write_text('[project]\nversion = "0.2.0"\n', encoding="utf-8")
    (bundle_dir / "bundle_manifest.json").write_text(
        json.dumps({"version": "0.3.99"}), encoding="utf-8"
    )
    assert resolve_app_version(app_dir) == "0.3.99"

    # Rendered login page displays APP_VERSION from settings/context processor
    login_html = client.get(reverse("accounts:login")).content.decode("utf-8")
    assert f"v{expected_repo_version}" in login_html
    assert global_context(client.get(reverse("accounts:login")).wsgi_request)["APP_VERSION"] == (
        expected_repo_version
    )
