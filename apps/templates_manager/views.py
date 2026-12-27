"""Views for uploading, versioning, inspecting, and managing DOCX templates."""

import logging
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.core.archive_security import build_safe_file_response
from apps.core.pagination import paginate_queryset
from apps.core.permissions import DocumentManagementPermissionMixin, get_safe_redirect_url
from apps.documents.models import DocumentType
from apps.templates_manager.forms import GlobalTemplateUploadForm, TemplateUploadForm
from apps.templates_manager.models import Template, TemplateStatus
from apps.templates_manager.services import (
    _UNSET,
    TemplateActivationConflictError,
    TemplateService,
    TemplateValidationError,
)

logger = logging.getLogger(__name__)


def _build_template_upload_message(template: Template) -> str:
    """Builds a user-friendly confirmation message with detected variable summary."""
    var_count = len(template.detected_variables)
    if var_count > 0:
        var_sample = ", ".join(template.detected_variables[:5])
        if var_count > 5:
            var_sample += f", ... (+{var_count - 5})"
        return _(
            "Шаблон «%(name)s» v%(ver)d успешно загружен. Обнаружено переменных: %(count)d (%(sample)s)."
        ) % {
            "name": template.name,
            "ver": template.version,
            "count": var_count,
            "sample": var_sample,
        }
    return _(
        "Шаблон «%(name)s» v%(ver)d успешно загружен. В документе не обнаружено переменных."
    ) % {"name": template.name, "ver": template.version}


class TemplateListView(LoginRequiredMixin, View):
    """Lists and filters all uploaded templates across document types."""

    def get(self, request: HttpRequest) -> HttpResponse:
        search = request.GET.get("q", "").strip()
        status_filter = request.GET.get("status", "").strip()
        doc_type_filter = request.GET.get("doc_type", "").strip()
        templates_qs = TemplateService.list_filtered(
            search=search,
            status=status_filter,
            document_type_id=doc_type_filter,
        )
        page_obj = paginate_queryset(
            templates_qs,
            request,
            setting_name="FLOWDOW_TEMPLATES_PAGE_SIZE",
        )
        return render(
            request,
            "templates_manager/list.html",
            {
                "title": _("Шаблоны документов"),
                "active_nav": "templates",
                "templates": page_obj,
                "page_obj": page_obj,
                "search_query": search,
                "selected_status": status_filter,
                "selected_doc_type": doc_type_filter,
                "status_choices": TemplateStatus.choices,
            },
        )


class GlobalTemplateUploadView(LoginRequiredMixin, DocumentManagementPermissionMixin, View):
    """Renders and processes direct DOCX template upload from the Templates catalog."""

    @staticmethod
    def _render_upload(request: HttpRequest, form: GlobalTemplateUploadForm) -> HttpResponse:
        return render(
            request,
            "templates_manager/upload.html",
            {
                "title": _("Загрузить DOCX-шаблон"),
                "active_nav": "templates",
                "form": form,
            },
        )

    def get(self, request: HttpRequest) -> HttpResponse:
        raw_doc_type = (request.GET.get("doc_type") or "").strip()
        initial = {"document_type": int(raw_doc_type)} if raw_doc_type.isdigit() else None
        return self._render_upload(request, GlobalTemplateUploadForm(initial=initial))

    def post(self, request: HttpRequest) -> HttpResponse:
        form = GlobalTemplateUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return self._render_upload(request, form)

        try:
            requested_status = form.cleaned_data.get("status") or TemplateStatus.ACTIVE
            template = TemplateService.create_template_from_catalog(
                document_type=form.cleaned_data.get("document_type"),
                new_document_type_name=form.cleaned_data.get("new_document_type_name", ""),
                file_obj=form.cleaned_data["file"],
                name=form.cleaned_data.get("name", ""),
                description=form.cleaned_data.get("description", ""),
                status=requested_status,
                user=request.user,
                defer_activation_if_exists=True,
            )
            if (
                requested_status == TemplateStatus.ACTIVE
                and template.status == TemplateStatus.DRAFT
            ):
                messages.info(
                    request,
                    _(
                        "Шаблон «%(name)s» v%(ver)d загружен как черновик. Проверьте последствия и подтвердите публикацию."
                    )
                    % {"name": template.name, "ver": template.version},
                )
                next_url = reverse("documents:detail", kwargs={"pk": template.document_type_id})
                return redirect(
                    f"{reverse('templates_manager:activate', kwargs={'pk': template.pk})}?{urlencode({'next': next_url})}"
                )
            messages.success(request, _build_template_upload_message(template))
            return redirect("documents:detail", pk=template.document_type_id)
        except TemplateValidationError as exc:
            form.add_error("file", str(exc))
        except Exception:
            logger.exception("Unexpected error during catalog template upload")
            form.add_error(None, _("Произошла непредвиденная ошибка при обработке файла шаблона."))

        return self._render_upload(request, form)


