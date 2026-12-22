"""Views for Field Mapping module."""

from typing import Any

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext_lazy as _
from django.views import View

from apps.core.pagination import paginate_queryset
from apps.core.permissions import (
    can_delete_mapping_config,
    can_view_data_source,
    can_view_mapping_config,
    require_permission,
)
from apps.core.value_formats import ValueFormat
from apps.data_sources.models import DataSource
from apps.mapping.forms import MappingConfigForm
from apps.mapping.models import MappingConfig
from apps.mapping.services import (
    MappingPermissionMixin,
    MappingService,
    MappingValidationService,
    get_system_variables,
)
from apps.templates_manager.models import Template, TemplateStatus


def _render_mapping_builder(
    request: HttpRequest,
    *,
    form: MappingConfigForm,
    title: str,
    is_edit: bool = False,
    mapping_config: MappingConfig | None = None,
    selected_template: Any = None,
    selected_data_source: Any = None,
    template_variables: list[str] | None = None,
    variable_rows: list[dict] | None = None,
    data_columns: list[str] | None = None,
    sample_values: dict[str, str] | None = None,
    migration: dict[str, Any] | None = None,
) -> HttpResponse:
    """Shared renderer for MappingCreateView and MappingEditView."""
    return render(
        request,
        "mapping/create.html",
        {
            "title": title,
            "active_nav": "mapping",
            "is_edit": is_edit,
            "mapping_config": mapping_config,
            "form": form,
            "selected_template": selected_template,
            "selected_data_source": selected_data_source,
            "template_variables": template_variables or [],
            "variable_rows": variable_rows or [],
            "value_formats": ValueFormat.choices,
            "data_columns": data_columns or [],
            "sample_values": sample_values or {},
            "system_vars": get_system_variables(),
            "migration": migration,
        },
    )


def _handle_mapping_save(
    request: HttpRequest,
    *,
    title: str,
    is_edit: bool = False,
    mapping_config: MappingConfig | None = None,
) -> HttpResponse:
    """Validates POST data, enforces dataset RBAC, and persists mapping config via service layer."""
    raw_ds_id = request.POST.get("data_source")
    if raw_ds_id and str(raw_ds_id).isdigit():
        ds_candidate = DataSource.objects.filter(pk=int(raw_ds_id)).first()
        if ds_candidate is not None:
            require_permission(
                can_view_data_source(request.user, ds_candidate),
                _("Недостаточно прав для использования выбранного источника данных."),
            )

    form = MappingConfigForm(request.POST, instance=mapping_config, user=request.user)
    if not form.is_valid():
        sel_tmpl, sel_ds = MappingService.resolve_selection_for_user(
            user=request.user,
            template_id=request.POST.get("template"),
            data_source_id=request.POST.get("data_source"),
        )
        template_vars, variable_rows = MappingService.build_rows_from_post(
            template=sel_tmpl,
            post_data=request.POST,
        )
        sample_values = MappingService.get_column_samples(sel_ds)
        return _render_mapping_builder(
            request,
            form=form,
            title=title,
            is_edit=is_edit,
            mapping_config=mapping_config,
            selected_template=sel_tmpl,
            selected_data_source=sel_ds,
            template_variables=template_vars,
            variable_rows=variable_rows,
            data_columns=sel_ds.headers if sel_ds else [],
            sample_values=sample_values,
        )

    template = form.cleaned_data["template"]
    data_source = form.cleaned_data["data_source"]
    rules_data = MappingService.extract_rules_from_post(template, request.POST)
    config = MappingService.create_or_update_mapping_config(
        name=form.cleaned_data["name"],
        template=template,
        data_source=data_source,
        rules_data=rules_data,
        user=request.user,
        description=form.cleaned_data.get("description", ""),
        config_id=mapping_config.pk if mapping_config else None,
    )
    messages.success(
        request,
        _("Конфигурация маппинга «%(name)s» успешно сохранена.") % {"name": config.name},
    )
    return redirect("mapping:detail", pk=config.pk)


