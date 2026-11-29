"""Accounts views for Authentication and Profile Management."""

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.views import LoginView
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.accounts.forms import LoginForm, UserProfileForm
from apps.accounts.services import UserService
from apps.core.logging import get_client_ip


class UserLoginView(LoginView):
    """B2B Login view using custom styled form."""

    template_name = "accounts/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True

    def form_valid(self, form: LoginForm) -> HttpResponse:
        response = super().form_valid(form)
        UserService.record_login(self.request.user, ip_address=get_client_ip(self.request))
        messages.success(
            self.request,
            _("Добро пожаловать, %(username)s!") % {"username": self.request.user.username},
        )
        return response


class UserLogoutView(View):
    """Handles logout strictly via CSRF-protected POST."""

    http_method_names = ["post", "options"]

    def post(self, request: HttpRequest) -> HttpResponse:
        if request.user.is_authenticated:
            UserService.record_logout(request.user, ip_address=get_client_ip(request))
            logout(request)
        messages.info(request, _("Вы успешно вышли из системы."))
        return redirect("accounts:login")


class UserProfileView(LoginRequiredMixin, View):
    """Allows authenticated users to view and update their profile."""

    def get(self, request: HttpRequest) -> HttpResponse:
        form = UserProfileForm(instance=request.user)
        return render(
            request,
            "accounts/profile.html",
            {"title": _("Мой профиль"), "form": form, "active_nav": "profile"},
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        form = UserProfileForm(request.POST, instance=request.user)
        if form.is_valid():
            UserService.update_profile(
                user=request.user,
                first_name=form.cleaned_data.get("first_name"),
                last_name=form.cleaned_data.get("last_name"),
                email=form.cleaned_data.get("email"),
                job_title=form.cleaned_data.get("job_title"),
                phone=form.cleaned_data.get("phone"),
                updated_fields=form.changed_data,
                ip_address=get_client_ip(request),
                record_audit=True,
            )
            messages.success(request, _("Профиль успешно обновлён."))
            return redirect("accounts:profile")

        return render(
            request,
            "accounts/profile.html",
            {"title": _("Мой профиль"), "form": form, "active_nav": "profile"},
        )
