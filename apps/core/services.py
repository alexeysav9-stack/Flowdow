"""Core services and selectors."""

import logging
from typing import Any

from django.db import connection
from django.db.models import Count, Q

from apps.core.permissions import (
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
        from apps.data_sources.models import DataSource, DataSourceStatus
        from apps.documents.models import DocumentType
        from apps.generation.async_services import BatchLaunchService
        from apps.generation.models import GenerationBatch
        from apps.generation.services import DocumentGenerationService
        from apps.mapping.models import MappingConfig
        from apps.mapping.services import MappingValidationService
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
        ready_data_sources_count = ds_qs.filter(status=DataSourceStatus.READY).count()
        total_mappings = mapping_qs.count()

        if user is None or can_manage_mappings(user):
            recent_mappings = MappingValidationService.attach_readiness_statuses(
                mapping_qs.order_by("-updated_at", "-created_at")[:4]
            )
        else:
            recent_mappings = []

        batch_stats = batch_qs.aggregate(
            total_batches=Count("id"),
            completed_batches=Count("id", filter=Q(status="COMPLETED")),
        )
        total_batches = batch_stats["total_batches"] or 0
        completed_batches = batch_stats["completed_batches"] or 0
        recent_batches = DocumentGenerationService.attach_batch_outcomes(
            batch_qs.select_related("template", "data_source", "mapping_config").order_by(
                "-created_at"
            )[:5]
        )

        if user is None or can_view_audit_logs(user):
            recent_activities = list(
                AuditLog.objects.select_related("user").order_by("-created_at")[:6]
            )
        else:
            recent_activities = []

        return {
            "total_document_types": total_document_types,
            "total_templates": total_templates,
            "active_templates_count": active_templates_count,
            "total_data_sources": total_data_sources,
            "ready_data_sources_count": ready_data_sources_count,
            "total_mappings": total_mappings,
            "total_batches": total_batches,
            "completed_batches": completed_batches,
            "recent_batches": recent_batches,
            "recent_mappings": recent_mappings,
            "recent_activities": recent_activities,
            "onboarding": {
                "has_doc_types": total_document_types > 0,
                "has_templates": active_templates_count > 0,
                "has_data_sources": ready_data_sources_count > 0,
                "has_mappings": total_mappings > 0,
                "has_batches": total_batches > 0,
                "is_ready": (
                    active_templates_count > 0
                    and ready_data_sources_count > 0
                    and total_mappings > 0
                ),
            },
        }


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
