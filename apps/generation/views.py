"""Views for document generation wizard, batch execution, and history."""

import logging
import os
from collections.abc import Iterable
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db.models import QuerySet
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
    can_view_mapping_config,
    require_permission,
    scope_mapping_configs,
)
from apps.data_sources.models import DataRecord, DataSourceStatus
from apps.generation.async_services import BatchLaunchService
from apps.generation.forms import (
    MAX_SEARCH_LENGTH,
    BatchRestoreForm,
    WizardMappingForm,
    WizardSelectionForm,
)
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.generation.preflight_services import (
    format_launch_button_label,
    format_record_identifier_display,
)
from apps.generation.retry_services import BatchRestoreError, BatchRetryService
from apps.generation.selection_services import WizardSelection, get_legacy_launch_records
from apps.generation.services import (
    DocumentGenerationService,
    GenerationPermissionMixin,
    GenerationValidationError,
    SelectedDataRecords,
    sanitize_filename,
)
from apps.generation.snapshot_services import preview_digest
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingService, MappingValidationService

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


@method_decorator(never_cache, name="dispatch")
class GenerationWizardView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Selects a mapping and records, and launches a batch with the saved selection."""

    def get(self, request: HttpRequest) -> HttpResponse:
        mappings = MappingValidationService.attach_readiness_statuses(
            scope_mapping_configs(self._mapping_queryset(), request.user).order_by("-created_at")
        )
        prefill_mapping_url = (
            reverse("mapping:create")
            if mappings
            else MappingService.build_prefill_mapping_url(request.user)
        )
        context = {
            "title": _("Мастер генерации документов"),
            "active_nav": "generation_wizard",
            "mappings": mappings,
            "prefill_mapping_url": prefill_mapping_url,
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
            raw_intent = request.POST.get("intent_token", "")
            intent_id, expected_digest = BatchLaunchService.read_intent(
                raw_intent, user_id=request.user.pk, mapping_id=mapping.pk
            )
            req_fp = BatchLaunchService.build_request_fingerprint(
                user_id=request.user.pk,
                mapping_id=mapping.pk,
                checked_ids=request.POST.getlist("record_ids"),
                select_all=request.POST.get("select_all") == "1",
            )
            existing = BatchLaunchService.find_existing_by_intent(
                intent_id=intent_id,
                user_id=request.user.pk,
                mapping_id=mapping.pk,
                request_fingerprint=req_fp,
            )
            if existing is not None:
                return redirect("generation:detail", pk=existing.pk)
            records = get_legacy_launch_records(
                mapping,
                request.POST.getlist("record_ids"),
                select_all=request.POST.get("select_all") == "1",
            )
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(self._wizard_url(mapping))
        return self._launch(
            request,
            mapping,
            records,
            intent_id=intent_id,
            request_fingerprint=req_fp,
            expected_digest=expected_digest,
        )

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
        readiness = MappingValidationService.get_readiness_status(mapping)
        is_valid = readiness.is_valid
        validation_errors = readiness.errors
        try:
            config_digest = preview_digest(mapping)
        except GenerationValidationError as err:
            config_digest = ""
            is_valid = False
            validation_errors = [*validation_errors, str(err)]
        intent_token = BatchLaunchService.issue_intent_token(
            user_id=request.user.pk,
            mapping_id=mapping.pk,
            draft_id=selection.draft_id,
            config_digest=config_digest,
            revision=selection.state["revision"],
        )
        page_ctx = selection.page_context(intent_token)
        preflight = None
        if is_valid and page_ctx["selected_count"] > 0:
            try:
                preflight = DocumentGenerationService.validate_selected_records(
                    mapping, selection.records_for_launch()
                )
            except GenerationValidationError as err:
                messages.error(request, str(err))
                page_ctx = selection.page_context(intent_token)
        return {
            **page_ctx,
            "selected_mapping": mapping,
            "readiness": readiness,
            "is_valid": is_valid,
            "validation_errors": validation_errors,
            "sample_previews": DocumentGenerationService.build_wizard_sample_preview(mapping),
            "preflight": preflight,
            "intent_token": intent_token,
            "restore_context": selection.restore_context,
            "max_search_length": MAX_SEARCH_LENGTH,
            "launch_button_label": format_launch_button_label(page_ctx["selected_count"]),
        }

    def _update_selection(self, request: HttpRequest, mapping: MappingConfig) -> HttpResponse:
        form = WizardSelectionForm(request.POST)
        draft_id = request.POST["draft"]
        if not form.is_valid():
            fallback_url = self._wizard_url(mapping, draft_id)
            messages.error(request, _("Не удалось обновить выбор записей. Повторите действие."))
            return redirect(fallback_url)

        action = form.cleaned_data["action"]
        confirm_partial = bool(form.cleaned_data["confirm_partial"])
        checked_ids = request.POST.getlist("record_ids")
        intent_id: str | None = None
        req_fp = ""

        if action == "launch":
            try:
                page_intent, revision = WizardSelection.page_intent(
                    form.cleaned_data["page_token"], form.cleaned_data.get("intent_token", "")
                )
                intent_id, expected_digest = BatchLaunchService.read_intent(
                    page_intent,
                    draft_id=draft_id,
                    revision=revision,
                    user_id=request.user.pk,
                    mapping_id=mapping.pk,
                )
                req_fp = BatchLaunchService.build_request_fingerprint(
                    user_id=request.user.pk,
                    mapping_id=mapping.pk,
                    draft_id=draft_id,
                    page_token=form.cleaned_data["page_token"],
                    checked_ids=checked_ids,
                    confirm_partial=confirm_partial,
                )
                existing = BatchLaunchService.find_existing_by_intent(
                    intent_id=intent_id,
                    user_id=request.user.pk,
                    mapping_id=mapping.pk,
                    request_fingerprint=req_fp,
                )
                if existing is not None:
                    self._announce_batch_result(request, existing)
                    return redirect("generation:detail", pk=existing.pk)
            except GenerationValidationError as err:
                messages.error(request, str(err))
                return redirect(self._wizard_url(mapping, draft_id))

        try:
            selection = WizardSelection(request.session, mapping, draft_id)
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(self._wizard_url(mapping))
        wizard_url = self._wizard_url(mapping, selection.draft_id)

        try:
            valid_ids = self._resolve_valid_ids_if_needed(
                mapping, selection, action, form.cleaned_data["page_token"], checked_ids
            )
            selection.update(
                page_token=form.cleaned_data["page_token"],
                search=form.cleaned_data["search"],
                target_page=form.cleaned_data["target_page"],
                action=action,
                checked_ids=checked_ids,
                valid_ids=valid_ids,
            )
            if action == "exclude_invalid":
                messages.info(request, _("Строки с ошибками исключены из текущего выбора."))
                return redirect(f"{wizard_url}#wizardPreflightPanel")
            if action != "launch":
                return redirect(f"{wizard_url}#wizard-records")
            records = selection.records_for_launch()
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(wizard_url)

        if self._requires_partial_confirmation(mapping, records, confirm_partial=confirm_partial):
            messages.warning(
                request,
                _(
                    "В выбранных строках обнаружены ошибки. Исключите проблемные строки или подтвердите формирование допустимой части."
                ),
            )
            return redirect(f"{wizard_url}#wizardPreflightPanel")

        return self._launch(
            request,
            mapping,
            records,
            selection,
            intent_id=intent_id,
            request_fingerprint=req_fp,
            expected_digest=expected_digest,
            confirm_partial=confirm_partial,
        )

    @staticmethod
    def _resolve_valid_ids_if_needed(
        mapping: MappingConfig,
        selection: WizardSelection,
        action: str,
        page_token: str,
        checked_ids: list[str],
    ) -> tuple[int, ...] | None:
        if action != "exclude_invalid":
            return None
        effective = selection.resolve_effective_selection(
            page_token=page_token, checked_ids=checked_ids
        )
        if effective is None:
            return ()
        return DocumentGenerationService.validate_selected_records(
            mapping, effective
        ).valid_record_ids

    @staticmethod
    def _requires_partial_confirmation(
        mapping: MappingConfig,
        records: SelectedDataRecords,
        *,
        confirm_partial: bool,
    ) -> bool:
        if confirm_partial:
            return False
        is_valid, _errs = MappingValidationService.validate_mapping_config(mapping)
        if not is_valid:
            return False
        preflight = DocumentGenerationService.validate_selected_records(mapping, records)
        return preflight.invalid_count > 0

    def _launch(
        self,
        request: HttpRequest,
        mapping: MappingConfig,
        records: QuerySet[DataRecord] | SelectedDataRecords | Iterable[DataRecord],
        selection: WizardSelection | None = None,
        *,
        intent_id: str | None = None,
        request_fingerprint: str = "",
        expected_digest: str = "",
        confirm_partial: bool = False,
    ) -> HttpResponse:
        try:
            claim = BatchLaunchService.launch_with_intent(
                mapping_config=mapping,
                data_records=records,
                user=request.user,
                intent_id=intent_id,
                request_fingerprint=request_fingerprint,
                expected_digest=expected_digest,
                allow_partial=selection is None or confirm_partial,
            )
            batch = claim.batch
        except GenerationValidationError as err:
            messages.error(request, str(err))
        except Exception:
            logger.exception("Unexpected error launching generation for mapping #%s", mapping.pk)
            messages.error(
                request,
                _("Произошла непредвиденная ошибка при запуске генерации документов."),
            )
        else:
            if not claim.created:
                request.session.modified = False
            elif selection is not None:
                is_clean_completion = (
                    batch.status == BatchStatus.COMPLETED and not batch.failed_records
                )
                is_clean_async = batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING) and (
                    not confirm_partial
                )
                if is_clean_completion or is_clean_async:
                    selection.finish()
            self._announce_batch_result(request, batch)
            return redirect("generation:detail", pk=batch.pk)
        return redirect(self._wizard_url(mapping, selection.draft_id if selection else None))

    @staticmethod
    def _announce_batch_result(request: HttpRequest, batch: GenerationBatch) -> None:
        if batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING):
            messages.info(
                request,
                _(
                    "Пакет генерации #%(batch_id)d поставлен в работу. Формирование документов запущено."
                )
                % {"batch_id": batch.pk},
            )
            return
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
        doc_status = request.GET.get("doc_status", "").strip().lower()
        errors_only = doc_status == "failed"
        documents_qs = BatchRetryService.get_batch_documents_queryset(
            batch, errors_only=errors_only
        )
        page_obj = paginate_queryset(
            documents_qs,
            request,
            setting_name="FLOWDOW_BATCH_DOCUMENTS_PAGE_SIZE",
        )
        is_terminal = batch.status in (BatchStatus.COMPLETED, BatchStatus.FAILED)
        batch_outcome = DocumentGenerationService.describe_batch_outcome(
            batch, verify_zip_contents=is_terminal
        )
        single_success_doc = None
        if batch_outcome.zip_document_count == 1:
            single_success_doc = (
                batch.documents.filter(status=GenerationDocumentStatus.SUCCESS)
                .exclude(file="")
                .only("id", "file")
                .first()
            )
        for doc in page_obj.object_list:
            row_num = doc.data_record.row_number if doc.data_record_id else None
            display_id, show_badge = format_record_identifier_display(
                doc.record_identifier, row_num
            )
            doc.display_identifier = display_id
            doc.show_row_badge = show_badge
        restore_mode = request.GET.get("restore_mode", "").strip()
        if restore_mode not in ("all", "failed"):
            restore_mode = ""
        recovery = (
            BatchRetryService.inspect_recovery_context(batch, request.user)
            if is_terminal and restore_mode
            else None
        )
        has_data_source = bool(batch.data_source_id)
        data_source_ready = bool(
            batch.data_source_id and batch.data_source.status == DataSourceStatus.READY
        )

        return render(
            request,
            "generation/detail.html",
            {
                "title": _("Пакет генерации #%(id)d") % {"id": batch.id},
                "active_nav": "generation",
                "batch": batch,
                "batch_outcome": batch_outcome,
                "single_success_doc": single_success_doc,
                "documents": page_obj,
                "page_obj": page_obj,
                "errors_only": errors_only,
                "total_documents_count": (
                    batch.documents.count() if errors_only else page_obj.paginator.count
                ),
                "is_terminal": is_terminal,
                "has_data_source": has_data_source,
                "data_source_ready": data_source_ready,
                "recovery": recovery,
                "restore_mode": restore_mode,
            },
        )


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


class GenerationWizardPreflightView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Read-only JSON pre-flight check for the currently selected wizard rows."""

    def post(self, request: HttpRequest) -> JsonResponse:
        form = WizardMappingForm(request.POST)
        if not form.is_valid():
            return JsonResponse({"error": str(_("Необходимо выбрать схему маппинга."))}, status=400)
        mapping = get_object_or_404(
            GenerationWizardView._mapping_queryset().prefetch_related("rules"),
            pk=form.cleaned_data["mapping_id"],
        )
        GenerationWizardView._require_mapping_access(request, mapping)
        is_valid, validation_errors = MappingValidationService.validate_mapping_config(mapping)
        if not is_valid:
            return JsonResponse({"error": "; ".join(str(e) for e in validation_errors)}, status=400)
        try:
            selection = WizardSelection(request.session, mapping, request.POST.get("draft"))
            effective = selection.resolve_effective_selection(
                page_token=request.POST.get("page_token", ""),
                checked_ids=request.POST.getlist("record_ids"),
            )
            if effective is None:
                return JsonResponse(
                    {
                        "total_count": 0,
                        "valid_count": 0,
                        "invalid_count": 0,
                        "truncated": False,
                        "issues": [],
                    }
                )
            preflight = DocumentGenerationService.validate_selected_records(mapping, effective)
            return JsonResponse(preflight.to_dict())
        except GenerationValidationError as err:
            return JsonResponse({"error": str(err)}, status=400)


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
