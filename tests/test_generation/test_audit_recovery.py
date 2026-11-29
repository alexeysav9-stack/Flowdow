"""Targeted regression tests for AUD-003 (generation failure recovery & storage cleanup)."""

import logging
import os
import zipfile
from pathlib import Path

import pytest
from django.db import OperationalError

from apps.data_sources.services import DataSourceService
from apps.documents.models import DocumentType
from apps.generation.models import BatchStatus, GeneratedDocument, GenerationBatch
from apps.generation.services import DocumentGenerationService, GenerationError
from apps.mapping.services import MappingService
from apps.templates_manager.services import TemplateService
from tests.conftest import make_uploaded_csv, make_uploaded_docx


def _setup_generation_context(admin_user, rows: list[list[str]]):
    doc_type = DocumentType.objects.create(name="Акт восстановления")
    tpl = TemplateService.create_template_version(
        document_type=doc_type,
        file_obj=make_uploaded_docx("recovery.docx", ["Сотрудник: {{ full_name }}"]),
        name="Шаблон восстановления",
        user=admin_user,
    )
    ds = DataSourceService.create_data_source(
        name="Набор восстановления",
        uploaded_file=make_uploaded_csv("rec.csv", rows=rows),
        user=admin_user,
    )
    mc = MappingService.create_or_update_mapping_config(
        name="Маппинг восстановления",
        template=tpl,
        data_source=ds,
        rules_data=[{"template_variable": "full_name", "source_column": "ФИО", "required": True}],
        user=admin_user,
    )
    return ds, mc


def _list_output_files(media_root: Path) -> list[Path]:
    output_dir = media_root / "output"
    if not output_dir.exists():
        return []
    return [p for p in output_dir.rglob("*") if p.is_file()]


@pytest.mark.django_db
def test_aud003_bulk_create_failure_marks_failed_no_retry_and_cleans_uncommitted_files(
    admin_user, monkeypatch, caplog, settings, tmp_path: Path
):
    """AUD-003: bulk_create failure is never blindly retried, transitions batch to FAILED,

    preserves the original exception in logs, and deletes uncommitted DOCX files from Storage.
    """
    settings.MEDIA_ROOT = str(tmp_path / "media")
    ds, mc = _setup_generation_context(
        admin_user,
        rows=[["ФИО"], ["Иванов Иван"], ["Петров Пётр"]],
    )

    bulk_calls = 0

    def _failing_bulk_create(*args, **kwargs):
        nonlocal bulk_calls
        bulk_calls += 1
        raise OperationalError("Simulated PostgreSQL bulk_create outage")

    monkeypatch.setattr(GeneratedDocument.objects, "bulk_create", _failing_bulk_create)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(GenerationError):
            DocumentGenerationService.generate_batch(
                mapping_config=mc,
                data_records=list(ds.records.order_by("row_number")),
                user=admin_user,
            )

    assert bulk_calls == 1
    assert "Simulated PostgreSQL bulk_create outage" in caplog.text

    batch = GenerationBatch.objects.order_by("-id").first()
    assert batch is not None
    assert batch.status == BatchStatus.FAILED
    assert batch.documents.count() == 0
    assert batch.processed_records == 0
    assert batch.successful_records == 0
    assert not batch.output_file
    assert _list_output_files(Path(settings.MEDIA_ROOT)) == []


@pytest.mark.django_db
def test_aud003_partial_chunk_db_failure_cleans_only_uncommitted_chunk_files(
    admin_user, monkeypatch, settings, tmp_path: Path
):
    """AUD-003: When chunk 1 commits and chunk 2 fails on bulk_create, only chunk 2 files are deleted."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    ds, mc = _setup_generation_context(
        admin_user,
        rows=[["ФИО"], ["Строка 1"], ["Строка 2"], ["Строка 3"]],
    )

    monkeypatch.setattr(DocumentGenerationService, "GENERATED_DOCS_BULK_CHUNK_SIZE", 2)
    real_bulk_create = GeneratedDocument.objects.bulk_create
    call_idx = 0

    def _fail_second_chunk(objs, *args, **kwargs):
        nonlocal call_idx
        call_idx += 1
        if call_idx == 2:
            raise OperationalError("Simulated chunk 2 DB failure")
        return real_bulk_create(objs, *args, **kwargs)

    monkeypatch.setattr(GeneratedDocument.objects, "bulk_create", _fail_second_chunk)

    with pytest.raises(GenerationError):
        DocumentGenerationService.generate_batch(
            mapping_config=mc,
            data_records=list(ds.records.order_by("row_number")),
            user=admin_user,
        )

    assert call_idx == 2
    batch = GenerationBatch.objects.order_by("-id").first()
    assert batch is not None
    assert batch.status == BatchStatus.FAILED
    assert batch.documents.count() == 2
    assert batch.processed_records == 2
    assert batch.successful_records == 2

    # Exactly the 2 committed documents remain on disk; the 3rd uncommitted file was deleted.
    files_on_disk = _list_output_files(Path(settings.MEDIA_ROOT))
    assert len(files_on_disk) == 2
    committed_paths = {Path(doc.file.path) for doc in batch.documents.all()}
    assert set(files_on_disk) == committed_paths


@pytest.mark.django_db
def test_aud003_storage_save_failure_leaves_no_orphans_and_marks_failed(
    admin_user, monkeypatch, settings, tmp_path: Path
):
    """AUD-003: Storage write failures during document saving do not crash or leak files."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    ds, mc = _setup_generation_context(
        admin_user,
        rows=[["ФИО"], ["Иванов Иван"], ["Петров Пётр"]],
    )

    doc_storage = GeneratedDocument._meta.get_field("file").storage

    def _broken_save(*args, **kwargs):
        raise OSError("Simulated storage write outage")

    monkeypatch.setattr(doc_storage, "save", _broken_save)

    batch = DocumentGenerationService.generate_batch(
        mapping_config=mc,
        data_records=list(ds.records.order_by("row_number")),
        user=admin_user,
    )
    assert batch.status == BatchStatus.FAILED
    assert batch.successful_records == 0
    assert batch.failed_records == 2
    assert _list_output_files(Path(settings.MEDIA_ROOT)) == []


