"""Audit service for recording, querying, and exporting compliance trails."""

import csv
import io
import json
import logging
from datetime import date
from typing import Any

from django.contrib.auth import get_user_model
from django.db.models import Q, QuerySet
from django.utils import translation
from django.utils.translation import gettext_lazy as _

from apps.core.permissions import can_view_audit_logs, require_permission

logger = logging.getLogger(__name__)
UserModel = get_user_model()

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")

AUDIT_ACTION_LABELS: dict[str, Any] = {
    "GENERATION_BATCH_COMPLETED": _("Пакет сформирован"),
    "GENERATION_BATCH_INTERRUPTED": _("Формирование пакета прервано"),
    "DATA_SOURCE_IMPORTED": _("Таблица загружена"),
    "DATA_SOURCE_IMPORT_FAILED": _("Ошибка загрузки таблицы"),
    "DATA_SOURCE_DELETED": _("Таблица удалена"),
    "DOCUMENT_TYPE_CREATED": _("Тип документа создан"),
    "DOCUMENT_TYPE_UPDATED": _("Тип документа изменён"),
    "TEMPLATE_UPLOADED": _("Шаблон загружен"),
    "TEMPLATE_ACTIVATED": _("Версия шаблона активирована"),
    "TEMPLATE_ARCHIVED": _("Версия шаблона архивирована"),
    "MAPPING_CONFIG_SAVED": _("Правила заполнения сохранены"),
    "MAPPING_CONFIG_DELETED": _("Правила заполнения удалены"),
    "USER_CREATED": _("Пользователь создан"),
    "USER_UPDATED": _("Пользователь изменён"),
    "USER_ACTIVATED": _("Пользователь активирован"),
    "USER_DEACTIVATED": _("Пользователь отключён"),
    "USER_PASSWORD_RESET": _("Пароль сброшен"),
    "USER_LOGIN": _("Вход в систему"),
    "USER_LOGOUT": _("Выход из системы"),
    "PROFILE_UPDATED": _("Профиль обновлён"),
    "SETTINGS_UPDATED": _("Настройки организации изменены"),
    "SYSTEM_INITIALIZED": _("Система инициализирована"),
    "AUDIT_EXPORTED": _("Экспорт журнала аудита"),
}

AUDIT_RESOURCE_LABELS: dict[str, Any] = {
    "GenerationBatch": _("Пакет документов"),
    "DataSource": _("Таблица"),
    "MappingConfig": _("Правила заполнения"),
    "Template": _("Шаблон DOCX"),
    "DocumentTemplate": _("Шаблон DOCX"),
    "DocumentType": _("Тип документа"),
    "User": _("Пользователь"),
    "Organization": _("Организация"),
    "AuditLog": _("Журнал аудита"),
    "System": _("Система"),
}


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
            needle = cleaned_search.casefold()
            matched_actions = cls._matching_codes_for_query(AUDIT_ACTION_LABELS, needle)
            matched_resources = cls._matching_codes_for_query(AUDIT_RESOURCE_LABELS, needle)
            search_q = (
                Q(action__icontains=cleaned_search)
                | Q(resource_type__icontains=cleaned_search)
                | Q(resource_id__icontains=cleaned_search)
                | Q(user__username__icontains=cleaned_search)
                | Q(user__first_name__icontains=cleaned_search)
                | Q(user__last_name__icontains=cleaned_search)
                | Q(ip_address__icontains=cleaned_search)
            )
            if matched_actions:
                search_q |= Q(action__in=matched_actions)
            if matched_resources:
                search_q |= Q(resource_type__in=matched_resources)
            qs = qs.filter(search_q)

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

    @staticmethod
    def _matching_codes_for_query(labels_map: dict[str, Any], needle: str) -> list[str]:
        """Finds event or resource codes whose RU/EN human label matches the query."""
        matched: list[str] = []
        active_lang = (translation.get_language() or "ru").split("-")[0]
        candidate_langs = list(dict.fromkeys([active_lang, "ru", "en"]))
        for code, lazy_label in labels_map.items():
            for lang in candidate_langs:
                with translation.override(lang):
                    if needle in str(lazy_label).casefold():
                        matched.append(code)
                        break
        return matched

    @classmethod
    def get_action_label(cls, action: str) -> tuple[str, bool]:
        """Returns (human_label, is_known_code) for an audit action code."""
        label = AUDIT_ACTION_LABELS.get(action)
        if label is not None:
            return str(label), True
        return action, False

    @classmethod
    def get_resource_label(cls, resource_type: str) -> str:
        """Returns human-readable resource type name with graceful fallback."""
        label = AUDIT_RESOURCE_LABELS.get(resource_type)
        return str(label) if label is not None else resource_type

    @classmethod
    def get_filter_options(cls) -> dict[str, list[Any]]:
        """Returns distinct actions (with labels), resource types, and users for filters."""
        from apps.audit.models import AuditLog

        action_codes = list(
            AuditLog.objects.order_by("action").values_list("action", flat=True).distinct()
        )
        actions = [
            {
                "code": code,
                "label": (f"{label} ({code})" if is_known else code),
            }
            for code in action_codes
            for label, is_known in [cls.get_action_label(code)]
        ]
        resource_codes = list(
            AuditLog.objects.order_by("resource_type")
            .values_list("resource_type", flat=True)
            .distinct()
        )
        resource_types = [
            {
                "code": code,
                "label": (
                    f"{cls.get_resource_label(code)} ({code})"
                    if code in AUDIT_RESOURCE_LABELS
                    else code
                ),
            }
            for code in resource_codes
        ]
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
        """Attaches localized labels, target summary, and JSON details without extra SQL."""
        result: list[Any] = []
        for entry in entries:
            details_dict = entry.details if isinstance(entry.details, dict) else {}
            action_label, is_known = cls.get_action_label(entry.action)
            resource_label = cls.get_resource_label(entry.resource_type)
            entry.action_label = action_label
            entry.is_known_action = is_known
            entry.resource_label = resource_label
            entry.actor_label = (
                (entry.user.get_full_name() or entry.user.username)
                if entry.user
                else str(_("Система"))
            )
            detail_hint = ""
            for key in ("name", "template_name", "data_source", "username", "filename", "title"):
                raw_val = details_dict.get(key)
                if isinstance(raw_val, str) and raw_val.strip():
                    detail_hint = raw_val.strip()[:50]
                    break
            id_suffix = f" #{entry.resource_id}" if entry.resource_id else ""
            hint_suffix = f" — {detail_hint}" if detail_hint else ""
            entry.target_label = f"{resource_label}{id_suffix}{hint_suffix}"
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
