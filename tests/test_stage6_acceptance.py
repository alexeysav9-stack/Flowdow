"""Stage 6 end-to-end acceptance tests: Cyrillic/space paths, upgrades, LAN tokens, and real PostgreSQL."""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import shutil
import socket
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from django.core.exceptions import ImproperlyConfigured

from config.runtime.storage import assert_local_sqlite_storage
from launcher import packaging_hooks
from launcher.db_config import (
    check_database_connection,
    load_database_config,
    save_database_config,
)
from launcher.diagnostics import collect_diagnostics
from launcher.gui.controller import LauncherController
from launcher.gui.settings_store import LauncherPreferences, LauncherPrefsStore
from launcher.models import DatabaseConfig, RuntimeConfig
from launcher.process import is_pid_running
from launcher.runtime import FlowdowRuntimeManager
from packaging.bundle import BundleConfig, build_portable_bundle

BASE_DIR = Path(__file__).resolve().parent.parent


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _make_local_embed_zip(dest_zip: Path) -> Path:
    dest_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dest_zip, "w") as zf:
        zf.writestr("python312.dll", b"dll")
        zf.writestr("python.exe", b"exe")
        zf.writestr("pythonw.exe", b"exew")
        zf.writestr("python312.zip", b"zip")
        zf.writestr("python312._pth", "python312.zip\n#import site\n")
    return dest_zip


def _extract_csrf_token(html: str) -> str:
    match = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', html)
    assert match is not None, "Expected csrfmiddlewaretoken hidden input in HTML form"
    return match.group(1)


def _complete_web_setup(
    opener: urllib.request.OpenerDirector,
    base_url: str,
    *,
    org_name: str,
    username: str,
    password: str,
    headers: dict[str, str] | None = None,
) -> str:
    setup_url = f"{base_url}/setup/"
    req = urllib.request.Request(setup_url, headers=headers or {})
    with opener.open(req, timeout=5) as resp:
        html = resp.read().decode("utf-8")

    csrf = _extract_csrf_token(html)
    body = urllib.parse.urlencode(
        {
            "csrfmiddlewaretoken": csrf,
            "organization_name": org_name,
            "username": username,
            "email": "admin@acceptance.local",
            "password1": password,
            "password2": password,
        }
    ).encode("utf-8")
    post_headers = {
        "Content-Type": "application/x-www-form-urlencoded",
        "Referer": setup_url,
        **(headers or {}),
    }
    post_req = urllib.request.Request(setup_url, data=body, headers=post_headers)
    with opener.open(post_req, timeout=5) as dash_resp:
        assert dash_resp.status == 200
        return dash_resp.read().decode("utf-8")


def _http_login(
    opener: urllib.request.OpenerDirector,
    base_url: str,
    *,
    username: str,
    password: str,
) -> str:
    login_url = f"{base_url}/accounts/login/"
    with opener.open(login_url, timeout=5) as resp:
        html = resp.read().decode("utf-8")
    csrf = _extract_csrf_token(html)
    body = urllib.parse.urlencode(
        {"csrfmiddlewaretoken": csrf, "username": username, "password": password}
    ).encode("utf-8")
    req = urllib.request.Request(
        login_url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": login_url},
    )
    with opener.open(req, timeout=5) as res:
        assert res.status == 200
        return res.read().decode("utf-8")


