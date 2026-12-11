"""Service layer for single and batch document generation via docxtpl."""

import io
import logging
import os
import re
import shutil
import tempfile
import time
import zipfile
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import batched
from typing import Any

from django.contrib.auth import get_user_model
from django.core.files.base import File
from django.db import OperationalError, connection, transaction
from django.db.models import Q, QuerySet
from django.utils.text import slugify
from django.utils.translation import gettext_lazy as _

from apps.audit.services import AuditService
from apps.core.permissions import (
    GenerationPermissionMixin,
    can_generate_documents,
    can_view_mapping_config,
    require_permission,
    scope_generation_batches,
)
from apps.core.storage import (
    delete_storage_file,
    get_storage_ref,
    is_local_filesystem_storage,
    open_for_processing,
    storage_file_exists,
)
from apps.core.template_security import (
    PreparedDocxTemplate,
    TemplateError,
    TemplateSecurityError,
    prepare_docx_template,
    render_docx_safely,
    render_prepared_docx,
)
from apps.data_sources.models import DataRecord, DataSource
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.generation.preflight_services import (
    BatchOutcomeSummary,
    RecordPreflightIssue,
    SelectionPreflightResult,
    describe_batch_outcome,
)
from apps.generation.preflight_services import (
    validate_selected_records as _validate_selected_records,
)
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingValidationService, get_system_variables
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template, TemplateStatus

logger = logging.getLogger(__name__)

UserModel = get_user_model()


class GenerationError(Exception):
    """Raised when document generation fails."""

    pass


class GenerationValidationError(Exception):
    """Raised when pre-generation validation fails."""

    pass


@dataclass(frozen=True)
class SelectedDataRecords:
    """An exact, source-scoped selection ordered by source row number."""

    source: DataSource
    ordered_ids: tuple[int, ...]

    def count(self) -> int:
        return len(self.ordered_ids)

    def __iter__(self) -> Iterator[DataRecord]:
        return self.iterator(chunk_size=500)

    def iterator(self, *, chunk_size: int) -> Iterator[DataRecord]:
        for ids in batched(self.ordered_ids, chunk_size):
            records = list(self.source.records.filter(pk__in=ids).order_by("row_number"))
            if len(records) != len(ids):
                raise GenerationValidationError(
                    _(
                        "Часть выбранных записей больше недоступна. Проверьте выбор и повторите запуск."
                    )
                )
            yield from records


__all__ = [
    "BatchOutcomeSummary",
    "DocumentGenerationService",
    "GenerationError",
    "GenerationPermissionMixin",
    "GenerationValidationError",
    "RecordPreflightIssue",
    "SelectedDataRecords",
    "SelectionPreflightResult",
    "can_generate_documents",
    "sanitize_filename",
]


def sanitize_filename(name: str, fallback: str = "document") -> str:
    """Removes filesystem-unsafe characters to prevent path traversal or broken filenames."""
    cleaned = re.sub(r'[\x00-\x1f\\/*?:"<>|]', "", name)
    cleaned = re.sub(r"\.{2,}", ".", cleaned)
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" ._")
    return cleaned[:80] or fallback


def deduplicate_zip_arcname(base_name: str, seen_names: set[str]) -> str:
    """Ensures every entry inside a batch ZIP archive has a unique filename."""
    clean_base = os.path.basename(base_name) or "document.docx"
    stem, ext = os.path.splitext(clean_base)
    candidate = clean_base
    suffix_idx = 2
    while candidate in seen_names:
        candidate = f"{stem}_{suffix_idx}{ext}"
        suffix_idx += 1
    seen_names.add(candidate)
    return candidate


