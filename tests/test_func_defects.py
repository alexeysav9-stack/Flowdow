"""Regression and boundary tests for confirmed and audited functional defects (FUNC)."""

import io
import zipfile
from pathlib import Path
from urllib.parse import unquote

import pytest
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.urls import reverse
from docx import Document

from apps.accounts.models import User, UserRole
from apps.core.template_security import render_docx_safely
from apps.data_sources.models import DataSource
from apps.data_sources.services import (
    DataSourceService,
    DataSourceValidationError,
    XlsxImportService,
)
from apps.documents.models import DocumentType
from apps.generation.models import BatchStatus, GenerationBatch, GenerationDocumentStatus
from apps.generation.services import (
    DocumentGenerationService,
    GenerationError,
    deduplicate_zip_arcname,
)
from apps.mapping.services import MappingService
from apps.templates_manager.services import (
    TemplateInspectionService,
    TemplateService,
    TemplateValidationError,
)
from tests.conftest import make_uploaded_csv, make_uploaded_docx, make_uploaded_xlsx


@pytest.mark.django_db
def test_func_001_admin_user_creation_and_edit(client, admin_user):
    """FUNC-001: Verifies Django Admin user add/change views work cleanly without FieldError."""
    client.force_login(admin_user)
    add_url = reverse("admin:accounts_user_add")

    res_get = client.get(add_url)
    assert res_get.status_code == 200

    res_post = client.post(
        add_url,
        {
            "username": "new_manager",
            "email": "manager2@flowdow.local",
            "first_name": "Мария",
            "last_name": "Соколова",
            "role": UserRole.MANAGER,
            "job_title": "Руководитель отдела",
            "password1": "StrongAdminPass123!",
            "password2": "StrongAdminPass123!",
        },
    )
    assert res_post.status_code == 302
    created = User.objects.get(username="new_manager")
    assert created.role == UserRole.MANAGER
    assert created.job_title == "Руководитель отдела"
    assert created.check_password("StrongAdminPass123!")

    # Mismatched passwords return validation error instead of creating user
    res_mismatch = client.post(
        add_url,
        {
            "username": "bad_user",
            "email": "bad@flowdow.local",
            "role": UserRole.OPERATOR,
            "password1": "StrongAdminPass123!",
            "password2": "DifferentPass123!",
        },
    )
    assert res_mismatch.status_code == 200
    assert not User.objects.filter(username="bad_user").exists()

    # Change view GET and POST work cleanly
    change_url = reverse("admin:accounts_user_change", args=[created.pk])
    assert client.get(change_url).status_code == 200
    res_change = client.post(
        change_url,
        {
            "username": "new_manager",
            "email": "manager2@flowdow.local",
            "first_name": "Мария",
            "last_name": "Соколова",
            "role": UserRole.ADMIN,
            "job_title": "Директор",
            "phone": "+79990001122",
            "is_active": "on",
            "date_joined_0": created.date_joined.strftime("%Y-%m-%d"),
            "date_joined_1": created.date_joined.strftime("%H:%M:%S"),
        },
    )
    assert res_change.status_code == 302
    created.refresh_from_db()
    assert created.role == UserRole.ADMIN


@pytest.mark.django_db
def test_migrations_match_current_models():
    """Verifies there are no pending ungenerated Django migrations."""
    call_command("makemigrations", check=True, dry_run=True)


