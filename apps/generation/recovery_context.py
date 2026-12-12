"""Recovery summaries and warnings shown before an intentional new launch."""

from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from apps.generation.models import GenerationBatch
from apps.mapping.models import MappingConfig
from apps.templates_manager.models import TemplateStatus


@dataclass(frozen=True)
class BatchRecoveryAnalysis:
    """Read-only summary of which records from a batch can still be restored."""

    has_data_source: bool
    data_source_ready: bool
    all_requested_count: int
    all_restorable_ids: tuple[int, ...]
    failed_requested_count: int
    failed_restorable_ids: tuple[int, ...]
    remaining_requested_count: int
    remaining_restorable_ids: tuple[int, ...]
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


def build_drift_warnings(
    *,
    batch: GenerationBatch,
    target_mapping: MappingConfig,
    requested_count: int,
    restored_count: int,
) -> list[str]:
    warnings: list[str] = []
    if not batch.config_snapshot:
        warnings.append(
            str(
                _(
                    "Этот пакет создан без снимка запуска. Можно вернуть только строки с сохранившимися результатами."
                )
            )
        )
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
                        "old_name": batch.template_name,
                        "old_ver": batch.template_version or 0,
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
