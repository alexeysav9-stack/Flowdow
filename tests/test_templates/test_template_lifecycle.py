"""Tests for template versioning, lifecycle, activation, and overwriting protection."""

import os

import pytest
from django.urls import reverse

from apps.accounts.models import UserRole
from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.services import DocumentGenerationService
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingService
from apps.templates_manager.models import Template, TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx


@pytest.mark.django_db
def test_create_template_version_1(standard_user):
    """Verifies uploading initial template version (v1) and variable extraction."""
    doc_type = DocumentType.objects.create(name="Трудовой договор")
    file_v1 = make_uploaded_docx(
        filename="contract_v1.docx",
        paragraphs=[
            "Трудовой договор с {{ employee_name }}.",
            "Должность: {{ job_title }}. Оклад: {{ salary }}.",
        ],
    )

    tpl_v1 = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=file_v1,
        name="Трудовой договор v1",
        description="Первая редакция",
        status=TemplateStatus.ACTIVE,
        user=standard_user,
    )

    assert tpl_v1.pk is not None
    assert tpl_v1.version == 1
    assert tpl_v1.status == TemplateStatus.ACTIVE
    assert tpl_v1.detected_variables == ["employee_name", "job_title", "salary"]
    assert doc_type.active_template == tpl_v1
    assert doc_type.total_templates == 1


@pytest.mark.django_db
def test_create_template_version_2_increments_and_preserves_old_file(standard_user):
    """Verifies that uploading a new version auto-increments version number

    and does NOT overwrite or corrupt the previous version's file on disk.
    """
    doc_type = DocumentType.objects.create(name="Акт выполненных работ")

    # Upload v1
    file_v1 = make_uploaded_docx("act.docx", ["Акт #{{ act_num }} на сумму {{ amount }}"])
    tpl_v1 = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=file_v1,
        name="Акт v1",
        status=TemplateStatus.ACTIVE,
        user=standard_user,
    )
    v1_file_path = tpl_v1.file.path
    assert os.path.exists(v1_file_path)
    assert tpl_v1.version == 1

    # Upload v2 with new variables
    file_v2 = make_uploaded_docx(
        "act.docx",
        ["Акт #{{ act_num }} на сумму {{ amount }}, НДС: {{ vat_rate }}"],
    )
    tpl_v2 = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=file_v2,
        name="Акт v2",
        status=TemplateStatus.ACTIVE,
        user=standard_user,
    )
    v2_file_path = tpl_v2.file.path

    # Verify version 2 properties
    assert tpl_v2.version == 2
    assert tpl_v2.status == TemplateStatus.ACTIVE
    assert tpl_v2.detected_variables == ["act_num", "amount", "vat_rate"]

    # Verify v1 was automatically archived
    tpl_v1.refresh_from_db()
    assert tpl_v1.status == TemplateStatus.ARCHIVED

    # Verify distinct files on disk (NO OVERWRITE)
    assert v1_file_path != v2_file_path
    assert os.path.exists(v1_file_path)
    assert os.path.exists(v2_file_path)

    # Active template is now v2
    assert doc_type.active_template == tpl_v2
    assert doc_type.total_templates == 2


@pytest.mark.django_db
def test_activate_and_archive_actions(standard_user):
    """Verifies activating and archiving templates."""
    doc_type = DocumentType.objects.create(name="Дополнительное соглашение")

    tpl_v1 = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=make_uploaded_docx("nda.docx", ["{{ term }}"]),
        status=TemplateStatus.DRAFT,
        user=standard_user,
    )
    tpl_v2 = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=make_uploaded_docx("nda.docx", ["{{ term }}"]),
        status=TemplateStatus.ACTIVE,
        user=standard_user,
    )

    assert tpl_v1.status == TemplateStatus.DRAFT
    assert tpl_v2.status == TemplateStatus.ACTIVE

    # Activate v1 -> v2 should become archived
    TemplateService.activate_template(tpl_v1, user=standard_user)
    tpl_v1.refresh_from_db()
    tpl_v2.refresh_from_db()
    assert tpl_v1.status == TemplateStatus.ACTIVE
    assert tpl_v2.status == TemplateStatus.ARCHIVED

    # Archive v1
    TemplateService.archive_template(tpl_v1, user=standard_user)
    tpl_v1.refresh_from_db()
    assert tpl_v1.status == TemplateStatus.ARCHIVED


@pytest.mark.django_db
def test_template_upload_view(client, standard_user):
    """Verifies template upload via HTTP POST view."""
    doc_type = DocumentType.objects.create(name="Справка")
    client.force_login(standard_user)

    url = reverse("documents:template_upload", kwargs={"pk": doc_type.pk})
    file_obj = make_uploaded_docx(
        "spravka.docx", ["Сотрудник {{ full_name }} работает в отделе {{ department }}"]
    )

    response = client.post(
        url,
        {
            "name": "Справка для визы",
            "file": file_obj,
            "status": "active",
            "description": "Форма справки",
        },
        follow=True,
    )
    assert response.status_code == 200

    tpl = Template.objects.filter(document_type=doc_type).first()
    assert tpl is not None
    assert tpl.name == "Справка для визы"
    assert tpl.version == 1
    assert tpl.detected_variables == ["department", "full_name"]


