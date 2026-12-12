"""Fence late writes, including Storage writes outside the database transaction."""

import logging
from datetime import timedelta
from pathlib import Path
from threading import Barrier, Event
from time import monotonic
from uuid import uuid4

import pytest
from django.core.files.storage import FileSystemStorage
from django.db import OperationalError, transaction
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.generation import async_services
from apps.generation.async_services import BatchLaunchService
from apps.generation.lease_services import Lease, LostLease, renew
from apps.generation.models import BatchStatus, GeneratedDocument, GenerationBatch
from apps.generation.services import DocumentGenerationService
from tests.test_generation.test_wizard_selection import create_mapping

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def launch(settings, tmp_path, admin_user):
    settings.FLOWDOW_GENERATION_EAGER = False
    settings.MEDIA_ROOT = str(tmp_path)
    mapping = create_mapping(admin_user, row_count=2)
    tasks = []

    def start():
        batch = BatchLaunchService.launch_with_intent(
            mapping_config=mapping, data_records=mapping.data_source.records.all(), user=admin_user
        ).batch
        tasks.append(batch)
        return batch

    yield start
    for batch in tasks:
        BatchLaunchService.wait_for_batch(batch.pk)


def test_submission_only_after_commit_and_failure_keeps_manifest(launch, monkeypatch):
    attempted = Event()

    def refuse(*args, **kwargs):
        attempted.set()
        raise RuntimeError("executor unavailable")

    monkeypatch.setattr(async_services._EXECUTOR, "submit", refuse)
    with transaction.atomic():
        batch = launch()
        assert batch.records.count() == 2
        assert not attempted.is_set()
        transaction.set_rollback(True)
    assert not attempted.is_set()
    assert not GenerationBatch.objects.exists()
    batch = launch()
    batch.refresh_from_db()
    assert attempted.is_set()
    assert batch.status == BatchStatus.FAILED
    assert batch.error_message and batch.finished_at
    assert batch.records.count() == 2


def test_heartbeat_covers_saturated_queue_slow_render_and_zip(launch, settings, monkeypatch):
    settings.FLOWDOW_GENERATION_LEASE_SECONDS = 1.5
    settings.FLOWDOW_GENERATION_HEARTBEAT_SECONDS = 0.1
    render = DocumentGenerationService.generate_single_document
    storage = GenerationBatch._meta.get_field("output_file").storage
    save = storage.save
    blocked = Barrier(3)
    release = Event()
    packing = Event()
    finish = Event()

    def slow_render(*args, **kwargs):
        if not release.is_set():
            blocked.wait(timeout=10)
            assert release.wait(timeout=15)
        return render(*args, **kwargs)

    def slow_save(name, content, **kwargs):
        if name.endswith(".zip"):
            packing.set()
            assert finish.wait(timeout=15)
        return save(name, content, **kwargs)

    def wait_for_renewal(batches):
        for batch in batches:
            batch.refresh_from_db()
        initial_deadline = max(batch.lease_expires_at for batch in batches)
        timeout = monotonic() + 10
        while monotonic() < timeout:
            if all(
                GenerationBatch.objects.filter(pk=b.pk, heartbeat_at__gt=initial_deadline).exists()
                for b in batches
            ):
                break
            Event().wait(0.05)
        else:
            pytest.fail("The original lease expired without renewal")
        assert BatchLaunchService.recover_stale_batches() == 0

    monkeypatch.setattr(DocumentGenerationService, "generate_single_document", slow_render)
    monkeypatch.setattr(storage, "save", slow_save)
    try:
        tasks = [launch(), launch()]
        blocked.wait(timeout=10)
        tasks.append(launch())
        wait_for_renewal(tasks)
        assert [batch.status for batch in tasks] == [BatchStatus.PROCESSING] * 2 + [
            BatchStatus.PENDING
        ]
        assert tasks[-1].attempt_id is None
        release.set()
        assert packing.wait(timeout=10)
        wait_for_renewal(tasks)
    finally:
        release.set()
        finish.set()
    for task in tasks:
        BatchLaunchService.wait_for_batch(task.pk)
        task.refresh_from_db()
        assert task.status == BatchStatus.COMPLETED
        assert task.attempt_id and task.started_at and task.finished_at
        assert task.documents.count() == task.successful_records == 2