def test_cyrillic_spaces_and_hash_paths_e2e_bundle_and_backup_restore(tmp_path: Path):
    """End-to-end run from a bundled app in a Cyrillic + spaces + # path with matching data dir."""
    assert not (BASE_DIR / "staticfiles").exists()

    embed_zip = _make_local_embed_zip(tmp_path / "embed" / "python-3.12.8-embed-amd64.zip")
    bundle_dir = tmp_path / "Программы #1" / "Флоудоу Профи (x64)" / "bundle"
    data_dir = tmp_path / "Данные компании #2" / "Бухгалтерия Флоудоу"
    prefs_path = data_dir / "launcher_prefs.json"

    bundle = build_portable_bundle(
        BundleConfig(
            project_root=BASE_DIR,
            output_dir=bundle_dir,
            embed_zip=embed_zip,
            install_deps=False,
            run_collectstatic=True,
            verify_imports=False,
        )
    )
    assert not (BASE_DIR / "staticfiles").exists()

    port = _pick_free_port()
    store = LauncherPrefsStore(prefs_path)
    store.save(
        LauncherPreferences(
            mode_selected=False,
            profile="desktop",
            preferred_port=port,
            custom_data_dir=str(data_dir),
        )
    )
    controller = LauncherController(
        project_root=bundle.app_dir,
        prefs_store=store,
        static_root=None,
    )

    try:
        res = controller.select_mode_and_start("desktop", open_app=False)
        assert res.ok is True and res.status is not None
        assert res.status.healthy is True
        base_url = res.status.local_url
        assert base_url is not None

        # Pre-built bundle/app/staticfiles serves CSS offline
        with urllib.request.urlopen(f"{base_url}/static/css/app.css", timeout=5) as css_resp:
            assert css_resp.status == 200
            assert len(css_resp.read()) > 50

        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        dash_html = _complete_web_setup(
            opener,
            base_url,
            org_name="ООО «Ромашка №1»",
            username="admin_cyr",
            password="Cyrillic#Pass!2026",
        )
        assert "ООО «Ромашка №1»" in dash_html

        # Verify SQLite URI helpers handle #, spaces, and Cyrillic cleanly
        ok_db, db_desc = check_database_connection(
            DatabaseConfig(backend="sqlite"), data_dir=data_dir
        )
        assert ok_db is True and "flowdow.sqlite3" in db_desc
        diag = json.loads(controller.collect_diagnostics_report())
        assert diag["sqlite_journal_mode"] == "wal"

        # Save media artifact with Cyrillic + spaces + # name, create backup while running, delete, restore
        sample_bytes = (BASE_DIR / "examples" / "sample_certificate_ru.docx").read_bytes()
        media_doc = data_dir / "media" / "templates" / "Шаблон #1 (2026).docx"
        media_doc.parent.mkdir(parents=True, exist_ok=True)
        media_doc.write_bytes(sample_bytes)

        bkp_res = controller.create_backup()
        assert bkp_res.ok is True
        media_doc.unlink()
        assert not media_doc.exists()

        rst_res = controller.restore_backup(bkp_res.data.archive_path)
        assert rst_res.ok is True
        assert rst_res.status is not None and rst_res.status.healthy is True
        assert media_doc.is_file() and media_doc.read_bytes() == sample_bytes

        # App remains initialized and authenticates after restore
        reauth_opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        reauth_html = _http_login(
            reauth_opener,
            rst_res.status.local_url or base_url,
            username="admin_cyr",
            password="Cyrillic#Pass!2026",
        )
        assert "ООО «Ромашка №1»" in reauth_html
    finally:
        controller.shutdown_on_exit()


