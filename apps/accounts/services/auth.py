"""Authentication and user profile service helpers."""

from collections.abc import Sequence
from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction

from apps.accounts.models import User, UserRole
from apps.audit.services import AuditService

UserModel = get_user_model()


class AuthProfileService:
    """Service methods for baseline user creation, login/logout auditing, and self-profile."""

    @classmethod
    def create_user(
        cls,
        username: str,
        email: str,
        password: str,
        role: str = UserRole.OPERATOR,
        first_name: str = "",
        last_name: str = "",
        job_title: str = "",
        is_staff: bool = False,
    ) -> User:
        """Creates a new user record with encrypted password."""
        with transaction.atomic():
            return UserModel.objects.create_user(
                username=username,
                email=email,
                password=password,
                role=role,
                first_name=first_name,
                last_name=last_name,
                job_title=job_title,
                is_staff=is_staff,
            )

    @classmethod
    def record_login(cls, user: Any, *, ip_address: str | None = None) -> None:
        """Records user login event in the compliance audit trail."""
        AuditService.log(
            action="USER_LOGIN",
            user=user,
            resource_type="User",
            resource_id=str(getattr(user, "id", "")),
            details={"username": getattr(user, "username", "")},
            ip_address=ip_address,
        )

    @classmethod
    def record_logout(cls, user: Any, *, ip_address: str | None = None) -> None:
        """Records user logout event in the compliance audit trail."""
        AuditService.log(
            action="USER_LOGOUT",
            user=user,
            resource_type="User",
            resource_id=str(getattr(user, "id", "")),
            ip_address=ip_address,
        )

    @classmethod
    def update_profile(
        cls,
        user: User,
        first_name: str | None = None,
        last_name: str | None = None,
        email: str | None = None,
        job_title: str | None = None,
        phone: str | None = None,
        *,
        updated_fields: Sequence[str] | None = None,
        ip_address: str | None = None,
        record_audit: bool = False,
    ) -> User:
        """Updates user profile details."""
        if first_name is not None:
            user.first_name = first_name
        if last_name is not None:
            user.last_name = last_name
        if email is not None:
            user.email = email
        if job_title is not None:
            user.job_title = job_title
        if phone is not None:
            user.phone = phone
        user.save()

        if record_audit:
            AuditService.log(
                action="PROFILE_UPDATED",
                user=user,
                resource_type="User",
                resource_id=str(user.id),
                details={"updated_fields": list(updated_fields or [])},
                ip_address=ip_address,
            )
        return user
