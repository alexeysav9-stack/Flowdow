"""Regression tests for Wave 1 (P1) frontend audit fixes."""

import re
from pathlib import Path

import pytest
from django.urls import reverse

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.mapping.services import get_system_variables
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx

BASE_DIR = Path(__file__).resolve().parent.parent


def test_all_templates_have_zero_inline_scripts_styles_or_handlers():
    """FE-006: Ensures zero inline <script>, <style>, style=, or on* handlers remain in templates."""
    inline_script_re = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>", re.IGNORECASE)
    inline_attr_re = re.compile(r"\b(?:style|on[a-z]+)\s*=", re.IGNORECASE)

    for path in sorted((BASE_DIR / "templates").rglob("*.html")):
        content = path.read_text(encoding="utf-8")
        assert not inline_script_re.search(content), f"Inline <script> found in {path}"
        assert "<style" not in content.lower(), f"Inline <style> found in {path}"
        assert not inline_attr_re.search(content), f"Inline style/event attr found in {path}"

    assert (BASE_DIR / "static/css/error-500.css").is_file()
    assert "/static/css/error-500.css" in (BASE_DIR / "templates/500.html").read_text(
        encoding="utf-8"
    )


def test_all_modal_close_buttons_use_dismiss_not_toggle():
    """FE-002: Verifies no modal .btn-close uses data-bs-toggle instead of data-bs-dismiss."""
    for path in sorted((BASE_DIR / "templates").rglob("*.html")):
        content = path.read_text(encoding="utf-8")
        for match in re.finditer(r"<button\b[^>]*class=\"[^\"]*btn-close[^\"]*\"[^>]*>", content):
            tag = match.group(0)
            assert 'data-bs-toggle="modal"' not in tag, (
                f"Broken modal close button in {path}: {tag}"
            )


@pytest.mark.django_db
def test_fe001_sidebar_uses_responsive_offcanvas_drawer(client, admin_user):
    """FE-001: Sidebar uses Bootstrap offcanvas-md drawer instead of brittle .d-none toggling."""
    client.force_login(admin_user)
    res = client.get(reverse("core:dashboard"))
    assert res.status_code == 200
    html = res.content.decode("utf-8")

    assert 'id="sidebar"' in html
    assert "offcanvas-md offcanvas-start" in html
    assert 'data-bs-toggle="offcanvas"' in html
    assert 'data-bs-target="#sidebar"' in html
    assert 'aria-controls="sidebar"' in html
    assert 'data-bs-dismiss="offcanvas"' in html

    app_js = (BASE_DIR / "static/js/app.js").read_text(encoding="utf-8")
    assert 'classList.toggle("d-none")' not in app_js
    assert "classList.toggle('d-none')" not in app_js


@pytest.mark.django_db
def test_fe002_data_sources_list_delete_modal_close_button_works(client, admin_user):
    """FE-002: Delete modal header close button uses data-bs-dismiss='modal'."""
    DataSourceService.create_data_source(
        name="Тестовый источник",
        uploaded_file=make_uploaded_csv("ds.csv"),
        user=admin_user,
    )
    client.force_login(admin_user)
    res = client.get(reverse("data_sources:list"))
    assert res.status_code == 200
    html = res.content.decode("utf-8")
    assert 'class="btn-close" data-bs-dismiss="modal"' in html
    assert 'class="btn-close" data-bs-toggle="modal"' not in html


@pytest.mark.django_db
def test_fe003_profile_and_settings_render_validation_errors(client, admin_user):
    """FE-003: Invalid profile and organization settings submissions render field error messages."""
    client.force_login(admin_user)

    res_profile = client.post(
        reverse("accounts:profile"),
        {"email": "not-an-email", "first_name": "Bob"},
    )
    assert res_profile.status_code == 200
    assert res_profile.context["form"].errors
    assert "Введите правильный адрес электронной почты." in res_profile.content.decode("utf-8")

    res_settings = client.post(
        reverse("organizations:settings"),
        {
            "name": "Corp",
            "website": "not-a-url",
            "default_date_format": "DD.MM.YYYY",
            "default_currency": "RUB",
            "retention_days": "-5",
        },
    )
    assert res_settings.status_code == 200
    assert res_settings.context["org_form"].errors
    assert res_settings.context["settings_form"].errors
    settings_html = res_settings.content.decode("utf-8")
    assert "Введите правильный URL." in settings_html
    assert "Убедитесь, что это значение больше либо равно 0." in settings_html


@pytest.mark.django_db
def test_fe003_template_upload_uses_prg_and_restores_modal_errors(client, standard_user):
    """FE-003: Invalid upload redirects via PRG, avoids 405 on GET, and auto-opens modal with errors."""
    doc_type = DocumentType.objects.create(name="Договор PRG")
    client.force_login(standard_user)
    upload_url = reverse("documents:template_upload", kwargs={"pk": doc_type.pk})
    detail_url = reverse("documents:detail", kwargs={"pk": doc_type.pk})

    # Direct GET on upload endpoint gracefully redirects instead of 405
    res_get = client.get(upload_url)
    assert res_get.status_code == 302
    assert res_get["Location"] == detail_url

    # Invalid POST redirects back to detail and opens modal with preserved values & errors
    res_post = client.post(
        upload_url,
        {
            "name": "Черновик с ошибкой",
            "status": "draft",
            "description": "Сохраненное описание",
        },
    )
    assert res_post.status_code == 302
    assert res_post["Location"] == detail_url

    res_detail = client.get(detail_url)
    assert res_detail.status_code == 200
    html = res_detail.content.decode("utf-8")
    assert 'id="uploadTemplateModal"' in html
    assert 'data-auto-open="true"' in html
    assert "Черновик с ошибкой" in html
    assert "Сохраненное описание" in html
    assert "Обязательное поле." in html

    # Second GET does not re-open modal once session state is consumed
    res_detail_clean = client.get(detail_url)
    assert 'data-auto-open="true"' not in res_detail_clean.content.decode("utf-8")


