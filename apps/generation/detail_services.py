"""Read models for paginated generation results and unprocessed source rows."""

from typing import Any

from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

from apps.core.pagination import paginate_queryset
from apps.data_sources.models import DataSourceStatus
from apps.generation.models import BatchStatus, GenerationBatch, GenerationDocumentStatus
from apps.generation.preflight_services import (
    describe_batch_outcome,
    format_record_identifier_display,
)
from apps.generation.retry_services import RESTORE_MODES, BatchRetryService


def _results(batch: GenerationBatch, status: str) -> QuerySet:
    if status == "unprocessed":
        return batch.records.filter(result__isnull=True)
    results = batch.documents.select_related("data_record", "batch_record").defer(
        "data_record__data"
    )
    if status:
        results = results.filter(status=status.upper())
    return results


def batch_detail_context(batch: GenerationBatch, request: HttpRequest) -> dict[str, Any]:
    status = request.GET.get("doc_status", "").strip().lower()
    if status not in ("failed", "success", "unprocessed"):
        status = ""
    page = paginate_queryset(
        _results(batch, status),
        request,
        setting_name="FLOWDOW_BATCH_DOCUMENTS_PAGE_SIZE",
    )
    terminal = batch.status in (BatchStatus.COMPLETED, BatchStatus.FAILED)
    outcome = describe_batch_outcome(batch, verify_zip_contents=terminal)
    single = None
    if outcome.zip_document_count == 1:
        single = (
            batch.documents.filter(status=GenerationDocumentStatus.SUCCESS)
            .exclude(file="")
            .only("id", "file")
            .first()
        )
    if status != "unprocessed":
        for doc in page.object_list:
            row = doc.batch_record or doc.data_record
            doc.display_row_number = row.row_number if row else None
            doc.display_identifier, doc.show_row_badge = format_record_identifier_display(
                doc.record_identifier, doc.display_row_number
            )
    mode = request.GET.get("restore_mode", "").strip()
    if mode not in RESTORE_MODES:
        mode = ""
    return {
        "title": _("Пакет генерации #%(id)d") % {"id": batch.id},
        "active_nav": "generation",
        "batch": batch,
        "batch_outcome": outcome,
        "single_success_doc": single,
        "documents": page,
        "page_obj": page,
        "doc_status": status,
        "errors_only": status == "failed",
        "total_documents_count": batch.documents.count() if status else page.paginator.count,
        "is_terminal": terminal,
        "has_data_source": bool(batch.data_source_id),
        "data_source_ready": bool(
            batch.data_source_id and batch.data_source.status == DataSourceStatus.READY
        ),
        "recovery": BatchRetryService.inspect_recovery_context(batch, request.user)
        if terminal and mode
        else None,
        "restore_mode": mode,
    }
