"""Regression tests for accepted background generation batches."""

import io
import json
import os
import subprocess
import sys
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Event

import pytest
from django.contrib.messages import get_messages
from django.db import connection
from django.test import Client
from django.urls import reverse
from docx import Document

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.async_services import BatchLaunchService
from apps.generation.models import BatchStatus, GenerationBatch, GenerationDocumentStatus
from apps.generation.services import GenerationValidationError
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingService
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx
from tests.test_generation.test_wizard_selection import create_mapping, post_selection

pytestmark = pytest.mark.django_db(transaction=True)

EXPECTED_TEXTS = ["Запись Испытуемый 001", "Запись Испытуемый 002"]


@pytest.fixture(autouse=True)
def _background_generation(settings, tmp_path):
    settings.FLOWDOW_GENERATION_EAGER = False
    settings.MEDIA_ROOT = str(tmp_path / "media")


@contextmanager
def _paused_worker(
    monkeypatch, *, failure: GenerationValidationError | None = None
) -> Iterator[Event]:
    entered = Event()
    release = Event()
    finished = Event()
    worker = BatchLaunchService._worker_run_batch

    def pause(batch_id: int) -> None:
        entered.set()
        if not release.wait(timeout=45):
            raise RuntimeError(f"Timed out waiting to release batch {batch_id}")
        if failure is not None:
            raise failure

    def run_worker(*args, **kwargs) -> None:
        try:
            worker(*args, **kwargs)
        finally:
            finished.set()

    with monkeypatch.context() as patch:
        patch.setattr(BatchLaunchService, "_before_worker_execute", staticmethod(pause))
        patch.setattr(BatchLaunchService, "_worker_run_batch", staticmethod(run_worker))
        try:
            yield entered
        finally:
            release.set()
            if entered.is_set():
                assert finished.wait(timeout=30), "The generation worker did not finish"


def _launch_selected(client: Client, mapping: MappingConfig, page) -> GenerationBatch:
    response = post_selection(
        client, page, action="launch", intent_token=page.context["intent_token"], follow=False
    )
    batch = GenerationBatch.objects.latest("pk")
    assert response.status_code == 302
    assert response.url == reverse("generation:detail", args=[batch.pk])
    assert batch.mapping_config_id == mapping.pk
    return batch


def _select_rows(client: Client, mapping: MappingConfig):
    record_ids = set(mapping.data_source.records.values_list("pk", flat=True))
    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    selected = post_selection(client, page, action="save", checked_rows=record_ids)
    assert selected.context["selected_ids"] == record_ids
    assert selected.context["preflight"].valid_count == 2
    return selected, record_ids


def _download(client: Client, route: str, pk: int) -> bytes:
    response = client.get(reverse(route, args=[pk]))
    try:
        assert response.status_code == 200
        return b"".join(response.streaming_content)
    finally:
        response.close()


def _downloaded_texts(client: Client, batch: GenerationBatch) -> list[str]:
    archive_bytes = _download(client, "generation:download_zip", batch.pk)
    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        names = archive.namelist()
        assert len(names) == 2
        archived_documents = [archive.read(name) for name in names]
    document_ids = batch.documents.values_list("pk", flat=True)
    downloaded_documents = [
        _download(client, "generation:download_doc", document_id) for document_id in document_ids
    ]
    assert sorted(archived_documents) == sorted(downloaded_documents)
    return sorted(
        Document(io.BytesIO(content)).paragraphs[0].text for content in archived_documents
    )


