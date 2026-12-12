"""Service layer for single and batch document generation via docxtpl."""

import io
import logging
from collections.abc import Iterable, Sequence
from typing import Any

from django.core.files.base import File
from django.db import connection, transaction
from django.db.models import Q, QuerySet
from django.utils.translation import gettext_lazy as _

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
from apps.data_sources.models import DataRecord
from apps.generation.artifact_services import save_artifact
from apps.generation.filenames import deduplicate_zip_arcname, sanitize_filename
from apps.generation.heartbeat import heartbeat
from apps.generation.inputs import GenerationError, GenerationValidationError, SelectedDataRecords
from apps.generation.lease_services import Lease
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.generation.pipeline_services import run_pipeline
from apps.generation.preflight_services import (
    BatchOutcomeSummary,
    RecordPreflightIssue,
    SelectionPreflightResult,
    describe_batch_outcome,
)
from apps.generation.preflight_services import (
    validate_selected_records as _validate_selected_records,
)
from apps.generation.snapshot_services import accept_launch
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingValidationService, get_system_variables
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template

logger = logging.getLogger(__name__)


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
    "deduplicate_zip_arcname",
]


class DocumentGenerationService:
    """Orchestrates single and batch document generation."""

    GENERATED_DOCS_BULK_CHUNK_SIZE = 1000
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
            save_artifact(doc_record.file, File(rendered_stream, name=doc_filename))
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
    def generate_batch(
        cls,
        mapping_config: MappingConfig,
        data_records: Iterable[DataRecord],
        user: Any | None = None,
    ) -> GenerationBatch:
        """Executes batch document generation synchronously across selected records."""
        batch, members, content = accept_launch(mapping_config, data_records, user, direct=True)
        lease = Lease.from_batch(batch)
        if not connection.in_atomic_block:
            heartbeat.watch(lease)
        try:
            return run_pipeline(
                cls, batch, members, content, lease, chunk_size=cls.GENERATED_DOCS_BULK_CHUNK_SIZE
            )
        finally:
            heartbeat.forget(lease)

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
            current = (
                Q(template__name__icontains=cleaned_search)
                | Q(data_source__name__icontains=cleaned_search)
                | Q(mapping_config__name__icontains=cleaned_search)
            )
            query = (
                Q(config_snapshot__template_name__icontains=cleaned_search)
                | Q(config_snapshot__source_name__icontains=cleaned_search)
                | Q(config_snapshot__mapping_name__icontains=cleaned_search)
                | (Q(config_snapshot={}) & current)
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
