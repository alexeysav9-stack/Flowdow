"""First-run initial setup service, LAN token protection, and atomic admin provisioning."""

from __future__ import annotations

import logging
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError, OperationalError, connection, transaction
from django.db.models import Q
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import UserRole
from apps.audit.services import AuditService
from apps.core.models import SetupCompletion
from apps.organizations.models import Organization
from apps.organizations.services import OrganizationService

security_logger = logging.getLogger("django.security")

_TOKEN_RATE_LOCK = threading.Lock()
_TOKEN_FAILURES: dict[str, list[float]] = {}
_TOKEN_RATE_WINDOW_SEC = 300.0
_TOKEN_MAX_ATTEMPTS = 10


class SetupError(ValueError):
    """Base domain exception for initial application setup."""


class SetupAlreadyCompletedError(SetupError):
    """Raised when an active administrator already exists in the database."""


class SetupValidationError(SetupError):
    """Raised when initial setup payload fails validation."""


class SetupTokenRateLimitError(SetupError):
    """Raised when too many invalid setup token attempts occur from an IP."""


def reset_setup_token_rate_limit() -> None:
    """Clears in-memory setup token rate-limit buckets (for testing)."""
    with _TOKEN_RATE_LOCK:
        _TOKEN_FAILURES.clear()