def _recover_in_another_process(batch_id: int, settings) -> dict:
    script = """
import json
import os
import sys

import django
from django.conf import settings

config = json.load(sys.stdin)
settings.DATABASES = {"default": config["database"]}
settings.MEDIA_ROOT = config["media_root"]
settings.FLOWDOW_GENERATION_EAGER = config["eager"]
django.setup()

from django.db import connections

from apps.generation.async_services import BatchLaunchService
from apps.generation.models import GenerationBatch

try:
    BatchLaunchService.recover_stale_batches_once()
    batch = GenerationBatch.objects.get(pk=config["batch_id"])
    print(json.dumps({
        "pid": os.getpid(),
        "status": batch.status,
        "error": batch.error_message,
        "documents": batch.documents.count(),
    }))
finally:
    connections.close_all()
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=settings.BASE_DIR,
        input=json.dumps(
            {
                "database": connection.settings_dict,
                "media_root": settings.MEDIA_ROOT,
                "eager": settings.FLOWDOW_GENERATION_EAGER,
                "batch_id": batch_id,
            },
            default=os.fspath,
        ),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.splitlines()[-1])


def test_queued_batch_renders_with_confirmed_mapping_rules(client, admin_user, monkeypatch):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, _ = _select_rows(client, mapping)

    with _paused_worker(monkeypatch) as entered:
        batch = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
        connection.close()
        MappingService.create_or_update_mapping_config(
            name=mapping.name,
            template=mapping.template,
            data_source=mapping.data_source,
            rules_data=[{"template_variable": "name", "source_column": "Группа", "required": True}],
            user=admin_user,
            config_id=mapping.pk,
        )

    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert _downloaded_texts(client, batch) == EXPECTED_TEXTS


def test_recovery_in_another_process_preserves_a_live_batch(
    client, admin_user, monkeypatch, settings
):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, _ = _select_rows(client, mapping)

    with _paused_worker(monkeypatch) as entered:
        batch = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"
        observation = _recover_in_another_process(batch.pk, settings)
        assert observation["pid"] != os.getpid()

    batch.refresh_from_db()
    assert observation["status"] in (BatchStatus.PENDING, BatchStatus.PROCESSING), observation
    assert batch.status == BatchStatus.COMPLETED
    assert GenerationBatch.objects.count() == 1
    assert _downloaded_texts(client, batch) == EXPECTED_TEXTS


def test_retry_restores_both_selected_rows_after_a_failure_before_first_result(
    client, admin_user, monkeypatch
):
    mapping = create_mapping(admin_user, row_count=2)
    client.force_login(admin_user)
    page, record_ids = _select_rows(client, mapping)
    failure = GenerationValidationError("Контрольная ошибка до первой записи результата")

    with _paused_worker(monkeypatch, failure=failure) as entered:
        batch = _launch_selected(client, mapping, page)
        assert entered.wait(timeout=10), "The generation worker did not reach the pause"

    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert batch.error_message == str(failure)
    assert batch.total_records == 2
    assert not batch.documents.exists()

    new_session = Client()
    new_session.force_login(admin_user)
    restored = new_session.post(
        reverse("generation:restore", args=[batch.pk]), {"mode": "all"}, follow=True
    )
    assert restored.status_code == 200
    assert restored.resolver_match.view_name == "generation:wizard", [
        str(message) for message in get_messages(restored.wsgi_request)
    ]
    assert restored.context["selected_ids"] == record_ids
    assert restored.context["selected_count"] == 2


def test_background_worker_uses_launch_session_language(client, admin_user):
    """Background worker error messages follow the launch session language (EN vs RU)."""
    doc_type = DocumentType.objects.create(name="Worker Lang Cert")
    template = TemplateService.create_template_version(
        doc_type,
        make_uploaded_docx("lang_cert.docx", ["{{ full_name }} — {{ salary }}"]),
        user=admin_user,
    )
    source = DataSourceService.create_data_source(
        name="Worker Lang CSV",
        uploaded_file=make_uploaded_csv(
            "lang.csv",
            rows=[
                ["ФИО", "Оклад"],
                ["Иванов", "100000"],
                ["Петрова", ""],
            ],
        ),
        user=admin_user,
    )
    mapping = MappingService.create_or_update_mapping_config(
        name="Worker Lang Mapping",
        template=template,
        data_source=source,
        rules_data=[
            {"template_variable": "full_name", "source_column": "ФИО", "required": True},
            {"template_variable": "salary", "source_column": "Оклад", "required": True},
        ],
        user=admin_user,
    )

    client.force_login(admin_user)
    client.cookies["django_language"] = "en"

    page = client.get(reverse("generation:wizard"), {"mapping_id": mapping.pk})
    record_ids = set(source.records.values_list("pk", flat=True))
    selected = post_selection(client, page, action="save", checked_rows=record_ids)
    assert selected.context["preflight"].invalid_count == 1

    response = post_selection(
        client,
        selected,
        action="launch",
        confirm_partial="1",
        intent_token=selected.context["intent_token"],
        follow=False,
    )
    assert response.status_code == 302
    batch = GenerationBatch.objects.latest("pk")
    BatchLaunchService.wait_for_batch(batch.pk, timeout=15.0)
    batch.refresh_from_db()

    assert batch.config_snapshot["language"] == "en"
    assert batch.status == BatchStatus.COMPLETED
    assert batch.failed_records == 1
    assert "Some documents failed to generate: 1 of 2." in batch.error_message
    failed_doc = batch.documents.get(status=GenerationDocumentStatus.FAILED)
    assert "Row 2: required field 'salary' (column 'Оклад') is empty." in failed_doc.error_message
