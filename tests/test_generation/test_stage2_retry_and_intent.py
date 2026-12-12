"""Stage 2 regression and acceptance tests for UX-05 retry and UX-06 launch protection."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import textwrap
import threading
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings as django_settings
from django.db import connection
from django.urls import reverse
from django.utils import timezone
from docx import Document

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.async_services import BatchLaunchService
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.services import DocumentGenerationService
from apps.mapping.services import MappingService
from apps.templates_manager.models import TemplateStatus
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx


def _create_four_of_five_fixture(user):
    doc_type = DocumentType.objects.create(name="Справка Этап 2")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx(
            "stage2_salary.docx",
            ["Сотрудник {{ full_name }} · Оклад {{ salary }} · Дата {{ current_date }}"],
        ),
        name="Справка Этап 2",
        user=user,
    )
    rows = [
        ["ФИО", "Оклад"],
        ["Иванов Иван", "100000"],
        ["Петрова Мария", "120000"],
        ["Сидоров Алексей", "150000"],
        ["Козлова Анна", ""],
        ["Смирнов Дмитрий", "110000"],
    ]
    source = DataSourceService.create_data_source(
        name="Сотрудники 5 (Этап 2)",
        uploaded_file=make_uploaded_csv("stage2_five.csv", rows),
        user=user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Схема Этап 2",
        template=template,
        data_source=source,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "salary", "source_column": "Оклад", "required": True},
            {"template_variable": "current_date", "source_column": "", "required": False},
        ],
        user=user,
    )
    return template, source, mapping


@pytest.mark.django_db
def test_ux05_detail_filter_errors_before_pagination_and_empty_error_state(
    client, standard_user, settings
):
    """Filter 'Только ошибки' applies before pagination and preserves across pages."""
    settings.FLOWDOW_BATCH_DOCUMENTS_PAGE_SIZE = 5
    doc_type = DocumentType.objects.create(name="Массовая справка")
    tpl = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("mass.docx", ["{{ full_name }} {{ salary }}"]),
        name="Массовый шаблон",
        user=standard_user,
    )
    rows = [["ФИО", "Оклад"]] + [
        [f"Участник {i:02}", "" if i in (27, 29) else "1000"] for i in range(1, 31)
    ]
    ds = DataSourceService.create_data_source(
        name="Список 30",
        uploaded_file=make_uploaded_csv("mass30.csv", rows),
        user=standard_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Маппинг 30",
        template=tpl,
        data_source=ds,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "salary", "source_column": "Оклад", "required": True},
        ],
        user=standard_user,
    )
    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(ds.records.order_by("row_number")),
        user=standard_user,
    )
    assert batch.failed_records == 2

    client.force_login(standard_user)
    detail_url = reverse("generation:detail", args=[batch.pk])

    # Unfiltered page 1 has only rows 1..5 (does not show row 27 or 29)
    res_all = client.get(detail_url)
    assert res_all.status_code == 200
    assert res_all.context["page_obj"].paginator.count == 30
    assert "Участник 01" in res_all.content.decode("utf-8")

    # Filter before pagination puts both late errors directly on page 1
    res_errors = client.get(detail_url, {"doc_status": "failed"})
    assert res_errors.status_code == 200
    html_errors = res_errors.content.decode("utf-8")
    assert res_errors.context["page_obj"].paginator.count == 2
    assert res_errors.context["errors_only"] is True
    assert "Row #27" in html_errors
    assert "Row #29" in html_errors
    assert "Участник 01" not in html_errors

    # Page 2 with ?page_size=1&doc_status=failed preserves filter
    res_page2 = client.get(detail_url, {"doc_status": "failed", "page_size": "1", "page": "2"})
    assert res_page2.status_code == 200
    assert [d.data_record.row_number for d in res_page2.context["documents"]] == [29]
    assert "doc_status=failed" in res_page2.context["page_obj"].query_suffix

    # Clean zero-error batch hides/blocks error retry cleanly
    clean_batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(ds.records.order_by("row_number")[:3]),
        user=standard_user,
    )
    res_clean_filtered = client.get(
        reverse("generation:detail", args=[clean_batch.pk]), {"doc_status": "failed"}
    )
    assert "В данном пакете нет строк с ошибками." in res_clean_filtered.content.decode("utf-8")

    res_empty_restore = client.post(
        reverse("generation:restore", args=[clean_batch.pk]),
        {"mode": "failed"},
        follow=True,
    )
    assert "нет строк с ошибками" in res_empty_restore.content.decode("utf-8")


@pytest.mark.django_db
def test_ux05_repeat_four_of_five_fixes_rule_and_retries_only_error_row(client, standard_user):
    """Canonical 4-of-5 repeat flow: fix rule, restore failed row 4, keep original 4-DOCX ZIP."""
    tpl, source, mapping = _create_four_of_five_fixture(standard_user)
    batch1 = DocumentGenerationService.generate_batch(
        mapping_config=mapping,
        data_records=list(source.records.order_by("row_number")),
        user=standard_user,
    )
    assert batch1.successful_records == 4
    assert batch1.failed_records == 1

    # Fix missing salary via default_value rule on existing schema
    MappingService.create_or_update_mapping_config(
        name=mapping.name,
        template=tpl,
        data_source=source,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {
                "template_variable": "salary",
                "source_column": "Оклад",
                "default_value": "85000",
                "required": True,
            },
            {"template_variable": "current_date", "source_column": "", "required": False},
        ],
        user=standard_user,
        config_id=mapping.pk,
    )

    client.force_login(standard_user)

    # Restore failed rows only -> exactly row 4 preselected with rules-changed warning & green preflight
    restore_res = client.post(
        reverse("generation:restore", args=[batch1.pk]),
        {"mode": "failed"},
        follow=True,
    )
    assert restore_res.status_code == 200
    assert restore_res.context["selected_count"] == 1
    row4 = source.records.get(row_number=4)
    assert restore_res.context["selected_ids"] == {row4.pk}
    assert restore_res.context["preflight"].valid_count == 1
    assert restore_res.context["preflight"].invalid_count == 0
    assert "изменились после запуска" in restore_res.content.decode("utf-8")

    # Launch retry batch -> 1 valid DOCX in new ZIP; batch1 ZIP remains 4 DOCX
    launch_res = client.post(
        reverse("generation:wizard"),
        {
            "mapping_id": mapping.pk,
            "draft": restore_res.context["draft_id"],
            "page_token": restore_res.context["page_token"],
            "intent_token": restore_res.context["intent_token"],
            "record_ids": [str(row4.pk)],
            "action": "launch",
        },
        follow=False,
    )
    assert launch_res.status_code == 302
    batch2 = GenerationBatch.objects.exclude(pk=batch1.pk).get()
    assert batch2.total_records == 1
    assert batch2.successful_records == 1
    assert batch2.failed_records == 0

    with zipfile.ZipFile(batch2.output_file.path, "r") as zf2:
        names2 = zf2.namelist()
        assert len(names2) == 1
        doc2 = Document(io.BytesIO(zf2.read(names2[0])))
        text2 = "\n".join(p.text for p in doc2.paragraphs)
        assert "Козлова Анна" in text2
        assert "85000" in text2

    with zipfile.ZipFile(batch1.output_file.path, "r") as zf1:
        assert len(zf1.namelist()) == 4

    # Restore all rows -> selects all 5 records
    restore_all_res = client.post(
        reverse("generation:restore", args=[batch1.pk]),
        {"mode": "all"},
        follow=True,
    )
    assert restore_all_res.context["selected_count"] == 5
    assert len(restore_all_res.context["selected_ids"]) == 5


@pytest.mark.django_db
def test_ux05_restore_guards_reimport_collision_deleted_rows_deleted_mapping_and_rbac(
    client, standard_user, other_operator_user, viewer_user
):
    """Strict FK restoration ignores same-named re-imports, handles deleted rows/schema, checks RBAC."""
    tpl, source_a, mapping_a = _create_four_of_five_fixture(standard_user)
    batch = DocumentGenerationService.generate_batch(
        mapping_config=mapping_a,
        data_records=list(source_a.records.order_by("row_number")),
        user=standard_user,
    )

    # Re-import table with exact same name and identical row_numbers (must NOT match batch docs)
    source_b = DataSourceService.create_data_source(
        name=source_a.name,
        uploaded_file=make_uploaded_csv(
            "reimport.csv",
            [["ФИО", "Оклад"], ["Чужой 1", "999"], ["Чужой 2", "999"]],
        ),
        user=standard_user,
    )
    source_b_ids = set(source_b.records.values_list("pk", flat=True))

    # Another operator and viewer get 403 on restore and status endpoints
    client.force_login(other_operator_user)
    assert (
        client.post(reverse("generation:restore", args=[batch.pk]), {"mode": "all"}).status_code
        == 403
    )
    assert client.get(reverse("generation:status", args=[batch.pk])).status_code == 403

    client.force_login(viewer_user)
    assert (
        client.post(reverse("generation:restore", args=[batch.pk]), {"mode": "all"}).status_code
        == 403
    )

    # Delete row 2 in source_a (sets data_record=None on doc 2) -> surviving 4 restored with warning
    client.force_login(standard_user)
    source_a.records.filter(row_number=2).delete()
    partial_restore = client.post(
        reverse("generation:restore", args=[batch.pk]),
        {"mode": "all"},
        follow=True,
    )
    assert partial_restore.context["selected_count"] == 4
    assert partial_restore.context["selected_ids"].isdisjoint(source_b_ids)
    assert "восстановлено 4 из 5" in partial_restore.content.decode("utf-8")

    # Delete mapping_config -> NO silent substitution; explicit compatible chooser / create hint shown
    alt_mapping_a = MappingService.create_or_update_mapping_config(
        name="Запасная схема на таблице A",
        template=tpl,
        data_source=source_a,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "salary", "source_column": "Оклад", "required": True},
        ],
        user=standard_user,
    )
    mapping_a.delete()
    batch.refresh_from_db()

    choice_res = client.post(
        reverse("generation:restore", args=[batch.pk]),
        {"mode": "all"},
        follow=True,
    )
    choice_html = choice_res.content.decode("utf-8")
    assert choice_res.status_code == 200
    assert "Исходная схема этого пакета была удалена" in choice_html
    assert alt_mapping_a.name in choice_html

    # Reject mapping pointing to source_b (re-imported table)
    mapping_b = MappingService.create_or_update_mapping_config(
        name="Схема чужой таблицы B",
        template=tpl,
        data_source=source_b,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=standard_user,
    )
    wrong_map_res = client.post(
        reverse("generation:restore", args=[batch.pk]),
        {"mode": "all", "target_mapping_id": mapping_b.pk},
        follow=True,
    )
    assert "Подмена таблицы запрещена" in wrong_map_res.content.decode("utf-8")

    # Explicitly choosing compatible alt_mapping_a restores the 4 surviving records
    explicit_res = client.post(
        reverse("generation:restore", args=[batch.pk]),
        {"mode": "all", "target_mapping_id": alt_mapping_a.pk},
        follow=True,
    )
    assert explicit_res.context["selected_mapping"].pk == alt_mapping_a.pk
    assert explicit_res.context["selected_count"] == 4

    # Activate v2 and create batch on v2 vs mapping updated to v2 -> template drift notice appears
    tpl_v2 = TemplateService.create_template_version(
        tpl.document_type,
        make_uploaded_docx("stage2_v2.docx", ["{{ full_name }} {{ salary }}"]),
        name="Справка Этап 2",
        status=TemplateStatus.ACTIVE,
        user=standard_user,
    )
    batch2 = (
        DocumentGenerationService.generate_batch(
            mapping_config=alt_mapping_a,
            data_records=list(source_a.records.order_by("row_number")[:2]),
            user=standard_user,
        )
        if tpl_v2 is None
        else None
    )
    assert batch2 is None
    # Simulate batch referencing old v1 while mapping was migrated/edited to v2
    alt_mapping_a.template = tpl_v2
    alt_mapping_a.save(update_fields=["template"])
    batch_on_v1 = DocumentGenerationService.create_batch(
        template=tpl,
        data_source=source_a,
        mapping_config=alt_mapping_a,
        user=standard_user,
        total_records=1,
    )
    first_rec = source_a.records.order_by("row_number").first()
    DocumentGenerationService.generate_single_document(
        template=tpl,
        mapping_config=alt_mapping_a,
        data_record=first_rec,
        batch=batch_on_v1,
    )
    batch_on_v1.status = BatchStatus.COMPLETED
    batch_on_v1.successful_records = 1
    batch_on_v1.save(update_fields=["status", "successful_records"])

    drift_res = client.post(
        reverse("generation:restore", args=[batch_on_v1.pk]),
        {"mode": "all"},
        follow=True,
    )
    assert "отличается от шаблона исходного пакета" in drift_res.content.decode("utf-8")


@pytest.mark.django_db(transaction=True)
def test_ux06_async_worker_polling_replay_and_changed_payload(
    client, standard_user, settings, monkeypatch, tmp_path
):
    """UX-06: Slowed async batch shows live progress, deduplicates replays, and rejects altered choice."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.FLOWDOW_GENERATION_EAGER = False

    tpl, source, mapping = _create_four_of_five_fixture(standard_user)
    valid_records = list(source.records.exclude(row_number=4).order_by("row_number"))
    record_ids = [r.pk for r in valid_records]

    entered = threading.Event()
    release = threading.Event()

    def _slow_hook(_batch_id: int) -> None:
        entered.set()
        release.wait(timeout=10)

    monkeypatch.setattr(BatchLaunchService, "_before_worker_execute", staticmethod(_slow_hook))

    client.force_login(standard_user)
    wizard_get = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    intent_token = wizard_get.context["intent_token"]
    draft_id = wizard_get.context["draft_id"]
    page_token = wizard_get.context["page_token"]

    batch_id: int | None = None
    try:
        # 1. Submit launch via HTTP -> returns 302 immediately while worker is paused in PROCESSING
        launch_post = client.post(
            reverse("generation:wizard"),
            {
                "mapping_id": mapping.pk,
                "draft": draft_id,
                "page_token": page_token,
                "intent_token": intent_token,
                "record_ids": [str(pk) for pk in record_ids],
                "action": "launch",
            },
            follow=False,
        )
        assert launch_post.status_code == 302
        batch = GenerationBatch.objects.get()
        batch_id = batch.pk
        assert launch_post.url == reverse("generation:detail", args=[batch_id])
        assert entered.wait(timeout=5)

        # 2. Detail page & JSON status endpoint report PROCESSING with progress panel
        status_res = client.get(reverse("generation:status", args=[batch_id]))
        assert status_res.status_code == 200
        status_data = status_res.json()
        assert status_data["status"] == BatchStatus.PROCESSING
        assert status_data["is_terminal"] is False

        processing_html = client.get(reverse("generation:detail", args=[batch_id])).content.decode(
            "utf-8"
        )
        assert "Формируем документы" in processing_html
        assert "batchProgressPanel" in processing_html

        # 3. Reload / replay / lost-response retry with exact same intent_token returns SAME batch
        dup_post = client.post(
            reverse("generation:wizard"),
            {
                "mapping_id": mapping.pk,
                "draft": draft_id,
                "page_token": page_token,
                "intent_token": intent_token,
                "record_ids": [str(pk) for pk in record_ids],
                "action": "launch",
            },
            follow=False,
        )
        assert dup_post.status_code == 302
        assert dup_post.url == reverse("generation:detail", args=[batch_id])
        assert GenerationBatch.objects.count() == 1

        # 4. Reusing same intent_token with modified composition rejects cleanly
        tampered_post = client.post(
            reverse("generation:wizard"),
            {
                "mapping_id": mapping.pk,
                "draft": draft_id,
                "page_token": page_token,
                "intent_token": intent_token,
                "record_ids": [str(record_ids[0])],
                "action": "launch",
            },
            follow=True,
        )
        assert GenerationBatch.objects.count() == 1
        assert "Состав или условия запуска изменились" in tampered_post.content.decode("utf-8")

        # 5. Unblock worker -> finishes cleanly & polling transitions to COMPLETED + 4 DOCX ZIP
        release.set()
        BatchLaunchService.wait_for_batch(batch_id, timeout=15)

        final_status = client.get(reverse("generation:status", args=[batch_id])).json()
        assert final_status["status"] == BatchStatus.COMPLETED
        assert final_status["is_terminal"] is True
        assert final_status["successful_records"] == 4
        assert final_status["outcome"]["zip_document_count"] == 4
    finally:
        release.set()
        if batch_id is not None:
            BatchLaunchService.wait_for_batch(batch_id, timeout=15)


