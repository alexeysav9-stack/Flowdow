"""Administrator views for managing workspace user accounts and roles."""

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.accounts.forms import AdminPasswordResetForm, AdminUserCreateForm, AdminUserEditForm
from apps.accounts.models import User, UserRole
from apps.accounts.services import UserManagementError, UserService
from apps.core.logging import get_client_ip
from apps.core.pagination import paginate_queryset
from apps.core.permissions import AdminRequiredMixin, get_safe_redirect_url


class UserManagementMixin(AdminRequiredMixin):
    """Restricts user management views strictly to administrators and superusers."""

    permission_denied_message = _(
        "Доступ к управлению пользователями разрешён только администраторам."
    )


def _ensure_superuser_edit_allowed(actor: User, target_user: User) -> None:
    """Blocks non-superuser admins from opening edit/reset views for superuser accounts."""
    if target_user.is_superuser and not getattr(actor, "is_superuser", False):
        raise PermissionDenied(
            _("Изменять учётную запись суперпользователя может только суперпользователь.")
        )


class UserListView(LoginRequiredMixin, UserManagementMixin, View):
    """Displays filterable list of workspace users and role distribution."""

    def get(self, request: HttpRequest) -> HttpResponse:
        search = request.GET.get("q", "").strip()
        role_filter = request.GET.get("role", "").strip()
        status_filter = request.GET.get("status", "").strip()
        users_qs = UserService.list_users_filtered(
            search=search, role=role_filter, status=status_filter
        )
        page_obj = paginate_queryset(users_qs, request, setting_name="FLOWDOW_USERS_PAGE_SIZE")
        return render(
            request,
            "accounts/user_list.html",
            {
                "title": _("Пользователи и роли"),
                "active_nav": "users",
                "users": page_obj,
                "page_obj": page_obj,
                "summary": UserService.get_role_summary(),
                "role_choices": UserRole.choices,
                "search_query": search,
                "selected_role": role_filter,
                "selected_status": status_filter,
            },
        )


class UserCreateView(LoginRequiredMixin, UserManagementMixin, View):
    """Creates a new workspace user account with assigned business role."""

    def get(self, request: HttpRequest) -> HttpResponse:
        return render(
            request,
            "accounts/user_form.html",
            {
                "title": _("Новый пользователь"),
                "active_nav": "users",
                "form": AdminUserCreateForm(),
                "is_edit": False,
            },
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        form = AdminUserCreateForm(request.POST)
        if form.is_valid():
            try:
                created = UserService.create_managed_user(
                    actor=request.user,
                    username=form.cleaned_data["username"],
                    email=form.cleaned_data["email"],
                    password=form.cleaned_data["password1"],
                    role=form.cleaned_data["role"],
                    first_name=form.cleaned_data.get("first_name", ""),
                    last_name=form.cleaned_data.get("last_name", ""),
                    job_title=form.cleaned_data.get("job_title", ""),
                    phone=form.cleaned_data.get("phone", ""),
                    is_active=bool(form.cleaned_data.get("is_active", True)),
                    ip_address=get_client_ip(request),
                )
            except UserManagementError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    _("Пользователь «%(username)s» успешно создан.")
                    % {"username": created.username},
                )
                return redirect("accounts:user_list")

        return render(
            request,
            "accounts/user_form.html",
            {
                "title": _("Новый пользователь"),
                "active_nav": "users",
                "form": form,
                "is_edit": False,
            },
        )


class UserEditView(LoginRequiredMixin, UserManagementMixin, View):
    """Edits user profile details, business role, and active state."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        target_user = get_object_or_404(User, pk=pk)
        _ensure_superuser_edit_allowed(request.user, target_user)
        return render(
            request,
            "accounts/user_form.html",
            {
                "title": _("Редактирование пользователя"),
                "active_nav": "users",
                "form": AdminUserEditForm(instance=target_user),
                "target_user": target_user,
                "is_edit": True,
            },
        )

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        target_user = get_object_or_404(User, pk=pk)
        _ensure_superuser_edit_allowed(request.user, target_user)
        form = AdminUserEditForm(request.POST, instance=target_user)
        if form.is_valid():
            try:
                updated = UserService.update_managed_user(
                    actor=request.user,
                    target_user=target_user,
                    first_name=form.cleaned_data.get("first_name", ""),
                    last_name=form.cleaned_data.get("last_name", ""),
                    email=form.cleaned_data.get("email", ""),
                    job_title=form.cleaned_data.get("job_title", ""),
                    phone=form.cleaned_data.get("phone", ""),
                    role=form.cleaned_data["role"],
                    is_active=bool(form.cleaned_data.get("is_active", False)),
                    ip_address=get_client_ip(request),
                )
            except UserManagementError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    _("Данные пользователя «%(username)s» обновлены.")
                    % {"username": updated.username},
                )
                return redirect("accounts:user_list")

        return render(
            request,
            "accounts/user_form.html",
            {
                "title": _("Редактирование пользователя"),
                "active_nav": "users",
                "form": form,
                "target_user": target_user,
                "is_edit": True,
            },
        )


class UserToggleActiveView(LoginRequiredMixin, UserManagementMixin, View):
    """Toggles a user's active state via CSRF-protected POST."""

    http_method_names = ["post", "options"]

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        target_user = get_object_or_404(User, pk=pk)
        try:
            updated = UserService.toggle_user_active(
                actor=request.user,
                target_user=target_user,
                ip_address=get_client_ip(request),
            )
            msg = (
                _("Пользователь «%(username)s» активирован.")
                if updated.is_active
                else _("Пользователь «%(username)s» заблокирован.")
            )
            messages.success(request, msg % {"username": updated.username})
        except UserManagementError as exc:
            messages.error(request, str(exc))

        redirect_url = get_safe_redirect_url(
            request,
            request.POST.get("next") or request.META.get("HTTP_REFERER"),
            reverse("accounts:user_list"),
        )
        return redirect(redirect_url)


class UserPasswordResetView(LoginRequiredMixin, UserManagementMixin, View):
    """Allows an administrator to assign a new password to a managed user."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        target_user = get_object_or_404(User, pk=pk)
        _ensure_superuser_edit_allowed(request.user, target_user)
        return render(
            request,
            "accounts/user_password_reset.html",
            {
                "title": _("Сброс пароля"),
                "active_nav": "users",
                "form": AdminPasswordResetForm(target_user),
                "target_user": target_user,
            },
        )

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        target_user = get_object_or_404(User, pk=pk)
        _ensure_superuser_edit_allowed(request.user, target_user)
        form = AdminPasswordResetForm(target_user, request.POST)
        if form.is_valid():
            try:
                UserService.reset_user_password(
                    actor=request.user,
                    target_user=target_user,
                    new_password=form.cleaned_data["new_password1"],
                    ip_address=get_client_ip(request),
                )
            except UserManagementError as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(
                    request,
                    _("Пароль пользователя «%(username)s» успешно изменён.")
                    % {"username": target_user.username},
                )
                return redirect("accounts:user_list")

        return render(
            request,
            "accounts/user_password_reset.html",
            {
                "title": _("Сброс пароля"),
                "active_nav": "users",
                "form": form,
                "target_user": target_user,
            },
        )