class MappingListView(LoginRequiredMixin, MappingPermissionMixin, View):
    """Lists existing field mapping configurations."""

    def get(self, request: HttpRequest) -> HttpResponse:
        search = request.GET.get("q", "").strip()
        status_filter = request.GET.get("status", "").strip()
        mappings_qs = MappingService.list_for_user(
            request.user, search=search, status_filter=status_filter
        )
        page_obj = paginate_queryset(
            mappings_qs,
            request,
            setting_name="FLOWDOW_MAPPINGS_PAGE_SIZE",
        )
        MappingValidationService.attach_readiness_statuses(page_obj.object_list, check_rules=False)
        return render(
            request,
            "mapping/list.html",
            {
                "title": _("Правила заполнения"),
                "active_nav": "mapping",
                "mappings": page_obj,
                "page_obj": page_obj,
                "search_query": search,
                "selected_status": status_filter,
            },
        )


class MappingPreviewRulesView(LoginRequiredMixin, MappingPermissionMixin, View):
    """Returns JSON variable/column preview metadata for dynamic mapping UI."""

    def get(self, request: HttpRequest) -> JsonResponse:
        selected_template, selected_data_source = MappingService.resolve_selection_for_user(
            user=request.user,
            template_id=request.GET.get("template_id"),
            data_source_id=request.GET.get("data_source_id"),
        )
        payload = MappingService.build_preview_payload(
            template=selected_template,
            data_source=selected_data_source,
        )
        return JsonResponse(payload)


class MappingCreateView(LoginRequiredMixin, MappingPermissionMixin, View):
    """Wizard for configuring template variable to data source column rules."""

    @staticmethod
    def _resolve_migration_target(
        request: HttpRequest, source_mapping: MappingConfig
    ) -> Template | None:
        raw_tpl_id = (request.GET.get("template_id") or "").strip()
        if raw_tpl_id.isdigit():
            explicit = Template.objects.filter(
                pk=int(raw_tpl_id), status=TemplateStatus.ACTIVE
            ).first()
            if explicit is not None:
                return explicit
        return (
            Template.objects.filter(
                document_type_id=source_mapping.template.document_type_id,
                status=TemplateStatus.ACTIVE,
            )
            .order_by("-version")
            .first()
        )

    def get(self, request: HttpRequest) -> HttpResponse:
        migrate_from = (request.GET.get("migrate_from") or "").strip()
        if migrate_from.isdigit():
            source_mapping = get_object_or_404(
                MappingConfig.objects.select_related(
                    "template", "data_source", "template__document_type"
                ).prefetch_related("rules"),
                pk=int(migrate_from),
            )
            target_template = self._resolve_migration_target(request, source_mapping)
            if target_template is not None:
                preview = MappingService.build_migration_payload(
                    source_mapping=source_mapping,
                    target_template=target_template,
                    user=request.user,
                )
                form = MappingConfigForm(
                    initial={
                        "name": preview["auto_name"],
                        "description": source_mapping.description,
                        "template": target_template,
                        "data_source": source_mapping.data_source,
                    },
                    user=request.user,
                )
                return _render_mapping_builder(
                    request,
                    form=form,
                    title=_("Новая схема для активной версии шаблона"),
                    selected_template=target_template,
                    selected_data_source=source_mapping.data_source,
                    template_variables=preview["template_variables"],
                    variable_rows=preview["rows"],
                    data_columns=preview["data_columns"],
                    sample_values=preview["sample_values"],
                    migration=preview["migration"],
                )

        selected_template, selected_data_source = MappingService.resolve_selection_for_user(
            user=request.user,
            template_id=request.GET.get("template_id"),
            data_source_id=request.GET.get("data_source_id"),
        )
        preview = MappingService.build_preview_payload(
            template=selected_template,
            data_source=selected_data_source,
        )
        name = request.GET.get("name", "").strip() or preview["auto_name"]
        form = MappingConfigForm(
            initial={
                "name": name,
                "description": request.GET.get("description", "").strip(),
                "template": selected_template,
                "data_source": selected_data_source,
            },
            user=request.user,
        )
        return _render_mapping_builder(
            request,
            form=form,
            title=_("Связать поля"),
            selected_template=selected_template,
            selected_data_source=selected_data_source,
            template_variables=preview["template_variables"],
            variable_rows=preview["rows"],
            data_columns=preview["data_columns"],
            sample_values=preview["sample_values"],
        )

    def post(self, request: HttpRequest) -> HttpResponse:
        return _handle_mapping_save(request, title=_("Связать поля"))