@pytest.mark.django_db
def test_fe004_login_preserves_next_and_uses_safe_autocomplete_and_placeholders(
    client, standard_user
):
    """FE-004: Login form preserves ?next=, sets autocomplete attributes, and hides misleading placeholder."""
    target = reverse("mapping:create")
    login_url = reverse("accounts:login")

    res_get = client.get(f"{login_url}?next={target}")
    assert res_get.status_code == 200
    html = res_get.content.decode("utf-8")
    assert f'<input type="hidden" name="next" value="{target}">' in html
    assert 'autocomplete="username"' in html
    assert 'autocomplete="current-password"' in html
    assert "Username or Email" not in html

    # Failed login preserves next and displays AuthenticationForm error
    res_bad = client.post(
        login_url,
        {"username": "testuser", "password": "wrong-password", "next": target},
    )
    assert res_bad.status_code == 200
    bad_html = res_bad.content.decode("utf-8")
    assert f'<input type="hidden" name="next" value="{target}">' in bad_html
    assert res_bad.context["form"].non_field_errors()

    # Valid login redirects to ?next= target
    res_ok = client.post(
        login_url,
        {"username": "testuser", "password": "testpassword123", "next": target},
    )
    assert res_ok.status_code == 302
    assert res_ok["Location"] == target


@pytest.mark.django_db
def test_fe004_login_ignores_external_next_open_redirect(client, standard_user):
    """FE-004: Unsafe external ?next= cannot cause an open redirect after login."""
    res_ok = client.post(
        reverse("accounts:login"),
        {
            "username": "testuser",
            "password": "testpassword123",
            "next": "https://evil.example.com/phish",
        },
    )
    assert res_ok.status_code == 302
    assert res_ok["Location"] == reverse("core:dashboard")


@pytest.mark.django_db
def test_fe005_mapping_preview_rules_json_endpoint_and_bola_protection(
    client, standard_user, other_operator_user, viewer_user
):
    """FE-005: Mapping preview endpoint returns variables/columns JSON and enforces RBAC/BOLA."""
    doc_type = DocumentType.objects.create(name="Договор")
    tpl = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=make_uploaded_docx("t.docx", ["{{ full_name }} {{ current_date_iso }}"]),
        name="Шаблон",
        user=standard_user,
    )
    ds_own = DataSourceService.create_data_source(
        name="Свой CSV",
        uploaded_file=make_uploaded_csv("own.csv", rows=[["full_name", "extra"], ["Алиса", "1"]]),
        user=standard_user,
    )
    ds_other = DataSourceService.create_data_source(
        name="Чужой CSV",
        uploaded_file=make_uploaded_csv("other.csv", rows=[["secret_col"], ["val"]]),
        user=other_operator_user,
    )

    preview_url = reverse("mapping:preview_rules")

    # VIEWER blocked
    client.force_login(viewer_user)
    assert client.get(preview_url).status_code == 403

    # OPERATOR cannot preview another operator's dataset
    client.force_login(standard_user)
    assert (
        client.get(preview_url, {"template_id": tpl.pk, "data_source_id": ds_other.pk}).status_code
        == 403
    )

    # Authorized preview returns full schema and system vars
    res = client.get(preview_url, {"template_id": tpl.pk, "data_source_id": ds_own.pk})
    assert res.status_code == 200
    payload = res.json()
    assert payload["data_columns"] == ["full_name", "extra"]
    assert payload["template_variables"] == ["current_date_iso", "full_name"]
    assert set(payload["system_variables"]) == set(get_system_variables().keys())
    rows_by_name = {row["name"]: row for row in payload["rows"]}
    assert rows_by_name["full_name"]["suggested_column"] == "full_name"
    assert rows_by_name["full_name"]["required"] is True
    assert rows_by_name["current_date_iso"]["is_system"] is True
    assert rows_by_name["current_date_iso"]["required"] is False

    # mapping/create.html documents all system variables
    create_html = client.get(reverse("mapping:create")).content.decode("utf-8")
    for sys_var in get_system_variables():
        assert sys_var in create_html


@pytest.mark.django_db
def test_fe006_csp_headers_enforced_without_unsafe_inline(client, admin_user):
    """FE-006: App responses enforce strict Content-Security-Policy without unsafe-inline."""
    login_res = client.get(reverse("accounts:login"))
    csp = login_res.headers.get("Content-Security-Policy", "")
    assert "script-src 'self'" in csp
    assert "style-src 'self'" in csp
    assert "object-src 'none'" in csp
    assert "base-uri 'none'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "form-action 'self'" in csp
    assert "'unsafe-inline'" not in csp

    client.force_login(admin_user)
    dash_res = client.get(reverse("core:dashboard"))
    assert "script-src 'self'" in dash_res.headers.get("Content-Security-Policy", "")

    # Django Admin retains frame-ancestors/object-src/base-uri without breaking admin inline assets
    admin_res = client.get(reverse("admin:login"))
    admin_csp = admin_res.headers.get("Content-Security-Policy", "")
    assert "frame-ancestors 'none'" in admin_csp
    assert "script-src 'self'" not in admin_csp