def test_ux06_parallel_intent_race_sqlite_wal(tmp_path: Path):
    """UX-06 (SQLite WAL): Parallel HTTP/service launches with one intent_id create 1 batch & 1 ZIP."""
    data_dir = tmp_path / "wal_race"
    env = {
        key: val
        for key, val in os.environ.items()
        if not key.startswith(("DB_", "FLOWDOW_", "MEDIA_", "STATIC_"))
    }
    env.update(
        {
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "FLOWDOW_RUNTIME_PROFILE": "lan",
            "FLOWDOW_DATA_DIR": str(data_dir),
            "FLOWDOW_GENERATION_EAGER": "False",
            "SQLITE_TRANSACTION_MODE": "IMMEDIATE",
            "SQLITE_TIMEOUT": "15",
            "ALLOWED_HOSTS": "127.0.0.1,localhost",
        }
    )
    repo_root = Path(django_settings.BASE_DIR)
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"],
        cwd=repo_root,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )

    script = textwrap.dedent(
        """
        import json, threading
        from concurrent.futures import ThreadPoolExecutor
        import django
        django.setup()
        from django.test.utils import setup_test_environment
        setup_test_environment()
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.db import connections
        from django.test import Client
        from django.urls import reverse
        from docx import Document
        import io
        from apps.core.setup import SetupService
        from apps.data_sources.services import DataSourceService
        from apps.documents.services import DocumentTypeService
        from apps.generation.async_services import BatchLaunchService
        from apps.generation.models import GenerationBatch
        from apps.mapping.services import MappingService
        from apps.templates_manager.services import TemplateService

        buf = io.BytesIO()
        doc = Document()
        doc.add_paragraph("Hi {{ full_name }}")
        doc.save(buf)

        admin, _ = SetupService.complete_initial_setup(
            organization_name="Race Org",
            username="race_admin",
            password="StrongRacePassword!2026",
        )
        dt = DocumentTypeService.create_document_type(name="Race Doc", user=admin)
        tpl = TemplateService.create_template_version(
            dt,
            SimpleUploadedFile("r.docx", buf.getvalue()),
            user=admin,
        )
        ds = DataSourceService.create_data_source(
            "Race DS",
            SimpleUploadedFile("r.csv", "ФИО\\nИван\\nМария\\n".encode("utf-8")),
            user=admin,
        )
        mapping = MappingService.create_or_update_mapping_config(
            "Race Map",
            tpl,
            ds,
            [{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
            user=admin,
        )
        client = Client(HTTP_HOST="127.0.0.1")
        client.force_login(admin)
        wiz = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
        session_key = client.session.session_key
        rec_ids = [str(pk) for pk in ds.records.order_by("row_number").values_list("pk", flat=True)]
        payload = {
            "mapping_id": mapping.pk,
            "draft": wiz.context["draft_id"],
            "page_token": wiz.context["page_token"],
            "intent_token": wiz.context["intent_token"],
            "record_ids": rec_ids,
            "action": "launch",
        }
        barrier = threading.Barrier(4)

        def _post_worker():
            c = Client(HTTP_HOST="127.0.0.1")
            c.cookies["sessionid"] = session_key
            try:
                barrier.wait(timeout=10)
                resp = c.post(reverse("generation:wizard"), payload, follow=False)
                return resp.status_code, resp.get("Location", "")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = [f.result(timeout=15) for f in [pool.submit(_post_worker) for _ in range(4)]]

        batch = GenerationBatch.objects.get()
        BatchLaunchService.wait_for_batch(batch.pk, timeout=15)
        batch.refresh_from_db()
        print(json.dumps({
            "results": results,
            "batch_count": GenerationBatch.objects.count(),
            "status": batch.status,
            "success": batch.successful_records,
            "has_zip": bool(batch.output_file),
        }))
        """
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    summary = json.loads(proc.stdout.strip().splitlines()[-1])
    assert summary["batch_count"] == 1
    assert summary["status"] == BatchStatus.COMPLETED
    assert summary["success"] == 2
    assert summary["has_zip"] is True
    assert all(code == 302 and "/generation/" in loc for code, loc in summary["results"])


@pytest.mark.django_db(transaction=True)
def test_ux06_parallel_intent_race_postgresql(standard_user, settings, tmp_path):
    """UX-06 (PostgreSQL): Concurrent claims with identical intent_id produce 1 GenerationBatch."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL concurrency test requires PostgreSQL backend")

    from concurrent.futures import ThreadPoolExecutor

    from django.db import connections

    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.FLOWDOW_GENERATION_EAGER = False
    _tpl, source, mapping = _create_four_of_five_fixture(standard_user)
    valid_records = list(source.records.exclude(row_number=4).order_by("row_number"))
    token = BatchLaunchService.issue_intent_token(user_id=standard_user.pk, mapping_id=mapping.pk)
    intent_id = BatchLaunchService.parse_intent_token(
        token, user_id=standard_user.pk, mapping_id=mapping.pk
    )
    req_fp = BatchLaunchService.build_request_fingerprint(
        user_id=standard_user.pk,
        mapping_id=mapping.pk,
        checked_ids=[r.pk for r in valid_records],
    )
    barrier = threading.Barrier(4)

    def _claim():
        try:
            barrier.wait(timeout=10)
            res = BatchLaunchService.launch_with_intent(
                mapping_config=mapping,
                data_records=valid_records,
                user=standard_user,
                intent_id=intent_id,
                request_fingerprint=req_fp,
            )
            return res.batch.pk, res.created
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = [f.result(timeout=15) for f in [pool.submit(_claim) for _ in range(4)]]

    batch_ids = {pk for pk, _created in outcomes}
    assert len(batch_ids) == 1
    batch_id = next(iter(batch_ids))
    BatchLaunchService.wait_for_batch(batch_id, timeout=15)
    assert sum(1 for _pk, created in outcomes if created) == 1
    assert GenerationBatch.objects.count() == 1
    assert GenerationBatch.objects.get(pk=batch_id).successful_records == 4


@pytest.mark.django_db(transaction=True)
def test_ux06_parallel_http_post_race_and_replay_postgresql(
    client, standard_user, settings, tmp_path
):
    """UX-06 (PostgreSQL HTTP): Concurrent wizard POSTs, replay, tamper, and new launch."""
    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL HTTP concurrency test requires PostgreSQL backend")

    from concurrent.futures import ThreadPoolExecutor

    from django.db import connections
    from django.test import Client

    settings.MEDIA_ROOT = str(tmp_path / "media")
    settings.FLOWDOW_GENERATION_EAGER = False
    _tpl, source, mapping = _create_four_of_five_fixture(standard_user)
    valid_records = list(source.records.exclude(row_number=4).order_by("row_number"))
    record_ids = [str(r.pk) for r in valid_records]

    client.force_login(standard_user)
    wiz = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    session_key = client.session.session_key
    payload = {
        "mapping_id": mapping.pk,
        "draft": wiz.context["draft_id"],
        "page_token": wiz.context["page_token"],
        "intent_token": wiz.context["intent_token"],
        "record_ids": record_ids,
        "action": "launch",
    }
    barrier = threading.Barrier(2)

    def _http_post():
        worker_client = Client(HTTP_HOST="127.0.0.1")
        worker_client.cookies["sessionid"] = session_key
        try:
            barrier.wait(timeout=10)
            resp = worker_client.post(reverse("generation:wizard"), payload, follow=False)
            return resp.status_code, resp.get("Location", "")
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [f.result(timeout=15) for f in [pool.submit(_http_post) for _ in range(2)]]

    assert all(code == 302 for code, _loc in results), results
    assert len({loc for _code, loc in results}) == 1, results
    assert GenerationBatch.objects.count() == 1
    first_batch = GenerationBatch.objects.get()
    assert results[0][1] == reverse("generation:detail", args=[first_batch.pk])

    BatchLaunchService.wait_for_batch(first_batch.pk, timeout=15)
    first_batch.refresh_from_db()
    assert first_batch.status == BatchStatus.COMPLETED
    assert first_batch.successful_records == 4
    with zipfile.ZipFile(first_batch.output_file.path, "r") as zf1:
        assert len(zf1.namelist()) == 4

    # Lost response replay even after winning request cleaned up the draft
    replay = client.post(reverse("generation:wizard"), payload, follow=False)
    assert replay.status_code == 302
    assert replay.get("Location", "") == reverse("generation:detail", args=[first_batch.pk])
    assert GenerationBatch.objects.count() == 1

    # Altered composition with the same intent_token is rejected cleanly
    tampered = client.post(
        reverse("generation:wizard"),
        {**payload, "record_ids": [record_ids[0]]},
        follow=True,
    )
    assert GenerationBatch.objects.count() == 1
    assert "Состав или условия запуска изменились" in tampered.content.decode("utf-8")

    # Intentional new launch creates a second batch and second ZIP
    wiz2 = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    second_resp = client.post(
        reverse("generation:wizard"),
        {
            "mapping_id": mapping.pk,
            "draft": wiz2.context["draft_id"],
            "page_token": wiz2.context["page_token"],
            "intent_token": wiz2.context["intent_token"],
            "record_ids": record_ids,
            "action": "launch",
        },
        follow=False,
    )
    assert second_resp.status_code == 302
    assert GenerationBatch.objects.count() == 2
    second_batch = GenerationBatch.objects.exclude(pk=first_batch.pk).get()
    BatchLaunchService.wait_for_batch(second_batch.pk, timeout=15)
    second_batch.refresh_from_db()
    assert second_batch.status == BatchStatus.COMPLETED
    assert second_batch.successful_records == 4
    with zipfile.ZipFile(second_batch.output_file.path, "r") as zf2:
        assert len(zf2.namelist()) == 4


@pytest.mark.django_db
def test_ux06_stale_processing_recovery_marks_only_pre_boot_batches(admin_user):
    """Stranded PROCESSING batches from prior boot become FAILED; fresh batches stay PROCESSING."""
    tpl, source, mapping = _create_four_of_five_fixture(admin_user)
    old_batch = GenerationBatch.objects.create(
        template=tpl,
        data_source=source,
        mapping_config=mapping,
        initiated_by=admin_user,
        status=BatchStatus.PROCESSING,
        total_records=5,
        processed_records=2,
    )
    GenerationBatch.objects.filter(pk=old_batch.pk).update(
        updated_at=timezone.now() - timedelta(minutes=10)
    )
    fresh_batch = GenerationBatch.objects.create(
        template=tpl,
        data_source=source,
        mapping_config=mapping,
        initiated_by=admin_user,
        status=BatchStatus.PROCESSING,
        total_records=5,
        processed_records=1,
    )

    recovered = BatchLaunchService.recover_stale_batches(
        before_time=timezone.now() - timedelta(minutes=5)
    )
    assert recovered == 1
    old_batch.refresh_from_db()
    fresh_batch.refresh_from_db()
    assert old_batch.status == BatchStatus.FAILED
    assert "перезапуском приложения" in old_batch.error_message
    assert fresh_batch.status == BatchStatus.PROCESSING