def test_bundle_upgrade_v1_to_v2_preserves_data_media_and_secret_key(tmp_path: Path):
    """Upgrading portable bundle directories stops running app cleanly and preserves FLOWDOW_DATA_DIR."""
    embed_zip = _make_local_embed_zip(tmp_path / "python-3.12.8-embed-amd64.zip")
    install_dir = tmp_path / "InstallRoot" / "Flowdow"
    data_dir = tmp_path / "LocalAppData" / "Flowdow"

    bundle_v1 = build_portable_bundle(
        BundleConfig(
            project_root=BASE_DIR,
            output_dir=install_dir,
            version="0.1.0",
            embed_zip=embed_zip,
            install_deps=False,
            run_collectstatic=True,
            verify_imports=False,
        )
    )

    port1 = _pick_free_port()
    mgr1 = FlowdowRuntimeManager(
        RuntimeConfig(
            project_root=bundle_v1.app_dir,
            profile="desktop",
            data_dir=data_dir,
            preferred_port=port1,
        )
    )
    try:
        st1 = mgr1.start()
        assert st1.local_url is not None
        opener1 = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        dash1 = _complete_web_setup(
            opener1,
            st1.local_url,
            org_name="ООО Вектор",
            username="chief_admin",
            password="UpgradeSafe!Pass2026",
        )
        assert "ООО Вектор" in dash1
        assert "v0.1.0" in dash1

        saved_secret = (data_dir / ".secret_key").read_text(encoding="utf-8")
        persisted_template = data_dir / "media" / "templates" / "contract_v1.docx"
        persisted_template.parent.mkdir(parents=True, exist_ok=True)
        persisted_template.write_bytes(b"docx-user-payload")

        # Installer stop hook stops active instance using user prefs
        prefs_file = tmp_path / "prefs.json"
        store = LauncherPrefsStore(prefs_file)
        store.save(
            LauncherPreferences(
                mode_selected=True,
                profile="desktop",
                preferred_port=port1,
                custom_data_dir=str(data_dir),
            )
        )
        assert st1.pid is not None and is_pid_running(st1.pid) is True
        with patch("launcher.packaging_hooks.LauncherPrefsStore", return_value=store):
            packaging_hooks.stop_running_instances(project_root=bundle_v1.app_dir)
        assert mgr1.get_status().state == "stopped"
    finally:
        mgr1.stop()

    # Overwrite install_dir with Bundle 0.2.0 while FLOWDOW_DATA_DIR remains outside install_dir
    bundle_v2 = build_portable_bundle(
        BundleConfig(
            project_root=BASE_DIR,
            output_dir=install_dir,
            version="0.2.0",
            embed_zip=embed_zip,
            install_deps=False,
            run_collectstatic=True,
            verify_imports=False,
        )
    )
    manifest_v2 = json.loads(bundle_v2.manifest_path.read_text(encoding="utf-8"))
    assert manifest_v2["version"] == "0.2.0"

    port2 = _pick_free_port()
    mgr2 = FlowdowRuntimeManager(
        RuntimeConfig(
            project_root=bundle_v2.app_dir,
            profile="desktop",
            data_dir=data_dir,
            preferred_port=port2,
        )
    )
    try:
        st2 = mgr2.start()
        assert st2.local_url is not None
        # Setup stays closed (404), .secret_key and media are intact, and old credentials log in!
        with pytest.raises(urllib.error.HTTPError) as exc_404:
            urllib.request.urlopen(f"{st2.local_url}/setup/", timeout=5)
        assert exc_404.value.code == 404
        assert (data_dir / ".secret_key").read_text(encoding="utf-8") == saved_secret
        assert persisted_template.read_bytes() == b"docx-user-payload"

        opener2 = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        dash2 = _http_login(
            opener2,
            st2.local_url,
            username="chief_admin",
            password="UpgradeSafe!Pass2026",
        )
        assert "ООО Вектор" in dash2
        assert "v0.2.0" in dash2
    finally:
        mgr2.stop()


