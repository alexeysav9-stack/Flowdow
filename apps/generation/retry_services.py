"""Services for filtering batch errors and strictly restoring rows into the wizard."""

from __future__ import annotations

from typing import Any

from django.db.models import F
from django.utils.translation import gettext_lazy as _

from apps.core.permissions import (
    can_generate_documents,
    can_view_data_source,
    can_view_generation_batch,
    can_view_mapping_config,
    require_permission,
    scope_mapping_configs,
)
from apps.data_sources.models import DataSourceStatus
from apps.generation.models import (
    BatchStatus,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.generation.recovery_context import (
    BatchRecoveryAnalysis,
    BatchRestoreOutcome,
    build_drift_warnings,
)
from apps.mapping.models import MappingConfig

RESTORE_MODES = ("all", "failed", "remaining")


class BatchRestoreError(Exception):
    """Raised when batch rows cannot be restored safely for repeat generation."""


class BatchRetryService:
    """Handles error filtering and verified record restoration from generation history."""

    @staticmethod
    def _collect_surviving_record_ids(
        batch: GenerationBatch,
        *,
        mode: str,
    ) -> tuple[int, tuple[int, ...]]:
        """Resolve original PKs, never names or row numbers from a replacement table."""
        if batch.config_snapshot:
            rows = batch.records.all()
            if mode == "failed":
                rows = rows.filter(result__status=GenerationDocumentStatus.FAILED)
            elif mode == "remaining":
                rows = rows.exclude(result__status=GenerationDocumentStatus.SUCCESS)
            requested = rows.count()
            ids = rows.filter(
                data_record_id=F("original_record_id"),
                data_record__data_source_id=batch.data_source_id,
            ).values_list("data_record_id", flat=True)
            return requested, tuple(ids)

        # A legacy batch can identify only rows with a surviving document link.
        docs = batch.documents.all()
        if mode == "failed":
            docs = docs.filter(status=GenerationDocumentStatus.FAILED)
            requested = docs.count()
        elif mode == "remaining":
            successes = docs.filter(status=GenerationDocumentStatus.SUCCESS)
            requested = max(0, batch.total_records - successes.count())
            docs = docs.filter(status=GenerationDocumentStatus.FAILED).exclude(
                data_record_id__in=successes.exclude(data_record_id=None).values("data_record_id")
            )
        else:
            requested = max(batch.total_records, docs.count())
        ids = (
            docs.filter(data_record__data_source_id=batch.data_source_id)
            .exclude(data_record_id=None)
            .order_by("data_record__row_number")
            .values_list("data_record_id", flat=True)
        )
        return requested, tuple(dict.fromkeys(ids))

    @staticmethod
    def _compatible_mappings_for_batch(
        batch: GenerationBatch,
        user: Any,
    ) -> tuple[MappingConfig, ...]:
        if not batch.data_source_id:
            return ()
        qs = scope_mapping_configs(
            MappingConfig.objects.filter(data_source_id=batch.data_source_id)
            .select_related("template", "data_source", "template__document_type")
            .order_by("-created_at"),
            user,
        )
        return tuple(qs)

    @classmethod
    def inspect_recovery_context(
        cls,
        batch: GenerationBatch,
        user: Any,
    ) -> BatchRecoveryAnalysis:
        """Analyzes batch recovery availability without side effects."""
        if not batch.data_source_id or batch.data_source is None:
            return BatchRecoveryAnalysis(
                has_data_source=False,
                data_source_ready=False,
                all_requested_count=batch.total_records,
                remaining_requested_count=batch.unprocessed_records + batch.failed_records,
                remaining_restorable_ids=(),
                all_restorable_ids=(),
                failed_requested_count=batch.documents.filter(
                    status=GenerationDocumentStatus.FAILED
                ).count(),
                failed_restorable_ids=(),
                requires_mapping_choice=False,
                compatible_mappings=(),
                blocking_reason=str(
                    _(
                        "Исходный источник данных был удалён — точное восстановление строк невозможно."
                    )
                ),
                drift_warnings=(),
            )

        require_permission(
            can_view_data_source(user, batch.data_source),
            _("Недостаточно прав для доступа к исходной таблице данных этого пакета."),
        )
        remaining_requested, remaining_ids = cls._collect_surviving_record_ids(
            batch, mode="remaining"
        )
        data_source_ready = batch.data_source.status == DataSourceStatus.READY
        all_requested, all_ids = cls._collect_surviving_record_ids(batch, mode="all")
        failed_requested, failed_ids = cls._collect_surviving_record_ids(batch, mode="failed")

        mapping = batch.mapping_config
        mapping_matches_source = (
            mapping is not None and mapping.data_source_id == batch.data_source_id
        )
        compatible_mappings = (
            () if mapping_matches_source else cls._compatible_mappings_for_batch(batch, user)
        )
        drift_warnings: list[str] = []
        if mapping_matches_source and mapping is not None:
            drift_warnings = build_drift_warnings(
                batch=batch,
                target_mapping=mapping,
                requested_count=all_requested,
                restored_count=len(all_ids),
            )

        blocking_reason = ""
        if not data_source_ready:
            blocking_reason = str(
                _("Источник данных «%(name)s» сейчас не готов к генерации.")
                % {"name": batch.data_source.name}
            )
        elif not all_ids:
            blocking_reason = str(
                _(
                    "Ни одна из исходных строк больше не связана с сохранившимися записями источника «%(name)s»."
                )
                % {"name": batch.data_source.name}
            )

        return BatchRecoveryAnalysis(
            has_data_source=True,
            data_source_ready=data_source_ready,
            all_requested_count=all_requested,
            all_restorable_ids=all_ids,
            failed_requested_count=failed_requested,
            failed_restorable_ids=failed_ids,
            remaining_requested_count=remaining_requested,
            remaining_restorable_ids=remaining_ids,
            requires_mapping_choice=not mapping_matches_source,
            compatible_mappings=compatible_mappings,
            blocking_reason=blocking_reason,
            drift_warnings=tuple(drift_warnings),
        )

    @classmethod
    def prepare_wizard_restoration(
        cls,
        session: Any,
        *,
        batch: GenerationBatch,
        user: Any,
        mode: str,
        explicit_mapping_id: int | None = None,
    ) -> BatchRestoreOutcome:
        """Validates permissions and restores exact surviving DataRecord IDs into a wizard draft."""
        if mode not in RESTORE_MODES:
            raise BatchRestoreError(_("Неизвестный режим восстановления строк пакета."))

        require_permission(
            can_generate_documents(user),
            _("У вашей роли недостаточно прав для запуска генерации документов."),
        )
        require_permission(
            can_view_generation_batch(user, batch),
            _("Недостаточно прав для повторного использования этого пакета."),
        )
        if batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING):
            raise BatchRestoreError(_("Дождитесь завершения обработки текущего пакета."))
        if not batch.data_source_id or batch.data_source is None:
            raise BatchRestoreError(
                _("Невозможно восстановить строки: исходная таблица данных удалена.")
            )
        require_permission(
            can_view_data_source(user, batch.data_source),
            _("Недостаточно прав для доступа к исходной таблице данных этого пакета."),
        )
        if batch.data_source.status != DataSourceStatus.READY:
            raise BatchRestoreError(
                _("Исходная таблица данных «%(name)s» не готова к использованию.")
                % {"name": batch.data_source.name}
            )

        requested_count, restored_ids = cls._collect_surviving_record_ids(batch, mode=mode)
        if mode == "remaining" and requested_count == 0:
            raise BatchRestoreError(_("Все строки уже обработаны успешно."))
        if mode == "failed" and requested_count == 0:
            raise BatchRestoreError(_("В этом пакете нет строк с ошибками для повтора."))
        if not restored_ids:
            raise BatchRestoreError(
                _(
                    "Не удалось восстановить ни одной строки из %(total)d: исходные записи удалены или не содержат привязки к таблице «%(source)s»."
                )
                % {"total": requested_count, "source": batch.data_source.name}
            )

        target_mapping: MappingConfig | None = None
        if explicit_mapping_id is not None:
            candidate = (
                MappingConfig.objects.select_related("template", "data_source")
                .filter(pk=explicit_mapping_id)
                .first()
            )
            if candidate is None or candidate.data_source_id != batch.data_source_id:
                raise BatchRestoreError(
                    _(
                        "Выбранная схема не относится к исходной таблице данных «%(source)s». Подмена таблицы запрещена."
                    )
                    % {"source": batch.data_source.name}
                )
            require_permission(
                can_view_mapping_config(user, candidate),
                _("Недостаточно прав для использования выбранной схемы маппинга."),
            )
            target_mapping = candidate
        elif (
            batch.mapping_config is not None
            and batch.mapping_config.data_source_id == batch.data_source_id
        ):
            require_permission(
                can_view_mapping_config(user, batch.mapping_config),
                _("Недостаточно прав для использования схемы маппинга этого пакета."),
            )
            target_mapping = batch.mapping_config

        missing_count = max(0, requested_count - len(restored_ids))
        if target_mapping is None:
            compatible = cls._compatible_mappings_for_batch(batch, user)
            return BatchRestoreOutcome(
                restored=False,
                requires_mapping_choice=True,
                mapping_config=None,
                draft_id="",
                mode=mode,
                requested_count=requested_count,
                restored_count=len(restored_ids),
                missing_count=missing_count,
                warnings=(),
                compatible_mappings=compatible,
            )

        warnings = tuple(
            build_drift_warnings(
                batch=batch,
                target_mapping=target_mapping,
                requested_count=requested_count,
                restored_count=len(restored_ids),
            )
        )
        from apps.generation.selection_services import WizardSelection

        restore_context = {
            "batch_id": batch.pk,
            "mode": mode,
            "requested_count": requested_count,
            "restored_count": len(restored_ids),
            "missing_count": missing_count,
            "warnings": list(warnings),
        }
        selection = WizardSelection(
            session,
            target_mapping,
            initial_selected=restored_ids,
            restore_context=restore_context,
        )
        return BatchRestoreOutcome(
            restored=True,
            requires_mapping_choice=False,
            mapping_config=target_mapping,
            draft_id=selection.draft_id,
            mode=mode,
            requested_count=requested_count,
            restored_count=len(restored_ids),
            missing_count=missing_count,
            warnings=warnings,
            compatible_mappings=(),
        )
