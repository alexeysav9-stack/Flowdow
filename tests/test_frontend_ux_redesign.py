"""Comprehensive UX, accessibility, localization, and functional regression tests."""

import re
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.accounts.models import UserRole
from apps.audit.services import AuditService
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.services import DocumentGenerationService
from apps.mapping.services import MappingService
from apps.templates_manager.models import Template, TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx, make_uploaded_xlsx

BASE_DIR = Path(__file__).resolve().parent.parent


def _extract_main_html(html: str) -> str:
    match = re.search(r"<main\b[^>]*>(.*?)</main>", html, re.DOTALL | re.IGNORECASE)
    return match.group(1) if match else html


@pytest.mark.django_db
def test_shell_landmarks_headings_labels_contrast_and_polish_across_pages(
    client, admin_user, standard_user
):
    """Verifies H1 hierarchy, landmarks, label associations, no emoji flags, and no modal-in-td."""
    doc_type = DocumentType.objects.create(name="Договор проверки UX")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("ux.docx", ["Сотрудник {{ full_name }}"]),
        name="Шаблон UX",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="Таблица UX",
        uploaded_file=make_uploaded_csv("ux.csv", rows=[["ФИО"], ["Алексей Смирнов"]]),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Схема UX",
        template=template,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=admin_user,
    )
    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(ds.records.all()),
        user=admin_user,
    )
    AuditService.log(
        action="UX_AUDIT_CHECK",
        resource_type="DocumentType",
        resource_id=str(doc_type.pk),
        user=admin_user,
        details={"checked": True},
    )

    # Check unauthenticated login page first
    login_res = client.get(reverse("accounts:login"))
    assert login_res.status_code == 200
    login_html = login_res.content.decode("utf-8")
    assert "<h1 " in login_html
    assert "Flowdow — Flowdow" not in login_html
    assert "🇷🇺" not in login_html and "🇬🇧" not in login_html

    client.force_login(admin_user)
    urls = [
        reverse("core:dashboard"),
        reverse("documents:list"),
        reverse("documents:create"),
        reverse("documents:detail", args=[doc_type.pk]),
        reverse("templates_manager:list"),
        reverse("templates_manager:upload"),
        reverse("templates_manager:activate", args=[template.pk]),
        reverse("data_sources:list"),
        reverse("data_sources:upload"),
        reverse("data_sources:detail", args=[ds.pk]),
        reverse("mapping:list"),
        f"{reverse('mapping:create')}?template_id={template.pk}&data_source_id={ds.pk}",
        reverse("mapping:edit", args=[mapping.pk]),
        reverse("mapping:detail", args=[mapping.pk]),
        reverse("generation:history"),
        f"{reverse('generation:wizard')}?mapping_id={mapping.pk}",
        reverse("generation:detail", args=[batch.pk]),
        reverse("accounts:profile"),
        reverse("accounts:user_list"),
        reverse("accounts:user_create"),
        reverse("accounts:user_edit", args=[standard_user.pk]),
        reverse("accounts:user_password_reset", args=[standard_user.pk]),
        reverse("audit:list"),
        reverse("organizations:settings"),
    ]

    orphan_label_re = re.compile(r"<label(?![^>]*\bfor=)[^>]*>", re.IGNORECASE)
    low_contrast_re = re.compile(
        r"bg-(?:primary|success|danger|info)-subtle\s+text-(?:primary|success|danger|info)(?![-\w])"
    )

    for url in urls:
        res = client.get(url)
        assert res.status_code == 200, f"Unexpected status {res.status_code} on {url}"
        html = res.content.decode("utf-8")
        main_html = _extract_main_html(html)

        assert '<header class="fd-topbar">' in html, f"Missing <header> on {url}"
        assert 'id="main-content"' in html, f"Missing #main-content landmark on {url}"
        assert 'href="#main-content"' in html, f"Missing skip link on {url}"
        assert 'aria-label="Основная навигация"' in html, f"Missing sidebar nav label on {url}"
        assert "/static/img/favicon.svg" in html, f"Missing SVG favicon on {url}"
        assert "Flowdow — Flowdow" not in html, f"Duplicate title suffix on {url}"
        assert "🇷🇺" not in html and "🇬🇧" not in html, f"Emoji flag remaining on {url}"
        assert len(re.findall(r"<h1\b", html)) == 1, (
            f"Expected single <h1> across full page on {url}"
        )
        assert len(re.findall(r"<h1\b", main_html)) == 1, (
            f"Expected single <h1> inside <main> on {url}"
        )
        assert not orphan_label_re.search(html), f"Orphaned <label> found on {url}"
        assert not low_contrast_re.search(html), f"Low-contrast subtle badge found on {url}"
        assert not re.search(
            r"<td\b[^>]*>(?:(?!</td>).)*<div\b[^>]*\bclass=\"modal\b",
            html,
            re.DOTALL,
        ), f"Modal nested inside <td> on {url}"