@pytest.mark.django_db
def test_wizard_row_selection_uncheck_all_and_partial_and_select_all(client, admin_user):
    """Verifies unchecking all rows rejects empty selection instead of generating entire dataset."""
    doc_type = DocumentType.objects.create(name="Выбор строк")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("sel.docx", ["Сотрудник {{ fio }}"]),
        name="Шаблон выбора",
        user=admin_user,
    )
    # Create 120 rows (> 100 wizard display page limit)
    rows = [["ФИО"]] + [[f"Сотрудник_{idx}"] for idx in range(1, 121)]
    ds = DataSourceService.create_data_source(
        name="Большой набор",
        uploaded_file=make_uploaded_csv("big.csv", rows=rows),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг выбора",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "fio", "source_column": "ФИО", "required": True}],
        user=admin_user,
    )

    client.force_login(admin_user)
    wizard_url = reverse("generation:wizard")

    # 1. Unchecking all checkboxes (no record_ids, no select_all) must NOT generate anything
    res_empty = client.post(wizard_url, {"mapping_id": mapping.pk})
    assert res_empty.status_code == 302
    assert f"mapping_id={mapping.pk}" in res_empty["Location"]
    assert GenerationBatch.objects.count() == 0
    msgs = [str(m) for m in get_messages(res_empty.wsgi_request)]
    assert any("Не выбрано ни одной строки" in m for m in msgs)

    # 2. Selecting only 2 individual checkboxes generates exactly 2 documents
    chosen_ids = [str(r.pk) for r in ds.records.order_by("row_number")[:2]]
    res_partial = client.post(
        wizard_url,
        {"mapping_id": mapping.pk, "record_ids": chosen_ids},
    )
    assert res_partial.status_code == 302
    batch_partial = GenerationBatch.objects.order_by("-id").first()
    assert batch_partial is not None
    assert batch_partial.total_records == 2
    assert batch_partial.successful_records == 2

    # 3. Checking select_all=1 generates all 120 records
    res_all = client.post(
        wizard_url,
        {"mapping_id": mapping.pk, "select_all": "1"},
    )
    assert res_all.status_code == 302
    batch_all = GenerationBatch.objects.order_by("-id").first()
    assert batch_all is not None
    assert batch_all.total_records == 120
    assert batch_all.successful_records == 120


@pytest.mark.django_db
def test_docx_inspection_and_items_values_and_missing_optional_variables(client, admin_user):
    """Verifies DOCX inspection (tables, headers, footers, styled runs) and items/values support."""
    doc = Document()
    table = doc.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Таблица: {{ table_col }}"
    cell_p = table.cell(0, 1).paragraphs[0]
    r1 = cell_p.add_run("{{ ")
    r1.bold = True
    r2 = cell_p.add_run("items")
    r2.italic = True
    r3 = cell_p.add_run(" }} / {{ ")
    r3.bold = False
    r4 = cell_p.add_run("values | upper")
    r4.underline = True
    r5 = cell_p.add_run(" }}")
    r5.italic = False
    doc.add_paragraph("Опционально: {{ missing_note }}")
    doc.sections[0].header.paragraphs[0].text = "Шапка: {{ header_title }}"
    doc.sections[0].footer.paragraphs[0].text = "Подвал: {{ footer_code }}"

    buf = io.BytesIO()
    doc.save(buf)
    # Intentionally leave stream position at end to test stream rewinding
    assert buf.tell() > 0

    variables = TemplateInspectionService.inspect_file(buf, filename="complex_items_values.docx")
    assert variables == [
        "footer_code",
        "header_title",
        "items",
        "missing_note",
        "table_col",
        "values",
    ]

    # Non-rewound stream works directly in render_docx_safely
    buf.seek(len(buf.getvalue()))
    rendered = render_docx_safely(
        buf,
        {
            "table_col": "T1",
            "items": "Пункты",
            "values": "значения",
            "header_title": "Заголовок",
            "footer_code": "F99",
        },
    )
    rendered_doc = Document(rendered)
    rendered_text = " ".join(p.text for p in rendered_doc.paragraphs)
    assert "Опционально: " in rendered_text
    assert rendered_doc.tables[0].cell(0, 1).text == "Пункты / ЗНАЧЕНИЯ"
    assert rendered_doc.sections[0].header.paragraphs[0].text == "Шапка: Заголовок"
    assert rendered_doc.sections[0].footer.paragraphs[0].text == "Подвал: F99"

    # End-to-end UI flow with CSV columns named "items" and "values"
    doc_type = DocumentType.objects.create(name="Договор items/values")
    buf.seek(0)
    tpl = TemplateService.create_template_version(
        doc_type,
        SimpleUploadedFile("iv.docx", buf.getvalue()),
        name="Шаблон items values",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="Источник items/values",
        uploaded_file=make_uploaded_csv(
            "iv.csv",
            rows=[
                ["items", "values", "col", "hdr", "ftr"],
                ["Позиция 1", "val_a", "Ячейка", "ООО Тест", "01"],
            ],
        ),
        user=admin_user,
    )

    client.force_login(admin_user)
    assert client.get(reverse("data_sources:detail", kwargs={"pk": ds.pk})).status_code == 200
    assert b"val_a" in client.get(reverse("data_sources:detail", kwargs={"pk": ds.pk})).content

    res_map = client.post(
        reverse("mapping:create"),
        {
            "name": "Маппинг items/values",
            "template": tpl.pk,
            "data_source": ds.pk,
            "col_items": "items",
            "req_items": "on",
            "col_values": "values",
            "req_values": "on",
            "col_table_col": "col",
            "req_table_col": "on",
            "col_header_title": "hdr",
            "req_header_title": "on",
            "col_footer_code": "ftr",
            "req_footer_code": "on",
            "col_missing_note": "",
            "def_missing_note": "",
        },
    )
    assert res_map.status_code == 302