def test_lan_remote_setup_token_and_smb_share_rejection(tmp_path: Path):
    """LAN server blocks unauthorized remote /setup/ with 403 until token verified, and blocks UNC/SMB SQLite."""
    with pytest.raises(ImproperlyConfigured):
        assert_local_sqlite_storage(r"\\fileserver\share\flowdow\flowdow.sqlite3")
    with pytest.raises(ImproperlyConfigured):
        RuntimeConfig(
            project_root=BASE_DIR, profile="lan", data_dir=Path(r"\\nas\flowdow")
        ).resolved_data_dir()

    data_dir = tmp_path / "lan_data"
    port = _pick_free_port()
    store = LauncherPrefsStore(tmp_path / "prefs.json")
    store.save(
        LauncherPreferences(
            mode_selected=False,
            profile="desktop",
            preferred_port=port,
            custom_data_dir=str(data_dir),
        )
    )
    controller = LauncherController(
        project_root=BASE_DIR,
        prefs_store=store,
        static_root=tmp_path / "staticfiles",
    )

    try:
        lan_res = controller.select_mode_and_start("lan", open_app=False)
        assert lan_res.ok is True and lan_res.status is not None
        assert lan_res.status.profile == "lan"
        base_url = lan_res.status.local_url
        assert base_url is not None

        token = controller.read_setup_token(lan_res.status)
        assert token is not None and len(token) >= 16

        # Non-loopback LAN peer (via LAN URL when present) & reverse-proxy X-Real-IP get 403
        # until the one-time setup token is verified (Waitress strips spoofed X-Forwarded-For).
        remote_headers = {"X-Real-IP": "192.168.50.25"}
        with pytest.raises(urllib.error.HTTPError) as exc_403:
            urllib.request.urlopen(
                urllib.request.Request(f"{base_url}/setup/", headers=remote_headers), timeout=5
            )
        assert exc_403.value.code == 403

        if lan_res.status.lan_urls:
            lan_url = lan_res.status.lan_urls[0]
            with pytest.raises(urllib.error.HTTPError) as exc_lan_403:
                urllib.request.urlopen(f"{lan_url}/setup/", timeout=5)
            assert exc_lan_403.value.code == 403

        # Remote colleague submits one-time setup token, completes setup, and token file is purged
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        tok_req = urllib.request.Request(
            f"{base_url}/setup/?token={urllib.parse.quote(token)}", headers=remote_headers
        )
        with opener.open(tok_req, timeout=5) as unlocked:
            assert unlocked.status == 200
            html = unlocked.read().decode("utf-8")
            assert "csrfmiddlewaretoken" in html

        csrf = _extract_csrf_token(html)
        setup_body = urllib.parse.urlencode(
            {
                "csrfmiddlewaretoken": csrf,
                "organization_name": "ООО Сеть",
                "username": "lan_admin",
                "password1": "LanServer!Pass2026",
                "password2": "LanServer!Pass2026",
            }
        ).encode("utf-8")
        submit_req = urllib.request.Request(
            f"{base_url}/setup/",
            data=setup_body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"{base_url}/setup/",
                **remote_headers,
            },
        )
        with opener.open(submit_req, timeout=5) as done_resp:
            assert done_resp.status == 200
            assert "ООО Сеть" in done_resp.read().decode("utf-8")

        assert not (data_dir / ".setup_token").exists()
        assert controller.read_setup_token() is None
        with pytest.raises(urllib.error.HTTPError) as exc_404:
            urllib.request.urlopen(f"{base_url}/setup/", timeout=5)
        assert exc_404.value.code == 404
    finally:
        controller.shutdown_on_exit()