@pytest.mark.django_db
def test_dashboard_rbac_scoping_for_operator_and_viewer(
    client, admin_user, standard_user, other_operator_user, viewer_user
):
    """FE-012 + UX: Dashboard counts and cards are scoped strictly per user role and ownership."""
    doc_type = DocumentType.objects.create(name="Трудовой")
    TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("t.docx", ["{{ name }}"]),
        name="Шаблон",
        user=admin_user,
    )
    ds_op1 = DataSourceService.create_data_source(
        name="Таблица OP1",
        uploaded_file=make_uploaded_csv("op1.csv", rows=[["name"], ["А"]]),
        user=standard_user,
    )
    DataSourceService.create_data_source(
        name="Таблица OP2",
        uploaded_file=make_uploaded_csv("op2.csv", rows=[["name"], ["Б"]]),
        user=other_operator_user,
    )
    assert standard_user.role == UserRole.OPERATOR

    # Operator sees only own data_source count (1), never org total (2)
    client.force_login(standard_user)
    res_op = client.get(reverse("core:dashboard"))
    assert res_op.status_code == 200
    assert res_op.context["total_data_sources"] == 1
    assert res_op.context["total_document_types"] == 1
    op_html = res_op.content.decode("utf-8")
    assert "Таблица OP1" not in op_html  # No unused mapping yet
    assert "Быстрый старт" in op_html

    # Create mapping for standard_user -> quick launch appears on dashboard
    tpl = Template.objects.first()
    mapping = MappingService.create_or_update_mapping_config(
        name="Быстрый маппинг OP1",
        template=tpl,
        data_source=ds_op1,
        rules_data=[{"template_variable": "name", "source_column": "name", "required": True}],
        user=standard_user,
    )
    res_op_ready = client.get(reverse("core:dashboard"))
    assert "Быстрый маппинг OP1" in res_op_ready.content.decode("utf-8")
    assert f"mapping_id={mapping.pk}" in res_op_ready.content.decode("utf-8")

    # Viewer sees only read-only info, zero operational metrics or generation CTAs
    client.force_login(viewer_user)
    res_viewer = client.get(reverse("core:dashboard"))
    assert res_viewer.status_code == 200
    viewer_html = res_viewer.content.decode("utf-8")
    assert "Режим только для просмотра" in viewer_html
    assert reverse("generation:wizard") not in viewer_html
    assert reverse("data_sources:list") not in viewer_html