@pytest.mark.django_db
def test_invalid_excel_sheet_name_rejected_and_atomic_no_orphans(admin_user, settings, tmp_path):
    """Verifies nonexistent XLSX sheet raises error instead of fallback and leaves no orphan DB/files."""
    settings.MEDIA_ROOT = str(tmp_path / "media")

    xlsx_file = make_uploaded_xlsx(
        "multi.xlsx",
        sheets_data={
            "Employees": [["ФИО"], ["Иванов"]],
            "Contracts": [["Номер"], ["Д-10"]],
        },
    )

    # 1. Direct XlsxImportService check
    with pytest.raises(DataSourceValidationError) as exc_info:
        XlsxImportService.parse_file(io.BytesIO(xlsx_file.read()), sheet_name="NoSuchSheet")
    assert "Несуществ" in str(exc_info.value) or "не найден" in str(exc_info.value)
    assert "Employees" in str(exc_info.value)

    # Whitespace-only explicit sheet_name must also fail cleanly
    xlsx_file.seek(0)
    with pytest.raises(DataSourceValidationError):
        XlsxImportService.parse_file(io.BytesIO(xlsx_file.read()), sheet_name="   ")

    # 2. Failed import via DataSourceService must NOT leave orphan DataSource row or media file
    xlsx_file.seek(0)
    with pytest.raises(DataSourceValidationError):
        DataSourceService.create_data_source(
            name="Ошибка листа",
            uploaded_file=xlsx_file,
            user=admin_user,
            sheet_name="MissingSheet",
        )
    assert DataSource.objects.count() == 0
    assert list(Path(settings.MEDIA_ROOT).rglob("*.*")) == []

    # 3. Empty files & header-only files also leave zero orphan records/files
    with pytest.raises(DataSourceValidationError):
        DataSourceService.create_data_source(
            name="Пустой CSV",
            uploaded_file=SimpleUploadedFile("empty.csv", b""),
            user=admin_user,
        )
    with pytest.raises(DataSourceValidationError):
        DataSourceService.create_data_source(
            name="Только заголовки",
            uploaded_file=make_uploaded_csv("header_only.csv", rows=[["ФИО", "Оклад"]]),
            user=admin_user,
        )
    assert DataSource.objects.count() == 0
    assert list(Path(settings.MEDIA_ROOT).rglob("*.*")) == []


