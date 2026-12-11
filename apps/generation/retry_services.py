"""Services for filtering batch errors and strictly restoring rows into the wizard."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from django.db.models import QuerySet
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from apps.core.permissions import (
    can_generate_documents,
    can_view_data_source,
    can_view_generation_batch,
    can_view_mapping_config,
    require_permission,
    scope_mapping_configs,
)
from apps.data_sources.models import DataRecord, DataSourceStatus
from apps.generation.models import (
    BatchStatus,
    GeneratedDocument,
    GenerationBatch,
    GenerationDocumentStatus,
)
from apps.mapping.models import MappingConfig
from apps.templates_manager.models import TemplateStatus

RESTORE_MODES = ("all", "failed")


class BatchRestoreError(Exception):
    """Raised when batch rows cannot be restored safely for repeat generation."""


@dataclass(frozen=True)
class BatchRecoveryAnalysis:
    """Read-only summary of which records from a batch can still be restored."""

    has_data_source: bool
    data_source_ready: bool
    all_requested_count: int
    all_restorable_ids: tuple[int, ...]
    failed_requested_count: int
    failed_restorable_ids: tuple[int, ...]
    requires_mapping_choice: bool
    compatible_mappings: tuple[MappingConfig, ...]
    blocking_reason: str
    drift_warnings: tuple[str, ...]

    @property
    def can_restore_all(self) -> bool:
        return self.has_data_source and len(self.all_restorable_ids) > 0

    @property
    def can_restore_failed(self) -> bool:
        return self.has_data_source and len(self.failed_restorable_ids) > 0


@dataclass(frozen=True)
class BatchRestoreOutcome:
    """Result of preparing a wizard restoration draft from an existing GenerationBatch."""

    restored: bool
    requires_mapping_choice: bool
    mapping_config: MappingConfig | None
    draft_id: str
    mode: str
    requested_count: int
    restored_count: int
    missing_count: int
    warnings: tuple[str, ...]
    compatible_mappings: tuple[MappingConfig, ...]


class BatchRetryService:
    """Handles error filtering and verified record restoration from generation history."""

    @staticmethod
    def get_batch_documents_queryset(
        batch: GenerationBatch,
        *,
        errors_only: bool = False,
    ) -> QuerySet[GeneratedDocument]:
        """Returns batch documents queryset optionally filtered to FAILED rows before pagination."""
        qs = (
            batch.documents.select_related("data_record")
            .only(
                "id",
                "batch_id",
                "data_record_id",
                "file",
                "original_filename",
                "status",
                "error_message",
                "record_identifier",
                "data_record__row_number",
            )
            .order_by("id")
        )
        if errors_only:
            qs = qs.filter(status=GenerationDocumentStatus.FAILED)
        return qs

    @staticmethod
    def _collect_surviving_record_ids(
        batch: GenerationBatch,
        *,
        mode: str,
    ) -> tuple[int, tuple[int, ...]]:
        """Resolves surviving DataRecord PKs strictly from batch.data_source and data_record FK."""
        docs_qs = batch.documents.all()
        if mode == "failed":
            docs_qs = docs_qs.filter(status=GenerationDocumentStatus.FAILED)

        raw_record_ids = list(
            docs_qs.filter(data_record_id__isnull=False)
            .values_list("data_record_id", flat=True)
            .distinct()
        )
        requested_count = docs_qs.count()
        if not raw_record_ids or not batch.data_source_id:
            return requested_count, ()

        ordered_ids = tuple(
            DataRecord.objects.filter(
                data_source_id=batch.data_source_id,
                pk__in=raw_record_ids,
            )
            .order_by("row_number")
            .values_list("pk", flat=True)
        )
        return requested_count, ordered_ids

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

    @staticmethod
    def _build_drift_warnings(
        *,
        batch: GenerationBatch,
        target_mapping: MappingConfig,
        requested_count: int,
        restored_count: int,
    ) -> list[str]:
        warnings: list[str] = []
        missing_count = max(0, requested_count - restored_count)
        if missing_count > 0:
            warnings.append(
                ngettext(
                    "Из исходного пакета #%(batch_id)d недоступна %(missing)d строка (удалена или отсутствует связь); восстановлено %(restored)d из %(requested)d.",
                    "Из исходного пакета #%(batch_id)d недоступны %(missing)d строки (удалены или отсутствует связь); восстановлено %(restored)d из %(requested)d.",
                    missing_count,
                )
                % {
                    "batch_id": batch.pk,
                    "missing": missing_count,
                    "restored": restored_count,
                    "requested": requested_count,
                }
            )

        if batch.mapping_config_id != target_mapping.pk:
            warnings.append(
                str(
                    _(
                        "Для восстановления используется выбранная схема «%(name)s» вместо схемы исходного пакета #%(batch_id)d."
                    )
                    % {"name": target_mapping.name, "batch_id": batch.pk}
                )
            )
        elif batch.mapping_config is not None:
            if target_mapping.template_id != batch.template_id:
                warnings.append(
                    str(
                        _(
                            "Шаблон текущей схемы (%(cur_name)s v%(cur_ver)d) отличается от шаблона исходного пакета (%(old_name)s v%(old_ver)d)."
                        )
                        % {
                            "cur_name": target_mapping.template.name,
                            "cur_ver": target_mapping.template.version,
                            "old_name": batch.template.name,
                            "old_ver": batch.template.version,
                        }
                    )
                )
            elif target_mapping.template.status != TemplateStatus.ACTIVE:
                warnings.append(
                    str(
                        _(
                            "Шаблон исходного пакета (v%(ver)d) переведён в статус «%(status)s» — перед запуском проверьте актуальную схему."
                        )
                        % {
                            "ver": target_mapping.template.version,
                            "status": target_mapping.template.get_status_display(),
                        }
                    )
                )
            if batch.created_at and target_mapping.updated_at > batch.created_at:
                warnings.append(
                    str(
                        _(
                            "Правила схемы «%(name)s» изменились после запуска исходного пакета #%(batch_id)d — предпроверка ниже пересчитана по новым правилам."
                        )
                        % {"name": target_mapping.name, "batch_id": batch.pk}
                    )
                )
        return warnings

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
                all_requested_count=batch.documents.count(),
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
            drift_warnings = cls._build_drift_warnings(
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
            cls._build_drift_warnings(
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
