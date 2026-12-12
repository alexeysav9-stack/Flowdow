"""Core services and selectors."""

import logging
from typing import Any
from urllib.parse import urlencode

from django.db import connection
from django.db.models import Count, Q
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from apps.core.permissions import (
    can_generate_documents,
    can_manage_data_sources,
    can_manage_documents,
    can_manage_mappings,
    can_view_audit_logs,
    scope_data_sources,
    scope_generation_batches,
    scope_mapping_configs,
)

logger = logging.getLogger(__name__)


class DashboardService:
    """Aggregates metrics and statistics for the main operations dashboard."""

    @classmethod
    def get_metrics(cls, user: Any | None = None) -> dict[str, Any]:
        """Calculates RBAC-scoped summary metrics, quick-launch configs, and onboarding readiness."""
        # Using late imports to avoid circular dependencies
        from apps.audit.models import AuditLog
        from apps.audit.services import AuditService
        from apps.data_sources.models import DataSource, DataSourceStatus
        from apps.documents.models import DocumentType
        from apps.generation.async_services import BatchLaunchService
        from apps.generation.models import BatchStatus, GenerationBatch
        from apps.generation.services import DocumentGenerationService
        from apps.mapping.models import MappingConfig
        from apps.mapping.services import MappingService, MappingValidationService
        from apps.templates_manager.models import DocumentTemplate, TemplateStatus

        BatchLaunchService.recover_stale_batches_once()

        total_document_types = DocumentType.objects.count()
        total_templates = DocumentTemplate.objects.count()
        active_templates_count = DocumentTemplate.objects.filter(
            status=TemplateStatus.ACTIVE
        ).count()

        ds_qs = DataSource.objects.all()
        mapping_qs = MappingConfig.objects.select_related(
            "template",
            "template__document_type",
            "data_source",
        )
        batch_qs = GenerationBatch.objects.all()

        if user is not None:
            ds_qs = scope_data_sources(ds_qs, user)
            mapping_qs = scope_mapping_configs(mapping_qs, user)
            batch_qs = scope_generation_batches(batch_qs, user)

        total_data_sources = ds_qs.count()
        ready_ds_qs = ds_qs.filter(status=DataSourceStatus.READY)
        ready_data_sources_count = ready_ds_qs.count()
        total_mappings = mapping_qs.count()

        can_docs = user is None or can_manage_documents(user)
        can_ds = user is None or can_manage_data_sources(user)
        can_map = user is None or can_manage_mappings(user)
        can_gen = user is None or can_generate_documents(user)

        if can_map:
            evaluated_mappings = MappingValidationService.attach_readiness_statuses(
                mapping_qs.order_by("-updated_at", "-created_at")[:12]
            )
            recent_mappings = evaluated_mappings[:4]
            ready_mapping = next(
                (item for item in evaluated_mappings if item.readiness.is_valid),
                None,
            )
        else:
            recent_mappings = []
            ready_mapping = None

        batch_stats = batch_qs.aggregate(
            total_batches=Count("id"),
            completed_batches=Count("id", filter=Q(status=BatchStatus.COMPLETED)),
            completed_clean_batches=Count(
                "id",
                filter=Q(
                    status=BatchStatus.COMPLETED,
                    successful_records__gt=0,
                    failed_records=0,
                ),
            ),
            failed_batches=Count(
                "id",
                filter=Q(status=BatchStatus.FAILED)
                | Q(status=BatchStatus.COMPLETED, failed_records__gt=0),
            ),
        )
        total_batches = batch_stats["total_batches"] or 0
        completed_batches = batch_stats["completed_batches"] or 0
        completed_clean_batches = batch_stats["completed_clean_batches"] or 0
        failed_batches = batch_stats["failed_batches"] or 0

        recent_batches = DocumentGenerationService.attach_batch_outcomes(
            batch_qs.select_related("template", "data_source", "mapping_config").order_by(
                "-created_at"
            )[:5]
        )

        if user is None or can_view_audit_logs(user):
            recent_activities = AuditService.prepare_display_entries(
                AuditLog.objects.select_related("user").order_by("-created_at")[:6]
            )
        else:
            recent_activities = []

        has_clean_batch = completed_clean_batches > 0
        prefill_mapping_url = (
            MappingService.build_prefill_mapping_url(user)
            if (not has_clean_batch and ready_mapping is None and can_map)
            else reverse("mapping:create")
        )

        latest_failed_batch = (
            next((b for b in recent_batches if b.outcome.has_errors), None)
            if failed_batches > 0
            else None
        )

        primary_action = cls._build_onboarding_primary_action(
            active_templates_count=active_templates_count,
            ready_data_sources_count=ready_data_sources_count,
            total_mappings=total_mappings,
            ready_mapping=ready_mapping,
            prefill_mapping_url=prefill_mapping_url,
            latest_failed_batch=latest_failed_batch,
            has_clean_batch=has_clean_batch,
            can_docs=can_docs,
            can_ds=can_ds,
            can_map=can_map,
            can_gen=can_gen,
        )

        step_template_url = (
            reverse("templates_manager:list")
            if active_templates_count > 0
            else reverse("templates_manager:upload")
        )
        step_source_url = (
            reverse("data_sources:list")
            if ready_data_sources_count > 0
            else reverse("data_sources:upload")
        )
        step_mapping_url = (
            reverse("mapping:list") if ready_mapping is not None else prefill_mapping_url
        )
        step_wizard_url = (
            f"{reverse('generation:wizard')}?{urlencode({'mapping_id': ready_mapping.pk})}"
            if ready_mapping is not None
            else reverse("generation:wizard")
        )

        return {
            "total_document_types": total_document_types,
            "total_templates": total_templates,
            "active_templates_count": active_templates_count,
            "total_data_sources": total_data_sources,
            "ready_data_sources_count": ready_data_sources_count,
            "total_mappings": total_mappings,
            "total_batches": total_batches,
            "completed_batches": completed_batches,
            "completed_clean_batches": completed_clean_batches,
            "recent_batches": recent_batches,
            "recent_mappings": recent_mappings,
            "ready_mapping": ready_mapping,
            "recent_activities": recent_activities,
            "onboarding": {
                "has_doc_types": total_document_types > 0,
                "has_templates": active_templates_count > 0,
                "has_data_sources": ready_data_sources_count > 0,
                "has_mappings": total_mappings > 0,
                "has_valid_mapping": ready_mapping is not None,
                "has_batches": total_batches > 0,
                "has_clean_batch": has_clean_batch,
                "has_failed_batches": failed_batches > 0,
                "latest_failed_batch": latest_failed_batch,
                "is_ready": has_clean_batch,
                "show": not has_clean_batch and (can_docs or can_ds or can_map or can_gen),
                "primary_action": primary_action,
                "step_template_url": step_template_url,
                "step_source_url": step_source_url,
                "step_mapping_url": step_mapping_url,
                "step_wizard_url": step_wizard_url,
            },
        }

    @staticmethod
    def _build_onboarding_primary_action(
        *,
        active_templates_count: int,
        ready_data_sources_count: int,
        total_mappings: int,
        ready_mapping: Any | None,
        prefill_mapping_url: str,
        latest_failed_batch: Any | None,
        has_clean_batch: bool,
        can_docs: bool,
        can_ds: bool,
        can_map: bool,
        can_gen: bool,
    ) -> dict[str, str] | None:
        """Selects one primary permitted CTA for the first-run guided workflow."""
        if has_clean_batch:
            return None

        if ready_mapping is not None and can_gen:
            wizard_url = (
                f"{reverse('generation:wizard')}?{urlencode({'mapping_id': ready_mapping.pk})}"
            )
            if latest_failed_batch is not None:
                return {
                    "label": str(_("Перейти к выбору строк")),
                    "url": wizard_url,
                    "icon": "bi-check2-square",
                    "title": str(
                        _(
                            "Предыдущий пакет завершился с ошибками — проверьте строки перед новым запуском"
                        )
                    ),
                }
            return {
                "label": str(_("Перейти к выбору строк")),
                "url": wizard_url,
                "icon": "bi-check2-square",
                "title": str(_("Правила уже настроены — отметьте строки и создайте документы")),
            }

        if active_templates_count > 0 and ready_data_sources_count > 0 and can_map:
            title = (
                _("Существующие правила требуют исправления или новой связи для активного шаблона")
                if total_mappings > 0
                else _("Шаблон и таблица готовы — свяжите переменные со столбцами таблицы")
            )
            return {
                "label": str(_("Связать поля")),
                "url": prefill_mapping_url,
                "icon": "bi-diagram-3",
                "title": str(title),
            }

        if active_templates_count > 0 and ready_data_sources_count == 0 and can_ds:
            return {
                "label": str(_("Загрузить таблицу")),
                "url": reverse("data_sources:upload"),
                "icon": "bi-table",
                "title": str(
                    _("Шаблон готов — загрузите таблицу CSV или Excel со строками данных")
                ),
            }

        if active_templates_count == 0 and can_docs:
            title = (
                _("Таблица уже загружена — добавьте активный DOCX-шаблон с переменными")
                if ready_data_sources_count > 0
                else _("Начните с загрузки Word-шаблона с переменными вида {{ full_name }}")
            )
            return {
                "label": str(_("Загрузить шаблон")),
                "url": reverse("templates_manager:upload"),
                "icon": "bi-file-earmark-arrow-up",
                "title": str(title),
            }

        return None


class HealthCheckService:
    """Verifies internal system and infrastructure health."""

    @classmethod
    def check_health(cls) -> dict[str, Any]:
        """Tests database connectivity and application status without exposing internals."""
        db_healthy = False
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1;")
                row = cursor.fetchone()
                db_healthy = row is not None and row[0] == 1
        except Exception:
            logger.exception("Health check database probe failed")

        return {
            "status": "healthy" if db_healthy else "unhealthy",
            "database": {
                "healthy": db_healthy,
            },
        }