def test_real_ephemeral_postgresql_e2e_via_launcher_db_config(tmp_path: Path):
    """End-to-end test connecting Flowdow launcher & Waitress runtime to a real PostgreSQL cluster."""
    initdb = shutil.which("initdb")
    pg_ctl = shutil.which("pg_ctl")
    if not initdb or not pg_ctl:
        pytest.skip("PostgreSQL server binaries (initdb/pg_ctl) not installed in test environment")

    pg_data = tmp_path / "pg_cluster"
    pg_sock = tmp_path / "pg_sock"
    pg_sock.mkdir()
    pw_file = tmp_path / "pg_pw.txt"
    pg_pass = "Stage6#PgStrong!2026"
    pw_file.write_text(pg_pass, encoding="utf-8")
    pg_port = _pick_free_port()

    init_res = subprocess.run(
        [
            initdb,
            "-D",
            str(pg_data),
            "-U",
            "flowdow_pg",
            f"--pwfile={pw_file}",
            "--auth=scram-sha-256",
            "--encoding=UTF8",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if init_res.returncode != 0 and os.geteuid() == 0:
        pytest.skip("initdb cannot run directly as root")
    assert init_res.returncode == 0, init_res.stderr

    start_res = subprocess.run(
        [
            pg_ctl,
            "-D",
            str(pg_data),
            "-l",
            str(tmp_path / "pg.log"),
            "-o",
            f"-p {pg_port} -k {pg_sock} -h 127.0.0.1",
            "start",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert start_res.returncode == 0, start_res.stderr

    data_dir = tmp_path / "pg_runtime_data"
    app_port = _pick_free_port()
    mgr = FlowdowRuntimeManager(
        RuntimeConfig(
            project_root=BASE_DIR,
            profile="desktop",
            data_dir=data_dir,
            preferred_port=app_port,
            static_root=tmp_path / "staticfiles",
            startup_timeout=35.0,
        )
    )
    try:
        pg_cfg = DatabaseConfig(
            backend="postgresql",
            db_host="127.0.0.1",
            db_port=pg_port,
            db_name="postgres",
            db_user="flowdow_pg",
            db_password=pg_pass,
        )
        save_database_config(data_dir, pg_cfg)
        assert load_database_config(data_dir) == pg_cfg

        ok_pg, ver_str = check_database_connection(pg_cfg, data_dir=data_dir)
        assert ok_pg is True and "PostgreSQL" in ver_str

        st = mgr.start(profile="desktop", run_migrations=True)
        assert st.state == "running" and st.healthy is True and st.local_url is not None

        with urllib.request.urlopen(f"{st.local_url}/health/", timeout=5) as hresp:
            payload = json.loads(hresp.read().decode("utf-8"))
            assert payload["status"] == "healthy"
            assert payload["database"]["healthy"] is True

        diag = collect_diagnostics(mgr.config, status=st)
        assert diag["database_backend"] == "postgresql"
        assert pg_pass not in json.dumps(diag, default=str)
    finally:
        mgr.stop()
        subprocess.run([pg_ctl, "-D", str(pg_data), "-m", "immediate", "stop"], check=False)


def test_acceptance_documentation_and_repo_hygiene():
    """Verifies Stage 6 Windows acceptance runbook and README coverage with clean repo root."""
    checklist = (BASE_DIR / "docs" / "WINDOWS_ACCEPTANCE_CHECKLIST.md").read_text(encoding="utf-8")
    for expected in (
        "PrivilegesRequired=lowest",
        "кириллиц",
        "Private, Domain",
        "FlowdowServer",
        "Flowdow-Setup.exe",
        "PostgreSQL",
    ):
        assert expected in checklist

    readme = (BASE_DIR / "README.md").read_text(encoding="utf-8")
    readme_ru = (BASE_DIR / "README.ru.md").read_text(encoding="utf-8")
    assert "Flowdow-GUI.bat" in readme
    assert "Flowdow-Setup.exe" in readme
    assert "WINDOWS_ACCEPTANCE_CHECKLIST.md" in readme
    assert "launcher/" in readme and "packaging/" in readme
    assert "https://github.com/alexeysav9-stack/Flowdow/releases/latest" in readme
    assert "https://github.com/alexeysav9-stack/Flowdow/releases/latest" in readme_ru
    assert "Flowdow-Setup.exe" in readme_ru

    bilingual_pairs = (
        ("README.md", "README.ru.md"),
        ("DEPLOYMENT.en.md", "DEPLOYMENT.md"),
        ("ARCHITECTURE.md", "ARCHITECTURE.ru.md"),
        ("ROADMAP.md", "ROADMAP.ru.md"),
        ("CHANGELOG.md", "CHANGELOG.ru.md"),
        ("CONTRIBUTING.md", "CONTRIBUTING.ru.md"),
        ("examples/README.md", "examples/README.ru.md"),
        ("docs/WINDOWS_ACCEPTANCE_CHECKLIST.en.md", "docs/WINDOWS_ACCEPTANCE_CHECKLIST.md"),
    )
    link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for en_rel, ru_rel in bilingual_pairs:
        en_file = BASE_DIR / en_rel
        ru_file = BASE_DIR / ru_rel
        assert en_file.is_file() and ru_file.is_file()
        assert Path(ru_rel).name in en_file.read_text(encoding="utf-8")
        assert Path(en_rel).name in ru_file.read_text(encoding="utf-8")
        for doc_file in (en_file, ru_file):
            doc_text = re.sub(r"```.*?```", "", doc_file.read_text(encoding="utf-8"), flags=re.S)
            for target in link_re.findall(doc_text):
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                target_path = (doc_file.parent / target.split("#", 1)[0]).resolve()
                assert target_path.exists(), f"Broken doc link in {doc_file.name}: {target}"

    gui_bat_bytes = (BASE_DIR / "Flowdow-GUI.bat").read_bytes()
    assert all(b < 0x80 for b in gui_bat_bytes)
    gui_bat_text = gui_bat_bytes.decode("ascii")
    assert "-m launcher.gui" in gui_bat_text
    assert "pythonw.exe" in gui_bat_text
    assert "if not errorlevel 1 goto :launch_gui" in gui_bat_text
    assert 'if "%ERRORLEVEL%"=="0"' not in gui_bat_text
    assert not (BASE_DIR / "staticfiles").exists()