@pytest.mark.django_db
def test_direct_template_upload_from_catalog_and_prg_validation(client, standard_user, viewer_user):
    """UX: Users can upload a DOCX template directly from /templates/ creating a DocumentType inline."""
    upload_url = reverse("templates_manager:upload")
    list_url = reverse("templates_manager:list")

    client.force_login(viewer_user)
    assert client.post(upload_url, {}).status_code == 403

    client.force_login(standard_user)
    assert client.get(upload_url).status_code == 200

    # Invalid POST missing file/type stays on form page with preserved input and errors
    bad_res = client.post(upload_url, {"new_document_type_name": "Справка каталога"})
    assert bad_res.status_code == 200
    assert "Справка каталога" in bad_res.content.decode("utf-8")

    # Valid upload creates DocumentType + Template v1 and opens detail page
    docx_file = make_uploaded_docx("cat.docx", ["Клиент {{ client_fio }} суммой {{ amount }}"])
    ok_res = client.post(
        upload_url,
        {
            "new_document_type_name": "Договор из каталога",
            "name": "Базовый шаблон",
            "file": docx_file,
            "status": TemplateStatus.ACTIVE,
            "description": "Создан напрямую",
        },
        follow=True,
    )
    assert ok_res.status_code == 200
    doc_type = DocumentType.objects.get(name="Договор из каталога")
    tpl = Template.objects.get(document_type=doc_type, name="Базовый шаблон")
    assert tpl.version == 1
    assert set(tpl.detected_variables) == {"client_fio", "amount"}
    assert ok_res.redirect_chain[-1][0] == reverse("documents:detail", args=[doc_type.pk])

    # Catalog filtering works cleanly
    filtered = client.get(f"{list_url}?q=Базовый&status=active&doc_type={doc_type.pk}")
    assert filtered.status_code == 200
    assert "Базовый шаблон" in filtered.content.decode("utf-8")


@pytest.mark.django_db
def test_data_source_xlsx_sheet_inspection_and_cyrillic_record_search(
    client, standard_user, viewer_user
):
    """UX: Uploading XLSX discovers worksheet tabs via JSON endpoint and detail search finds Cyrillic rows."""
    inspect_url = reverse("data_sources:inspect_sheets")

    client.force_login(viewer_user)
    assert client.post(inspect_url).status_code == 403

    client.force_login(standard_user)
    bad_res = client.post(
        inspect_url,
        {"file": SimpleUploadedFile("bad.exe", b"MZ")},
    )
    assert bad_res.status_code == 400
    assert "error" in bad_res.json()

    xlsx_file = make_uploaded_xlsx(
        "sheets.xlsx",
        sheets_data={
            "Сотрудники": [["ФИО", "Отдел"], ["Соколов Павел", "ИТ"], ["Орлова Анна", "HR"]],
            "Архив": [["ФИО"], ["Старая запись"]],
        },
    )
    ok_res = client.post(inspect_url, {"file": xlsx_file})
    assert ok_res.status_code == 200
    assert ok_res.json() == {"sheets": ["Сотрудники", "Архив"]}

    xlsx_file.seek(0)
    ds = DataSourceService.create_data_source(
        name="Кадры",
        uploaded_file=xlsx_file,
        user=standard_user,
        sheet_name="Сотрудники",
    )
    detail_url = reverse("data_sources:detail", args=[ds.pk])
    search_res = client.get(f"{detail_url}?q=орлова")
    assert search_res.status_code == 200
    html = search_res.content.decode("utf-8")
    assert "Орлова Анна" in html
    assert "Соколов Павел" not in html