@pytest.mark.django_db
def test_aud003_zip_creation_and_batch_finalize_failures_clean_temp_and_leaked_zip(
    admin_user, monkeypatch, settings, tmp_path: Path
):
    """AUD-003: Temp ZIP and uploaded ZIP object are cleaned up when packaging or final save fails."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    ds, mc = _setup_generation_context(admin_user, rows=[["ФИО"], ["Алиса"]])

    # 1. Fail during ZIP file creation
    real_zip = zipfile.ZipFile

    def _broken_zip(*args, **kwargs):
        mode = kwargs.get("mode") if "mode" in kwargs else (args[1] if len(args) > 1 else "r")
        if "w" in str(mode):
            raise OSError("Simulated ZIP failure")
        return real_zip(*args, **kwargs)

    monkeypatch.setattr(zipfile, "ZipFile", _broken_zip)
    with pytest.raises(GenerationError):
        DocumentGenerationService.generate_batch(
            mapping_config=mc,
            data_records=list(ds.records.order_by("row_number")),
            user=admin_user,
        )
    monkeypatch.undo()

    batch_zip_fail = GenerationBatch.objects.order_by("-id").first()
    assert batch_zip_fail.status == BatchStatus.FAILED
    assert not batch_zip_fail.output_file

    # 2. Fail during final batch.save() AFTER batch.output_file.save() wrote ZIP to Storage
    real_batch_save = GenerationBatch.save
    fail_next_completed_save = True

    def _fail_completed_save(self, *args, **kwargs):
        nonlocal fail_next_completed_save
        if fail_next_completed_save and self.status == BatchStatus.COMPLETED:
            fail_next_completed_save = False
            raise OperationalError("Simulated DB commit failure after ZIP upload")
        return real_batch_save(self, *args, **kwargs)

    monkeypatch.setattr(GenerationBatch, "save", _fail_completed_save)
    with pytest.raises(GenerationError):
        DocumentGenerationService.generate_batch(
            mapping_config=mc,
            data_records=list(ds.records.order_by("row_number")),
            user=admin_user,
        )

    batch_commit_fail = GenerationBatch.objects.order_by("-id").first()
    assert batch_commit_fail.status == BatchStatus.FAILED
    assert not batch_commit_fail.output_file
    batches_dir = Path(settings.MEDIA_ROOT) / "output" / "batches"
    if batches_dir.exists():
        assert list(batches_dir.rglob("*.*")) == []


@pytest.mark.django_db
def test_aud003_worker_interruption_cleans_uncommitted_files_and_marks_failed(
    admin_user, monkeypatch, settings, tmp_path: Path
):
    """AUD-003: Synchronous worker interruption (KeyboardInterrupt) cleans uncommitted files and marks FAILED."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    ds, mc = _setup_generation_context(
        admin_user,
        rows=[["ФИО"], ["Первая"], ["Вторая"]],
    )

    real_generate_single = DocumentGenerationService.generate_single_document
    calls = 0

    def _interrupt_on_second(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise KeyboardInterrupt("Simulated SIGINT worker interruption")
        return real_generate_single(*args, **kwargs)

    monkeypatch.setattr(DocumentGenerationService, "generate_single_document", _interrupt_on_second)

    with pytest.raises(KeyboardInterrupt):
        DocumentGenerationService.generate_batch(
            mapping_config=mc,
            data_records=list(ds.records.order_by("row_number")),
            user=admin_user,
        )

    batch = GenerationBatch.objects.order_by("-id").first()
    assert batch is not None
    assert batch.status == BatchStatus.FAILED
    assert batch.documents.count() == 0
    assert _list_output_files(Path(settings.MEDIA_ROOT)) == []


@pytest.mark.django_db
def test_aud003_cleanup_failure_does_not_prevent_failed_transition_or_mask_root_error(
    admin_user, monkeypatch, caplog, settings, tmp_path: Path
):
    """AUD-003: Failure in Storage.delete or os.remove during recovery logs warnings without masking root error."""
    settings.MEDIA_ROOT = str(tmp_path / "media")
    ds, mc = _setup_generation_context(
        admin_user,
        rows=[["ФИО"], ["Иванов Иван"]],
    )

    doc_storage = GeneratedDocument._meta.get_field("file").storage

    def _broken_delete(name: str) -> None:
        raise OSError(f"Simulated delete outage for {name}")

    def _broken_bulk_create(*args, **kwargs):
        raise OperationalError("Root DB failure")

    def _broken_remove(path):
        raise OSError("Simulated tmp remove outage")

    monkeypatch.setattr(doc_storage, "delete", _broken_delete)
    monkeypatch.setattr(GeneratedDocument.objects, "bulk_create", _broken_bulk_create)
    monkeypatch.setattr(os, "remove", _broken_remove)

    with caplog.at_level(logging.WARNING):
        with pytest.raises(GenerationError):
            DocumentGenerationService.generate_batch(
                mapping_config=mc,
                data_records=list(ds.records.order_by("row_number")),
                user=admin_user,
            )

    assert "Root DB failure" in caplog.text
    assert "Failed to delete storage object" in caplog.text

    batch = GenerationBatch.objects.order_by("-id").first()
    assert batch is not None
    assert batch.status == BatchStatus.FAILED
