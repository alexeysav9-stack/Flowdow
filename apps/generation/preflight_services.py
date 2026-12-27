"""Pre-flight validation for selected records and unified batch outcome formatting."""

from __future__ import annotations

import logging
import re
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from django.db.models import QuerySet
from django.utils import translation
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from apps.core.storage import is_local_filesystem_storage, open_for_processing
from apps.data_sources.models import DataRecord
from apps.generation.models import BatchStatus, GenerationBatch
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingValidationService, get_system_variables
from apps.organizations.services import OrganizationService

if TYPE_CHECKING:
    from apps.generation.services import SelectedDataRecords

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RecordPreflightIssue:
    """Single validation problem detected for a selected DataRecord before generation."""

    record_id: int
    row_number: int
    record_identifier: str
    variable: str
    source_column: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "row_number": self.row_number,
            "record_identifier": self.record_identifier,
            "variable": self.variable,
            "source_column": self.source_column,
            "message": self.message,
        }


@dataclass(frozen=True)
class SelectionPreflightResult:
    """Aggregated pre-flight validation outcome across selected records."""

    total_count: int
    valid_count: int
    invalid_count: int
    valid_record_ids: tuple[int, ...]
    invalid_record_ids: tuple[int, ...]
    issues: tuple[RecordPreflightIssue, ...]
    truncated: bool
    samples: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_count": self.total_count,
            "valid_count": self.valid_count,
            "invalid_count": self.invalid_count,
            "truncated": self.truncated,
            "issues": [issue.to_dict() for issue in self.issues],
        }


@dataclass(frozen=True)
class BatchOutcomeSummary:
    """Unified display summary for a GenerationBatch across dashboard, history, and detail."""

    status_key: str
    status_label: str
    badge_class: str
    ready_summary: str
    error_summary: str
    zip_document_count: int
    zip_button_label: str
    has_errors: bool
    is_complete_without_errors: bool


def _format_ready_summary(ready: int, total: int) -> str:
    if total == 1:
        return ngettext(
            "Готов %(ready)d из %(total)d документа",
            "Готовы %(ready)d из %(total)d документа",
            ready,
        ) % {"ready": ready, "total": total}
    return ngettext(
        "Готов %(ready)d из %(total)d документов",
        "Готовы %(ready)d из %(total)d документов",
        ready,
    ) % {"ready": ready, "total": total}


def _format_error_count(failed: int) -> str:
    if failed <= 0:
        return ""
    return ngettext(
        "%(failed)d строка с ошибкой",
        "%(failed)d строки с ошибками",
        failed,
    ) % {"failed": failed}


def format_launch_button_label(count: int) -> str:
    """Formats pluralized batch creation label ('Создать 1 документ' / '2 документа' / '5 документов')."""
    if count <= 0:
        return str(_("Создать документы"))
    lang = (translation.get_language() or "ru").split("-")[0].lower()
    if lang != "ru":
        if count == 1:
            return str(_("Создать %(count)d документ") % {"count": count})
        return str(_("Создать %(count)d документов") % {"count": count})
    mod100 = count % 100
    mod10 = count % 10
    if mod10 == 1 and mod100 != 11:
        return str(_("Создать %(count)d документ") % {"count": count})
    if mod10 in (2, 3, 4) and mod100 not in (12, 13, 14):
        return str(_("Создать %(count)d документа") % {"count": count})
    return str(_("Создать %(count)d документов") % {"count": count})


def _format_download_button_label(zip_count: int) -> str:
    """Chooses Word single-document CTA for 1 file and ZIP multi-document CTA otherwise."""
    if zip_count <= 0:
        return str(_("Скачать архив (ZIP)"))
    if zip_count == 1:
        return str(_("Скачать документ Word"))
    lang = (translation.get_language() or "ru").split("-")[0].lower()
    if lang != "ru":
        return str(
            _("Скачать все готовые документы (ZIP, %(count)d файлов)") % {"count": zip_count}
        )
    mod100 = zip_count % 100
    mod10 = zip_count % 10
    if mod10 == 1 and mod100 != 11:
        return str(_("Скачать все готовые документы (ZIP, %(count)d файл)") % {"count": zip_count})
    if mod10 in (2, 3, 4) and mod100 not in (12, 13, 14):
        return str(_("Скачать все готовые документы (ZIP, %(count)d файла)") % {"count": zip_count})
    return str(_("Скачать все готовые документы (ZIP, %(count)d файлов)") % {"count": zip_count})