@pytest.mark.django_db
def test_mapping_edit_workflow_and_sample_values_preview(
    client, standard_user, other_operator_user
):
    """FE-005 + UX: Existing mappings can be edited cleanly and preview endpoint returns sample values."""
    dt = DocumentType.objects.create(name="Приказ")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx("order.docx", ["Кому: {{ employee }} ({{ department }})"]),
        name="Шаблон приказа",
        user=standard_user,
    )
    ds = DataSourceService.create_data_source(
        name="Штат",
        uploaded_file=make_uploaded_csv(
            "staff.csv",
            rows=[["Сотрудник", "Отдел"], ["Иванова Мария", "Бухгалтерия"]],
        ),
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг приказа",
        template=tpl,
        data_source=ds,
        rules_data=[
            {"template_variable": "employee", "source_column": "Сотрудник", "required": True},
            {
                "template_variable": "department",
                "source_column": "",
                "default_value": "Общий",
                "required": True,
            },
        ],
        user=standard_user,
    )

    client.force_login(standard_user)
    preview_res = client.get(
        reverse("mapping:preview_rules"),
        {"template_id": tpl.pk, "data_source_id": ds.pk},
    )
    assert preview_res.status_code == 200
    payload = preview_res.json()
    assert payload["sample_values"] == {"Сотрудник": "Иванова Мария", "Отдел": "Бухгалтерия"}

    edit_url = reverse("mapping:edit", args=[mapping.pk])
    get_res = client.get(edit_url)
    assert get_res.status_code == 200
    assert "Иванова Мария" in get_res.content.decode("utf-8")

    # Update mapping via edit view
    post_res = client.post(
        edit_url,
        {
            "name": "Маппинг приказа (обновлённый)",
            "template": tpl.pk,
            "data_source": ds.pk,
            "description": "Привязан отдел",
            "col_employee": "Сотрудник",
            "req_employee": "on",
            "col_department": "Отдел",
            "def_department": "",
            "req_department": "on",
        },
    )
    assert post_res.status_code == 302
    assert post_res["Location"] == reverse("mapping:detail", args=[mapping.pk])

    mapping.refresh_from_db()
    assert mapping.name == "Маппинг приказа (обновлённый)"
    assert mapping.get_rules_dict()["department"]["source_column"] == "Отдел"

    # Another operator is blocked by BOLA protection
    client.force_login(other_operator_user)
    assert client.get(edit_url).status_code == 403
    assert client.post(edit_url, {"name": "hacked"}).status_code == 403


@pytest.mark.django_db
def test_generation_wizard_preview_extra_columns_and_no_auto_submit(client, standard_user):
    """FE-012 + UX: Wizard shows substitution preview, exposes extra columns toggle, and avoids auto-submit."""
    dt = DocumentType.objects.create(name="Карточка")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx("card.docx", ["{{ col1 }} — {{ col6 }}"]),
        name="Шаблон карточки",
        user=standard_user,
    )
    ds = DataSourceService.create_data_source(
        name="7 колонок",
        uploaded_file=make_uploaded_csv(
            "cols.csv",
            rows=[
                ["col1", "col2", "col3", "col4", "col5", "col6", "col7"],
                ["Значение1", "2", "3", "4", "5", "ШестоеЗначение", "7"],
            ],
        ),
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг 7 кол.",
        template=tpl,
        data_source=ds,
        rules_data=[
            {"template_variable": "col1", "source_column": "col1", "required": True},
            {"template_variable": "col6", "source_column": "col6", "required": True},
        ],
        user=standard_user,
    )

    client.force_login(standard_user)
    res = client.get(f"{reverse('generation:wizard')}?mapping_id={mapping.pk}")
    assert res.status_code == 200
    html = res.content.decode("utf-8")
    assert "Правила схемы проверены." in html
    assert "Примеры подстановки для выбранных" in html
    assert "ШестоеЗначение" in html
    assert 'id="toggleAllColumnsBtn"' in html
    assert 'data-extra-col="true"' in html

    wizard_js = (BASE_DIR / "static/js/generation-wizard.js").read_text(encoding="utf-8")
    assert "form.submit()" not in wizard_js
    assert 'event.key === "Enter"' in wizard_js

    # Document detail uses shared confirmation modal for archiving active template
    detail_html = client.get(reverse("documents:detail", args=[dt.pk])).content.decode("utf-8")
    assert 'data-confirm-url="' in detail_html
    assert reverse("templates_manager:archive", args=[tpl.pk]) in detail_html


