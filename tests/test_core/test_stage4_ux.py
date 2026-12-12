"""Stage 4 tests: UX-07 onboarding, Finding #2/#4/#5/#6, UX-13 glossary, audit & Row fallback."""

from __future__ import annotations

import csv
import io
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import translation

from apps.accounts.models import User, UserRole
from apps.audit.services import AuditService
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.generation.preflight_services import format_launch_button_label
from apps.generation.services import DocumentGenerationService
from apps.mapping.services import MappingService
from apps.templates_manager.models import TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx


def _onboarding_primary_cta(html: str) -> tuple[str, str]:
    card_match = re.search(
        r'<div id="firstRunOnboardingCard".*?</div>\s*</div>\s*</div>',
        html,
        re.DOTALL,
    )
    assert card_match, "Expected onboarding card to be visible"
    cta_match = re.search(
        r'<a id="onboardingPrimaryCta"\s+href="([^"]+)"[^>]*>.*?<span>([^<]+)</span>',
        html,
        re.DOTALL,
    )
    assert cta_match, "Expected onboarding primary CTA"
    return cta_match.group(1), cta_match.group(2).strip()


@pytest.mark.django_db
def test_ux07_onboarding_routes_permissions_and_clean_batch_dismissal(
    client, admin_user, standard_user, other_operator_user, viewer_user
):
    """UX-07: Single primary CTA per stage, opens data_sources:list, hides only after clean batch, RBAC safe."""
    dash_url = reverse("core:dashboard")

    # 1. Viewer never sees operational onboarding routes
    client.force_login(viewer_user)
    viewer_html = client.get(dash_url).content.decode("utf-8")
    assert "firstRunOnboardingCard" not in viewer_html
    assert "onboardingPrimaryCta" not in viewer_html

    # 2. Empty installation -> upload template CTA
    client.force_login(admin_user)
    empty_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(empty_html)
    assert href == reverse("templates_manager:upload")
    assert label == "Загрузить шаблон"
    assert (
        len(
            re.findall(
                r'class="btn btn-primary\b',
                empty_html.split('id="firstRunOnboardingCard"')[1].split("<!-- Ready Mappings")[0],
            )
        )
        == 1
    )

    # 3a. One ready table, no active template -> still points directly to template upload
    ds = DataSourceService.create_data_source(
        name="Список для старта",
        uploaded_file=make_uploaded_csv("start.csv", rows=[["ФИО"], ["Иванов"], ["Петров"]]),
        user=standard_user,
    )
    client.force_login(standard_user)
    ds_only_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(ds_only_html)
    assert href == reverse("templates_manager:upload")
    assert label == "Загрузить шаблон"

    # 3b. Active template only (check operator who has NO own tables yet, while admin owns ds2)
    doc_type = DocumentType.objects.create(name="Справка UX-07")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("ux07.docx", ["Сотрудник {{ full_name }}"]),
        name="Шаблон UX-07",
        status=TemplateStatus.ACTIVE,
        user=admin_user,
    )
    client.force_login(other_operator_user)
    tpl_only_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(tpl_only_html)
    assert href == reverse("data_sources:upload")
    assert label == "Загрузить таблицу"

    # 4. Both resources ready (standard_user has tpl + ds), no mapping yet -> prefilled Связать поля, and Открыть таблицы -> data_sources:list
    client.force_login(standard_user)
    need_map_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(need_map_html)
    assert label == "Связать поля"
    assert f"template_id={tpl.pk}" in href and f"data_source_id={ds.pk}" in href
    assert f'href="{reverse("data_sources:list")}"' in need_map_html

    # Broken mapping still counts as needing compatible mapping
    broken_mapping = MappingService.create_or_update_mapping_config(
        name="Битые правила UX-07",
        template=tpl,
        data_source=ds,
        rules_data=[
            {
                "template_variable": "full_name",
                "source_column": "",
                "default_value": "",
                "required": True,
            }
        ],
        user=standard_user,
    )
    broken_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(broken_html)
    assert label == "Связать поля"

    # Empty wizard also offers prefilled Связать поля when compatible mapping doesn't exist? First delete broken to verify wizard empty
    broken_mapping.delete()
    empty_wiz = client.get(reverse("generation:wizard")).content.decode("utf-8")
    assert (
        f"template_id={tpl.pk}&amp;data_source_id={ds.pk}" in empty_wiz
        or f"template_id={tpl.pk}&data_source_id={ds.pk}" in empty_wiz
    )
    assert "Связать поля" in empty_wiz

    # 5. Create valid mapping -> onboarding CTA is Перейти к выбору строк with direct mapping_id
    ready_mapping = MappingService.create_or_update_mapping_config(
        name="Готовые правила UX-07",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=standard_user,
    )
    ready_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(ready_html)
    assert label == "Перейти к выбору строк"
    assert href == f"{reverse('generation:wizard')}?mapping_id={ready_mapping.pk}"

    # 6. Failed first batch -> onboarding stays visible AND shows link to inspect failed batch
    failed_batch = GenerationBatch.objects.create(
        template=tpl,
        data_source=ds,
        mapping_config=ready_mapping,
        status=BatchStatus.FAILED,
        total_records=1,
        successful_records=0,
        failed_records=1,
        initiated_by=standard_user,
    )
    failed_html = client.get(dash_url).content.decode("utf-8")
    href, label = _onboarding_primary_cta(failed_html)
    assert label == "Перейти к выбору строк"
    assert reverse("generation:detail", args=[failed_batch.pk]) in failed_html

    # 7. Clean completed batch -> onboarding disappears, repeat quick launch points directly to row selection
    DocumentGenerationService.generate_batch(
        mapping_config=ready_mapping,
        data_records=list(ds.records.order_by("row_number")),
        user=standard_user,
    )
    repeat_html = client.get(dash_url).content.decode("utf-8")
    assert "firstRunOnboardingCard" not in repeat_html
    assert f"{reverse('generation:wizard')}?mapping_id={ready_mapping.pk}" in repeat_html
    assert "Перейти к выбору строк" in repeat_html


