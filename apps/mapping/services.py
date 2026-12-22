"""Service layer for variable mapping, data validation, and system variables."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery, prefetch_related_objects
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.services import AuditService
from apps.core.date_formats import DATE_FORMAT_STRFTIME_MAP, resolve_date_strftime
from apps.core.permissions import (
    MappingPermissionMixin,
    can_delete_mapping_config,
    can_manage_mappings,
    can_view_data_source,
    can_view_mapping_config,
    require_permission,
    scope_data_sources,
    scope_mapping_configs,
)
from apps.core.value_formats import ValueFormat, format_variable
from apps.data_sources.models import DataSource, DataSourceStatus
from apps.mapping.models import MappingConfig, MappingRule
from apps.mapping.variables import column_fields
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template, TemplateStatus

UserModel = get_user_model()


class MappingValidationError(Exception):
    """Raised when mapping configuration or record data fails validation."""

    pass


__all__ = [
    "DATE_FORMAT_STRFTIME_MAP",
    "MappingPermissionMixin",
    "MappingReadinessStatus",
    "MappingService",
    "MappingValidationError",
    "can_manage_mappings",
    "get_system_variables",
    "resolve_date_strftime",
]


@dataclass(frozen=True)
class MappingReadinessStatus:
    """Unified readiness state for a MappingConfig across dashboard, lists, and wizard."""

    is_valid: bool
    errors: tuple[str, ...]
    needs_template_update: bool
    active_template: Template | None
    badge_label: str
    action_label: str
    action_kind: str  # "ready" | "migrate_v2" | "fix_rules"


def get_system_variables(
    extra_context: dict[str, Any] | None = None,
    *,
    date_format: str | None = None,
) -> dict[str, str]:
    """Generates standard, safe system variables available to any template.

    Never executes arbitrary user code or allows system shell access.
    """
    now = timezone.now()
    strftime_pattern = resolve_date_strftime(date_format)
    system_vars = {
        "current_date": now.strftime(strftime_pattern),
        "current_date_iso": now.strftime("%Y-%m-%d"),
        "current_datetime": now.strftime(f"{strftime_pattern} %H:%M"),
        "current_datetime_iso": now.strftime("%Y-%m-%d %H:%M:%S"),
        "current_year": str(now.year),
        "current_month": f"{now.month:02d}",
        "current_day": f"{now.day:02d}",
        "system_platform": "Flowdow",
    }
    if extra_context:
        system_vars.update(extra_context)
    return system_vars


class MappingValidationService:
    """Validates mapping configurations and builds verified record contexts."""

    @classmethod
    def validate_rules(
        cls,
        template_variables: list[str],
        mapping_rules: dict[str, dict],
        data_columns: list[str],
    ) -> tuple[bool, list[str]]:
        """Backwards-compatible rule validation.

        Returns (is_valid, list_of_error_messages).
        """
        errors = []
        available_columns = set(data_columns)
        system_vars = get_system_variables()

        for var in template_variables:
            if var in system_vars and var not in mapping_rules:
                # System variable automatically resolved
                continue

            rule = mapping_rules.get(var)
            if not rule:
                errors.append(f"Variable '{var}' has no assigned mapping rule.")
                continue

            target_col = rule.get("column") or rule.get("source_column")
            default_val = rule.get("default") or rule.get("default_value")
            is_required = rule.get("required", True)

            if target_col and target_col not in available_columns:
                errors.append(f"Variable '{var}' maps to unknown column '{target_col}'.")
            elif not target_col and not default_val and is_required:
                if var in system_vars:
                    continue
                errors.append(
                    f"Required variable '{var}' has neither a column mapping nor a default value."
                )

        return len(errors) == 0, errors

    @classmethod
    def _validate_base_resources(cls, mapping_config: MappingConfig) -> tuple[bool, list[str]]:
        """Validates linked template and data source without querying mapping rules."""
        errors: list[str] = []
        template = mapping_config.template
        data_source = mapping_config.data_source

        if not template:
            errors.append(_("В конфигурации маппинга отсутствует ссылка на шаблон."))
            return False, errors

        if template.status != TemplateStatus.ACTIVE:
            errors.append(
                _("Шаблон «%(name)s» v%(ver)d не активен (текущий статус: %(status)s).")
                % {
                    "name": template.name,
                    "ver": template.version,
                    "status": template.get_status_display(),
                }
            )

        if not template.file:
            errors.append(_("Файл шаблона отсутствует."))

        if not data_source:
            errors.append(_("В конфигурации маппинга отсутствует источник данных."))
            return False, errors

        if data_source.status != DataSourceStatus.READY:
            errors.append(
                _(
                    "Источник данных «%(name)s» не готов к использованию (текущий статус: %(status)s)."
                )
                % {"name": data_source.name, "status": data_source.get_status_display()}
            )

        return True, errors

    @classmethod
    def validate_mapping_config(cls, mapping_config: MappingConfig) -> tuple[bool, list[str]]:
        """Performs complete validation on a MappingConfig.

        Returns (is_valid, list_of_errors).
        """
        has_resources, errors = cls._validate_base_resources(mapping_config)
        if not has_resources:
            return False, errors

        template = mapping_config.template
        data_source = mapping_config.data_source

        # 3. Variable coverage checks
        rules_dict = mapping_config.get_rules_dict()
        available_columns = set(data_source.headers)
        system_vars = get_system_variables()

        for var in template.detected_variables:
            if var in system_vars and var not in rules_dict:
                continue

            rule = rules_dict.get(var)
            if not rule:
                errors.append(
                    _("Переменная шаблона «%(var)s» не имеет настроенного правила маппинга.")
                    % {"var": var}
                )
                continue

            src_col = rule.get("source_column", "").strip()
            def_val = rule.get("default_value", "").strip()
            is_req = rule.get("required", True)

            if src_col and src_col not in available_columns:
                errors.append(
                    _(
                        "Переменная «%(var)s» сопоставлена с отсутствующей в источнике колонкой «%(col)s»."
                    )
                    % {"var": var, "col": src_col}
                )
            elif not src_col and not def_val and is_req:
                if var in system_vars:
                    continue
                errors.append(
                    _(
                        "Обязательная переменная «%(var)s» не имеет привязки к колонке или значения по умолчанию."
                    )
                    % {"var": var}
                )

        return len(errors) == 0, errors

    @classmethod
    def _resolve_active_template_ref(
        cls,
        mapping_config: MappingConfig,
        active_templates_by_doc_type: dict[int, Template] | None,
    ) -> Template | None:
        template = mapping_config.template
        if template is None or template.status == TemplateStatus.ACTIVE:
            return None
        if hasattr(mapping_config, "_active_template_id"):
            active_id = getattr(mapping_config, "_active_template_id", None)
            active_ver = getattr(mapping_config, "_active_template_version", None)
            if active_id is not None and active_ver is not None:
                return Template(
                    pk=active_id,
                    document_type_id=template.document_type_id,
                    version=active_ver,
                )
            return None
        if active_templates_by_doc_type is not None:
            return active_templates_by_doc_type.get(template.document_type_id)
        return (
            Template.objects.filter(
                document_type_id=template.document_type_id,
                status=TemplateStatus.ACTIVE,
            )
            .order_by("-version")
            .first()
        )

    @classmethod
    def get_readiness_status(
        cls,
        mapping_config: MappingConfig,
        *,
        active_templates_by_doc_type: dict[int, Template] | None = None,
        check_rules: bool = True,
        system_vars: dict[str, str] | None = None,
    ) -> MappingReadinessStatus:
        """Evaluates mapping readiness and resolves the recommended recovery action."""
        if check_rules:
            is_valid, errors = cls.validate_mapping_config(mapping_config)
        else:
            has_resources, errors = cls._validate_base_resources(mapping_config)
            if has_resources and not errors:
                sys_vars = system_vars if system_vars is not None else get_system_variables()
                template = mapping_config.template
                rules_count = getattr(mapping_config, "_rules_count", None)
                broken_rules = getattr(mapping_config, "_broken_required_rules", 0) or 0
                if broken_rules > 0 or (
                    rules_count == 0
                    and template is not None
                    and any(var not in sys_vars for var in template.detected_variables)
                ):
                    errors.append(
                        _("Не все переменные шаблона имеют настроенные правила маппинга.")
                    )
            is_valid = has_resources and not errors
        template = mapping_config.template
        active_template = cls._resolve_active_template_ref(
            mapping_config, active_templates_by_doc_type
        )
        if not is_valid and active_template is not None:
            return MappingReadinessStatus(
                is_valid=False,
                errors=tuple(str(err) for err in errors),
                needs_template_update=True,
                active_template=active_template,
                badge_label=str(_("Нужна новая версия")),
                action_label=str(
                    _("Создать схему для v%(ver)d") % {"ver": active_template.version}
                ),
                action_kind="migrate_v2",
            )
        if not is_valid:
            return MappingReadinessStatus(
                is_valid=False,
                errors=tuple(str(err) for err in errors),
                needs_template_update=False,
                active_template=None,
                badge_label=str(_("Требует настройки")),
                action_label=str(_("Исправить схему")),
                action_kind="fix_rules",
            )
        return MappingReadinessStatus(
            is_valid=True,
            errors=(),
            needs_template_update=False,
            active_template=template,
            badge_label=str(_("Готова")),
            action_label=str(_("Сформировать")),
            action_kind="ready",
        )

    @classmethod
    def attach_readiness_statuses(
        cls,
        mappings: Iterable[MappingConfig],
        *,
        check_rules: bool = True,
    ) -> list[MappingConfig]:
        """Attaches MappingReadinessStatus onto each mapping in bounded queries."""
        items = list(mappings)
        if check_rules:
            needing_rules = [
                m
                for m in items
                if m.template_id
                and m.data_source_id
                and "rules" not in getattr(m, "_prefetched_objects_cache", {})
            ]
            if needing_rules:
                prefetch_related_objects(needing_rules, "rules")
        inactive_doc_type_ids = {
            m.template.document_type_id
            for m in items
            if m.template_id
            and m.template.status != TemplateStatus.ACTIVE
            and not hasattr(m, "_active_template_id")
        }
        active_by_doc_type: dict[int, Template] = {}
        if inactive_doc_type_ids:
            for tpl in Template.objects.filter(
                document_type_id__in=inactive_doc_type_ids,
                status=TemplateStatus.ACTIVE,
            ).order_by("-version"):
                active_by_doc_type.setdefault(tpl.document_type_id, tpl)
        system_vars = get_system_variables() if not check_rules else None
        for mapping in items:
            mapping.readiness = cls.get_readiness_status(
                mapping,
                active_templates_by_doc_type=active_by_doc_type,
                check_rules=check_rules,
                system_vars=system_vars,
            )
        return items

    @classmethod
    def evaluate_record_context(
        cls,
        mapping_config: MappingConfig,
        record_data: dict[str, Any],
        row_number: int = 1,
        *,
        rules_dict: dict[str, dict[str, Any]] | None = None,
        template_vars: list[str] | tuple[str, ...] | None = None,
        system_vars: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, str]]]:
        """Constructs rendering context and returns structured per-variable issues."""
        issues: list[dict[str, str]] = []
        context: dict[str, Any] = (
            dict(system_vars)
            if system_vars is not None
            else get_system_variables(date_format=OrganizationService.get_effective_date_format())
        )
        effective_rules = rules_dict if rules_dict is not None else mapping_config.get_rules_dict()
        effective_vars = (
            template_vars
            if template_vars is not None
            else mapping_config.template.detected_variables
        )

        for var in effective_vars:
            rule = effective_rules.get(var)
            if not rule:
                if var in context:
                    # Satisfied by system variable
                    continue
                issues.append(
                    {
                        "variable": str(var),
                        "source_column": "",
                        "message": str(
                            _("Строка %(row)d: отсутствует правило для переменной «%(var)s».")
                            % {"row": row_number, "var": var}
                        ),
                    }
                )
                continue

            src_col = rule.get("source_column", "").strip()
            def_val = rule.get("default_value", "").strip()
            is_req = rule.get("required", True)

            val = ""
            if src_col:
                raw_val = record_data.get(src_col, "")
                val = str(raw_val).strip() if raw_val is not None else ""

            if not val and def_val:
                val = def_val

            if not val and var in context:
                val = context[var]

            if val:
                try:
                    val = format_variable(val, rule.get("value_format", ValueFormat.SOURCE))
                except ValueError:
                    issues.append(
                        {
                            "variable": str(var),
                            "source_column": src_col,
                            "message": str(
                                _(
                                    "Строка %(row)d: значение «%(var)s» не соответствует выбранному формату."
                                )
                                % {"row": row_number, "var": var}
                            ),
                        }
                    )

            if not val and is_req:
                issues.append(
                    {
                        "variable": str(var),
                        "source_column": src_col,
                        "message": str(
                            _(
                                "Строка %(row)d: обязательное поле «%(var)s» (колонка «%(col)s») не заполнено."
                            )
                            % {"row": row_number, "var": var, "col": src_col or _("по умолчанию")}
                        ),
                    }
                )

            context[var] = val

        return context, issues

    @classmethod
    def build_record_context(
        cls,
        mapping_config: MappingConfig,
        record_data: dict[str, Any],
        row_number: int = 1,
        *,
        rules_dict: dict[str, dict[str, Any]] | None = None,
        template_vars: list[str] | tuple[str, ...] | None = None,
        system_vars: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], list[str]]:
        """Constructs rendering context for a single record row.

        Accepts precomputed rules_dict, template_vars, and system_vars to avoid
        repeating database queries and context construction during batch runs.
        """
        context, issues = cls.evaluate_record_context(
            mapping_config,
            record_data,
            row_number=row_number,
            rules_dict=rules_dict,
            template_vars=template_vars,
            system_vars=system_vars,
        )
        return context, [issue["message"] for issue in issues]


class MappingService:
    """Service managing MappingConfig and MappingRule entities."""

    @staticmethod
    def with_active_template_annotations(qs: QuerySet[MappingConfig]) -> QuerySet[MappingConfig]:
        """Annotates active template id/version per document type without extra SQL queries."""
        active_template_sq = Template.objects.filter(
            document_type_id=OuterRef("template__document_type_id"),
            status=TemplateStatus.ACTIVE,
        ).order_by("-version")
        return qs.annotate(
            _active_template_id=Subquery(active_template_sq.values("id")[:1]),
            _active_template_version=Subquery(active_template_sq.values("version")[:1]),
        )

    @classmethod
    def detail_queryset(cls) -> QuerySet[MappingConfig]:
        """Returns queryset for mapping detail view with prefetched rules and active template info."""
        return cls.with_active_template_annotations(
            MappingConfig.objects.select_related(
                "template", "data_source", "template__document_type", "created_by"
            ).prefetch_related("rules")
        )

    @classmethod
    def list_for_user(
        cls,
        user: Any,
        *,
        search: str = "",
        status_filter: str = "",
    ) -> QuerySet[MappingConfig]:
        """Returns mapping configs accessible to user optionally filtered by search and readiness."""
        sys_var_names = sorted(get_system_variables().keys())
        base_qs = cls.with_active_template_annotations(
            MappingConfig.objects.select_related(
                "template", "data_source", "template__document_type", "created_by"
            ).annotate(
                _rules_count=Count("rules", distinct=True),
                _broken_required_rules=Count(
                    "rules",
                    filter=Q(
                        rules__required=True,
                        rules__source_column="",
                        rules__default_value="",
                    )
                    & ~Q(rules__template_variable__in=sys_var_names),
                    distinct=True,
                ),
            )
        )
        qs = scope_mapping_configs(base_qs, user).order_by("-created_at")
        cleaned = (search or "").strip()
        if cleaned:
            qs = qs.filter(
                Q(name__icontains=cleaned)
                | Q(description__icontains=cleaned)
                | Q(template__name__icontains=cleaned)
                | Q(data_source__name__icontains=cleaned)
            )
        normalized_status = (status_filter or "").strip().lower()
        if normalized_status in ("needs_setup", "ready"):
            needs_setup_q = (
                ~Q(template__status=TemplateStatus.ACTIVE)
                | Q(template__file="")
                | ~Q(data_source__status=DataSourceStatus.READY)
                | Q(_broken_required_rules__gt=0)
                | (Q(_rules_count=0) & ~Q(template__detected_variables=[]))
            )
            qs = (
                qs.filter(needs_setup_q)
                if normalized_status == "needs_setup"
                else qs.exclude(needs_setup_q)
            )
        return qs

    @staticmethod
    def _find_suggested_column(var: str, data_columns: list[str], *, is_system: bool) -> str:
        """Finds exact or separator/case-normalized matching column header."""
        if is_system or not data_columns:
            return ""
        if var in data_columns:
            return var
        norm_var = re.sub(r"[\s_-]+", "", var).casefold()
        if not norm_var:
            return ""
        for col in data_columns:
            if re.sub(r"[\s_-]+", "", col).casefold() == norm_var:
                return col
        return ""

    @staticmethod
    def build_prefill_mapping_url(user: Any | None = None) -> str:
        """Builds mapping:create URL prefilled with the newest active template and ready table."""
        base_url = reverse("mapping:create")
        latest_tpl = (
            Template.objects.filter(status=TemplateStatus.ACTIVE)
            .order_by("-updated_at", "-id")
            .values_list("pk", flat=True)
            .first()
        )
        ds_qs = DataSource.objects.filter(status=DataSourceStatus.READY)
        if user is not None:
            ds_qs = scope_data_sources(ds_qs, user)
        latest_ds = ds_qs.order_by("-created_at", "-id").values_list("pk", flat=True).first()
        params: dict[str, int] = {}
        if latest_tpl:
            params["template_id"] = latest_tpl
        if latest_ds:
            params["data_source_id"] = latest_ds
        if params:
            return f"{base_url}?{urlencode(params)}"
        return base_url

    @staticmethod
    def build_default_mapping_name(template: Template, data_source: DataSource) -> str:
        """Builds a localized default mapping name from template document type and dataset."""
        doc_type_name = getattr(getattr(template, "document_type", None), "name", template.name)
        return str(
            _("Маппинг: %(doc_type)s — %(data_source)s")
            % {
                "doc_type": doc_type_name,
                "data_source": data_source.name,
            }
        )

    @staticmethod
    def get_column_samples(data_source: DataSource | None) -> dict[str, str]:
        """Collects first non-empty preview cell value per column using DataSourceService."""
        if not data_source:
            return {}
        from apps.data_sources.services import DataSourceService

        sample_rows = DataSourceService.get_preview_records(data_source, limit=3)
        samples: dict[str, str] = {}
        for col in (data_source.headers or [])[:200]:
            sample_val = ""
            for row in sample_rows:
                raw = row.get(col)
                if raw is not None and str(raw).strip():
                    sample_val = str(raw).strip()[:80]
                    break
            samples[col] = sample_val
        return samples

    @classmethod
    def resolve_selection_for_user(
        cls,
        *,
        user: Any,
        template_id: str | None,
        data_source_id: str | None,
    ) -> tuple[Template | None, DataSource | None]:
        """Resolves active Template and authorized READY DataSource for mapping UI."""
        selected_template = None
        selected_data_source = None

        if template_id and str(template_id).isdigit():
            selected_template = (
                Template.objects.select_related("document_type")
                .filter(pk=int(template_id), status=TemplateStatus.ACTIVE)
                .first()
            )

        if data_source_id and str(data_source_id).isdigit():
            ds_candidate = DataSource.objects.filter(pk=int(data_source_id)).first()
            if ds_candidate is not None:
                require_permission(
                    can_view_data_source(user, ds_candidate),
                    _("Недостаточно прав для использования выбранного источника данных."),
                )
                if ds_candidate.status == DataSourceStatus.READY:
                    selected_data_source = ds_candidate

        return selected_template, selected_data_source

    @classmethod
    def inspect_template_dependents(
        cls,
        template: Template | None,
        *,
        user: Any,
    ) -> tuple[list[MappingConfig], int, int]:
        """Returns (visible_mappings, hidden_count, total_count) respecting RBAC isolation."""
        if template is None:
            return [], 0, 0
        all_qs = (
            MappingConfig.objects.filter(template=template)
            .select_related("template", "template__document_type", "data_source", "created_by")
            .order_by("name", "id")
        )
        total_count = all_qs.count()
        if total_count == 0:
            return [], 0, 0
        scoped = scope_mapping_configs(all_qs, user)
        visible = [m for m in scoped if can_view_mapping_config(user, m)]
        hidden_count = max(0, total_count - len(visible))
        return visible, hidden_count, total_count

    @classmethod
    def build_migration_payload(
        cls,
        *,
        source_mapping: MappingConfig,
        target_template: Template,
        user: Any,
    ) -> dict[str, Any]:
        """Builds a prefilled builder payload migrating compatible rules to target_template."""
        require_permission(
            can_manage_mappings(user) and can_view_mapping_config(user, source_mapping),
            _("Недостаточно прав для переноса выбранной схемы сопоставления."),
        )
        data_source = source_mapping.data_source
        require_permission(
            can_view_data_source(user, data_source),
            _("Недостаточно прав для использования таблицы данных исходной схемы."),
        )
        payload = cls.build_preview_payload(
            template=target_template,
            data_source=data_source,
            existing_config=source_mapping,
        )
        old_vars = set(source_mapping.template.detected_variables or [])
        new_vars = list(target_template.detected_variables or [])
        new_var_set = set(new_vars)
        added_vars = [v for v in new_vars if v not in old_vars]
        removed_vars = [
            v for v in (source_mapping.template.detected_variables or []) if v not in new_var_set
        ]
        for row in payload["rows"]:
            row["is_new_in_v2"] = row["name"] in added_vars
        version_suffix = f" (v{target_template.version})"
        base_name = source_mapping.name[: max(1, 200 - len(version_suffix))]
        payload["auto_name"] = f"{base_name}{version_suffix}"
        payload["migration"] = {
            "source_mapping": source_mapping,
            "source_template": source_mapping.template,
            "target_template": target_template,
            "added_variables": added_vars,
            "removed_variables": removed_vars,
            "carried_variables": [v for v in new_vars if v in old_vars],
        }
        return payload

    @classmethod
    def build_preview_payload(
        cls,
        *,
        template: Template | None,
        data_source: DataSource | None,
        existing_config: MappingConfig | None = None,
    ) -> dict[str, Any]:
        """Builds variable-to-column preview rows, sample cell values, and metadata."""
        template_variables = template.detected_variables if template else []
        data_columns = data_source.headers if data_source else []
        system_vars = get_system_variables()
        sample_values = cls.get_column_samples(data_source)
        existing_rules = existing_config.get_rules_dict() if existing_config else {}

        fields = column_fields(data_columns, set(system_vars))
        variable_rows = []
        for var in template_variables:
            is_sys = var in system_vars
            saved_rule = existing_rules.get(var)
            suggested_col = fields.get(var) or cls._find_suggested_column(
                var, data_columns, is_system=is_sys
            )
            if saved_rule:
                chosen_col = (
                    saved_rule.get("source_column", "")
                    if saved_rule.get("source_column", "") in data_columns
                    else ""
                )
                def_val = saved_rule.get("default_value", "")
                is_req = bool(saved_rule.get("required", not is_sys))
            else:
                chosen_col = suggested_col
                def_val = ""
                is_req = not is_sys

            variable_rows.append(
                {
                    "name": var,
                    "is_system": is_sys,
                    "source_column": chosen_col,
                    "suggested_column": suggested_col,
                    "default_value": def_val,
                    "value_format": (saved_rule or {}).get("value_format", ValueFormat.SOURCE),
                    "required": is_req,
                }
            )

        auto_name = (
            cls.build_default_mapping_name(template, data_source)
            if template and data_source
            else ""
        )
        return {
            "auto_name": auto_name,
            "template_variables": template_variables,
            "data_columns": data_columns,
            "sample_values": sample_values,
            "row_count": data_source.row_count if data_source else 0,
            "system_variables": sorted(system_vars.keys()),
            "rows": variable_rows,
        }

    @staticmethod
    def build_rows_from_post(
        *,
        template: Template | None,
        post_data: Any,
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """Reconstructs matrix preview rows from POST payload when form validation fails."""
        template_variables = template.detected_variables if template else []
        system_vars = get_system_variables()
        rows: list[dict[str, Any]] = []
        for var in template_variables:
            rows.append(
                {
                    "name": var,
                    "is_system": var in system_vars,
                    "source_column": post_data.get(f"col_{var}", "").strip(),
                    "default_value": post_data.get(f"def_{var}", "").strip(),
                    "value_format": post_data.get(f"fmt_{var}", ValueFormat.SOURCE),
                    "required": post_data.get(f"req_{var}") == "on",
                }
            )
        return template_variables, rows

    @staticmethod
    def extract_rules_from_post(template: Template, post_data: Any) -> list[dict[str, Any]]:
        """Extracts normalized MappingRule payloads from submitted builder POST data."""
        return [
            {
                "template_variable": var,
                "source_column": post_data.get(f"col_{var}", "").strip(),
                "default_value": post_data.get(f"def_{var}", "").strip(),
                "value_format": post_data.get(f"fmt_{var}", ValueFormat.SOURCE),
                "required": post_data.get(f"req_{var}") == "on",
            }
            for var in template.detected_variables
        ]

    @classmethod
    def create_or_update_mapping_config(
        cls,
        name: str,
        template: Template,
        data_source: DataSource,
        rules_data: list[dict[str, Any]],
        user: Any | None = None,
        description: str = "",
        config_id: int | None = None,
    ) -> MappingConfig:
        """Saves a MappingConfig and its associated MappingRules in an atomic transaction."""
        if user is not None:
            require_permission(
                can_manage_mappings(user),
                _("У вашей роли недостаточно прав для создания или изменения схем сопоставления."),
            )
            require_permission(
                can_view_data_source(user, data_source),
                _("Недостаточно прав для использования выбранного источника данных."),
            )

        with transaction.atomic():
            if config_id:
                mapping_config = MappingConfig.objects.select_for_update().get(pk=config_id)
                if user is not None:
                    require_permission(
                        can_delete_mapping_config(user, mapping_config),
                        _("Недостаточно прав для изменения этой схемы сопоставления."),
                    )
                mapping_config.name = name
                mapping_config.template = template
                mapping_config.data_source = data_source
                mapping_config.description = description
                mapping_config.save()
                mapping_config.rules.all().delete()
            else:
                mapping_config = MappingConfig.objects.create(
                    name=name,
                    template=template,
                    data_source=data_source,
                    description=description,
                    created_by=user
                    if (user and getattr(user, "is_authenticated", False))
                    else None,
                )

            # Persist MappingRules
            rules_to_create = []
            for item in rules_data:
                var_name = item.get("template_variable", "").strip()
                if not var_name:
                    continue
                rules_to_create.append(
                    MappingRule(
                        mapping_config=mapping_config,
                        template_variable=var_name,
                        source_column=item.get("source_column", "").strip(),
                        default_value=item.get("default_value", "").strip(),
                        value_format=ValueFormat(item.get("value_format", ValueFormat.SOURCE)),
                        required=bool(item.get("required", True)),
                    )
                )

            if rules_to_create:
                MappingRule.objects.bulk_create(rules_to_create)

        AuditService.log(
            action="MAPPING_CONFIG_SAVED",
            resource_type="MappingConfig",
            resource_id=str(mapping_config.id),
            user=user,
            details={
                "name": mapping_config.name,
                "template": template.name,
                "data_source": data_source.name,
                "rules_count": len(rules_to_create),
            },
        )
        return mapping_config

    @classmethod
    def delete_mapping_config(cls, config_id: int, user: Any | None = None) -> bool:
        """Deletes a MappingConfig with audit trail."""
        config = MappingConfig.objects.filter(pk=config_id).first()
        if not config:
            return False
        if user is not None:
            require_permission(
                can_delete_mapping_config(user, config),
                _("Недостаточно прав для удаления этой схемы сопоставления."),
            )

        name = config.name
        with transaction.atomic():
            config.delete()

        AuditService.log(
            action="MAPPING_CONFIG_DELETED",
            resource_type="MappingConfig",
            resource_id=str(config_id),
            user=user,
            details={"name": name},
        )
        return True
