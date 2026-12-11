"""Views for managing Document Types."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.core.pagination import paginate_queryset
from apps.documents.forms import DocumentTypeForm
from apps.documents.models import DocumentType
from apps.documents.services import DocumentManagementPermissionMixin, DocumentTypeService
from apps.templates_manager.forms import TemplateUploadForm


class DocumentListView(LoginRequiredMixin, View):
    """Displays the catalog of all configured document types."""

    def get(self, request: HttpRequest) -> HttpResponse:
        search = request.GET.get("q", "").strip()
        page_obj = paginate_queryset(
            DocumentTypeService.list_filtered(search=search),
            request,
            setting_name="FLOWDOW_DOCUMENT_TYPES_PAGE_SIZE",
        )
        return render(
            request,
            "documents/list.html",
            {
                "title": _("Типы документов"),
                "active_nav": "documents",
                "document_types": page_obj,
                "page_obj": page_obj,
                "search_query": search,
            },
        )


class DocumentTypeCreateView(LoginRequiredMixin, DocumentManagementPermissionMixin, View):
    """Creates a new document type category."""

    def get(self, request: HttpRequest) -> HttpResponse:
        form = DocumentTypeForm()
        return render(
            request,
            "documents/create.html",
            {
                "title": _("Новый тип документа"),
                "active_nav": "documents",
                "form": form,
            },
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        form = DocumentTypeForm(request.POST)
        if form.is_valid():
            try:
                doc_type = DocumentTypeService.create_document_type(
                    name=form.cleaned_data["name"],
                    description=form.cleaned_data.get("description", ""),
                    user=request.user,
                )
            except IntegrityError:
                form.add_error("name", _("Тип документа с таким названием уже существует."))
            else:
                messages.success(
                    request,
                    _("Тип документа «%(name)s» успешно создан.") % {"name": doc_type.name},
                )
                return redirect("documents:detail", pk=doc_type.pk)

        return render(
            request,
            "documents/create.html",
            {
                "title": _("Новый тип документа"),
                "active_nav": "documents",
                "form": form,
            },
        )


class DocumentTypeDetailView(LoginRequiredMixin, View):
    """Detailed view of a DocumentType with its versioned templates history."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        doc_type = get_object_or_404(DocumentType, pk=pk)
        templates_qs = doc_type.templates.all().order_by("-version")
        page_obj = paginate_queryset(
            templates_qs,
            request,
            setting_name="FLOWDOW_TEMPLATES_PAGE_SIZE",
        )
        active_template = doc_type.active_template
        saved_upload_state = request.session.pop(f"upload_template_form_state_{doc_type.pk}", None)
        if saved_upload_state:
            upload_form = TemplateUploadForm.restore_from_session_state(saved_upload_state)
            open_upload_modal = True
        else:
            upload_form = TemplateUploadForm()
            open_upload_modal = False

        return render(
            request,
            "documents/detail.html",
            {
                "title": doc_type.name,
                "active_nav": "documents",
                "doc_type": doc_type,
                "active_template": active_template,
                "total_templates": page_obj.paginator.count,
                "templates": page_obj,
                "page_obj": page_obj,
                "upload_form": upload_form,
                "open_upload_modal": open_upload_modal,
            },
        )
