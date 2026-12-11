"""Views for document generation wizard, batch execution, and history."""

import logging
import os
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.cache import never_cache

from apps.core.archive_security import build_safe_file_response
from apps.core.pagination import paginate_queryset
from apps.core.permissions import (
    can_download_generated_document,
    can_view_generation_batch,
    can_view_mapping_config,
    require_permission,
    scope_mapping_configs,
)
from apps.data_sources.models import DataRecord
from apps.generation.forms import MAX_SEARCH_LENGTH, WizardMappingForm, WizardSelectionForm
from apps.generation.models import BatchStatus, GeneratedDocument, GenerationBatch
from apps.generation.selection_services import WizardSelection, get_legacy_launch_records
from apps.generation.services import (
    DocumentGenerationService,
    GenerationPermissionMixin,
    GenerationValidationError,
    SelectedDataRecords,
    sanitize_filename,
)
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingValidationService

logger = logging.getLogger(__name__)


class GenerationHistoryView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Displays history of all document generation batches."""

    def get(self, request: HttpRequest) -> HttpResponse:
        status_filter = request.GET.get("status", "").strip()
        search = request.GET.get("q", "").strip()
        batches_qs = DocumentGenerationService.list_batches_for_user(
            request.user,
            status_filter=status_filter,
            search=search,
        )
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
                "selected_status": status_filter,
                "search_query": search,
            },
        )


@method_decorator(never_cache, name="dispatch")
class GenerationWizardView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Selects a mapping and records, and launches a batch with the saved selection."""

    def get(self, request: HttpRequest) -> HttpResponse:
        context = {
            "title": _("Мастер генерации документов"),
            "active_nav": "generation_wizard",
            "mappings": scope_mapping_configs(self._mapping_queryset(), request.user).order_by(
                "-created_at"
            ),
        }
        form = WizardMappingForm(request.GET)
        if form.is_valid():
            mapping = (
                self._mapping_queryset()
                .prefetch_related("rules")
                .filter(pk=form.cleaned_data["mapping_id"])
                .first()
            )
            if mapping is not None:
                self._require_mapping_access(request, mapping)
                context.update(self._selected_mapping_context(request, mapping))
        return render(request, "generation/wizard.html", context)

    def post(self, request: HttpRequest) -> HttpResponse:
        form = WizardMappingForm(request.POST)
        if not form.is_valid():
            messages.error(request, _("Необходимо выбрать схему маппинга."))
            return redirect("generation:wizard")

        mapping = get_object_or_404(
            self._mapping_queryset().prefetch_related("rules"), pk=form.cleaned_data["mapping_id"]
        )
        self._require_mapping_access(request, mapping)
        try:
            if "draft" in request.POST:
                return self._update_selection(request, mapping)
            records = get_legacy_launch_records(
                mapping,
                request.POST.getlist("record_ids"),
                select_all=request.POST.get("select_all") == "1",
            )
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(self._wizard_url(mapping))
        return self._launch(request, mapping, records)

    @staticmethod
    def _mapping_queryset() -> QuerySet[MappingConfig]:
        return MappingConfig.objects.select_related(
            "template", "template__document_type", "data_source"
        )

    @staticmethod
    def _require_mapping_access(request: HttpRequest, mapping: MappingConfig) -> None:
        require_permission(
            can_view_mapping_config(request.user, mapping),
            _("Недостаточно прав для использования выбранной схемы маппинга."),
        )

    @staticmethod
    def _wizard_url(mapping: MappingConfig, draft_id: str | None = None) -> str:
        params = {"mapping_id": mapping.pk}
        if draft_id is not None:
            params["draft"] = draft_id
        return f"{reverse('generation:wizard')}?{urlencode(params)}"

    def _selected_mapping_context(self, request: HttpRequest, mapping: MappingConfig) -> dict:
        try:
            selection = WizardSelection(request.session, mapping, request.GET.get("draft"))
        except GenerationValidationError as err:
            messages.error(request, str(err))
            selection = WizardSelection(request.session, mapping)
        is_valid, validation_errors = MappingValidationService.validate_mapping_config(mapping)
        return {
            **selection.page_context(),
            "selected_mapping": mapping,
            "is_valid": is_valid,
            "validation_errors": validation_errors,
            "sample_previews": DocumentGenerationService.build_wizard_sample_preview(mapping),
            "max_search_length": MAX_SEARCH_LENGTH,
        }

    def _update_selection(self, request: HttpRequest, mapping: MappingConfig) -> HttpResponse:
        selection = WizardSelection(request.session, mapping, request.POST["draft"])
        wizard_url = self._wizard_url(mapping, selection.draft_id)
        form = WizardSelectionForm(request.POST)
        if not form.is_valid():
            messages.error(request, _("Не удалось обновить выбор записей. Повторите действие."))
            return redirect(wizard_url)

        try:
            selection.update(**form.cleaned_data, checked_ids=request.POST.getlist("record_ids"))
            if form.cleaned_data["action"] != "launch":
                return redirect(f"{wizard_url}#wizard-records")
            records = selection.records_for_launch()
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(wizard_url)
        return self._launch(request, mapping, records, selection)

    def _launch(
        self,
        request: HttpRequest,
        mapping: MappingConfig,
        records: QuerySet[DataRecord] | SelectedDataRecords,
        selection: WizardSelection | None = None,
    ) -> HttpResponse:
        try:
            batch = DocumentGenerationService.generate_batch(
                mapping_config=mapping, data_records=records, user=request.user
            )
        except GenerationValidationError as err:
            messages.error(request, str(err))
        except Exception:
            logger.exception("Unexpected error launching generation for mapping #%s", mapping.pk)
            messages.error(
                request,
                _("Произошла непредвиденная ошибка при запуске генерации документов."),
            )
        else:
            if (
                selection is not None
                and batch.status == BatchStatus.COMPLETED
                and not batch.failed_records
            ):
                selection.finish()
            self._announce_batch_result(request, batch)
            return redirect("generation:detail", pk=batch.pk)
        return redirect(self._wizard_url(mapping, selection.draft_id if selection else None))

    @staticmethod
    def _announce_batch_result(request: HttpRequest, batch: GenerationBatch) -> None:
        if batch.status == BatchStatus.FAILED:
            messages.error(
                request,
                _(
                    "Пакетная генерация #%(batch_id)d завершилась с ошибкой: ни один документ не сформирован."
                )
                % {"batch_id": batch.pk},
            )
        elif batch.failed_records > 0:
            messages.warning(
                request,
                _(
                    "Пакетная генерация #%(batch_id)d завершена частично: сформировано %(success)d из %(total)d (ошибок: %(failed)d)."
                )
                % {
                    "batch_id": batch.pk,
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
                    "batch_id": batch.pk,
                    "success": batch.successful_records,
                    "total": batch.total_records,
                },
            )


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
