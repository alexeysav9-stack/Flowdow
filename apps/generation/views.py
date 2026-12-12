"""Views for document generation wizard, batch execution, and history."""

import logging
import os
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse, JsonResponse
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
    require_permission,
)
from apps.generation.async_services import BatchLaunchService
from apps.generation.detail_services import batch_detail_context
from apps.generation.forms import (
    BatchRestoreForm,
)
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
)
from apps.generation.retry_services import BatchRestoreError, BatchRetryService
from apps.generation.services import (
    DocumentGenerationService,
    GenerationPermissionMixin,
    sanitize_filename,
)

logger = logging.getLogger(__name__)


class GenerationHistoryView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Displays history of all document generation batches."""

    def get(self, request: HttpRequest) -> HttpResponse:
        BatchLaunchService.recover_stale_batches_once()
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
        DocumentGenerationService.attach_batch_outcomes(page_obj.object_list)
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


class GenerationDetailView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Displays detailed batch results, error filters, repeat restoration, and live status."""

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
        if batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING):
            BatchLaunchService.recover_stale_batches_once()
            batch.refresh_from_db()
        return render(request, "generation/detail.html", batch_detail_context(batch, request))


@method_decorator(never_cache, name="dispatch")
class GenerationStatusView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Lightweight JSON polling endpoint for live batch generation status."""

    def get(self, request: HttpRequest, pk: int) -> JsonResponse:
        BatchLaunchService.recover_stale_batches_once()
        batch = get_object_or_404(
            GenerationBatch.objects.select_related("template", "data_source"),
            pk=pk,
        )
        require_permission(
            can_view_generation_batch(request.user, batch),
            _("Недостаточно прав для просмотра статуса этого пакета генерации."),
        )
        return JsonResponse(BatchLaunchService.build_status_payload(batch))


class GenerationRestoreView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Restores exact surviving DataRecords from an existing batch into the wizard."""

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        batch = get_object_or_404(
            GenerationBatch.objects.select_related(
                "template", "data_source", "initiated_by", "mapping_config"
            ),
            pk=pk,
        )
        form = BatchRestoreForm(request.POST)
        if not form.is_valid():
            require_permission(
                can_view_generation_batch(request.user, batch),
                _("Недостаточно прав для повторного использования этого пакета."),
            )
            messages.error(request, _("Некорректный режим восстановления строк пакета."))
            return redirect("generation:detail", pk=batch.pk)

        try:
            outcome = BatchRetryService.prepare_wizard_restoration(
                request.session,
                batch=batch,
                user=request.user,
                mode=form.cleaned_data["mode"],
                explicit_mapping_id=form.cleaned_data.get("target_mapping_id"),
            )
        except BatchRestoreError as err:
            messages.error(request, str(err))
            return redirect("generation:detail", pk=batch.pk)

        if outcome.requires_mapping_choice:
            messages.warning(
                request,
                _(
                    "Исходная схема пакета удалена или связана с другой таблицей. Доступно к восстановлению строк: %(restored)d из %(requested)d — выберите схему или создайте новую для этой таблицы."
                )
                % {"restored": outcome.restored_count, "requested": outcome.requested_count},
            )
            return redirect(
                f"{reverse('generation:detail', args=[batch.pk])}?restore_mode={outcome.mode}#batch-recovery-panel"
            )

        params = {"mapping_id": outcome.mapping_config.pk, "draft": outcome.draft_id}
        return redirect(f"{reverse('generation:wizard')}?{urlencode(params)}#wizardPreflightPanel")


class GenerationBatchDownloadView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Downloads the compiled ZIP archive of all successfully created documents."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        batch = get_object_or_404(GenerationBatch.objects.select_related("template"), pk=pk)
        require_permission(
            can_view_generation_batch(request.user, batch),
            _("Недостаточно прав для скачивания архива этого пакета генерации."),
        )
        filename = (
            f"batch_{batch.id}_{sanitize_filename(batch.template_name, fallback='docs')[:40]}.zip"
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
