"""Views for document generation wizard, batch execution, and history."""

import logging
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.db.models import QuerySet
from django.http import FileResponse, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext_lazy as _
from django.views import View
from django.views.decorators.cache import never_cache

from apps.core.permissions import (
    can_view_mapping_config,
    require_permission,
    scope_mapping_configs,
)
from apps.generation.async_services import BatchLaunchService
from apps.generation.forms import (
    MAX_SEARCH_LENGTH,
    WizardMappingForm,
    WizardSelectionForm,
)
from apps.generation.inputs import GenerationError
from apps.generation.models import (
    BatchStatus,
    GenerationBatch,
)
from apps.generation.preflight_services import (
    format_launch_button_label,
)
from apps.generation.selection_services import WizardSelection
from apps.generation.services import (
    DocumentGenerationService,
    GenerationPermissionMixin,
    GenerationValidationError,
)
from apps.generation.snapshot_services import preview_digest
from apps.generation.wizard_services import confirm_launch, update_draft
from apps.mapping.models import MappingConfig
from apps.mapping.services import MappingService, MappingValidationService

logger = logging.getLogger(__name__)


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
        draft_id = request.POST.get("draft")
        checked = request.POST.getlist("record_ids")
        if draft_id is not None:
            selection_form = WizardSelectionForm(request.POST)
            if not selection_form.is_valid():
                messages.error(request, _("Не удалось обновить выбор записей. Повторите действие."))
                return redirect(self._wizard_url(mapping, draft_id))
            fields = selection_form.cleaned_data
        else:
            fields = {
                "intent_token": request.POST.get("intent_token", ""),
                "select_all": request.POST.get("select_all") == "1",
            }
        return self._submit(request, mapping, draft_id, checked, fields)

    def _submit(
        self,
        request: HttpRequest,
        mapping: MappingConfig,
        draft_id: str | None,
        checked: list[str],
        fields: dict,
    ) -> HttpResponse:
        wizard_url = self._wizard_url(mapping, draft_id)
        try:
            if draft_id is not None and fields["action"] != "launch":
                update_draft(request.session, mapping, draft_id, fields, checked)
                if fields["action"] == "exclude_invalid":
                    messages.info(request, _("Строки с ошибками исключены из текущего выбора."))
                    return redirect(f"{wizard_url}#wizardPreflightPanel")
                return redirect(f"{wizard_url}#wizard-records")
            batch = confirm_launch(
                request.session, mapping, request.user, checked, draft_id=draft_id, fields=fields
            )
        except GenerationValidationError as err:
            messages.error(request, str(err))
            return redirect(wizard_url)
        except PermissionDenied:
            raise
        except Exception:
            logger.exception("Unexpected error launching generation for mapping #%s", mapping.pk)
            messages.error(
                request, _("Произошла непредвиденная ошибка при запуске генерации документов.")
            )
            return redirect(wizard_url)
        self._announce_batch_result(request, batch)
        return redirect("generation:detail", pk=batch.pk)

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
            "sample_previews": preflight.samples if preflight else (),
            "preflight": preflight,
            "intent_token": intent_token,
            "restore_context": selection.restore_context,
            "max_search_length": MAX_SEARCH_LENGTH,
            "launch_button_label": format_launch_button_label(page_ctx["selected_count"]),
        }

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
                    "Пакет #%(batch_id)d завершился с ошибкой. Проверьте готовые документы и оставшиеся строки."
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


@method_decorator(never_cache, name="dispatch")
class GenerationWizardPreflightView(LoginRequiredMixin, GenerationPermissionMixin, View):
    """Read-only JSON pre-flight check for the currently selected wizard rows."""

    trial = False

    def post(self, request: HttpRequest) -> HttpResponse:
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
            if self.trial:
                stream, row = DocumentGenerationService.render_trial(
                    mapping, effective, request.POST.get("trial_id", "")
                )
                return FileResponse(
                    stream,
                    as_attachment=True,
                    filename=f"Flowdow-{row}.docx",
                    content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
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
            payload = preflight.to_dict()
            if request.POST.get("include_samples") == "1":
                payload["samples_html"] = render_to_string(
                    "generation/samples.html",
                    {
                        "sample_previews": preflight.samples,
                        "onlyoffice_enabled": settings.ONLYOFFICE_ENABLED,
                    },
                )
            return JsonResponse(payload)
        except (GenerationValidationError, GenerationError) as err:
            return JsonResponse({"error": str(err)}, status=400)
