"""Render immutable inputs and publish only committed, fenced results."""

import io
import logging
import os
import shutil
import tempfile
import time
import zipfile
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from django.core.files.base import File
from django.db import transaction
from django.utils.text import slugify
from django.utils.translation import gettext as _

from apps.audit.services import AuditService
from apps.core.storage import get_storage_ref, is_local_filesystem_storage
from apps.generation.artifact_services import discard_unpublished, save_artifact
from apps.generation.filenames import deduplicate_zip_arcname, sanitize_filename
from apps.generation.inputs import GenerationError, GenerationValidationError
from apps.generation.lease_services import Lease, LostLease
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationBatchRecord,
    GenerationDocumentStatus,
)
from apps.mapping.services import get_system_variables

if TYPE_CHECKING:
    from apps.generation.services import DocumentGenerationService

logger = logging.getLogger(__name__)


def _flush(batch: GenerationBatch, lease: Lease, docs: list[GeneratedDocument]) -> None:
    if not docs:
        return
    with transaction.atomic():
        GeneratedDocument.objects.bulk_create(docs)
        # Roll back the entire insert if ownership expired during this chunk.
        lease.progress(batch)
    docs.clear()


def _archive(batch: GenerationBatch, zip_entries: list[tuple[Any, str, str]]) -> None:
    with tempfile.TemporaryFile(suffix=".zip", prefix=f"flowdow_batch_{batch.pk}_") as tmp_zip:
        seen_arcnames: set[str] = set()
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
            for doc_storage, doc_name, raw_arcname in zip_entries:
                arcname = deduplicate_zip_arcname(raw_arcname, seen_arcnames)
                if is_local_filesystem_storage(doc_storage):
                    zf.write(doc_storage.path(doc_name), arcname=arcname)
                else:
                    zinfo = zipfile.ZipInfo(
                        filename=arcname,
                        date_time=time.localtime()[:6],
                    )
                    zinfo.compress_type = zipfile.ZIP_DEFLATED
                    with (
                        doc_storage.open(doc_name, "rb") as src_fh,
                        zf.open(zinfo, "w") as dst_fh,
                    ):
                        shutil.copyfileobj(src_fh, dst_fh, length=64 * 1024)

        zip_filename = f"batch_{batch.id}_{slugify(batch.template_name) or 'docs'}.zip"

        tmp_zip.seek(0)
        save_artifact(batch.output_file, File(tmp_zip, name=zip_filename))


def run_pipeline(
    cls: type["DocumentGenerationService"],
    batch: GenerationBatch,
    members: Iterable[GenerationBatchRecord],
    template_bytes: bytes,
    lease: Lease,
    *,
    chunk_size: int,
) -> GenerationBatch:
    template, mapping_config, user = batch.template, batch.mapping_config, batch.initiated_by
    snapshot = batch.config_snapshot
    rules_dict = snapshot["rules"]
    system_vars = get_system_variables(date_format=snapshot["date_format"])
    template_vars = snapshot["variables"]
    clean_template_name = sanitize_filename(snapshot["template_name"], fallback="document")[:40]
    pending: list[GeneratedDocument] = []
    zip_entries: list[tuple[Any, str, str]] = []
    prepared_template = None
    template_prep_error = None

    try:
        try:
            prepared_template = cls.prepare_template(io.BytesIO(template_bytes))
        except GenerationError as err:
            template_prep_error = str(err)
        for member in members:
            record = member.data_record
            if template_prep_error is not None:
                first_val = next(
                    (str(v).strip() for v in record.data.values() if str(v).strip()),
                    "",
                )
                doc = GeneratedDocument(
                    batch=batch,
                    data_record=record,
                    status=GenerationDocumentStatus.FAILED,
                    error_message=template_prep_error,
                    record_identifier=(
                        f"Row #{record.row_number} ({first_val[:30]})"
                        if first_val
                        else f"Row #{record.row_number}"
                    ),
                )
            else:
                doc = cls.generate_single_document(
                    template=template,
                    mapping_config=mapping_config,
                    data_record=record,
                    batch=batch,
                    rules_dict=rules_dict,
                    template_vars=template_vars,
                    system_vars=system_vars,
                    prepared_template=prepared_template,
                    clean_template_name=clean_template_name,
                    persist=False,
                )

            pending.append(doc)
            doc.batch_record_id = member.pk
            batch.processed_records += 1
            if doc.status == GenerationDocumentStatus.SUCCESS:
                batch.successful_records += 1
                storage, name = get_storage_ref(doc.file)
                zip_entries.append((storage, name, doc.original_filename or os.path.basename(name)))
            else:
                batch.failed_records += 1
            if len(pending) >= chunk_size:
                _flush(batch, lease, pending)
        _flush(batch, lease, pending)
        if zip_entries:
            _archive(batch, zip_entries)
            batch.status = BatchStatus.COMPLETED
            if batch.failed_records:
                batch.error_message = _(
                    "Часть документов сформирована с ошибками: %(failed)d из %(total)d."
                ) % {"failed": batch.failed_records, "total": batch.total_records}
        else:
            batch.status = BatchStatus.FAILED
            batch.error_message = _("Ни один документ не был сформирован из-за ошибок валидации.")
        lease.publish(batch)
    except BaseException as err:
        candidates = [doc.file for doc in pending if doc.file]
        if batch.output_file:
            candidates.append(batch.output_file)
        discard_unpublished(batch.pk, candidates)
        if isinstance(err, LostLease):
            raise
        if isinstance(err, GenerationValidationError):
            lease.fail(str(err))
            raise
        logger.exception("Batch #%s failed during generation or packaging", batch.pk)
        if not isinstance(err, Exception):
            lease.fail(_("Генерация пакета была прервана до завершения."))
            raise
        message = _("Сбой при упаковке или сохранении результатов пакета генерации.")
        lease.fail(message)
        raise GenerationError(message) from err

    AuditService.log(
        action="GENERATION_BATCH_COMPLETED",
        resource_type="GenerationBatch",
        resource_id=str(batch.id),
        user=user,
        details={
            "template": batch.template_name,
            "data_source": batch.source_name,
            "total": batch.total_records,
            "success": batch.successful_records,
            "failed": batch.failed_records,
            "status": batch.status,
        },
    )
    return batch
