"""Business admin user management service operations and RBAC invariants."""

from typing import Any

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User, UserRole
from apps.audit.services import AuditService
from apps.core.permissions import can_manage_users, require_permission

UserModel = get_user_model()


class UserManagementError(ValueError):
    """Domain validation error raised when a user management invariant is violated."""


class UserManagementService:
    """Service methods for listing, creating, updating, toggling, and resetting users."""

    @classmethod
    def list_users_filtered(
        cls,
        *,
        search: str = "",
        role: str = "",
        status: str = "",
    ) -> QuerySet[User]:
        """Returns users filtered by search term, role, and active status."""
        qs = UserModel.objects.all().order_by("-is_active", "username")

        cleaned_search = (search or "").strip()
        if cleaned_search:
            qs = qs.filter(
                Q(username__icontains=cleaned_search)
                | Q(email__icontains=cleaned_search)
                | Q(first_name__icontains=cleaned_search)
                | Q(last_name__icontains=cleaned_search)
                | Q(job_title__icontains=cleaned_search)
            )

        cleaned_role = (role or "").strip()
        if cleaned_role in UserRole.values:
            qs = qs.filter(role=cleaned_role)

        cleaned_status = (status or "").strip().lower()
        if cleaned_status == "active":
            qs = qs.filter(is_active=True)
        elif cleaned_status == "inactive":
            qs = qs.filter(is_active=False)

        return qs

    @classmethod
    def get_role_summary(cls) -> dict[str, int]:
        """Aggregates user counts by status and business role in a single query."""
        stats = UserModel.objects.aggregate(
            total=Count("id"),
            active=Count("id", filter=Q(is_active=True)),
            inactive=Count("id", filter=Q(is_active=False)),
            admins=Count("id", filter=Q(role=UserRole.ADMIN) | Q(is_superuser=True)),
            managers=Count("id", filter=Q(role=UserRole.MANAGER, is_superuser=False)),
            operators=Count("id", filter=Q(role=UserRole.OPERATOR, is_superuser=False)),
            viewers=Count("id", filter=Q(role=UserRole.VIEWER, is_superuser=False)),
        )
        return {key: int(value or 0) for key, value in stats.items()}

    @classmethod
    def _ensure_actor_can_manage(cls, actor: Any, target_user: User | None = None) -> None:
        """Enforces admin RBAC and prevents non-superusers from modifying superuser accounts."""
        require_permission(
            can_manage_users(actor),
            _("Управлять пользователями может только администратор."),
        )
        if (
            target_user is not None
            and target_user.is_superuser
            and not getattr(actor, "is_superuser", False)
        ):
            raise PermissionDenied(
                _("Изменять учётную запись суперпользователя может только суперпользователь.")
            )

    @classmethod
    def _ensure_safe_admin_invariants(
        cls,
        actor: Any,
        target_user: User,
        *,
        new_role: str,
        new_is_active: bool,
    ) -> None:
        """Prevents self-lockout, self-demotion, and removal of the last active admin."""
        actor_pk = getattr(actor, "pk", None)
        is_self = actor_pk is not None and target_user.pk == actor_pk

        if is_self and not new_is_active:
            raise UserManagementError(_("Нельзя деактивировать собственную учётную запись."))

        if (
            is_self
            and target_user.role == UserRole.ADMIN
            and new_role != UserRole.ADMIN
            and not target_user.is_superuser
        ):
            raise UserManagementError(_("Нельзя понизить собственную роль администратора."))

        was_active_admin = target_user.is_active and (
            target_user.role == UserRole.ADMIN or target_user.is_superuser
        )
        remains_active_admin = new_is_active and (
            new_role == UserRole.ADMIN or target_user.is_superuser
        )
        if was_active_admin and not remains_active_admin:
            has_other_admin = (
                UserModel.objects.filter(is_active=True)
                .filter(Q(role=UserRole.ADMIN) | Q(is_superuser=True))
                .exclude(pk=target_user.pk)
                .exists()
            )
            if not has_other_admin:
                raise UserManagementError(
                    _("В системе должен оставаться хотя бы один активный администратор.")
                )

    @classmethod
    def create_managed_user(
        cls,
        *,
        actor: Any,
        username: str,
        email: str,
        password: str,
        role: str = UserRole.OPERATOR,
        first_name: str = "",
        last_name: str = "",
        job_title: str = "",
        phone: str = "",
        is_active: bool = True,
        ip_address: str | None = None,
    ) -> User:
        """Creates a user from the business admin UI with RBAC checks and audit logging."""
        cls._ensure_actor_can_manage(actor)
        if role not in UserRole.values:
            raise UserManagementError(_("Указана недопустимая роль пользователя."))

        candidate = UserModel(
            username=username,
            email=email,
            first_name=first_name,
            last_name=last_name,
            role=role,
            job_title=job_title,
            phone=phone,
        )
        try:
            validate_password(password, user=candidate)
        except DjangoValidationError as exc:
            raise UserManagementError(" ".join(exc.messages)) from exc

        with transaction.atomic():
            user = UserModel.objects.create_user(
                username=username,
                email=email,
                password=password,
                role=role,
                first_name=first_name,
                last_name=last_name,
                job_title=job_title,
                phone=phone,
                is_active=is_active,
                is_staff=False,
                is_superuser=False,
            )

        AuditService.log(
            action="USER_CREATED",
            user=actor,
            resource_type="User",
            resource_id=str(user.id),
            details={"username": user.username, "role": user.role, "is_active": user.is_active},
            ip_address=ip_address,
        )
        return user

    @classmethod
    def update_managed_user(
        cls,
        *,
        actor: Any,
        target_user: User,
        first_name: str,
        last_name: str,
        email: str,
        job_title: str,
        phone: str,
        role: str,
        is_active: bool,
        ip_address: str | None = None,
    ) -> User:
        """Updates a managed user's profile, role, and active status safely with audit logging."""
        cls._ensure_actor_can_manage(actor, target_user)
        if role not in UserRole.values:
            raise UserManagementError(_("Указана недопустимая роль пользователя."))

        with transaction.atomic():
            managed_user = UserModel.objects.get(pk=target_user.pk)
            cls._ensure_safe_admin_invariants(
                actor,
                managed_user,
                new_role=role,
                new_is_active=is_active,
            )
            previous_role = managed_user.role
            previous_active = managed_user.is_active

            changed_fields: list[str] = []
            updates = {
                "first_name": first_name,
                "last_name": last_name,
                "email": email,
                "job_title": job_title,
                "phone": phone,
                "role": role,
                "is_active": is_active,
            }
            for field_name, new_value in updates.items():
                if getattr(managed_user, field_name) != new_value:
                    setattr(managed_user, field_name, new_value)
                    changed_fields.append(field_name)

            if changed_fields:
                managed_user.save(update_fields=changed_fields)

        if changed_fields:
            details: dict[str, Any] = {
                "username": managed_user.username,
                "updated_fields": changed_fields,
            }
            if previous_role != managed_user.role:
                details["previous_role"] = previous_role
                details["new_role"] = managed_user.role
            if previous_active != managed_user.is_active:
                details["is_active"] = managed_user.is_active

            AuditService.log(
                action="USER_UPDATED",
                user=actor,
                resource_type="User",
                resource_id=str(managed_user.id),
                details=details,
                ip_address=ip_address,
            )
        return managed_user

    @classmethod
    def toggle_user_active(
        cls,
        *,
        actor: Any,
        target_user: User,
        ip_address: str | None = None,
    ) -> User:
        """Toggles a user's active status while protecting self and the last active admin."""
        cls._ensure_actor_can_manage(actor, target_user)
        new_is_active = not target_user.is_active

        with transaction.atomic():
            cls._ensure_safe_admin_invariants(
                actor,
                target_user,
                new_role=target_user.role,
                new_is_active=new_is_active,
            )
            target_user.is_active = new_is_active
            target_user.save(update_fields=["is_active"])

        AuditService.log(
            action="USER_ACTIVATED" if new_is_active else "USER_DEACTIVATED",
            user=actor,
            resource_type="User",
            resource_id=str(target_user.id),
            details={"username": target_user.username, "is_active": new_is_active},
            ip_address=ip_address,
        )
        return target_user

    @classmethod
    def reset_user_password(
        cls,
        *,
        actor: Any,
        target_user: User,
        new_password: str,
        ip_address: str | None = None,
    ) -> User:
        """Resets a managed user's password after validation and logs the security event."""
        cls._ensure_actor_can_manage(actor, target_user)
        try:
            validate_password(new_password, user=target_user)
        except DjangoValidationError as exc:
            raise UserManagementError(" ".join(exc.messages)) from exc

        with transaction.atomic():
            target_user.set_password(new_password)
            target_user.save(update_fields=["password"])

        AuditService.log(
            action="USER_PASSWORD_RESET",
            user=actor,
            resource_type="User",
            resource_id=str(target_user.id),
            details={"username": target_user.username},
            ip_address=ip_address,
        )
        return target_user