def format_record_identifier_display(
    raw_identifier: str | None,
    row_number: int | None,
) -> tuple[str, bool]:
    """Normalizes fallback 'Row #N' into a single localized row number without duplication."""
    raw = (raw_identifier or "").strip()
    # The table already shows a localized row badge next to the first cell.
    if row_number is not None:
        named = re.fullmatch(rf"Row #{row_number} \((.+)\)", raw, re.DOTALL)
        if named and named.group(1).strip():
            return named.group(1), True
    fallback_match = re.fullmatch(r"Row #(\d+)", raw)
    if not raw or fallback_match:
        effective_row = row_number or (int(fallback_match.group(1)) if fallback_match else 0)
        if effective_row > 0:
            return str(_("Строка №%(row)d") % {"row": effective_row}), False
        return str(_("Запись данных")), row_number is not None
    return raw, row_number is not None


def _count_zip_docx_entries(batch: GenerationBatch) -> int:
    if not batch.output_file:
        return 0
    try:
        storage = batch.output_file.storage
        name = batch.output_file.name
        if not name or not storage.exists(name):
            return batch.successful_records
        if is_local_filesystem_storage(storage):
            with zipfile.ZipFile(storage.path(name), "r") as zf:
                return len(zf.namelist())
        with open_for_processing(batch.output_file, suffix=".zip") as fh:
            with zipfile.ZipFile(fh, "r") as zf:
                return len(zf.namelist())
    except (OSError, zipfile.BadZipFile):
        logger.warning("Failed to inspect ZIP entry count for batch #%s", batch.pk, exc_info=True)
        return batch.successful_records


def describe_batch_outcome(
    batch: GenerationBatch,
    *,
    verify_zip_contents: bool = False,
) -> BatchOutcomeSummary:
    """Builds a single authoritative presentation summary for a GenerationBatch."""
    zip_count = (
        _count_zip_docx_entries(batch)
        if verify_zip_contents and batch.output_file
        else (batch.successful_records if batch.output_file else 0)
    )
    zip_label = _format_download_button_label(zip_count)

    if batch.status == BatchStatus.PENDING:
        return BatchOutcomeSummary(
            status_key="pending",
            status_label=str(_("В очереди")),
            badge_class="badge-status-pending",
            ready_summary=str(
                _("Обработано %(done)d из %(total)d")
                % {"done": batch.processed_records, "total": batch.total_records}
            ),
            error_summary="",
            zip_document_count=zip_count,
            zip_button_label=zip_label,
            has_errors=False,
            is_complete_without_errors=False,
        )

    if batch.status == BatchStatus.PROCESSING:
        return BatchOutcomeSummary(
            status_key="processing",
            status_label=str(_("Обработка")),
            badge_class="badge-status-processing",
            ready_summary=str(
                _("Обработано %(done)d из %(total)d")
                % {"done": batch.processed_records, "total": batch.total_records}
            ),
            error_summary="",
            zip_document_count=zip_count,
            zip_button_label=zip_label,
            has_errors=False,
            is_complete_without_errors=False,
        )

    if batch.status == BatchStatus.FAILED:
        err_text = (
            _format_error_count(batch.failed_records)
            if batch.failed_records > 0
            else str(
                _("Обработка прервана") if batch.successful_records else _("Пакет не сформирован")
            )
        )
        return BatchOutcomeSummary(
            status_key="failed",
            status_label=str(_("Ошибка")),
            badge_class="badge-status-failed",
            ready_summary=_format_ready_summary(batch.successful_records, batch.total_records),
            error_summary=err_text,
            zip_document_count=zip_count,
            zip_button_label=zip_label,
            has_errors=True,
            is_complete_without_errors=False,
        )

    if batch.failed_records > 0:
        return BatchOutcomeSummary(
            status_key="partial",
            status_label=str(_("Завершено с ошибками")),
            badge_class="bg-warning-subtle text-warning-emphasis border border-warning-subtle",
            ready_summary=_format_ready_summary(batch.successful_records, batch.total_records),
            error_summary=_format_error_count(batch.failed_records),
            zip_document_count=zip_count,
            zip_button_label=zip_label,
            has_errors=True,
            is_complete_without_errors=False,
        )

    return BatchOutcomeSummary(
        status_key="completed",
        status_label=str(_("Завершено")),
        badge_class="bg-success-subtle text-success-emphasis border border-success-subtle",
        ready_summary=_format_ready_summary(batch.successful_records, batch.total_records),
        error_summary="",
        zip_document_count=zip_count,
        zip_button_label=zip_label,
        has_errors=False,
        is_complete_without_errors=True,
    )