@pytest.mark.django_db
def test_english_localization_has_no_untranslated_fuzzy_regressions(client, admin_user):
    """FE-011: Confirms EN locale renders translated dashboard, sidebar, auth flash, 403/404 cleanly."""
    client.cookies["django_language"] = "en"

    # 1. Login flash & Dashboard EN rendering
    res_login = client.post(
        reverse("accounts:login"),
        {"username": admin_user.username, "password": "adminpassword123"},
        follow=True,
    )
    assert res_login.status_code == 200
    html = res_login.content.decode("utf-8")
    assert f"Welcome, {admin_user.username}!" in html
    assert "Dashboard" in html
    assert "Create Documents" in html
    assert "Workflow" in html
    assert "Resources" in html
    assert "DOCX Templates" in html
    assert "Quick start: from template to finished documents" in html
    assert "Панель управления" not in html
    assert "Создать документы" not in html

    # 2. 404 rendered in EN
    res_404 = client.get("/nonexistent-ux-check-page/")
    assert res_404.status_code == 404
    html_404 = res_404.content.decode("utf-8")
    assert "Page Not Found" in html_404
    assert "Страница не найдена" not in html_404


@pytest.mark.django_db
def test_ux_simplification_eliminates_duplicate_sections_and_buttons(
    client, admin_user, standard_user
):
    """Verifies unified Templates section, single account menu, lean dashboard, and zero duplicate row/header buttons."""
    doc_type = DocumentType.objects.create(name="Договор оказания услуг")
    tpl_v1 = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("v1.docx", ["Клиент {{ client_name }}"]),
        name="Шаблон услуг",
        status=TemplateStatus.ACTIVE,
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="База клиентов",
        uploaded_file=make_uploaded_csv("clients.csv", rows=[["Клиент"], ["ООО Альфа"]]),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Правила услуг",
        template=tpl_v1,
        data_source=ds,
        rules_data=[
            {"template_variable": "client_name", "source_column": "Клиент", "required": True}
        ],
        user=admin_user,
    )
    client.force_login(admin_user)

    # 0. Onboarding card has strictly 1 primary CTA and zero buttons inside the 4 checklist steps
    onboarding_dash_html = _extract_main_html(
        client.get(reverse("core:dashboard")).content.decode("utf-8")
    )
    onboarding_block = onboarding_dash_html.split('id="firstRunOnboardingCard"')[1].split(
        "<!-- Ready Mappings"
    )[0]
    checklist_block = onboarding_block.split('class="fd-checklist"')[1]
    assert "<a " not in checklist_block and "<button" not in checklist_block
    assert len(re.findall(r"<a\b", onboarding_block)) == 1
    assert 'id="onboardingPrimaryCta"' in onboarding_block

    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(ds.records.all()),
        user=admin_user,
    )

    # 1. Shell: unified Шаблоны DOCX nav (no Типы документов nav), single Profile/Logout only in topbar
    dash_html = client.get(reverse("core:dashboard")).content.decode("utf-8")
    sidebar_match = re.search(r"<aside\b[^>]*>(.*?)</aside>", dash_html, re.DOTALL)
    assert sidebar_match
    sidebar_html = sidebar_match.group(1)
    assert reverse("templates_manager:list") in sidebar_html
    assert f'href="{reverse("documents:list")}"' not in sidebar_html
    assert "fd-sidebar-footer" not in sidebar_html
    assert dash_html.count(reverse("accounts:logout")) == 1
    assert dash_html.count(reverse("accounts:profile")) == 1

    # Backward-compatible /documents/ routes highlight the unified Templates nav item
    for url in (
        reverse("documents:list"),
        reverse("documents:create"),
        reverse("documents:detail", args=[doc_type.pk]),
    ):
        page_html = client.get(url).content.decode("utf-8")
        assert re.search(
            rf'<a href="{re.escape(reverse("templates_manager:list"))}" class="fd-nav-item active" aria-current="page">',
            page_html,
        )

    # 2. Dashboard: no header action buttons, 3 KPI cards, single quick-launch action, no eye/Смотреть все duplicates
    main_dash = _extract_main_html(dash_html)
    assert "fd-page-actions" not in main_dash
    assert "Смотреть все" not in main_dash
    assert "Все правила" not in main_dash
    assert 'title="Детали пакета"' not in main_dash
    assert 'title="Изменить правила заполнения"' not in main_dash
    assert len(re.findall(r"fd-stat-card-link", main_dash)) == 3

    # 3. Unified Templates list & detail: no cross-section buttons or duplicate detail/mapping buttons
    tpl_list_html = _extract_main_html(
        client.get(reverse("templates_manager:list")).content.decode("utf-8")
    )
    assert f'href="{reverse("documents:list")}"' not in tpl_list_html
    assert 'title="Открыть тип документа"' not in tpl_list_html
    assert tpl_list_html.count(f'href="{reverse("documents:detail", args=[doc_type.pk])}"') == 1

    doc_detail_html = _extract_main_html(
        client.get(reverse("documents:detail", args=[doc_type.pk])).content.decode("utf-8")
    )
    assert f'href="{reverse("templates_manager:list")}"' in doc_detail_html
    assert doc_detail_html.count(f"template_id={tpl_v1.pk}") == 1

    # 4. Data Sources, Mapping, and Generation History lists have single detail link (no eye button)
    ds_list_html = _extract_main_html(
        client.get(reverse("data_sources:list")).content.decode("utf-8")
    )
    assert 'title="Просмотр записей"' not in ds_list_html
    assert ds_list_html.count(f'href="{reverse("data_sources:detail", args=[ds.pk])}"') == 1

    map_list_html = _extract_main_html(client.get(reverse("mapping:list")).content.decode("utf-8"))
    assert 'title="Просмотр схемы"' not in map_list_html
    assert map_list_html.count(f'href="{reverse("mapping:detail", args=[mapping.pk])}"') == 1

    gen_list_html = _extract_main_html(
        client.get(reverse("generation:history")).content.decode("utf-8")
    )
    assert 'title="Детали пакета"' not in gen_list_html
    assert reverse("generation:wizard") not in gen_list_html
    assert gen_list_html.count(f'href="{reverse("generation:detail", args=[batch.pk])}"') == 1

    # 5. Mapping builder, Wizard, Settings, and User Form omit redundant controls
    map_create_html = _extract_main_html(
        client.get(reverse("mapping:create")).content.decode("utf-8")
    )
    assert "refreshVariablesBtn" not in map_create_html
    assert "Открыть шаблоны" not in map_create_html
    assert "Загрузить CSV/XLSX" not in map_create_html

    wizard_html = _extract_main_html(
        client.get(f"{reverse('generation:wizard')}?mapping_id={mapping.pk}").content.decode(
            "utf-8"
        )
    )
    assert "Изменить правила заполнения" not in wizard_html

    settings_html = _extract_main_html(
        client.get(reverse("organizations:settings")).content.decode("utf-8")
    )
    assert reverse("accounts:user_list") not in settings_html
    assert reverse("audit:list") not in settings_html
    assert reverse("admin:index") not in settings_html

    user_edit_html = _extract_main_html(
        client.get(reverse("accounts:user_edit", args=[standard_user.pk])).content.decode("utf-8")
    )
    assert "Справка по ролям" not in user_edit_html
    assert reverse("accounts:user_password_reset", args=[standard_user.pk]) not in user_edit_html

    # 6. Invalid mapping detail hides wizard launch and avoids duplicate edit CTA inside banner
    tpl_v1.status = TemplateStatus.ARCHIVED
    tpl_v1.save(update_fields=["status"])
    map_detail_html = _extract_main_html(
        client.get(reverse("mapping:detail", args=[mapping.pk])).content.decode("utf-8")
    )
    assert reverse("generation:wizard") not in map_detail_html
    assert "Исправить правила" not in map_detail_html
    assert map_detail_html.count(reverse("mapping:edit", args=[mapping.pk])) == 1