@pytest.mark.parametrize("extension", [".docx", ".zip"])
def test_worker_losing_ownership_after_storage_write_cannot_publish(
    launch, tmp_path, extension, monkeypatch
):
    storage = GeneratedDocument._meta.get_field("file").storage
    save = storage.save
    written = Event()
    release = Event()

    def delay_return(name, content, **kwargs):
        result = save(name, content, **kwargs)
        if name.endswith(extension) and not written.is_set():
            written.set()
            assert release.wait(10)
        return result

    monkeypatch.setattr(storage, "save", delay_return)
    try:
        batch = launch()
        assert written.wait(10)
        batch.refresh_from_db()
        old = Lease.from_batch(batch)
        with pytest.raises(LostLease):
            Lease(batch.pk, old.owner).acquire()
        assert batch.status == BatchStatus.PROCESSING
        replacement = uuid4()
        GenerationBatch.objects.filter(pk=batch.pk).update(
            attempt_id=replacement,
            lease_owner="replacement",
            error_message="replacement owns this batch",
        )
        assert renew((old,)) == 0
        old.fail("obsolete attempt")
    finally:
        release.set()
    BatchLaunchService.wait_for_batch(batch.pk)
    batch.refresh_from_db()
    assert batch.attempt_id == replacement
    assert batch.error_message == "replacement owns this batch"
    assert batch.status == BatchStatus.PROCESSING
    assert not batch.output_file
    assert not AuditLog.objects.filter(
        action="GENERATION_BATCH_COMPLETED", resource_id=batch.pk
    ).exists()
    committed = 0 if extension == ".docx" else 2
    assert (
        batch.successful_records == batch.processed_records == batch.documents.count() == committed
    )
    assert {file for file in (tmp_path / "output").rglob("*") if file.is_file()} == {
        Path(doc.file.path) for doc in batch.documents.all()
    }