def validate_selected_records(
    mapping_config: MappingConfig,
    data_records: Iterable[DataRecord] | SelectedDataRecords,
    *,
    preview_limit: int = 20,
    stream_chunk_size: int = 500,
) -> SelectionPreflightResult:
    """Runs the exact generation substitution rules on selected records without side effects."""
    template = mapping_config.template
    rules_dict = mapping_config.get_rules_dict()
    template_vars = list(template.detected_variables or [])
    system_vars = get_system_variables(date_format=OrganizationService.get_effective_date_format())

    if isinstance(data_records, QuerySet) or hasattr(data_records, "iterator"):
        iterator = data_records.iterator(chunk_size=stream_chunk_size)
    elif isinstance(data_records, Sequence):
        iterator = iter(data_records)
    else:
        iterator = iter(data_records)

    valid_ids: list[int] = []
    invalid_ids: list[int] = []
    issues: list[RecordPreflightIssue] = []
    truncated = False
    samples = []

    for record in iterator:
        context, row_issues = MappingValidationService.evaluate_record_context(
            mapping_config=mapping_config,
            record_data=record.data,
            row_number=record.row_number,
            rules_dict=rules_dict,
            template_vars=template_vars,
            system_vars=system_vars,
        )
        if len(samples) < 3:
            samples.append(
                {
                    "record_id": record.pk,
                    "row_number": record.row_number,
                    "items": [
                        {
                            "variable": var,
                            "source_column": rules_dict.get(var, {}).get("source_column", ""),
                            "value": str(context.get(var, "")),
                        }
                        for var in template_vars
                    ],
                    "errors": [issue["message"] for issue in row_issues],
                }
            )
        if not row_issues:
            valid_ids.append(record.pk)
            continue

        invalid_ids.append(record.pk)
        first_val = next(
            (str(v).strip() for v in record.data.values() if str(v).strip()),
            "",
        )
        display_id = (
            str(_("Строка %(row)d (%(val)s)") % {"row": record.row_number, "val": first_val[:30]})
            if first_val
            else str(_("Строка %(row)d") % {"row": record.row_number})
        )
        for item in row_issues:
            if len(issues) < preview_limit:
                issues.append(
                    RecordPreflightIssue(
                        record_id=record.pk,
                        row_number=record.row_number,
                        record_identifier=display_id,
                        variable=item["variable"],
                        source_column=item["source_column"] or str(_("по умолчанию")),
                        message=item["message"],
                    )
                )
            else:
                truncated = True

    total_count = len(valid_ids) + len(invalid_ids)
    return SelectionPreflightResult(
        total_count=total_count,
        valid_count=len(valid_ids),
        invalid_count=len(invalid_ids),
        valid_record_ids=tuple(valid_ids),
        invalid_record_ids=tuple(invalid_ids),
        issues=tuple(issues),
        truncated=truncated,
        samples=tuple(samples),
    )