class MappingEditView(LoginRequiredMixin, MappingPermissionMixin, View):
    """Edits an existing MappingConfig and its MappingRule entries."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        mapping_config = get_object_or_404(
            MappingConfig.objects.select_related(
                "template", "data_source", "template__document_type"
            ).prefetch_related("rules"),
            pk=pk,
        )
        require_permission(
            can_delete_mapping_config(request.user, mapping_config),
            _("Недостаточно прав для изменения этой схемы сопоставления."),
        )
        preview = MappingService.build_preview_payload(
            template=mapping_config.template,
            data_source=mapping_config.data_source,
            existing_config=mapping_config,
        )
        form = MappingConfigForm(instance=mapping_config, user=request.user)
        return _render_mapping_builder(
            request,
            form=form,
            title=_("Редактирование правил заполнения"),
            is_edit=True,
            mapping_config=mapping_config,
            selected_template=mapping_config.template,
            selected_data_source=mapping_config.data_source,
            template_variables=preview["template_variables"],
            variable_rows=preview["rows"],
            data_columns=preview["data_columns"],
            sample_values=preview["sample_values"],
        )

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        mapping_config = get_object_or_404(MappingConfig, pk=pk)
        require_permission(
            can_delete_mapping_config(request.user, mapping_config),
            _("Недостаточно прав для изменения этой схемы сопоставления."),
        )
        return _handle_mapping_save(
            request,
            title=_("Редактирование правил заполнения"),
            is_edit=True,
            mapping_config=mapping_config,
        )


class MappingDetailView(LoginRequiredMixin, MappingPermissionMixin, View):
    """Displays detailed rule bindings and validation status for a MappingConfig."""

    def get(self, request: HttpRequest, pk: int) -> HttpResponse:
        mapping_config = get_object_or_404(
            MappingService.detail_queryset(),
            pk=pk,
        )
        require_permission(
            can_view_mapping_config(request.user, mapping_config),
            _("Недостаточно прав для просмотра этой схемы маппинга."),
        )

        readiness = MappingValidationService.get_readiness_status(mapping_config)
        system_vars = get_system_variables()

        return render(
            request,
            "mapping/detail.html",
            {
                "title": mapping_config.name,
                "active_nav": "mapping",
                "mapping_config": mapping_config,
                "readiness": readiness,
                "is_valid": readiness.is_valid,
                "validation_errors": readiness.errors,
                "system_vars": system_vars,
            },
        )


class MappingDeleteView(LoginRequiredMixin, MappingPermissionMixin, View):
    """Deletes a MappingConfig."""

    def post(self, request: HttpRequest, pk: int) -> HttpResponse:
        config = get_object_or_404(MappingConfig, pk=pk)
        require_permission(
            can_delete_mapping_config(request.user, config),
            _("Недостаточно прав для удаления этой схемы маппинга."),
        )
        name = config.name
        MappingService.delete_mapping_config(pk, user=request.user)
        messages.info(
            request,
            _("Схема маппинга «%(name)s» успешно удалена.") % {"name": name},
        )
        return redirect("mapping:list")