@pytest.mark.django_db
def test_finding2_distinguishes_empty_catalog_from_no_search_matches(client, admin_user):
    """Finding #2: Filtered empty states show 'По этим условиям ничего не найдено' + 'Сбросить фильтры'."""
    client.force_login(admin_user)

    # Empty catalog baseline checks
    assert "Генерации документов пока не производились." in client.get(
        reverse("generation:history")
    ).content.decode("utf-8")
    assert "Таблицы пока не загружены." in client.get(reverse("data_sources:list")).content.decode(
        "utf-8"
    )
    assert "Типы документов пока не зарегистрированы." in client.get(
        reverse("documents:list")
    ).content.decode("utf-8")
    assert "Шаблоны DOCX не найдены." in client.get(
        reverse("templates_manager:list")
    ).content.decode("utf-8")
    assert "Правила заполнения пока не созданы." in client.get(
        reverse("mapping:list")
    ).content.decode("utf-8")

    # Populate catalogs
    doc_type = DocumentType.objects.create(name="Договор")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("cat.docx", ["{{ full_name }}"]),
        name="Шаблон",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="Клиенты",
        uploaded_file=make_uploaded_csv("cli.csv", rows=[["ФИО"], ["Сидоров"]]),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Правила",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=admin_user,
    )
    DocumentGenerationService.generate_batch(mapping, list(ds.records.all()), user=admin_user)
    AuditService.log(action="SYSTEM_INITIALIZED", resource_type="System", user=admin_user)

    checks = [
        (reverse("generation:history"), "Генерации документов пока не производились."),
        (reverse("data_sources:list"), "Таблицы пока не загружены."),
        (reverse("documents:list"), "Типы документов пока не зарегистрированы."),
        (reverse("templates_manager:list"), "Шаблоны DOCX не найдены."),
        (reverse("mapping:list"), "Правила заполнения пока не созданы."),
        (reverse("audit:list"), "Журнал аудита пока пуст."),
    ]
    for url, truly_empty_text in checks:
        html = client.get(url, {"q": "несуществующий_запрос_xyz"}).content.decode("utf-8")
        assert "По этим условиям ничего не найдено." in html, f"Missing no-match message on {url}"
        assert "Сбросить фильтры" in html, f"Missing reset filters link on {url}"
        assert truly_empty_text not in html, f"False empty CTA shown on {url}"


