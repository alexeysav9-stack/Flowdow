"""Tests for production readiness, Gunicorn/WhiteNoise serving, offline assets, and Docker configs."""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.services import DocumentGenerationService
from apps.mapping.services import MappingService
from apps.templates_manager.services import TemplateService
from docker import healthcheck as container_healthcheck

BASE_DIR = Path(__file__).resolve().parent.parent


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def test_offline_frontend_assets_exist_and_no_external_cdn_links():
    """Verifies Bootstrap and Bootstrap Icons are vendored locally with zero CDN references in UI."""
    required_files = [
        BASE_DIR / "static/vendor/bootstrap/css/bootstrap.min.css",
        BASE_DIR / "static/vendor/bootstrap/js/bootstrap.bundle.min.js",
        BASE_DIR / "static/vendor/bootstrap/LICENSE",
        BASE_DIR / "static/vendor/bootstrap-icons/bootstrap-icons.min.css",
        BASE_DIR / "static/vendor/bootstrap-icons/fonts/bootstrap-icons.woff",
        BASE_DIR / "static/vendor/bootstrap-icons/fonts/bootstrap-icons.woff2",
        BASE_DIR / "static/vendor/bootstrap-icons/LICENSE",
    ]
    for path in required_files:
        assert path.is_file(), f"Missing offline vendor asset: {path}"
        assert path.stat().st_size > 0, f"Empty offline vendor asset: {path}"

    # Verify Bootstrap Icons CSS points to local ./fonts/bootstrap-icons.woff2 and .woff
    bi_css = (BASE_DIR / "static/vendor/bootstrap-icons/bootstrap-icons.min.css").read_text(
        encoding="utf-8"
    )
    assert "fonts/bootstrap-icons.woff2" in bi_css
    assert "fonts/bootstrap-icons.woff" in bi_css

    # Check all HTML templates and app JS/CSS for external HTTP(S) asset tags or CDN URLs
    forbidden_patterns = (
        re.compile(r"cdn\.jsdelivr\.net", re.IGNORECASE),
        re.compile(r"cdnjs\.cloudflare\.com", re.IGNORECASE),
        re.compile(r"unpkg\.com", re.IGNORECASE),
        re.compile(r"fonts\.googleapis\.com", re.IGNORECASE),
        re.compile(r"fonts\.gstatic\.com", re.IGNORECASE),
        re.compile(r"<(?:script|link|img)[^>]+(?:src|href)=[\"']https?://", re.IGNORECASE),
    )
    for template_path in (BASE_DIR / "templates").rglob("*.html"):
        content = template_path.read_text(encoding="utf-8")
        for pattern in forbidden_patterns:
            assert not pattern.search(content), (
                f"External asset reference {pattern.pattern} found in {template_path}"
            )

    for app_asset in [
        *(BASE_DIR / "static/css").rglob("*.css"),
        *(BASE_DIR / "static/js").rglob("*.js"),
    ]:
        content = app_asset.read_text(encoding="utf-8")
        assert not re.search(r"https?://", content, re.IGNORECASE), (
            f"External URL found in {app_asset}"
        )


@pytest.mark.django_db
def test_rendered_pages_serve_local_static_and_workflow_offline(client, admin_user, monkeypatch):
    """Runs core workflow with non-local outbound sockets blocked to guarantee air-gapped operation."""
    real_create_connection = socket.create_connection

    def _block_external_network(address, *args, **kwargs):
        host = address[0] if isinstance(address, tuple) else str(address)
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise OSError(f"External network access blocked in air-gapped test: {host}")
        return real_create_connection(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", _block_external_network)

    # 1. Login page contains only local /static/ assets (no external URLs)
    login_res = client.get(reverse("accounts:login"))
    assert login_res.status_code == 200
    login_html = login_res.content.decode("utf-8")
    assert "/static/vendor/bootstrap/css/bootstrap.min.css" in login_html
    assert "/static/vendor/bootstrap-icons/bootstrap-icons.min.css" in login_html
    assert "/static/vendor/bootstrap/js/bootstrap.bundle.min.js" in login_html
    assert "/static/css/app.css" in login_html
    assert "/static/js/app.js" in login_html
    assert "https://" not in login_html and "http://" not in login_html

    # 2. Core document generation workflow using bundled example DOCX and CSV without internet
    doc_type = DocumentType.objects.create(name="Справка с места работы (Offline)")
    example_docx = (BASE_DIR / "examples/sample_certificate_ru.docx").read_bytes()
    example_csv = (BASE_DIR / "examples/sample_employees_ru.csv").read_bytes()

    template = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=SimpleUploadedFile("sample_certificate_ru.docx", example_docx),
        name="Справка RU",
        user=admin_user,
    )
    data_source = DataSourceService.create_data_source(
        name="Сотрудники RU",
        uploaded_file=SimpleUploadedFile("sample_employees_ru.csv", example_csv),
        user=admin_user,
    )
    rules = [
        {
            "template_variable": var,
            "source_column": var if var in data_source.headers else "",
            "default_value": "",
            "required": False,
        }
        for var in template.detected_variables
    ]
    mapping = MappingService.create_or_update_mapping_config(
        name="Offline Mapping",
        template=template,
        data_source=data_source,
        rules_data=rules,
        user=admin_user,
    )
    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(data_source.records.all()),
        user=admin_user,
    )
    assert batch.successful_records > 0
    assert batch.output_file and batch.output_file.size > 0


