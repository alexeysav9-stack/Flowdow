"""Service layer for variable mapping, data validation, and system variables."""

from typing import Any

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Count, Q, QuerySet
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.audit.services import AuditService
from apps.core.permissions import (
    MappingPermissionMixin,
    can_delete_mapping_config,
    can_manage_mappings,
    can_view_data_source,
    require_permission,
    scope_mapping_configs,
)
from apps.data_sources.models import DataSource, DataSourceStatus
from apps.mapping.models import MappingConfig, MappingRule
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template, TemplateStatus

DATE_FORMAT_STRFTIME_MAP: dict[str, str] = {
    "DD.MM.YYYY": "%d.%m.%Y",
    "d.m.Y": "%d.%m.%Y",
    "YYYY-MM-DD": "%Y-%m-%d",
    "Y-m-d": "%Y-%m-%d",
    "DD/MM/YYYY": "%d/%m/%Y",
    "d/m/Y": "%d/%m/%Y",
    "MM/DD/YYYY": "%m/%d/%Y",
    "m/d/Y": "%m/%d/%Y",
}


def resolve_date_strftime(date_format: str | None = None) -> str:
    """Translates workspace date format labels to Python strftime directives."""
    if not date_format:
        return "%d.%m.%Y"
    cleaned = date_format.strip()
    if cleaned in DATE_FORMAT_STRFTIME_MAP:
        return DATE_FORMAT_STRFTIME_MAP[cleaned]
    if "%" in cleaned:
        return cleaned
    return "%d.%m.%Y"


UserModel = get_user_model()


class MappingValidationError(Exception):
    """Raised when mapping configuration or record data fails validation."""

    pass


__all__ = [
    "MappingPermissionMixin",
    "MappingService",
    "MappingValidationError",
    "can_manage_mappings",
    "get_system_variables",
]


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
    def validate_mapping_config(cls, mapping_config: MappingConfig) -> tuple[bool, list[str]]:
        """Performs complete validation on a MappingConfig.

        Returns (is_valid, list_of_errors).
        """
        errors: list[str] = []
        template = mapping_config.template
        data_source = mapping_config.data_source

        # 1. Template checks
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

        # 2. DataSource checks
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
        errors: list[str] = []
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
                errors.append(
                    _("Строка %(row)d: отсутствует правило для переменной «%(var)s».")
                    % {"row": row_number, "var": var}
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

            if not val and is_req:
                errors.append(
                    _(
                        "Строка %(row)d: обязательное поле «%(var)s» (колонка «%(col)s») не заполнено."
                    )
                    % {"row": row_number, "var": var, "col": src_col or _("по умолчанию")}
                )

            context[var] = val

        return context, errors


class MappingService:
    """Service managing MappingConfig and MappingRule entities."""

    @classmethod
    def list_for_user(cls, user: Any, *, search: str = "") -> QuerySet[MappingConfig]:
        """Returns mapping configs accessible to user optionally filtered by search term."""
        qs = scope_mapping_configs(
            MappingConfig.objects.select_related(
                "template", "data_source", "template__document_type", "created_by"
            )
            .annotate(_rules_count=Count("rules"))
            .all(),
            user,
        ).order_by("-created_at")
        cleaned = (search or "").strip()
        if cleaned:
            qs = qs.filter(
                Q(name__icontains=cleaned)
                | Q(description__icontains=cleaned)
                | Q(template__name__icontains=cleaned)
                | Q(data_source__name__icontains=cleaned)
            )
        return qs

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

        variable_rows = []
        for var in template_variables:
            is_sys = var in system_vars
            saved_rule = existing_rules.get(var)
            suggested_col = var if var in data_columns else ""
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
                mapping_config = MappingConfig.objects.get(pk=config_id)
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