@pytest.mark.django_db
def test_finding4_wizard_row_selection_declension_and_preview_chain(client, standard_user):
    """Finding #4: Wizard CTA, plural declension, and Word -> column -> value chain."""
    with translation.override("ru"):
        assert format_launch_button_label(0) == "Создать документы"
        assert format_launch_button_label(1) == "Создать 1 документ"
        assert format_launch_button_label(2) == "Создать 2 документа"
        assert format_launch_button_label(4) == "Создать 4 документа"
        assert format_launch_button_label(5) == "Создать 5 документов"
        assert format_launch_button_label(11) == "Создать 11 документов"
        assert format_launch_button_label(21) == "Создать 21 документ"

    with translation.override("en"):
        assert format_launch_button_label(1) == "Create 1 document"
        assert format_launch_button_label(2) == "Create 2 documents"
        assert format_launch_button_label(21) == "Create 21 documents"

    dt = DocumentType.objects.create(name="Справка 2")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx("two.docx", ["Сотрудник: {{ full_name }}"]),
        name="Шаблон справки",
        user=standard_user,
    )
    ds = DataSourceService.create_data_source(
        name="Два сотрудника",
        uploaded_file=make_uploaded_csv(
            "two.csv",
            rows=[["Сотрудник"], ["Анна Смирнова"], ["Борис Орлов"]],
        ),
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Правила справки",
        template=tpl,
        data_source=ds,
        rules_data=[
            {"template_variable": "full_name", "source_column": "Сотрудник", "required": True}
        ],
        user=standard_user,
    )

    client.force_login(standard_user)
    wiz_url = f"{reverse('generation:wizard')}?mapping_id={mapping.pk}"
    res = client.get(wiz_url)
    assert res.status_code == 200
    html = res.content.decode("utf-8")
    assert "Перейти к выбору строк" in html
    assert "Загрузить данные" not in html
    assert "Цепочка подстановки: Поле Word → столбец таблицы → значение" in html
    assert "Анна Смирнова" in html and "Борис Орлов" in html

    draft_match = re.search(r'name="draft"\s+value="([^"]+)"', html)
    token_match = re.search(r'name="page_token"\s+value="([^"]+)"', html)
    assert draft_match and token_match

    # Select all 2 records -> button shows "Создать 2 документа"
    res_sel = client.post(
        reverse("generation:wizard"),
        {
            "mapping_id": str(mapping.pk),
            "draft": draft_match.group(1),
            "page_token": token_match.group(1),
            "action": "select_all",
        },
        follow=True,
    )
    assert "Создать 2 документа" in res_sel.content.decode("utf-8")


@pytest.mark.django_db
def test_finding5_and_ux13_single_word_download_and_localized_row_fallback(client, standard_user):
    """Finding #5 + UX-13: Single DOCX CTA vs ZIP CTA, and single localized Строка №1 without Row #1."""
    dt = DocumentType.objects.create(name="Выписка")
    tpl = TemplateService.create_template_version(
        dt,
        make_uploaded_docx("ex.docx", ["Кому: {{ full_name }}"]),
        name="Шаблон выписки",
        user=standard_user,
    )
    ds = DataSourceService.create_data_source(
        name="Таблица выписки",
        uploaded_file=make_uploaded_csv(
            "ex.csv",
            rows=[["ФИО", "Должность"], ["Кузнецов Олег", "Директор"], ["Волков Илья", "Инженер"]],
        ),
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Правила выписки",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=standard_user,
    )
    recs = list(ds.records.order_by("row_number"))

    # 1. Single-document batch shows "Скачать документ Word" pointing to download_doc
    batch_one = DocumentGenerationService.generate_batch(mapping, recs[:1], user=standard_user)
    single_doc = batch_one.documents.get(status=GenerationDocumentStatus.SUCCESS)

    client.force_login(standard_user)
    detail_one = client.get(reverse("generation:detail", args=[batch_one.pk])).content.decode(
        "utf-8"
    )
    assert "Скачать документ Word" in detail_one
    assert reverse("generation:download_doc", args=[single_doc.pk]) in detail_one
    assert "Скачать все готовые документы (ZIP" not in detail_one

    dl_doc = client.get(reverse("generation:download_doc", args=[single_doc.pk]))
    assert dl_doc.status_code == 200
    assert "openxmlformats-officedocument.wordprocessingml.document" in dl_doc["Content-Type"]

    # Simulate empty-cell fallback Row #1 record on a partial/error doc row
    GeneratedDocument.objects.create(
        batch=batch_one,
        data_record=recs[0],
        status=GenerationDocumentStatus.FAILED,
        error_message="Пустая ячейка",
        record_identifier="Row #1",
    )
    detail_fallback_ru = client.get(
        reverse("generation:detail", args=[batch_one.pk])
    ).content.decode("utf-8")
    assert "Строка №1" in detail_fallback_ru
    assert re.search(r"Строка №1\s*</span>\s*</td>", detail_fallback_ru)
    assert "Row #1<" not in detail_fallback_ru

    client.cookies["django_language"] = "en"
    detail_fallback_en = client.get(
        reverse("generation:detail", args=[batch_one.pk])
    ).content.decode("utf-8")
    assert "Download Word Document" in detail_fallback_en
    assert re.search(r"Row #1\s*</span>\s*</td>", detail_fallback_en)

    # 2. Multi-document batch shows ZIP CTA in RU
    client.cookies["django_language"] = "ru"
    batch_two = DocumentGenerationService.generate_batch(mapping, recs[:2], user=standard_user)
    detail_two = client.get(reverse("generation:detail", args=[batch_two.pk])).content.decode(
        "utf-8"
    )
    assert "Скачать все готовые документы (ZIP, 2 файла)" in detail_two
    assert reverse("generation:download_zip", args=[batch_two.pk]) in detail_two


