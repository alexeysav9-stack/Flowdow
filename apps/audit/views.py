"""Views for inspecting and exporting the organization audit trail."""

from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.audit.forms import AuditFilterForm
from apps.audit.services import AuditService
from apps.core.logging import get_client_ip
from apps.core.pagination import paginate_queryset
from apps.core.permissions import AuditLogPermissionMixin


class AuditLogListView(LoginRequiredMixin, AuditLogPermissionMixin, View):
    """Displays paginated, filterable compliance audit entries (ADMIN & MANAGER)."""

    def get(self, request: HttpRequest) -> HttpResponse:
        filter_form = AuditFilterForm(request.GET)
        filters = filter_form.extract_filters()
        logs_qs = AuditService.list_audit_logs_filtered(user=request.user, **filters)
        page_obj = paginate_queryset(logs_qs, request, setting_name="FLOWDOW_AUDIT_PAGE_SIZE")
        entries = AuditService.prepare_display_entries(page_obj.object_list)
        options = AuditService.get_filter_options()
        export_query = request.GET.copy()
        export_query.pop("page", None)

        return render(
            request,
            "audit/list.html",
            {
                "title": _("Журнал аудита"),
                "active_nav": "audit",
                "filter_form": filter_form,
                "filters": filters,
                "entries": entries,
                "page_obj": page_obj,
                "action_choices": options["actions"],
                "resource_choices": options["resource_types"],
                "user_choices": options["users"],
                "export_query": export_query.urlencode(),
            },
        )


class AuditLogExportView(LoginRequiredMixin, AuditLogPermissionMixin, View):
    """Downloads filtered audit log records as a formula-safe UTF-8 BOM CSV file."""

    def get(self, request: HttpRequest) -> HttpResponse:
        filter_form = AuditFilterForm(request.GET)
        filters = filter_form.extract_filters()
        logs_qs = AuditService.list_audit_logs_filtered(user=request.user, **filters)
        csv_data = AuditService.export_audit_logs_csv(
            user=request.user,
            queryset=logs_qs,
            ip_address=get_client_ip(request),
        )
        timestamp = timezone.now().strftime("%Y%m%d_%H%M%S")
        response = HttpResponse(csv_data, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="flowdow_audit_{timestamp}.csv"'
        response["X-Content-Type-Options"] = "nosniff"
        return response
