"""Core views for Dashboard, Health Monitoring, and First-Run Setup Wizard."""

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.core.forms import InitialSetupForm, SetupTokenForm
from apps.core.logging import get_client_ip
from apps.core.services import DashboardService, HealthCheckService
from apps.core.setup import (
    SetupAlreadyCompletedError,
    SetupService,
    SetupTokenRateLimitError,
    SetupValidationError,
)

SETUP_AUTH_SESSION_KEY = "flowdow_setup_authorized"


class DashboardView(LoginRequiredMixin, View):
    """Main dashboard presenting operations statistics and quick actions."""

    def get(self, request: HttpRequest) -> HttpResponse:
        metrics = DashboardService.get_metrics(user=request.user)
        context = {
            "title": _("Панель управления"),
            "active_nav": "dashboard",
            **metrics,
        }
        return render(request, "core/dashboard.html", context)


class HealthCheckView(View):
    """Health check endpoint for Docker / orchestration probes."""

    def get(self, request: HttpRequest) -> JsonResponse:
        report = HealthCheckService.check_health()
        status_code = 200 if report["status"] == "healthy" else 503
        return JsonResponse(report, status=status_code)


class InitialSetupView(View):
    """First-run web setup wizard for desktop and LAN deployments."""

    def dispatch(self, request: HttpRequest, *args, **kwargs) -> HttpResponse:
        if not SetupService.is_setup_required():
            raise Http404(_("Мастер первоначальной настройки недоступен."))
        return super().dispatch(request, *args, **kwargs)

    def _is_token_authorized(self, request: HttpRequest) -> bool:
        if not SetupService.requires_setup_token(request):
            return True
        return bool(request.session.get(SETUP_AUTH_SESSION_KEY))

    def _render_token_gate(
        self,
        request: HttpRequest,
        *,
        form: SetupTokenForm | None = None,
        remote_allowed: bool = True,
        status: int = 403,
    ) -> HttpResponse:
        if remote_allowed:
            SetupService.ensure_setup_token()
        return render(
            request,
            "core/setup.html",
            {
                "title": _("Первичная настройка"),
                "hide_app_shell": True,
                "token_required": True,
                "remote_allowed": remote_allowed,
                "token_form": form or SetupTokenForm(),
            },
            status=status,
        )

    def _render_setup_form(
        self,
        request: HttpRequest,
        form: InitialSetupForm,
        *,
        status: int = 200,
    ) -> HttpResponse:
        return render(
            request,
            "core/setup.html",
            {
                "title": _("Первичная настройка"),
                "hide_app_shell": True,
                "token_required": False,
                "remote_allowed": True,
                "form": form,
                "password_help_texts": InitialSetupForm.get_password_help_texts(),
            },
            status=status,
        )

    def get(self, request: HttpRequest) -> HttpResponse:
        if not self._is_token_authorized(request):
            return self._handle_token_get(request)
        return self._render_setup_form(request, InitialSetupForm())

    def _handle_token_get(self, request: HttpRequest) -> HttpResponse:
        if not SetupService.is_remote_setup_allowed():
            return self._render_token_gate(request, remote_allowed=False, status=403)
        query_token = request.GET.get("token", "").strip()
        if query_token:
            try:
                if SetupService.verify_setup_token(query_token, client_ip=get_client_ip(request)):
                    request.session[SETUP_AUTH_SESSION_KEY] = True
                    return redirect("core:setup")
                messages.error(request, _("Недействительный токен настройки."))
            except SetupTokenRateLimitError as exc:
                messages.error(request, str(exc))
        return self._render_token_gate(request, remote_allowed=True, status=403)

    def post(self, request: HttpRequest) -> HttpResponse:
        if not self._is_token_authorized(request):
            return self._handle_token_post(request)
        return self._handle_setup_post(request)

    def _handle_token_post(self, request: HttpRequest) -> HttpResponse:
        if not SetupService.is_remote_setup_allowed():
            return self._render_token_gate(request, remote_allowed=False, status=403)
        form = SetupTokenForm(request.POST)
        if form.is_valid():
            try:
                ok = SetupService.verify_setup_token(
                    form.cleaned_data["setup_token"],
                    client_ip=get_client_ip(request),
                )
            except SetupTokenRateLimitError as exc:
                form.add_error(None, str(exc))
            else:
                if ok:
                    request.session[SETUP_AUTH_SESSION_KEY] = True
                    return redirect("core:setup")
                form.add_error("setup_token", _("Неверный одноразовый токен настройки."))
        return self._render_token_gate(request, form=form, remote_allowed=True, status=403)

    def _handle_setup_post(self, request: HttpRequest) -> HttpResponse:
        form = InitialSetupForm(request.POST)
        if not form.is_valid():
            return self._render_setup_form(request, form, status=200)
        try:
            admin_user, _org = SetupService.complete_initial_setup(
                organization_name=form.cleaned_data["organization_name"],
                username=form.cleaned_data["username"],
                email=form.cleaned_data["email"],
                password=form.cleaned_data["password1"],
                ip_address=get_client_ip(request),
            )
        except SetupAlreadyCompletedError as exc:
            raise Http404(_("Первичная настройка уже выполнена.")) from exc
        except SetupValidationError as exc:
            form.add_error(None, str(exc))
            return self._render_setup_form(request, form, status=200)

        request.session.pop(SETUP_AUTH_SESSION_KEY, None)
        login(request, admin_user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(
            request,
            _("Первичная настройка завершена. Добро пожаловать, %(username)s!")
            % {"username": admin_user.username},
        )
        return redirect("core:dashboard")