@pytest.mark.django_db
def test_ux13_glossary_and_readable_audit_search_and_csv_export(client, admin_user, standard_user):
    """UX-13: Unified RU/EN glossary, human audit events, Details button, legacy unknown code & CSV codes."""
    client.force_login(admin_user)

    AuditService.log(
        action="GENERATION_BATCH_COMPLETED",
        resource_type="GenerationBatch",
        resource_id="77",
        user=standard_user,
        details={"successful": 3, "template_name": "Справка"},
    )
    AuditService.log(
        action="LEGACY_UNKNOWN_EVENT",
        resource_type="LegacyEntity",
        resource_id="9",
        user=None,
        details={"info": "legacy"},
    )

    dash_html = client.get(reverse("core:dashboard")).content.decode("utf-8")
    assert "Таблицы" in dash_html
    assert "Правила заполнения" in dash_html
    assert "Пакет сформирован" in dash_html

    audit_url = reverse("audit:list")
    with CaptureQueriesContext(connection) as q_audit:
        res_audit = client.get(audit_url)
    assert res_audit.status_code == 200
    assert len(q_audit) <= 8
    audit_html = res_audit.content.decode("utf-8")
    assert "Пакет сформирован" in audit_html
    assert "LEGACY_UNKNOWN_EVENT" in audit_html
    assert "Подробности" in audit_html
    assert ">JSON<" not in audit_html

    # Search by RU label, EN label, or code all match GENERATION_BATCH_COMPLETED
    for query in ("Пакет сформирован", "Batch generated", "GENERATION_BATCH_COMPLETED"):
        entries = list(client.get(audit_url, {"q": query}).context["entries"])
        assert [e.action for e in entries] == ["GENERATION_BATCH_COMPLETED"]

    # CSV export retains stable event codes
    csv_res = client.get(reverse("audit:export"), {"q": "Пакет сформирован"})
    assert csv_res.status_code == 200
    rows = list(csv.reader(io.StringIO(csv_res.content.decode("utf-8").lstrip("\ufeff"))))
    assert rows[1][3] == "GENERATION_BATCH_COMPLETED"
    assert rows[1][4] == "GenerationBatch"

    # EN glossary & audit check
    client.cookies["django_language"] = "en"
    en_dash = client.get(reverse("core:dashboard")).content.decode("utf-8")
    assert "Tables" in en_dash
    assert "Field Rules" in en_dash
    en_audit = client.get(audit_url).content.decode("utf-8")
    assert "Batch generated" in en_audit
    assert "Details" in en_audit


@pytest.mark.django_db
def test_finding6_login_setup_and_user_role_guidance(client, settings):
    """Finding #6: Login help, /setup/ team onboarding instructions, and role capability summary."""
    settings.FLOWDOW_ENABLE_WEB_SETUP = True
    settings.FLOWDOW_RUNTIME_PROFILE = "desktop"
    setup_res = client.get(reverse("core:setup"))
    assert setup_res.status_code == 200
    setup_html = setup_res.content.decode("utf-8")
    assert "Как дальше подключаются сотрудники" in setup_html
    assert "Пользователи и роли" in setup_html
    assert "/accounts/login/" in setup_html

    # Recreate admin user cleanly and check login & user create form
    admin = User.objects.create_user(
        username="admin_hint",
        email="ah@flowdow.local",
        password="AdminHintPass123!",
        role=UserRole.ADMIN,
        is_superuser=True,
    )
    login_html = client.get(reverse("accounts:login")).content.decode("utf-8")
    assert (
        "Нет учётной записи или забыли пароль? Обратитесь к администратору Flowdow вашей организации."
        in login_html
    )

    client.force_login(admin)
    user_form_html = client.get(reverse("accounts:user_create")).content.decode("utf-8")
    assert 'id="roleCapabilitiesSummary"' in user_form_html
    assert "Без доступа к чужим таблицам, аудиту и настройкам" in user_form_html
    assert "Только просмотр типов документов" in user_form_html