@override_settings(ALLOWED_HOSTS=["flowdow.corp.local"])
def test_healthcheck_script_respects_allowed_hosts_and_reports_status(monkeypatch):
    """Verifies docker/healthcheck.py passes Allowed Host header and parses healthy JSON."""

    class _FakeResp:
        def __init__(self, status: int, body: bytes):
            self.status = status
            self._body = body

        def read(self) -> bytes:
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    seen_headers: dict[str, str] = {}

    def _fake_urlopen(req, timeout=4):
        seen_headers.update({k.lower(): v for k, v in req.header_items()})
        return _FakeResp(200, b'{"status": "healthy", "database": {"healthy": true}}')

    monkeypatch.setenv("ALLOWED_HOSTS", "flowdow.corp.local,localhost")
    monkeypatch.setenv("PORT", "8000")
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    assert container_healthcheck.main() == 0
    assert seen_headers.get("host") == "flowdow.corp.local"

    def _fake_unhealthy(req, timeout=4):
        return _FakeResp(503, b'{"status": "unhealthy", "database": {"healthy": false}}')

    monkeypatch.setattr(urllib.request, "urlopen", _fake_unhealthy)
    assert container_healthcheck.main() == 1


def test_gunicorn_debug_false_static_healthcheck_and_restart_persistence(tmp_path):
    """Boots real Gunicorn with DEBUG=False, WhiteNoise staticfiles, /health/, and persistence across restart."""
    db_file = tmp_path / "prod_verify.sqlite3"
    media_dir = tmp_path / "media"
    static_dir = tmp_path / "staticfiles"
    media_dir.mkdir(parents=True, exist_ok=True)
    static_dir.mkdir(parents=True, exist_ok=True)

    strong_secret = "G7#mQ9!pL2$xW5^zN8&cB4*vR1(tY6)kJ3+sD0=fH9_uA7-eP2"
    port = _find_free_port()

    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DEBUG": "False",
        "SECRET_KEY": strong_secret,
        "ALLOWED_HOSTS": "127.0.0.1,localhost",
        "DB_ENGINE": "django.db.backends.sqlite3",
        "DB_NAME": str(db_file),
        "MEDIA_ROOT": str(media_dir),
        "STATIC_ROOT": str(static_dir),
        "SECURE_SSL_REDIRECT": "False",
        "SESSION_COOKIE_SECURE": "False",
        "CSRF_COOKIE_SECURE": "False",
        "SECURE_HSTS_SECONDS": "0",
        "PORT": str(port),
        "GUNICORN_WORKERS": "2",
        "GUNICORN_THREADS": "1",
    }

    # 1. Run migrations and collectstatic cleanly with DEBUG=False
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"],
        cwd=BASE_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        [sys.executable, "manage.py", "collectstatic", "--noinput"],
        cwd=BASE_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    # Create sample admin user and persisted generated batch artifact before starting Gunicorn
    seed_code = (
        "import django; django.setup(); "
        "from django.core.files.uploadedfile import SimpleUploadedFile; "
        "from apps.accounts.models import User, UserRole; "
        "from apps.documents.models import DocumentType; "
        "from apps.templates_manager.services import TemplateService; "
        "u = User.objects.create_user(username='prodadmin', password='ProdAdminPass123!', role=UserRole.ADMIN, is_staff=True, is_superuser=True); "
        "dt = DocumentType.objects.create(name='Приказ'); "
        "raw = open('examples/sample_certificate_ru.docx', 'rb').read(); "
        "tpl = TemplateService.create_template_version(document_type=dt, file_obj=SimpleUploadedFile('cert.docx', raw), name='Cert', user=u); "
        "print(tpl.pk, tpl.file.name)"
    )
    seed_res = subprocess.run(
        [sys.executable, "-c", seed_code],
        cwd=BASE_DIR,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    tpl_pk, tpl_rel_path = seed_res.stdout.strip().split(" ", 1)

    gunicorn_bin = str(Path(sys.executable).parent / "gunicorn")

    def _start_gunicorn(listen_port: int) -> subprocess.Popen[str]:
        proc = subprocess.Popen(
            [
                gunicorn_bin,
                "--config",
                str(BASE_DIR / "docker/gunicorn.conf.py"),
                "config.wsgi:application",
            ],
            cwd=BASE_DIR,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                out = proc.stdout.read() if proc.stdout else ""
                raise AssertionError(f"Gunicorn exited early ({proc.returncode}):\n{out}")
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
        raise AssertionError(f"Gunicorn failed to become healthy within 15s:\n{out}")

    proc = _start_gunicorn(port)
    try:
        # Healthcheck
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health/", timeout=3) as resp:
            assert resp.status == 200
            assert b'"status": "healthy"' in resp.read()

        # Verify all offline static assets are served by WhiteNoise under DEBUG=False
        static_paths = (
            "/static/vendor/bootstrap/css/bootstrap.min.css",
            "/static/vendor/bootstrap/js/bootstrap.bundle.min.js",
            "/static/vendor/bootstrap-icons/bootstrap-icons.min.css",
            "/static/vendor/bootstrap-icons/fonts/bootstrap-icons.woff2",
            "/static/css/app.css",
            "/static/js/app.js",
        )
        for spath in static_paths:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{spath}",
                headers={"Accept-Encoding": "gzip"},
            )
            with urllib.request.urlopen(req, timeout=3) as resp:
                assert resp.status == 200, f"Static path failed under DEBUG=False: {spath}"
                assert resp.headers.get("X-Content-Type-Options") == "nosniff"
                assert len(resp.read()) > 100

        # Raw /media/ must NOT be served even under Gunicorn
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/media/{tpl_rel_path}", timeout=3)
        assert exc_info.value.code == 404

        # Login page HTML loads cleanly with local static links only
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/accounts/login/", timeout=3) as resp:
            assert resp.status == 200
            body = resp.read().decode("utf-8")
            assert "/static/vendor/bootstrap/css/bootstrap.min.css" in body
            assert "cdn.jsdelivr.net" not in body
    finally:
        proc.terminate()
        proc.wait(timeout=10)

    # Simulate container/server restart on a fresh port with the same DB and MEDIA_ROOT
    port_after_restart = _find_free_port()
    env["PORT"] = str(port_after_restart)
    proc_restarted = _start_gunicorn(port_after_restart)
    try:
        # Verify authenticated download via Gunicorn cookie session works after restart
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        with opener.open(f"http://127.0.0.1:{port_after_restart}/accounts/login/", timeout=3) as r:
            login_page = r.read().decode("utf-8")
        csrf_match = re.search(r'name="csrfmiddlewaretoken"\s+value="([^"]+)"', login_page)
        assert csrf_match is not None
        form_data = (
            f"csrfmiddlewaretoken={csrf_match.group(1)}&username=prodadmin&password=ProdAdminPass123!"
        ).encode()
        login_req = urllib.request.Request(
            f"http://127.0.0.1:{port_after_restart}/accounts/login/",
            data=form_data,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": f"http://127.0.0.1:{port_after_restart}/accounts/login/",
            },
        )
        with opener.open(login_req, timeout=3) as logged_in_resp:
            assert logged_in_resp.status == 200
            assert "Flowdow" in logged_in_resp.read().decode("utf-8")

        with opener.open(
            f"http://127.0.0.1:{port_after_restart}/templates/{tpl_pk}/download/", timeout=3
        ) as dl_resp:
            assert dl_resp.status == 200
            assert dl_resp.read()[:2] == b"PK"
    finally:
        proc_restarted.terminate()
        proc_restarted.wait(timeout=10)