class DocumentGenerationService:
    """Orchestrates single and batch document generation."""

    GENERATED_DOCS_BULK_CHUNK_SIZE = 250
    DATA_RECORD_STREAM_CHUNK_SIZE = 500

    @classmethod
    def build_document_filename(
        cls,
        template: Template,
        data_record: DataRecord | None,
        first_val: str = "",
        *,
        clean_template_name: str | None = None,
    ) -> str:
        """Builds a descriptive, sanitized DOCX download/ZIP filename."""
        clean_tmpl = (
            clean_template_name
            if clean_template_name is not None
            else sanitize_filename(template.name, fallback="document")[:40]
        )
        if data_record is None:
            return f"{clean_tmpl}.docx"
        if not first_val:
            first_val = next(
                (str(v).strip() for v in data_record.data.values() if str(v).strip()),
                "",
            )
        clean_val = (
            sanitize_filename(first_val, fallback=f"rec_{data_record.row_number}")[:50]
            if first_val
            else f"rec_{data_record.row_number}"
        )
        return f"{clean_tmpl}_rec{data_record.row_number}_{clean_val}.docx"

    @classmethod
    def create_batch(
        cls,
        template: Template,
        user: Any | None = None,
        data_source: Any | None = None,
        mapping_config: MappingConfig | None = None,
        total_records: int = 1,
    ) -> GenerationBatch:
        """Initializes a new generation batch record (preserves backward compatibility)."""
        if user is not None:
            require_permission(
                can_generate_documents(user),
                _("У вашей роли недостаточно прав для запуска генерации документов."),
            )
            if mapping_config is not None:
                require_permission(
                    can_view_mapping_config(user, mapping_config),
                    _("Недостаточно прав для запуска генерации по выбранной схеме маппинга."),
                )
        with transaction.atomic():
            return GenerationBatch.objects.create(
                template=template,
                data_source=data_source,
                mapping_config=mapping_config,
                initiated_by=user if (user and getattr(user, "is_authenticated", False)) else None,
                status=BatchStatus.PENDING,
                total_records=total_records,
                processed_records=0,
            )

    @classmethod
    def prepare_template(cls, template_source: Any) -> PreparedDocxTemplate:
        """Validates archive security and compiles DOCX Jinja AST once per batch."""
        try:
            return prepare_docx_template(template_source)
        except TemplateSecurityError as exc:
            logger.warning("Blocked unsafe template during rendering: %s", exc)
            raise GenerationError(str(exc)) from exc
        except TemplateError as exc:
            logger.warning("Template rendering syntax/runtime error: %s", type(exc).__name__)
            raise GenerationError(
                _("Ошибка в разметке Jinja2 шаблона DOCX. Генерация отклонена.")
            ) from exc
        except OSError as exc:
            logger.exception("Failed to read DOCX template file during rendering")
            raise GenerationError(_("Не удалось прочитать файл шаблона для генерации.")) from exc
        except Exception as exc:
            logger.exception("Unexpected error while preparing DOCX template")
            raise GenerationError(_("Ошибка при генерации документа из шаблона.")) from exc

    @classmethod
    def render_template_to_stream(
        cls,
        template_source: Any,
        context: dict[str, Any],
        *,
        prepared_template: PreparedDocxTemplate | None = None,
    ) -> io.BytesIO:
        """Validates and renders a docxtpl template inside the hardened Jinja2 sandbox."""
        try:
            if prepared_template is not None:
                return render_prepared_docx(prepared_template, context)
            return render_docx_safely(template_source, context)
        except TemplateSecurityError as exc:
            logger.warning("Blocked unsafe template during rendering: %s", exc)
            raise GenerationError(str(exc)) from exc
        except TemplateError as exc:
            logger.warning("Template rendering syntax/runtime error: %s", type(exc).__name__)
            raise GenerationError(
                _("Ошибка в разметке Jinja2 шаблона DOCX. Генерация отклонена.")
            ) from exc
        except OSError as exc:
            logger.exception("Failed to read DOCX template file during rendering")
            raise GenerationError(_("Не удалось прочитать файл шаблона для генерации.")) from exc
        except Exception as exc:
            logger.exception("Unexpected error while rendering DOCX template")
            raise GenerationError(_("Ошибка при генерации документа из шаблона.")) from exc

    @classmethod
    def generate_single_document(
        cls,
        template: Template,
        mapping_config: MappingConfig,
        data_record: DataRecord,
        batch: GenerationBatch,
        *,
        rules_dict: dict[str, dict[str, Any]] | None = None,
        template_vars: Sequence[str] | None = None,
        system_vars: dict[str, str] | None = None,
        prepared_template: PreparedDocxTemplate | None = None,
        clean_template_name: str | None = None,
        persist: bool = True,
    ) -> GeneratedDocument:
        """Renders a single DOCX document for a specific DataRecord within a batch.

        Isolates errors so that individual record failures do not halt batch execution.
        When persist=False, returns an unsaved GeneratedDocument for bulk DB insertion.
        """
        first_val = next(
            (str(v).strip() for v in data_record.data.values() if str(v).strip()),
            "",
        )
        record_id_str = (
            f"Row #{data_record.row_number} ({first_val[:30]})"
            if first_val
            else f"Row #{data_record.row_number}"
        )

        # 1. Build and validate record context
        context, errors = MappingValidationService.build_record_context(
            mapping_config=mapping_config,
            record_data=data_record.data,
            row_number=data_record.row_number,
            rules_dict=rules_dict,
            template_vars=template_vars,
            system_vars=system_vars,
        )

        if errors:
            doc_record = GeneratedDocument(
                batch=batch,
                data_record=data_record,
                status=GenerationDocumentStatus.FAILED,
                error_message="; ".join(errors),
                record_identifier=record_id_str,
            )
            if persist:
                doc_record.save()
            return doc_record

        # 2. Render DOCX template via Django Storage API
        created_file_ref: tuple[Any, str] = (None, "")
        rendered_stream: io.BytesIO | None = None
        try:
            if prepared_template is not None:
                rendered_stream = cls.render_template_to_stream(
                    "",
                    context,
                    prepared_template=prepared_template,
                )
            else:
                if not storage_file_exists(template.file):
                    raise GenerationError(_("Файл шаблона отсутствует на сервере."))
                with open_for_processing(template.file, suffix=".docx") as template_source:
                    rendered_stream = cls.render_template_to_stream(template_source, context)

            doc_filename = cls.build_document_filename(
                template,
                data_record,
                first_val=first_val,
                clean_template_name=clean_template_name,
            )

            doc_record = GeneratedDocument(
                batch=batch,
                data_record=data_record,
                status=GenerationDocumentStatus.SUCCESS,
                record_identifier=record_id_str,
                original_filename=doc_filename,
            )
            rendered_stream.seek(0)
            doc_record.file.save(doc_filename, File(rendered_stream, name=doc_filename), save=False)
            created_file_ref = get_storage_ref(doc_record.file)
            if persist:
                with transaction.atomic():
                    doc_record.save()
            return doc_record

        except GenerationError as err:
            if created_file_ref == (None, ""):
                created_file_ref = (
                    get_storage_ref(doc_record.file) if "doc_record" in locals() else (None, "")
                )
            delete_storage_file(*created_file_ref)
            doc_record = GeneratedDocument(
                batch=batch,
                data_record=data_record,
                status=GenerationDocumentStatus.FAILED,
                error_message=str(err),
                record_identifier=record_id_str,
            )
            if persist:
                doc_record.save()
            return doc_record
        except Exception:
            if created_file_ref == (None, ""):
                created_file_ref = (
                    get_storage_ref(doc_record.file) if "doc_record" in locals() else (None, "")
                )
            delete_storage_file(*created_file_ref)
            logger.exception("Unexpected failure generating document for batch #%s", batch.id)
            doc_record = GeneratedDocument(
                batch=batch,
                data_record=data_record,
                status=GenerationDocumentStatus.FAILED,
                error_message=_("Внутренняя ошибка при формировании документа."),
                record_identifier=record_id_str,
            )
            if persist:
                doc_record.save()
            return doc_record
        finally:
            if rendered_stream is not None:
                rendered_stream.close()

    @classmethod
    def _cleanup_uncommitted_documents(cls, docs: list[GeneratedDocument]) -> None:
        """Deletes Storage files for GeneratedDocument rows not yet persisted in the DB."""
        for doc in docs:
            if doc.file:
                delete_storage_file(*get_storage_ref(doc.file))

    @classmethod
    def _mark_batch_failed(
        cls,
        batch: GenerationBatch,
        *,
        error_message: str,
        processed_records: int,
        successful_records: int,
        failed_records: int,
    ) -> None:
        """Best-effort transition of a failed batch to FAILED without masking the root error."""
        batch.output_file = None
        batch.status = BatchStatus.FAILED
        batch.error_message = error_message
        batch.processed_records = processed_records
        batch.successful_records = successful_records
        batch.failed_records = failed_records
        update_fields = [
            "output_file",
            "status",
            "error_message",
            "processed_records",
            "successful_records",
            "failed_records",
            "updated_at",
        ]
        try:
            batch.save(update_fields=update_fields)
        except OperationalError:
            if not connection.in_atomic_block:
                try:
                    connection.close()
                    batch.save(update_fields=update_fields)
                    return
                except Exception:
                    logger.exception(
                        "Failed to transition batch #%s to FAILED after connection reset",
                        batch.id,
                    )
                    return
            logger.exception("Failed to transition batch #%s to FAILED", batch.id)
        except Exception:
            logger.exception("Failed to transition batch #%s to FAILED", batch.id)

    @classmethod
    def _flush_pending_documents(cls, pending_docs: list[GeneratedDocument]) -> None:
        """Persists buffered GeneratedDocument rows atomically and clears the chunk buffer."""
        if not pending_docs:
            return
        with transaction.atomic():
            GeneratedDocument.objects.bulk_create(
                pending_docs,
                batch_size=cls.GENERATED_DOCS_BULK_CHUNK_SIZE,
            )
        pending_docs.clear()

    @classmethod
    def _prepare_batch_inputs(
        cls,
        mapping_config: MappingConfig,
        data_records: Iterable[DataRecord],
        user: Any | None = None,
    ) -> tuple[Template, Any, dict[str, dict[str, Any]], int, Iterator[DataRecord]]:
        """Validates permissions, mapping readiness, and records before creating a batch."""
        if user is not None:
            require_permission(
                can_generate_documents(user),
                _("У вашей роли недостаточно прав для запуска генерации документов."),
            )
            require_permission(
                can_view_mapping_config(user, mapping_config),
                _("Недостаточно прав для запуска генерации по выбранной схеме маппинга."),
            )

        template = mapping_config.template
        data_source = mapping_config.data_source

        if template.status != TemplateStatus.ACTIVE:
            raise GenerationValidationError(
                _("Шаблон «%(name)s» v%(ver)d не активен. Генерация невозможна.")
                % {"name": template.name, "ver": template.version}
            )

        rules_dict = mapping_config.get_rules_dict()
        is_valid, config_errors = MappingValidationService.validate_mapping_config(mapping_config)
        if not is_valid:
            raise GenerationValidationError("; ".join(config_errors))

        if isinstance(data_records, (QuerySet, SelectedDataRecords)):
            total_records = data_records.count()
            record_iterator = data_records.iterator(chunk_size=cls.DATA_RECORD_STREAM_CHUNK_SIZE)
        else:
            record_list = data_records if isinstance(data_records, Sequence) else list(data_records)
            total_records = len(record_list)
            if any(
                data_source is None or record.data_source_id != data_source.id
                for record in record_list
            ):
                raise GenerationValidationError(
                    _("Обнаружены записи, не принадлежащие выбранному источнику данных.")
                )
            record_iterator = iter(record_list)

        if total_records == 0:
            raise GenerationValidationError(
                _("Не выбрано ни одной записи для формирования документов.")
            )

        return template, data_source, rules_dict, total_records, record_iterator

    @classmethod
    def execute_batch_pipeline(
        cls,
        *,
        batch: GenerationBatch,
        mapping_config: MappingConfig,
        record_iterator: Iterator[DataRecord],
        rules_dict: dict[str, dict[str, Any]],
        user: Any | None = None,
        sync_progress_on_flush: bool = False,
    ) -> GenerationBatch:
        """Streams rendering, chunked persistence, ZIP creation, and finalization for a batch."""
        template = mapping_config.template
        data_source = mapping_config.data_source
        system_vars = get_system_variables(
            date_format=OrganizationService.get_effective_date_format()
        )
        template_vars = list(template.detected_variables)
        clean_template_name = sanitize_filename(template.name, fallback="document")[:40]
        prepared_template: PreparedDocxTemplate | None = None
        template_prep_error: str | None = None

        pending_docs: list[GeneratedDocument] = []
        zip_entries: list[tuple[Any, str, str]] = []
        zip_output_ref: tuple[Any, str] = (None, "")
        tmp_zip_path: str | None = None
        committed_processed = 0
        committed_successful = 0
        committed_failed = 0
        chunk_processed = 0
        chunk_successful = 0
        chunk_failed = 0

        try:
            for record in record_iterator:
                if data_source is None or record.data_source_id != data_source.id:
                    raise GenerationValidationError(
                        _("Обнаружены записи, не принадлежащие выбранному источнику данных.")
                    )

                if prepared_template is None and template_prep_error is None:
                    if not storage_file_exists(template.file):
                        template_prep_error = str(_("Файл шаблона отсутствует на сервере."))
                    else:
                        try:
                            with open_for_processing(
                                template.file, suffix=".docx"
                            ) as template_source:
                                prepared_template = cls.prepare_template(template_source)
                        except GenerationError as err:
                            template_prep_error = str(err)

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

                chunk_processed += 1
                batch.processed_records = committed_processed + chunk_processed
                if doc.status == GenerationDocumentStatus.SUCCESS:
                    chunk_successful += 1
                    batch.successful_records = committed_successful + chunk_successful
                    if doc.file:
                        doc_storage, doc_name = get_storage_ref(doc.file)
                        if doc_storage is not None and doc_name:
                            zip_entries.append(
                                (
                                    doc_storage,
                                    doc_name,
                                    doc.original_filename or os.path.basename(doc_name),
                                )
                            )
                else:
                    chunk_failed += 1
                    batch.failed_records = committed_failed + chunk_failed

                pending_docs.append(doc)
                if len(pending_docs) >= cls.GENERATED_DOCS_BULK_CHUNK_SIZE:
                    cls._flush_pending_documents(pending_docs)
                    committed_processed += chunk_processed
                    committed_successful += chunk_successful
                    committed_failed += chunk_failed
                    chunk_processed = 0
                    chunk_successful = 0
                    chunk_failed = 0
                    if sync_progress_on_flush:
                        GenerationBatch.objects.filter(pk=batch.pk).update(
                            processed_records=committed_processed,
                            successful_records=committed_successful,
                            failed_records=committed_failed,
                        )
                elif sync_progress_on_flush and chunk_processed % 20 == 0:
                    GenerationBatch.objects.filter(pk=batch.pk).update(
                        processed_records=batch.processed_records,
                        successful_records=batch.successful_records,
                        failed_records=batch.failed_records,
                    )

            cls._flush_pending_documents(pending_docs)
            committed_processed += chunk_processed
            committed_successful += chunk_successful
            committed_failed += chunk_failed
            chunk_processed = 0
            chunk_successful = 0
            chunk_failed = 0

            if zip_entries:
                with tempfile.NamedTemporaryFile(
                    prefix=f"flowdow_batch_{batch.id}_",
                    suffix=".zip",
                    delete=False,
                ) as tmp_zip:
                    tmp_zip_path = tmp_zip.name

                seen_arcnames: set[str] = set()
                with zipfile.ZipFile(tmp_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                    for doc_storage, doc_name, raw_arcname in zip_entries:
                        if not doc_storage.exists(doc_name):
                            continue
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

                zip_filename = f"batch_{batch.id}_{slugify(template.name) or 'docs'}.zip"
                with transaction.atomic():
                    with open(tmp_zip_path, "rb") as zip_fh:
                        batch.output_file.save(
                            zip_filename,
                            File(zip_fh, name=zip_filename),
                            save=False,
                        )
                    zip_output_ref = get_storage_ref(batch.output_file)

                    batch.status = BatchStatus.COMPLETED
                    if batch.failed_records == 0:
                        batch.error_message = ""
                    else:
                        batch.error_message = str(
                            _("Часть документов сформирована с ошибками: %(failed)d из %(total)d.")
                            % {"failed": batch.failed_records, "total": batch.total_records}
                        )
                    batch.save()
            else:
                batch.status = BatchStatus.FAILED
                batch.error_message = str(
                    _("Ни один документ не был сформирован из-за ошибок валидации.")
                )
                batch.save()
        except GenerationValidationError as err:
            logger.warning("Batch #%s failed validation during generation: %s", batch.id, err)
            cls._cleanup_uncommitted_documents(pending_docs)
            pending_docs.clear()
            delete_storage_file(*zip_output_ref)
            cls._mark_batch_failed(
                batch,
                error_message=str(err),
                processed_records=committed_processed,
                successful_records=committed_successful,
                failed_records=committed_failed,
            )
            raise
        except Exception as err:
            logger.exception(
                "Batch #%s failed during generation, packaging, or finalization", batch.id
            )
            cls._cleanup_uncommitted_documents(pending_docs)
            pending_docs.clear()
            delete_storage_file(*zip_output_ref)
            error_msg = str(_("Сбой при упаковке или сохранении результатов пакета генерации."))
            cls._mark_batch_failed(
                batch,
                error_message=error_msg,
                processed_records=committed_processed,
                successful_records=committed_successful,
                failed_records=committed_failed,
            )
            raise GenerationError(error_msg) from err
        except BaseException:
            logger.exception("Batch #%s interrupted before completion", batch.id)
            cls._cleanup_uncommitted_documents(pending_docs)
            pending_docs.clear()
            delete_storage_file(*zip_output_ref)
            cls._mark_batch_failed(
                batch,
                error_message=str(_("Генерация пакета была прервана до завершения.")),
                processed_records=committed_processed,
                successful_records=committed_successful,
                failed_records=committed_failed,
            )
            raise
        finally:
            if tmp_zip_path and os.path.exists(tmp_zip_path):
                try:
                    os.remove(tmp_zip_path)
                except OSError:
                    logger.warning(
                        "Failed to remove temporary ZIP file %r for batch #%s",
                        tmp_zip_path,
                        batch.id,
                        exc_info=True,
                    )

        AuditService.log(
            action="GENERATION_BATCH_COMPLETED",
            resource_type="GenerationBatch",
            resource_id=str(batch.id),
            user=user,
            details={
                "template": template.name,
                "data_source": data_source.name if data_source else "",
                "total": batch.total_records,
                "success": batch.successful_records,
                "failed": batch.failed_records,
                "status": batch.status,
            },
        )
        return batch

    @classmethod
    def generate_batch(
        cls,
        mapping_config: MappingConfig,
        data_records: Iterable[DataRecord],
        user: Any | None = None,
    ) -> GenerationBatch:
        """Executes batch document generation synchronously across selected records."""
        template, data_source, rules_dict, total_records, record_iterator = (
            cls._prepare_batch_inputs(mapping_config, data_records, user=user)
        )
        with transaction.atomic():
            batch = GenerationBatch.objects.create(
                template=template,
                data_source=data_source,
                mapping_config=mapping_config,
                initiated_by=user if (user and getattr(user, "is_authenticated", False)) else None,
                status=BatchStatus.PROCESSING,
                total_records=total_records,
                processed_records=0,
                successful_records=0,
                failed_records=0,
            )
        return cls.execute_batch_pipeline(
            batch=batch,
            mapping_config=mapping_config,
            record_iterator=record_iterator,
            rules_dict=rules_dict,
            user=user,
        )

    @classmethod
    def list_batches_for_user(
        cls,
        user: Any,
        *,
        status_filter: str = "",
        search: str = "",
    ) -> QuerySet[GenerationBatch]:
        """Returns GenerationBatch records accessible to user filtered by outcome or query."""
        qs = scope_generation_batches(
            GenerationBatch.objects.select_related(
                "template", "data_source", "initiated_by", "mapping_config"
            ).all(),
            user,
        ).order_by("-created_at")

        cleaned_status = (status_filter or "").strip().lower()
        if cleaned_status == "completed":
            qs = qs.filter(status=BatchStatus.COMPLETED, failed_records=0)
        elif cleaned_status == "partial":
            qs = qs.filter(status=BatchStatus.COMPLETED, failed_records__gt=0)
        elif cleaned_status == "failed":
            qs = qs.filter(status=BatchStatus.FAILED)

        cleaned_search = (search or "").strip()
        if cleaned_search:
            query = (
                Q(template__name__icontains=cleaned_search)
                | Q(data_source__name__icontains=cleaned_search)
                | Q(mapping_config__name__icontains=cleaned_search)
            )
            if cleaned_search.isdigit():
                query |= Q(id=int(cleaned_search))
            qs = qs.filter(query)

        return qs

    @classmethod
    def build_wizard_sample_preview(
        cls,
        mapping_config: MappingConfig,
        *,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        """Builds resolved variable values for the first N records as pre-flight UX preview."""
        if not mapping_config.template or not mapping_config.data_source:
            return []
        rules_dict = mapping_config.get_rules_dict()
        template_vars = list(mapping_config.template.detected_variables or [])
        system_vars = get_system_variables(
            date_format=OrganizationService.get_effective_date_format()
        )
        sample_records = list(
            mapping_config.data_source.records.all().order_by("row_number")[:limit]
        )

        previews: list[dict[str, Any]] = []
        for rec in sample_records:
            context, row_errors = MappingValidationService.build_record_context(
                mapping_config,
                rec.data,
                row_number=rec.row_number,
                rules_dict=rules_dict,
                template_vars=template_vars,
                system_vars=system_vars,
            )
            previews.append(
                {
                    "row_number": rec.row_number,
                    "items": [
                        {
                            "variable": var,
                            "source_column": rules_dict.get(var, {}).get("source_column", ""),
                            "value": str(context.get(var, "")),
                        }
                        for var in template_vars
                    ],
                    "errors": row_errors,
                }
            )
        return previews

    @classmethod
    def validate_selected_records(
        cls,
        mapping_config: MappingConfig,
        data_records: Iterable[DataRecord] | SelectedDataRecords,
        *,
        preview_limit: int = 20,
    ) -> SelectionPreflightResult:
        """Evaluates selected records against active mapping rules without generating files."""
        return _validate_selected_records(
            mapping_config,
            data_records,
            preview_limit=preview_limit,
            stream_chunk_size=cls.DATA_RECORD_STREAM_CHUNK_SIZE,
        )

    @classmethod
    def describe_batch_outcome(
        cls,
        batch: GenerationBatch,
        *,
        verify_zip_contents: bool = False,
    ) -> BatchOutcomeSummary:
        """Builds a single authoritative summary for displaying batch results everywhere."""
        return describe_batch_outcome(batch, verify_zip_contents=verify_zip_contents)

    @classmethod
    def attach_batch_outcomes(
        cls,
        batches: Iterable[GenerationBatch],
    ) -> list[GenerationBatch]:
        """Attaches unified outcome summaries onto a sequence/page of GenerationBatch rows."""
        result = list(batches)
        for batch in result:
            batch.outcome = cls.describe_batch_outcome(batch)
        return result
