"""Audit service for recording, querying, and exporting compliance trails."""

import csv
import io
import json
import logging
from datetime import date
from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import Q, QuerySet
from django.utils.translation import gettext_lazy as _

from apps.core.permissions import can_view_audit_logs, require_permission

logger = logging.getLogger(__name__)
UserModel = get_user_model()

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: Any) -> str:
    """Neutralizes spreadsheet formula injection in exported CSV text values."""
    text = "" if value is None else str(value)
    if text and text[0] in FORMULA_PREFIXES:
        return f"'{text}"
    return text


class AuditService:
    """Service for creating, filtering, and exporting system and user activity audit records."""

    @classmethod
    def log(
        cls,
        action: str,
        resource_type: str,
        user: Any | None = None,
        resource_id: str = "",
        details: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> Any:
        """Safely creates an audit record while logging unexpected persistence errors."""
        from apps.audit.models import AuditLog

        log_user = user if (user and getattr(user, "is_authenticated", False)) else None

        try:
            return AuditLog.objects.create(
                user=log_user,
                action=action,
                resource_type=resource_type,
                resource_id=str(resource_id),
                details=details or {},
                ip_address=ip_address,
            )
        except Exception:
            # Audit logging must never crash primary business transactions,
            # but errors must still be visible to operators.
            logger.exception(
                "Failed to persist audit entry action=%r resource_type=%r",
                action,
                resource_type,
            )
            return None

    @classmethod
    def list_audit_logs_filtered(
        cls,
        *,
        user: Any | None = None,
        search: str = "",
        action: str = "",
        resource_type: str = "",
        actor_id: str = "",
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> QuerySet[Any]:
        """Returns audit log entries filtered by criteria and enforcing read RBAC."""
        from apps.audit.models import AuditLog

        if user is not None:
            require_permission(
                can_view_audit_logs(user),
                _("Доступ к журналу аудита разрешён только администраторам и менеджерам."),
            )

        qs = AuditLog.objects.select_related("user").order_by("-created_at", "-id")

        cleaned_search = (search or "").strip()
        if cleaned_search:
            qs = qs.filter(
                Q(action__icontains=cleaned_search)
                | Q(resource_type__icontains=cleaned_search)
                | Q(resource_id__icontains=cleaned_search)
                | Q(user__username__icontains=cleaned_search)
                | Q(user__first_name__icontains=cleaned_search)
                | Q(user__last_name__icontains=cleaned_search)
                | Q(ip_address__icontains=cleaned_search)
            )

        cleaned_action = (action or "").strip()
        if cleaned_action:
            qs = qs.filter(action=cleaned_action)

        cleaned_resource = (resource_type or "").strip()
        if cleaned_resource:
            qs = qs.filter(resource_type=cleaned_resource)

        cleaned_actor = (actor_id or "").strip()
        if cleaned_actor == "system":
            qs = qs.filter(user__isnull=True)
        elif cleaned_actor.isdigit():
            qs = qs.filter(user_id=int(cleaned_actor))

        if date_from is not None:
            qs = qs.filter(created_at__date__gte=date_from)
        if date_to is not None:
            qs = qs.filter(created_at__date__lte=date_to)

        return qs

    @classmethod
    def get_filter_options(cls) -> dict[str, list[Any]]:
        """Returns distinct actions, resource types, and user options for audit filters."""
        from apps.audit.models import AuditLog

        actions = list(
            AuditLog.objects.order_by("action").values_list("action", flat=True).distinct()
        )
        resource_types = list(
            AuditLog.objects.order_by("resource_type")
            .values_list("resource_type", flat=True)
            .distinct()
        )
        users = list(
            UserModel.objects.order_by("username").values(
                "id", "username", "first_name", "last_name"
            )
        )
        return {
            "actions": actions,
            "resource_types": resource_types,
            "users": users,
        }

    @classmethod
    def prepare_display_entries(cls, entries: Any) -> list[Any]:
        """Attaches formatted JSON details onto paginated audit entries without extra SQL."""
        result: list[Any] = []
        for entry in entries:
            details_dict = entry.details if isinstance(entry.details, dict) else {}
            entry.details_pretty = (
                json.dumps(details_dict, ensure_ascii=False, indent=2) if details_dict else ""
            )
            entry.details_preview = (
                ", ".join(f"{k}: {v}" for k, v in list(details_dict.items())[:2])
                if details_dict
                else ""
            )
            result.append(entry)
        return result

    @classmethod
    def export_audit_logs_csv(
        cls,
        *,
        user: Any,
        queryset: QuerySet[Any],
        max_rows: int = 10000,
        ip_address: str | None = None,
    ) -> str:
        """Exports filtered audit entries to a formula-safe UTF-8 BOM CSV string."""
        require_permission(
            can_view_audit_logs(user),
            _("Экспорт журнала аудита разрешён только администраторам и менеджерам."),
        )

        buffer = io.StringIO()
        buffer.write("\ufeff")
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "ID",
                "Timestamp",
                "Username",
                "Action",
                "Resource Type",
                "Resource ID",
                "IP Address",
                "Details",
            ]
        )

        for entry in queryset[:max_rows].iterator(chunk_size=500):
            username = entry.user.username if entry.user else "System"
            details_json = json.dumps(entry.details or {}, ensure_ascii=False)
            writer.writerow(
                [
                    entry.id,
                    entry.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                    _sanitize_csv_cell(username),
                    _sanitize_csv_cell(entry.action),
                    _sanitize_csv_cell(entry.resource_type),
                    _sanitize_csv_cell(entry.resource_id),
                    _sanitize_csv_cell(entry.ip_address or ""),
                    _sanitize_csv_cell(details_json),
                ]
            )

        cls.log(
            action="AUDIT_EXPORTED",
            user=user,
            resource_type="AuditLog",
            details={"max_rows": max_rows},
            ip_address=ip_address,
        )
        return buffer.getvalue()