@pytest.mark.django_db
def test_zip_preserves_descriptive_unique_filenames_with_duplicate_rows(
    client, admin_user, settings, tmp_path
):
    """Verifies ZIP entries and single downloads preserve descriptive names without hash replacement."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc_type = DocumentType.objects.create(name="Справка")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("cert.docx", ["Работник: {{ full_name }}"]),
        name="Справка о доходах",
        user=admin_user,
    )
    # Duplicate row values must yield two distinct non-overwriting files inside ZIP
    ds = DataSourceService.create_data_source(
        name="Однофамильцы",
        uploaded_file=make_uploaded_csv(
            "dups.csv",
            rows=[
                ["ФИО"],
                ["Иванов Иван"],
                ["Иванов Иван"],
            ],
        ),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг однофамильцев",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=admin_user,
    )

    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(ds.records.order_by("row_number")),
        user=admin_user,
    )
    assert batch.successful_records == 2

    with zipfile.ZipFile(batch.output_file.path, "r") as zf:
        names = zf.namelist()
    assert names == [
        "Справка_о_доходах_rec1_Иванов_Иван.docx",
        "Справка_о_доходах_rec2_Иванов_Иван.docx",
    ]

    # Verify deduplicate_zip_arcname prevents collisions even for identical base names
    seen: set[str] = set()
    assert deduplicate_zip_arcname("doc.docx", seen) == "doc.docx"
    assert deduplicate_zip_arcname("doc.docx", seen) == "doc_2.docx"
    assert deduplicate_zip_arcname("doc.docx", seen) == "doc_3.docx"

    # Single document download preserves readable filename
    client.force_login(admin_user)
    first_doc = batch.documents.order_by("id").first()
    dl_res = client.get(reverse("generation:download_doc", kwargs={"pk": first_doc.pk}))
    assert dl_res.status_code == 200
    disposition = unquote(dl_res["Content-Disposition"])
    assert "Справка_о_доходах_rec1_Иванов_Иван.docx" in disposition


@pytest.mark.django_db
def test_partial_and_full_failure_statuses_success_rate_and_atomicity(
    client, admin_user, monkeypatch, settings, tmp_path
):
    """Verifies partial failures preserve valid docs, report accurate success_rate_percent, and handle ZIP failures safely."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    doc_type = DocumentType.objects.create(name="Договор")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("c.docx", ["Клиент: {{ client }}"]),
        name="Договор аренды",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="Клиенты",
        uploaded_file=make_uploaded_csv(
            "clients.csv",
            rows=[
                ["Клиент", "Отдел"],
                ["ООО Альфа", "ИТ"],
                ["", "Продажи"],  # Row has data in Отдел, missing required Клиент
                ["ООО Гамма", "Кадры"],
            ],
        ),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг аренды",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "client", "source_column": "Клиент", "required": True}],
        user=admin_user,
    )

    client.force_login(admin_user)
    res = client.post(
        reverse("generation:wizard"),
        {"mapping_id": mapping.pk, "select_all": "1"},
    )
    assert res.status_code == 302
    partial_msgs = list(get_messages(res.wsgi_request))
    assert any("warning" in m.tags for m in partial_msgs)
    batch = GenerationBatch.objects.order_by("-id").first()
    assert batch.status == BatchStatus.COMPLETED
    assert batch.total_records == 3
    assert batch.processed_records == 3
    assert batch.successful_records == 2
    assert batch.failed_records == 1
    assert batch.progress_percent == 100
    assert batch.success_rate_percent == 66
    assert "1 из 3" in batch.error_message

    docs = list(batch.documents.order_by("id"))
    assert [d.status for d in docs] == [
        GenerationDocumentStatus.SUCCESS,
        GenerationDocumentStatus.FAILED,
        GenerationDocumentStatus.SUCCESS,
    ]
    assert Path(docs[0].file.path).is_file()
    assert Path(docs[2].file.path).is_file()

    # Detail page displays accurate partial warning and 66% success rate (not 100%)
    detail_html = client.get(reverse("generation:detail", kwargs={"pk": batch.pk})).content.decode(
        "utf-8"
    )
    assert "Завершено с ошибками" in detail_html
    assert "66%" in detail_html

    # Total failure marks batch FAILED (0% success rate) and shows error flash (not success)
    bad_record = ds.records.order_by("row_number")[1]
    res_fail = client.post(
        reverse("generation:wizard"),
        {"mapping_id": mapping.pk, "record_ids": [str(bad_record.pk)]},
    )
    assert res_fail.status_code == 302
    fail_msgs = list(get_messages(res_fail.wsgi_request))
    assert any("error" in m.tags for m in fail_msgs)
    fail_batch = GenerationBatch.objects.order_by("-id").first()
    assert fail_batch.status == BatchStatus.FAILED
    assert fail_batch.successful_records == 0
    assert fail_batch.failed_records == 1
    assert fail_batch.success_rate_percent == 0
    assert not fail_batch.output_file

    # Unexpected failure during ZIP archiving does not leave batch stuck in PROCESSING or drop docs
    good_record = ds.records.order_by("row_number")[0]

    real_zip_file = zipfile.ZipFile

    def _broken_zip(*args, **kwargs):
        mode = kwargs.get("mode") if "mode" in kwargs else (args[1] if len(args) > 1 else "r")
        if "w" in str(mode):
            raise OSError("Simulated disk full while creating ZIP")
        return real_zip_file(*args, **kwargs)

    monkeypatch.setattr(zipfile, "ZipFile", _broken_zip)
    with pytest.raises(GenerationError):
        DocumentGenerationService.generate_batch(
            mapping_config=mapping,
            data_records=[good_record],
            user=admin_user,
        )
    stuck_check = GenerationBatch.objects.order_by("-id").first()
    assert stuck_check.status == BatchStatus.FAILED
    assert stuck_check.processed_records == 1
    assert stuck_check.successful_records == 1
    assert stuck_check.documents.filter(status=GenerationDocumentStatus.SUCCESS).count() == 1


