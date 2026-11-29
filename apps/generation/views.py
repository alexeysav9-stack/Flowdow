"""Views for document generation wizard, batch execution, and history."""

import logging
import os

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.core.archive_security import build_safe_file_response
from apps.core.pagination import paginate_queryset
from apps.core.permissions import (
    can_download_generated_document,
    can_view_generation_batch,
    can_view_mapping_config,
    require_permission,
    scope_generation_batches,
    scope_mapping_configs,
)
from apps.data_sources.models import DataRecord
from apps.generation.models import BatchStatus, GeneratedDocument, GenerationBatch
from apps.generation.services import (
    DocumentGenerationService,
    GenerationPermissionMixin,
    GenerationValidationError,
    sanitize_filename,
)
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingValidationService

logger = logging.getLogger(__name__)


class GenerationHistoryView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Displays history of all document generation batches."""

    def get(self, request: HttpRequest) -> HttpResponse:
        batches_qs = scope_generation_batches(
            GenerationBatch.objects.select_related(
                "template", "data_source", "initiated_by", "mapping_config"
            ).all(),
            request.user,
        ).order_by("-created_at")
        page_obj = paginate_queryset(
            batches_qs,
            request,
            setting_name="FLOWDOW_GENERATION_HISTORY_PAGE_SIZE",
        )
        return render(
            request,
            "generation/list.html",
            {
                "title": _("История генераций"),
                "active_nav": "generation",
                "batches": page_obj,
                "page_obj": page_obj,
            },
        )


class GenerationWizardView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Interactive wizard for selecting mapping configuration, records, and launching generation."""

    def get(self, request: HttpRequest) -> HttpResponse:
        mapping_id = request.GET.get("mapping_id")
        selected_mapping = None
        records = []
        is_valid = True
        validation_errors = []

        mappings = scope_mapping_configs(
            MappingConfig.objects.select_related("template", "data_source").all(),
            request.user,
        ).order_by("-created_at")

        if mapping_id and str(mapping_id).isdigit():
            selected_mapping = (
                MappingConfig.objects.select_related("template", "data_source")
                .prefetch_related("rules")
                .filter(pk=int(mapping_id))
                .first()
            )
            if selected_mapping:
                require_permission(
                    can_view_mapping_config(request.user, selected_mapping),
                    _("Недостаточно прав для использования выбранной схемы маппинга."),
                )
                is_valid, validation_errors = MappingValidationService.validate_mapping_config(
                    selected_mapping
                )
                # Show first 100 records for selection
                records = selected_mapping.data_source.records.all().order_by("row_number")[:100]

        return render(
            request,
            "generation/wizard.html",
            {
                "title": _("Мастер генерации документов"),
                "active_nav": "generation",
                "mappings": mappings,
                "selected_mapping": selected_mapping,
                "records": records,
                "is_valid": is_valid,
                "validation_errors": validation_errors,
            },
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        mapping_id = request.POST.get("mapping_id")
        if not mapping_id or not str(mapping_id).isdigit():
            messages.error(request, _("Необходимо выбрать схему маппинга."))
            return redirect("generation:wizard")

        mapping_config = get_object_or_404(
            MappingConfig.objects.select_related(
                "template", "template__document_type", "data_source"
            ).prefetch_related("rules"),
            pk=int(mapping_id),
        )
        require_permission(
            can_view_mapping_config(request.user, mapping_config),
            _("Недостаточно прав для запуска генерации по выбранной схеме маппинга."),
        )

        record_ids = request.POST.getlist("record_ids")
        select_all = request.POST.get("select_all") == "1"

        if select_all:
            data_records_qs = mapping_config.data_source.records.all().order_by("row_number")
        else:
            valid_record_ids = [int(rid) for rid in record_ids if str(rid).isdigit()]
            data_records_qs = DataRecord.objects.filter(
                data_source=mapping_config.data_source,
                pk__in=valid_record_ids,
            ).order_by("row_number")

        wizard_with_mapping_url = f"{reverse('generation:wizard')}?mapping_id={mapping_config.id}"
        if not data_records_qs.exists():
            messages.error(request, _("Не выбрано ни одной строки данных для генерации."))
            return redirect(wizard_with_mapping_url)

        try:
            batch = DocumentGenerationService.generate_batch(
                mapping_config=mapping_config,
                data_records=data_records_qs,
                user=request.user,
            )
            if batch.status == BatchStatus.FAILED:
                messages.error(
                    request,
                    _(
                        "Пакетная генерация #%(batch_id)d завершилась с ошибкой: ни один документ не сформирован."
                    )
                    % {"batch_id": batch.id},
                )
            elif batch.failed_records > 0:
                messages.warning(
                    request,
                    _(
                        "Пакетная генерация #%(batch_id)d завершена частично: сформировано %(success)d из %(total)d (ошибок: %(failed)d)."
                    )
                    % {
                        "batch_id": batch.id,
                        "success": batch.successful_records,
                        "total": batch.total_records,
                        "failed": batch.failed_records,
                    },
                )
            else:
                messages.success(
                    request,
                    _(
                        "Пакетная генерация #%(batch_id)d завершена. Сформировано: %(success)d из %(total)d документов."
                    )
                    % {
                        "batch_id": batch.id,
                        "success": batch.successful_records,
                        "total": batch.total_records,
                    },
                )
            return redirect("generation:detail", pk=batch.pk)
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(wizard_with_mapping_url)
        except Exception:
            logger.exception("Unexpected error launching generation for mapping #%s", mapping_id)
            messages.error(
                request,
                _("Произошла непредвиденная ошибка при запуске генерации документов."),
            )
            return redirect(wizard_with_mapping_url)


class GenerationDetailView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Displays detailed batch results, generated documents, and error diagnostics."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        batch = get_object_or_404(
            GenerationBatch.objects.select_related(
                "template", "data_source", "initiated_by", "mapping_config"
            ),
            pk=pk,
        )
        require_permission(
            can_view_generation_batch(request.user, batch),
            _("Недостаточно прав для просмотра этого пакета генерации."),
        )
        documents_qs = (
            batch.documents.select_related("data_record")
            .only(
                "id",
                "batch_id",
                "data_record_id",
                "file",
                "original_filename",
                "status",
                "error_message",
                "record_identifier",
                "data_record__row_number",
            )
            .order_by("id")
        )
        page_obj = paginate_queryset(
            documents_qs,
            request,
            setting_name="FLOWDOW_BATCH_DOCUMENTS_PAGE_SIZE",
        )

        return render(
            request,
            "generation/detail.html",
            {
                "title": _("Пакет генерации #%(id)d") % {"id": batch.id},
                "active_nav": "generation",
                "batch": batch,
                "documents": page_obj,
                "page_obj": page_obj,
            },
        )


class GenerationBatchDownloadView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Downloads the compiled ZIP archive of all successfully created documents."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        batch = get_object_or_404(GenerationBatch.objects.select_related("template"), pk=pk)
        require_permission(
            can_view_generation_batch(request.user, batch),
            _("Недостаточно прав для скачивания архива этого пакета генерации."),
        )
        filename = (
            f"batch_{batch.id}_{sanitize_filename(batch.template.name, fallback='docs')[:40]}.zip"
            if batch.output_file
            else ""
        )
        return build_safe_file_response(
            batch.output_file,
            download_name=filename,
            content_type="application/zip",
            not_found_message=_("Архив документов не сформирован или отсутствует на сервере."),
        )


class GeneratedDocumentDownloadView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Downloads an individual generated DOCX document."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        doc = get_object_or_404(GeneratedDocument.objects.select_related("batch"), pk=pk)
        require_permission(
            can_download_generated_document(request.user, doc),
            _("Недостаточно прав для скачивания этого документа."),
        )
        filename = doc.original_filename or (os.path.basename(doc.file.name) if doc.file else "")
        return build_safe_file_response(
            doc.file,
            download_name=filename,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            not_found_message=_("Файл документа не найден на сервере."),
        )