def test_expired_attempt_cannot_revive_or_overwrite_recovery(launch, monkeypatch):
    entered, release = Event(), Event()

    def pause(batch_id):
        entered.set()
        assert release.wait(10)

    monkeypatch.setattr(BatchLaunchService, "_before_worker_execute", staticmethod(pause))
    try:
        batch = launch()
        assert entered.wait(10)
        batch.refresh_from_db()
        expired = Lease.from_batch(batch)
        GenerationBatch.objects.filter(pk=batch.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        assert renew((expired,)) == 0
        assert BatchLaunchService.recover_stale_batches() == 1
        assert BatchLaunchService.recover_stale_batches() == 0
    finally:
        release.set()
    BatchLaunchService.wait_for_batch(batch.pk)
    batch.refresh_from_db()
    assert not batch.documents.exists()
    assert batch.status == BatchStatus.FAILED
    assert batch.processed_records == 0


def test_storage_failure_after_writing_a_file_leaves_no_orphan(launch, tmp_path, monkeypatch):
    storage = GeneratedDocument._meta.get_field("file").storage
    save = storage.save

    def write_then_fail(name, content, **kwargs):
        save(name, content, **kwargs)
        raise OSError("failure at end of write")

    monkeypatch.setattr(storage, "save", write_then_fail)
    batch = launch()
    BatchLaunchService.wait_for_batch(batch.pk)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert batch.failed_records == 2
    assert not list((tmp_path / "output").rglob("*.docx"))


def test_lost_commit_acknowledgement_keeps_published_files(launch, monkeypatch):
    from django.db import OperationalError

    publish = Lease.publish

    def lost_ack(self, batch):
        publish(self, batch)
        raise OperationalError("lost commit acknowledgement")

    monkeypatch.setattr(Lease, "publish", lost_ack)
    batch = launch()
    BatchLaunchService.wait_for_batch(batch.pk)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert Path(batch.output_file.path).is_file()
    assert all(Path(doc.file.path).is_file() for doc in batch.documents.all())


def test_recovery_only_removes_unpublished_files_from_interrupted_attempt(
    launch, tmp_path, monkeypatch
):
    entered, release = Event(), Event()

    def pause(batch_id):
        entered.set()
        assert release.wait(10)

    monkeypatch.setattr(BatchLaunchService, "_before_worker_execute", staticmethod(pause))
    try:
        batch = launch()
        assert entered.wait(10)
        batch.refresh_from_db()
        directory = tmp_path / "output" / "documents" / batch.attempt_id.hex
        directory.mkdir(parents=True)
        for name in ("linked.docx", "staged.docx"):
            (directory / name).write_bytes(b"synthetic")
        GeneratedDocument.objects.create(
            batch=batch, file=str((directory / "linked.docx").relative_to(tmp_path))
        )
        GenerationBatch.objects.filter(pk=batch.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        assert BatchLaunchService.recover_stale_batches() == 1
        assert list(directory.iterdir()) == [directory / "linked.docx"]
    finally:
        release.set()


def test_long_outer_atomic_past_lease_duration_runs_on_commit(launch, settings):
    settings.FLOWDOW_GENERATION_LEASE_SECONDS = 0.2
    settings.FLOWDOW_GENERATION_HEARTBEAT_SECONDS = 0.05

    with transaction.atomic():
        batch = launch()
        assert batch.status == BatchStatus.PENDING
        Event().wait(0.35)

    BatchLaunchService.wait_for_batch(batch.pk, timeout=15)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert batch.successful_records == 2
    assert batch.documents.count() == 2


def test_dispatch_skips_when_recovery_already_failed_queued_batch(launch):
    with transaction.atomic():
        batch = launch()
        queued = Lease.from_batch(batch)
        transaction.set_rollback(True)

    # Re-create an expired PENDING batch without running _dispatch_worker via on_commit.
    with transaction.atomic():
        fresh = launch()
        queued = Lease.from_batch(fresh)
        GenerationBatch.objects.filter(pk=fresh.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        assert BatchLaunchService.recover_stale_batches() == 1
        # Simulate delayed on_commit dispatch after recovery already intervened.
        BatchLaunchService._dispatch_worker(queued)
        fresh.refresh_from_db()
        assert fresh.status == BatchStatus.FAILED


def test_lost_commit_acknowledgement_on_chunk_flush_keeps_committed_docs(launch, monkeypatch):
    from apps.generation import pipeline_services

    monkeypatch.setattr(DocumentGenerationService, "GENERATED_DOCS_BULK_CHUNK_SIZE", 1)
    real_flush = pipeline_services._flush

    def lost_flush_ack(batch, lease, docs):
        snapshot = list(docs)
        real_flush(batch, lease, docs)
        docs.extend(snapshot)
        raise OperationalError("lost chunk flush commit acknowledgement")

    monkeypatch.setattr(pipeline_services, "_flush", lost_flush_ack)
    batch = launch()
    BatchLaunchService.wait_for_batch(batch.pk, timeout=15)
    batch.refresh_from_db()
    assert batch.status == BatchStatus.FAILED
    assert batch.documents.count() == 1
    assert batch.successful_records == 1
    committed_doc = batch.documents.get()
    assert Path(committed_doc.file.path).is_file()


def test_discard_unpublished_retains_files_when_db_check_fails(launch, monkeypatch):
    from apps.generation import artifact_services

    real_publish = Lease.publish

    def lost_publish_ack(self, batch):
        real_publish(self, batch)
        raise OperationalError("lost publish commit acknowledgement")

    def db_down(*args, **kwargs):
        raise OperationalError("DB unreachable during cleanup check")

    monkeypatch.setattr(Lease, "publish", lost_publish_ack)
    monkeypatch.setattr(GeneratedDocument.objects, "filter", db_down)
    batch = launch()
    BatchLaunchService.wait_for_batch(batch.pk, timeout=15)
    monkeypatch.undo()
    batch.refresh_from_db()
    assert batch.status == BatchStatus.COMPLETED
    assert batch.documents.count() == 2
    docs = list(batch.documents.all())
    assert Path(batch.output_file.path).is_file()
    assert all(Path(doc.file.path).is_file() for doc in docs)

    monkeypatch.setattr(GeneratedDocument.objects, "filter", db_down)
    artifact_services.discard_unpublished(
        batch.pk, [batch.output_file, *(doc.file for doc in docs)]
    )
    assert Path(batch.output_file.path).is_file()
    assert all(Path(doc.file.path).is_file() for doc in docs)


def test_recovery_handles_storage_without_listdir(
    admin_user, settings, tmp_path, monkeypatch, caplog
):
    class NoListdirStorage(FileSystemStorage):
        def listdir(self, path):
            raise NotImplementedError("Object storage without listdir")

    settings.FLOWDOW_GENERATION_EAGER = False
    settings.MEDIA_ROOT = str(tmp_path / "media")
    storage = NoListdirStorage(location=str(tmp_path / "media"))
    doc_field = GeneratedDocument._meta.get_field("file")
    batch_field = GenerationBatch._meta.get_field("output_file")
    monkeypatch.setattr(doc_field, "storage", storage)
    monkeypatch.setattr(batch_field, "storage", storage)

    mapping = create_mapping(admin_user, row_count=2)
    entered, release = Event(), Event()

    def pause(batch_id):
        entered.set()
        assert release.wait(10)

    monkeypatch.setattr(BatchLaunchService, "_before_worker_execute", staticmethod(pause))
    try:
        batch = BatchLaunchService.launch_with_intent(
            mapping_config=mapping,
            data_records=mapping.data_source.records.all(),
            user=admin_user,
        ).batch
        assert entered.wait(10)
        GenerationBatch.objects.filter(pk=batch.pk).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        with caplog.at_level(logging.INFO):
            assert BatchLaunchService.recover_stale_batches() == 1
        assert "Cannot collect interrupted batch" not in caplog.text
        assert "does not implement listdir()" in caplog.text
        assert AuditLog.objects.filter(
            action="GENERATION_BATCH_INTERRUPTED", resource_id=str(batch.pk)
        ).exists()
    finally:
        release.set()
        BatchLaunchService.wait_for_batch(batch.pk, timeout=15)