def test_docker_production_files_hardening_and_separation():
    """Verifies Dockerfile.prod and docker-compose.prod.yml security and isolation invariants."""
    dockerfile_prod = (BASE_DIR / "Dockerfile.prod").read_text(encoding="utf-8")
    assert "AS builder" in dockerfile_prod
    assert "AS runtime" in dockerfile_prod
    assert "requirements.prod.txt" in dockerfile_prod
    assert ".[dev]" not in dockerfile_prod
    assert "pytest" not in dockerfile_prod
    assert "USER flowdow" in dockerfile_prod
    assert "collectstatic --noinput" in dockerfile_prod
    assert "gunicorn" in dockerfile_prod
    assert "/app/docker/healthcheck.py" in dockerfile_prod

    compose_prod = (BASE_DIR / "docker-compose.prod.yml").read_text(encoding="utf-8")
    assert "Dockerfile.prod" in compose_prod
    assert 'DEBUG: "False"' in compose_prod
    assert "flowdow_postgres_data" in compose_prod
    assert "flowdow_media_data" in compose_prod
    assert "internal: true" in compose_prod
    assert "cap_drop:" in compose_prod
    assert "read_only: true" in compose_prod
    assert "DB_PASSWORD:?" in compose_prod
    assert "flowdow_secure_password" not in compose_prod
    # Ensure PostgreSQL service does not expose port 5432 in production compose
    db_section = compose_prod.split("  web:")[0]
    assert "ports:" not in db_section

    # Development workflow remains intact
    compose_dev = (BASE_DIR / "docker-compose.yml").read_text(encoding="utf-8")
    assert "runserver" in compose_dev
    assert "media_data:/app/media" in compose_dev

    # Check shell entrypoint script syntax
    subprocess.run(
        ["sh", "-n", str(BASE_DIR / "docker/entrypoint.prod.sh")],
        check=True,
    )