class TemplateUploadView(LoginRequiredMixin, DocumentManagementPermissionMixin, View):
    """Handles upload and inspection of a new DOCX template version via PRG."""

    @staticmethod
    def _session_state_key(doc_type_id: int) -> str:
        return f"upload_template_form_state_{doc_type_id}"

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        return redirect("documents:detail", pk=pk)

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        doc_type = get_object_or_404(DocumentType, pk=pk)
        form = TemplateUploadForm(request.POST, request.FILES)

        if not form.is_valid():
            request.session[self._session_state_key(doc_type.pk)] = form.serialize_error_state()
            return redirect("documents:detail", pk=doc_type.pk)

        try:
            requested_status = form.cleaned_data.get("status") or TemplateStatus.ACTIVE
            template = TemplateService.create_template_version(
                document_type=doc_type,
                file_obj=form.cleaned_data["file"],
                name=form.cleaned_data.get("name"),
                description=form.cleaned_data.get("description", ""),
                status=requested_status,
                user=request.user,
                defer_activation_if_exists=True,
            )
            if (
                requested_status == TemplateStatus.ACTIVE
                and template.status == TemplateStatus.DRAFT
            ):
                messages.info(
                    request,
                    _(
                        "Шаблон «%(name)s» v%(ver)d загружен как черновик. Проверьте последствия и подтвердите публикацию."
                    )
                    % {"name": template.name, "ver": template.version},
                )
                next_url = reverse("documents:detail", kwargs={"pk": doc_type.pk})
                return redirect(
                    f"{reverse('templates_manager:activate', kwargs={'pk': template.pk})}?{urlencode({'next': next_url})}"
                )
            messages.success(request, _build_template_upload_message(template))
        except TemplateValidationError as exc:
            form.add_error("file", str(exc))
            request.session[self._session_state_key(doc_type.pk)] = form.serialize_error_state()
        except Exception:
            logger.exception("Unexpected error during template upload for doc_type #%s", pk)
            form.add_error(
                None,
                _("Произошла непредвиденная ошибка при обработке файла шаблона."),
            )
            request.session[self._session_state_key(doc_type.pk)] = form.serialize_error_state()

        return redirect("documents:detail", pk=doc_type.pk)


class TemplateActivateView(LoginRequiredMixin, DocumentManagementPermissionMixin, View):
    """Previews activation impact (GET) and atomically publishes template version (POST)."""

    @staticmethod
    def _resolve_next_url(request: HttpRequest, template: Template) -> str:
        fallback_url = reverse("documents:detail", kwargs={"pk": template.document_type_id})
        return get_safe_redirect_url(
            request,
            request.POST.get("next") or request.GET.get("next") or request.META.get("HTTP_REFERER"),
            fallback_url,
        )

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        template = get_object_or_404(Template.objects.select_related("document_type"), pk=pk)
        next_url = self._resolve_next_url(request, template)
        is_activated_view = request.GET.get("activated") == "1"
        from_tpl_id = request.GET.get("from_tpl", "").strip()
        previous_template = (
            Template.objects.filter(
                pk=int(from_tpl_id), document_type_id=template.document_type_id
            ).first()
            if is_activated_view and from_tpl_id.isdigit()
            else _UNSET
        )
        impact = TemplateService.build_activation_impact(
            template, user=request.user, previous_template=previous_template
        )
        mapping_create_prefix = reverse("mapping:create") + "?"
        doc_type_url = reverse("documents:detail", args=[template.document_type_id])
        next_is_mapping = next_url.startswith(mapping_create_prefix)
        return render(
            request,
            "templates_manager/activate_confirm.html",
            {
                "title": _("Публикация версии шаблона")
                if not is_activated_view
                else _("Версия шаблона опубликована"),
                "active_nav": "templates",
                "template": template,
                "impact": impact,
                "next_url": next_url,
                "next_is_mapping": next_is_mapping,
                "doc_type_url": doc_type_url,
                "cancel_url": doc_type_url if next_is_mapping else next_url,
                "is_activated_view": is_activated_view,
            },
        )

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        template = get_object_or_404(Template.objects.select_related("document_type"), pk=pk)
        target_url = self._resolve_next_url(request, template)
        has_expected = "expected_active_id" in request.POST
        raw_expected = request.POST.get("expected_active_id", "").strip()
        expected_active_id: int | None | object = (
            (int(raw_expected) if raw_expected.isdigit() else None) if has_expected else _UNSET
        )
        impact_before = (
            TemplateService.build_activation_impact(template, user=request.user)
            if request.POST.get("confirm_preview") == "1"
            else None
        )
        try:
            TemplateService.activate_template(
                template, user=request.user, expected_active_id=expected_active_id
            )
        except TemplateActivationConflictError as exc:
            messages.error(request, str(exc))
            params = urlencode({"next": target_url})
            return redirect(
                f"{reverse('templates_manager:activate', kwargs={'pk': template.pk})}?{params}"
            )

        messages.success(
            request,
            _("Шаблон «%(name)s» v%(ver)d активирован.")
            % {"name": template.name, "ver": template.version},
        )
        if (
            impact_before is not None
            and impact_before.current_active is not None
            and impact_before.total_affected_count > 0
        ):
            params = urlencode(
                {
                    "activated": "1",
                    "from_tpl": impact_before.current_active.pk,
                    "next": target_url,
                }
            )
            return redirect(
                f"{reverse('templates_manager:activate', kwargs={'pk': template.pk})}?{params}"
            )
        return redirect(target_url)


class TemplateArchiveView(DocumentManagementPermissionMixin, View):
    """Moves a template version to the archived state."""

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        template = get_object_or_404(Template.objects.select_related("document_type"), pk=pk)
        TemplateService.archive_template(template, user=request.user)
        messages.info(
            request,
            _("Шаблон «%(name)s» v%(ver)d перемещён в архив.")
            % {"name": template.name, "ver": template.version},
        )
        fallback_url = reverse("documents:detail", kwargs={"pk": template.document_type_id})
        target_url = get_safe_redirect_url(
            request,
            request.POST.get("next") or request.GET.get("next") or request.META.get("HTTP_REFERER"),
            fallback_url,
        )
        return redirect(target_url)


class TemplateDownloadView(DocumentManagementPermissionMixin, View):
    """Safely downloads the DOCX template file (operational roles only)."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        template = get_object_or_404(Template, pk=pk)
        download_name = f"{template.name}_v{template.version}.docx"
        return build_safe_file_response(
            template.file,
            download_name=download_name,
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            not_found_message=_("Файл шаблона не найден на диске."),
        )
