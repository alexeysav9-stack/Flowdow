"""Authenticated template editing. The browser submits ordinary DOCX files."""

import logging

from django.contrib import messages
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.utils.translation import gettext as _
from django.views import View
from django.views.decorators.cache import never_cache

from apps.core.permissions import DocumentManagementPermissionMixin
from apps.documents.models import DocumentType
from apps.mapping.variables import field_name
from apps.templates_manager.editor_services import (
    blank_document,
    ready_tables,
    save_edited_template,
    system_variables,
    table_variables,
)
from apps.templates_manager.forms import EditorSaveForm
from apps.templates_manager.models import Template
from apps.templates_manager.services import TemplateValidationError

logger = logging.getLogger(__name__)


@method_decorator(never_cache, name="dispatch")
class EditorView(DocumentManagementPermissionMixin, View):
    def get(self, request: HttpRequest, pk: int | None = None) -> HttpResponse:
        original = get_object_or_404(Template, pk=pk) if pk else None
        tables = ready_tables(request.user).values("pk", "name")
        context = {
            "original": original,
            "doc_types": DocumentType.objects.order_by("name").values("pk", "name"),
            "doc_type_id": str(original.document_type_id)
            if original
            else request.GET.get("doc_type"),
            "tables": tables,
            "table_id": request.GET.get("data_source"),
            "system_fields": system_variables(),
            "template_fields": original.detected_variables if original else [],
        }
        return render(request, "templates_manager/editor.html", context)

    def post(self, request: HttpRequest, pk: int | None = None) -> JsonResponse:
        if pk is not None:
            get_object_or_404(Template, pk=pk)
        form = EditorSaveForm(request.POST, request.FILES, user=request.user)
        if not form.is_valid():
            return JsonResponse({"error": next(iter(form.errors.values()))[0]}, status=400)
        try:
            template, target = save_edited_template(request.user, form.cleaned_data)
        except TemplateValidationError as exc:
            return JsonResponse({"error": exc.messages[0]}, status=400)
        except IntegrityError:
            return JsonResponse(
                {"error": _("Название уже занято. Выберите тип из списка.")}, status=409
            )
        except Exception:
            logger.exception("Unexpected error saving template from ONLYOFFICE editor")
            return JsonResponse(
                {"error": _("Произошла непредвиденная ошибка при сохранении шаблона.")},
                status=500,
            )
        messages.success(
            request,
            _("Сохранён шаблон «%(name)s» v%(version)s. Найдено переменных: %(count)s.")
            % {
                "name": template.name,
                "version": template.version,
                "count": len(template.detected_variables),
            },
        )
        return JsonResponse({"next": target})


@method_decorator(never_cache, name="dispatch")
class EditorBlankView(DocumentManagementPermissionMixin, View):
    def get(self, request: HttpRequest) -> HttpResponse:
        return HttpResponse(
            blank_document(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )


@method_decorator(never_cache, name="dispatch")
class EditorTablesView(DocumentManagementPermissionMixin, View):
    def get(self, request: HttpRequest) -> JsonResponse:
        tables = ready_tables(request.user).values("pk", "name")
        return JsonResponse(
            {
                "tables": [
                    {**table, "url": reverse("templates_manager:fields", args=[table["pk"]])}
                    for table in tables
                ]
            }
        )


@method_decorator(never_cache, name="dispatch")
class EditorFieldsView(DocumentManagementPermissionMixin, View):
    def get(self, request: HttpRequest, pk: int) -> JsonResponse:
        table = get_object_or_404(ready_tables(request.user).only("headers", "uploaded_by"), pk=pk)
        return JsonResponse(table_variables(table))


class EditorFieldNameView(DocumentManagementPermissionMixin, View):
    def post(self, request: HttpRequest) -> JsonResponse:
        label = request.POST.get("label", "").strip()
        if not label or len(label) > 150:
            return JsonResponse(
                {"error": _("Введите название длиной до 150 символов.")}, status=400
            )
        if not any(ch.isalnum() for ch in label):
            return JsonResponse(
                {"error": _("Название должно содержать хотя бы одну букву или цифру.")},
                status=400,
            )
        return JsonResponse({"name": field_name(label)})