class SetupService:
    """Coordinates secure, atomic first-run initialization of Flowdow."""

    @classmethod
    def is_web_setup_enabled(cls) -> bool:
        """Returns True when the web-based first-run setup wizard is enabled."""
        return bool(getattr(settings, "FLOWDOW_ENABLE_WEB_SETUP", False))

    @classmethod
    def has_active_admin(cls) -> bool:
        """Returns True if at least one active ADMIN or superuser exists."""
        user_model = get_user_model()
        return (
            user_model.objects.filter(is_active=True)
            .filter(Q(role=UserRole.ADMIN) | Q(is_superuser=True))
            .exists()
        )

    @classmethod
    def is_setup_required(cls) -> bool:
        """Returns True when web setup is enabled and no active admin exists yet."""
        if not cls.is_web_setup_enabled():
            return False
        return not cls.has_active_admin()

    @classmethod
    def is_direct_localhost_request(cls, request: HttpRequest) -> bool:
        """Returns True only for direct loopback TCP requests without proxy forwarding headers."""
        remote_addr = (request.META.get("REMOTE_ADDR") or "").strip()
        if remote_addr not in ("127.0.0.1", "::1"):
            return False
        if (
            request.META.get("HTTP_X_FORWARDED_FOR")
            or request.META.get("HTTP_FORWARDED")
            or request.META.get("HTTP_X_REAL_IP")
        ):
            return False
        return True

    @classmethod
    def requires_setup_token(cls, request: HttpRequest) -> bool:
        """Determines whether the current request must verify a one-time setup token."""
        profile = getattr(settings, "FLOWDOW_RUNTIME_PROFILE", "prod")
        if profile in ("desktop", "lan"):
            return not cls.is_direct_localhost_request(request)
        return True

    @classmethod
    def is_remote_setup_allowed(cls) -> bool:
        """Returns True when remote setup via one-time token is permitted."""
        profile = getattr(settings, "FLOWDOW_RUNTIME_PROFILE", "prod")
        if profile == "lan":
            return getattr(settings, "FLOWDOW_LAN_REMOTE_SETUP", "token") != "localhost_only"
        if profile == "desktop":
            return True
        return True

    @classmethod
    def _token_file_path(cls) -> Path:
        raw = getattr(settings, "FLOWDOW_SETUP_TOKEN_FILE", None)
        if raw:
            return Path(raw)
        data_dir = getattr(settings, "FLOWDOW_DATA_DIR", None)
        if data_dir:
            return Path(data_dir) / ".setup_token"
        return Path(settings.BASE_DIR) / ".flowdow_setup_token"

    @classmethod
    def ensure_setup_token(cls) -> str:
        """Returns configured or persisted one-time setup token, generating one if absent."""
        explicit = (getattr(settings, "FLOWDOW_SETUP_TOKEN", "") or "").strip()
        if explicit:
            return explicit

        token_file = cls._token_file_path()
        if token_file.is_file():
            existing = token_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 20:
                return existing

        token_file.parent.mkdir(parents=True, exist_ok=True)
        generated = secrets.token_urlsafe(32)
        try:
            fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, generated.encode("ascii"))
            finally:
                os.close(fd)
            return generated
        except FileExistsError:
            existing = token_file.read_text(encoding="utf-8").strip()
            if len(existing) >= 20:
                return existing
            tmp_file = token_file.with_name(f"{token_file.name}.tmp.{os.getpid()}")
            tmp_file.write_text(generated, encoding="ascii")
            os.replace(tmp_file, token_file)
            if os.name != "nt":
                os.chmod(token_file, 0o600)
            return generated

    @classmethod
    def clear_setup_token(cls) -> None:
        """Removes the persisted one-time setup token after initialization succeeds."""
        token_file = cls._token_file_path()
        try:
            token_file.unlink(missing_ok=True)
        except OSError:
            security_logger.warning("Could not delete setup token file at %s", token_file)

    @classmethod
    def verify_setup_token(cls, submitted_token: str, *, client_ip: str | None = None) -> bool:
        """Validates submitted setup token in constant time with per-IP brute-force protection."""
        ip_key = (client_ip or "unknown").strip() or "unknown"
        now = time.monotonic()

        with _TOKEN_RATE_LOCK:
            recent = [
                ts for ts in _TOKEN_FAILURES.get(ip_key, []) if now - ts < _TOKEN_RATE_WINDOW_SEC
            ]
            _TOKEN_FAILURES[ip_key] = recent
            if len(recent) >= _TOKEN_MAX_ATTEMPTS:
                raise SetupTokenRateLimitError(
                    _("Слишком много неверных попыток ввода токена. Повторите через 5 минут.")
                )

        expected = cls.ensure_setup_token()
        candidate = (submitted_token or "").strip()
        if candidate and secrets.compare_digest(candidate, expected):
            with _TOKEN_RATE_LOCK:
                _TOKEN_FAILURES.pop(ip_key, None)
            return True

        with _TOKEN_RATE_LOCK:
            bucket = [
                ts for ts in _TOKEN_FAILURES.get(ip_key, []) if now - ts < _TOKEN_RATE_WINDOW_SEC
            ]
            bucket.append(now)
            _TOKEN_FAILURES[ip_key] = bucket

        security_logger.warning("Rejected invalid setup token attempt from client_ip=%s", ip_key)
        return False

    @classmethod
    def _reserve_sqlite_write_lock(cls) -> None:
        """Acquires an immediate SQLite write reservation before reading admin state."""
        if connection.vendor != "sqlite":
            return
        if getattr(connection, "transaction_mode", None) == "IMMEDIATE":
            return
        with connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM core_setupcompletion WHERE singleton_key = %s",
                ["__lock_probe__"],
            )

    @classmethod
    def complete_initial_setup(
        cls,
        *,
        organization_name: str,
        username: str,
        password: str,
        email: str = "",
        ip_address: str | None = None,
    ) -> tuple[Any, Organization]:
        """Atomically provisions the primary Organization and first active ADMIN superuser."""
        cleaned_org = (organization_name or "").strip()
        cleaned_username = (username or "").strip()
        cleaned_email = (email or "").strip()

        if not cleaned_org:
            raise SetupValidationError(_("Укажите название организации."))
        if not cleaned_username:
            raise SetupValidationError(_("Укажите имя пользователя администратора."))

        if cls.has_active_admin():
            raise SetupAlreadyCompletedError(_("Первичная настройка уже выполнена."))

        user_model = get_user_model()
        candidate = user_model(username=cleaned_username, email=cleaned_email, role=UserRole.ADMIN)
        try:
            validate_password(password, user=candidate)
        except DjangoValidationError as exc:
            raise SetupValidationError(" ".join(exc.messages)) from exc

        try:
            with transaction.atomic():
                cls._reserve_sqlite_write_lock()

                if cls.has_active_admin():
                    raise SetupAlreadyCompletedError(_("Первичная настройка уже выполнена."))

                org = OrganizationService.get_or_create_default()
                if connection.vendor == "postgresql":
                    org = Organization.objects.select_for_update().get(pk=org.pk)
                    if cls.has_active_admin():
                        raise SetupAlreadyCompletedError(_("Первичная настройка уже выполнена."))

                if user_model.objects.filter(username=cleaned_username).exists():
                    raise SetupValidationError(
                        _("Пользователь с таким именем уже существует в базе данных.")
                    )

                org.name = cleaned_org
                org.save(update_fields=["name", "updated_at"])

                admin_user = user_model.objects.create_superuser(
                    username=cleaned_username,
                    email=cleaned_email,
                    password=password,
                    role=UserRole.ADMIN,
                )
                SetupCompletion.objects.create(
                    singleton_key="default",
                    initialized_by=admin_user,
                )

                AuditService.log(
                    action="SYSTEM_INITIALIZED",
                    resource_type="System",
                    user=admin_user,
                    resource_id=str(admin_user.id),
                    details={
                        "username": admin_user.username,
                        "organization_name": org.name,
                    },
                    ip_address=ip_address,
                )
        except SetupError:
            raise
        except (IntegrityError, OperationalError, DatabaseError) as exc:
            if cls.has_active_admin():
                raise SetupAlreadyCompletedError(_("Первичная настройка уже выполнена.")) from exc
            raise SetupValidationError(
                _("Не удалось завершить настройку: %(err)s") % {"err": exc}
            ) from exc

        cls.clear_setup_token()
        return admin_user, org
