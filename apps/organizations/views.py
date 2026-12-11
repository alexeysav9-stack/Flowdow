"""Views for Organization and Settings management."""

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.accounts.services import UserService
from apps.core.date_formats import resolve_date_strftime
from apps.core.logging import get_client_ip
from apps.core.permissions import AdminRequiredMixin
from apps.core.services import HealthCheckService
from apps.organizations.forms import OrganizationForm, OrganizationSettingsForm
from apps.organizations.models import Organization
from apps.organizations.services import OrganizationService


class OrganizationSettingsView(AdminRequiredMixin, View):
    """Configuration view for organization identity and formatting settings (ADMIN only)."""

    def _render_settings(
        self,
        request: HttpRequest,
        *,
        org: Organization,
        org_form: OrganizationForm,
        settings_form: OrganizationSettingsForm,
    ) -> HttpResponse:
        now = timezone.localtime(timezone.now())
        raw_format = (
            settings_form.data.get("default_date_format")
            if settings_form.is_bound
            else org.settings.default_date_format
        )
        try:
            date_preview = now.strftime(resolve_date_strftime(raw_format))
        except ValueError:
            date_preview = now.strftime("%d.%m.%Y")
        return render(
            request,
            "organizations/settings.html",
            {
                "title": _("Настройки организации"),
                "active_nav": "settings",
                "org_form": org_form,
                "settings_form": settings_form,
                "org": org,
                "date_format_preview": date_preview,
                "preview_now": now,
                "system_health": HealthCheckService.check_health(),
                "user_summary": UserService.get_role_summary(),
            },
        )

    def get(self, request: HttpRequest) -> HttpResponse:
        org = OrganizationService.get_or_create_default()
        return self._render_settings(
            request,
            org=org,
            org_form=OrganizationForm(instance=org),
            settings_form=OrganizationSettingsForm(instance=org.settings),
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        org = OrganizationService.get_or_create_default()
        org_form = OrganizationForm(request.POST, instance=org)
        settings_form = OrganizationSettingsForm(request.POST, instance=org.settings)

        if org_form.is_valid() and settings_form.is_valid():
            OrganizationService.save_settings_forms(
                org_form=org_form,
                settings_form=settings_form,
                user=request.user,
                ip_address=get_client_ip(request),
            )
            messages.success(request, _("Настройки организации успешно обновлены."))
            return redirect("organizations:settings")

        return self._render_settings(
            request,
            org=org,
            org_form=org_form,
            settings_form=settings_form,
        )