@pytest.mark.django_db
def test_template_download_view(client, standard_user):
    """Verifies safe downloading of template DOCX file."""
    doc_type = DocumentType.objects.create(name="Договор поставки")
    file_obj = make_uploaded_docx("delivery.docx", ["Поставщик {{ vendor }}"])
    tpl = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=file_obj,
        name="Поставка",
        user=standard_user,
    )

    client.force_login(standard_user)
    url = reverse("templates_manager:download", kwargs={"pk": tpl.pk})
    response = client.get(url)
    assert response.status_code == 200
    assert (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        in response["Content-Type"]
    )


@pytest.mark.django_db
def test_viewer_role_cannot_upload_or_activate_templates(client, viewer_user):
    """Verifies that user with VIEWER role cannot upload, activate, or archive templates."""
    doc_type = DocumentType.objects.create(name="Служебная записка")
    file_obj = make_uploaded_docx("memo.docx", ["Записка {{ memo_id }}"])

    client.force_login(viewer_user)
    assert viewer_user.role == UserRole.VIEWER

    # Cannot upload
    upload_url = reverse("documents:template_upload", kwargs={"pk": doc_type.pk})
    upload_res = client.post(upload_url, {"file": file_obj, "name": "Memo", "status": "active"})
    assert upload_res.status_code == 403
    assert Template.objects.filter(document_type=doc_type).count() == 0

    # Create template with service to test activate/archive
    tpl = TemplateService.create_template_version(doc_type, file_obj, status=TemplateStatus.DRAFT)

    # Cannot activate
    act_url = reverse("templates_manager:activate", kwargs={"pk": tpl.pk})
    assert client.post(act_url).status_code == 403

    # Cannot archive
    arch_url = reverse("templates_manager:archive", kwargs={"pk": tpl.pk})
    assert client.post(arch_url).status_code == 403