@pytest.mark.django_db
def test_boundary_cases_single_row_and_large_dataset(admin_user, settings, tmp_path):
    """Verifies single-row, >1000-row batch import/generation, and empty DOCX boundary cases."""
    settings.MEDIA_ROOT = str(tmp_path / "media")

    # Empty DOCX rejected cleanly
    with pytest.raises(TemplateValidationError):
        TemplateInspectionService.inspect_file(
            SimpleUploadedFile("empty.docx", b""), filename="empty.docx"
        )

    # Single-row XLSX -> single generated DOCX in ZIP
    doc_type = DocumentType.objects.create(name="Граничный тест")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("boundary.docx", ["Имя: {{ name }}"]),
        name="Граничный шаблон",
        user=admin_user,
    )
    single_ds = DataSourceService.create_data_source(
        name="Одна строка",
        uploaded_file=make_uploaded_xlsx("one.xlsx", {"Лист1": [["Имя"], ["Елена"]]}),
        sheet_name="Лист1",
        user=admin_user,
    )
    assert single_ds.row_count == 1
    mc_single = MappingService.create_or_update_mapping_config(
        name="Один",
        template=tpl,
        data_source=single_ds,
        rules_data=[{"template_variable": "name", "source_column": "Имя", "required": True}],
        user=admin_user,
    )
    batch_single = DocumentGenerationService.generate_batch(
        mc_single, list(single_ds.records.all()), user=admin_user
    )
    assert batch_single.successful_records == 1
    with zipfile.ZipFile(batch_single.output_file.path, "r") as zf:
        assert zf.namelist() == ["Граничный_шаблон_rec1_Елена.docx"]

    # Large CSV import (> 1000 records, spanning multiple bulk_create chunks)
    large_rows = [["Имя"]] + [[f"Человек_{i}"] for i in range(1, 1051)]
    large_ds = DataSourceService.create_data_source(
        name="1050 строк",
        uploaded_file=make_uploaded_csv("large.csv", rows=large_rows),
        user=admin_user,
    )
    assert large_ds.row_count == 1050
    assert large_ds.records.count() == 1050