@pytest.mark.django_db
def test_ux04_activation_preview_cancel_diff_concurrency_migration_and_rbac(
    client, admin_user, standard_user, other_operator_user
):
    """UX-04: Previews v1->v2 impact, protects concurrent activation, migrates rules, and isolates foreign schemas."""
    doc_type = DocumentType.objects.create(name="Трудовая справка UX04")
    tpl_v1 = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("v1.docx", ["{{ full_name }} {{ salary }} {{ current_date }}"]),
        name="Справка",
        status=TemplateStatus.ACTIVE,
        user=standard_user,
    )
    ds_op1 = DataSourceService.create_data_source(
        name="Таблица OP1",
        uploaded_file=make_uploaded_csv("op1.csv", [["ФИО", "Оклад"], ["Иванов", "50000"]]),
        user=standard_user,
    )
    ds_op2 = DataSourceService.create_data_source(
        name="Секретная Таблица OP2",
        uploaded_file=make_uploaded_csv("op2.csv", [["ФИО", "Оклад"], ["Петров", "90000"]]),
        user=other_operator_user,
    )
    map_op1 = MappingService.create_or_update_mapping_config(
        name="Схема OP1",
        template=tpl_v1,
        data_source=ds_op1,
        rules_data=[
            {
                "template_variable": "full_name",
                "source_column": "ФИО",
                "default_value": "Без имени",
                "required": False,
            },
            {
                "template_variable": "salary",
                "source_column": "Оклад",
                "default_value": "1000",
                "required": True,
            },
            {"template_variable": "current_date", "source_column": "", "required": False},
        ],
        user=standard_user,
    )
    MappingService.create_or_update_mapping_config(
        name="Секретная схема OP2",
        template=tpl_v1,
        data_source=ds_op2,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "salary", "source_column": "Оклад", "required": True},
        ],
        user=other_operator_user,
    )
    old_batch = DocumentGenerationService.generate_batch(
        mapping_config=map_op1,
        data_records=list(ds_op1.records.all()),
        user=standard_user,
    )

    client.force_login(standard_user)

    # 1. Uploading v2 immediately as ACTIVE from catalog redirects to impact preview (v2 stays DRAFT)
    upload_res = client.post(
        reverse("templates_manager:upload"),
        {
            "document_type": doc_type.pk,
            "name": "Справка",
            "file": make_uploaded_docx(
                "v2.docx", ["{{ full_name }} {{ department }} {{ current_date }}"]
            ),
            "status": TemplateStatus.ACTIVE,
        },
        follow=False,
    )
    assert upload_res.status_code == 302
    tpl_v2 = Template.objects.get(document_type=doc_type, version=2)
    assert tpl_v2.status == TemplateStatus.DRAFT
    tpl_v1.refresh_from_db()
    assert tpl_v1.status == TemplateStatus.ACTIVE
    assert reverse("templates_manager:activate", args=[tpl_v2.pk]) in upload_res["Location"]

    # 2. Preview shows v1->v2, variable diff (+department, -salary), own schema, and anonymized foreign count
    preview_res = client.get(upload_res["Location"])
    assert preview_res.status_code == 200
    preview_html = preview_res.content.decode("utf-8")
    assert "v1" in preview_html and "v2" in preview_html
    assert "+ department" in preview_html
    assert "- salary" in preview_html
    assert "Схема OP1" in preview_html
    assert "Секретная схема OP2" not in preview_html
    assert "Секретная Таблица OP2" not in preview_html
    assert "1 схем других пользователей" in preview_html

    # 3. Uploading v3 as DRAFT via DocumentType modal stays DRAFT; activating via catalog upload with ACTIVE also previews
    modal_res = client.post(
        reverse("documents:template_upload", args=[doc_type.pk]),
        {
            "name": "Справка v3",
            "file": make_uploaded_docx("v3.docx", ["{{ full_name }}"]),
            "status": TemplateStatus.ACTIVE,
        },
        follow=False,
    )
    tpl_v3 = Template.objects.get(document_type=doc_type, version=3)
    assert tpl_v3.status == TemplateStatus.DRAFT
    assert reverse("templates_manager:activate", args=[tpl_v3.pk]) in modal_res["Location"]

    # 4. Concurrent active version change between preview and confirmation is rejected cleanly
    TemplateService.activate_template(tpl_v3, user=admin_user)
    conflict_res = client.post(
        reverse("templates_manager:activate", args=[tpl_v2.pk]),
        {
            "expected_active_id": str(tpl_v1.pk),
            "confirm_preview": "1",
            "next": reverse("documents:detail", args=[doc_type.pk]),
        },
        follow=True,
    )
    assert conflict_res.status_code == 200
    assert "Активная версия шаблона изменилась" in conflict_res.content.decode("utf-8")
    tpl_v3.refresh_from_db()
    tpl_v2.refresh_from_db()
    assert tpl_v3.status == TemplateStatus.ACTIVE
    assert tpl_v2.status == TemplateStatus.DRAFT

    # 5. Re-confirm activation of v2 against actual active v3 (and also test v1->v2 migration path)
    TemplateService.activate_template(tpl_v1, user=admin_user)
    ok_act = client.post(
        reverse("templates_manager:activate", args=[tpl_v2.pk]),
        {
            "expected_active_id": str(tpl_v1.pk),
            "confirm_preview": "1",
            "next": reverse("documents:detail", args=[doc_type.pk]),
        },
        follow=True,
    )
    assert ok_act.status_code == 200
    tpl_v2.refresh_from_db()
    tpl_v1.refresh_from_db()
    assert tpl_v2.status == TemplateStatus.ACTIVE
    assert tpl_v1.status == TemplateStatus.ARCHIVED
    act_html = ok_act.content.decode("utf-8")
    assert "Создать схему для v2" in act_html

    # 6. Unified readiness check marks old v1 schema consistently on Dashboard, List, Detail, and Wizard
    for url in (
        reverse("core:dashboard"),
        reverse("mapping:list"),
        reverse("mapping:detail", args=[map_op1.pk]),
        f"{reverse('generation:wizard')}?mapping_id={map_op1.pk}",
    ):
        body = client.get(url).content.decode("utf-8")
        assert "Нужна новая версия" in body
        assert "Создать схему для v2" in body

    # Old batch continues opening with v1 template
    old_batch_html = client.get(reverse("generation:detail", args=[old_batch.pk])).content.decode(
        "utf-8"
    )
    assert "v1" in old_batch_html

    # 7. Migration builder copies compatible rules (including required/default) and flags new variable
    mig_url = f"{reverse('mapping:create')}?migrate_from={map_op1.pk}&template_id={tpl_v2.pk}"
    mig_res = client.get(mig_url)
    assert mig_res.status_code == 200
    mig_html = mig_res.content.decode("utf-8")
    assert "Перенос правил из «Схема OP1» (v1" in mig_html
    assert "Новое в v2" in mig_html
    assert "Без имени" in mig_html

    # Save new schema for v2
    save_res = client.post(
        reverse("mapping:create"),
        {
            "name": "Схема OP1 (v2)",
            "template": tpl_v2.pk,
            "data_source": ds_op1.pk,
            "col_full_name": "ФИО",
            "def_full_name": "Без имени",
            "col_department": "",
            "def_department": "ИТ",
            "req_department": "on",
            "col_current_date": "",
            "def_current_date": "",
        },
    )
    assert save_res.status_code == 302
    new_map = MappingConfig.objects.get(name="Схема OP1 (v2)")
    assert new_map.template_id == tpl_v2.pk
    rules = new_map.get_rules_dict()
    assert rules["full_name"] == {
        "source_column": "ФИО",
        "default_value": "Без имени",
        "required": False,
    }
    assert rules["department"] == {
        "source_column": "",
        "default_value": "ИТ",
        "required": True,
    }
