"""Transactional acceptance of a launch and verification of its pinned inputs."""

import hashlib
import json
from collections.abc import Iterable, Iterator
from itertools import batched, chain
from typing import Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Prefetch, QuerySet
from django.utils import translation
from django.utils.translation import gettext as _

from apps.core.permissions import (
    can_generate_documents,
    can_view_data_source,
    can_view_mapping_config,
    require_permission,
)
from apps.data_sources.models import DataRecord, DataSourceStatus
from apps.generation.inputs import GenerationValidationError, SelectedDataRecords
from apps.generation.lease_services import lease_fields, renewal
from apps.generation.models import GenerationBatch, GenerationBatchRecord
from apps.mapping.models import MappingConfig, MappingRule
from apps.mapping.services import MappingValidationService, get_system_variables
from apps.organizations.services import OrganizationService
from apps.templates_manager.models import Template

CHUNK_SIZE = 500


def digest(value: Any) -> str:
    """JSON preserves numbers, strings, booleans and nulls, including header order."""
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def read_template(template: Template) -> bytes:
    limit = getattr(settings, "FLOWDOW_MAX_TEMPLATE_FILE_SIZE", 10 * 1024 * 1024)
    try:
        with template.file.storage.open(template.file.name, "rb") as stream:
            content = stream.read(limit + 1)
    except (OSError, ValueError, KeyError) as error:
        raise GenerationValidationError(
            _("Файл шаблона недоступен. Проверьте шаблон и повторите запуск.")
        ) from error
    if len(content) > limit:
        raise GenerationValidationError(_("Превышен допустимый размер файла шаблона."))
    return content


def configuration(mapping: MappingConfig, file_digest: str) -> dict[str, Any]:
    template, source = mapping.template, mapping.data_source
    return {
        "mapping_id": mapping.pk,
        "mapping_name": mapping.name,
        "template_id": template.pk,
        "template_name": template.name,
        "template_version": template.version,
        "template_file": template.file.name,
        "template_digest": file_digest,
        "variables": template.detected_variables,
        "source_id": source.pk,
        "source_name": source.name,
        "headers": source.headers,
        "date_format": OrganizationService.get_effective_date_format(),
        "rules": mapping.get_rules_dict(),
    }


def preview_digest(mapping: MappingConfig) -> str:
    content = read_template(mapping.template)
    return digest(configuration(mapping, hashlib.sha256(content).hexdigest()))


def _selected_rows(
    records: Iterable[DataRecord], source_id: int, *, direct: bool
) -> Iterator[DataRecord]:
    if isinstance(records, SelectedDataRecords):
        ids = records.ordered_ids
    elif isinstance(records, QuerySet):
        yield from records.select_for_update().iterator(chunk_size=CHUNK_SIZE)
        return
    elif direct:
        # The synchronous API accepts the supplied values, including in-memory edits.
        yield from records
        return
    else:
        ids = tuple(record.pk for record in records)
    for group in batched(ids, CHUNK_SIZE):
        rows = (
            DataRecord.objects.select_for_update().filter(data_source_id=source_id).in_bulk(group)
        )
        for pk in group:
            if pk not in rows:
                raise GenerationValidationError(
                    _(
                        "Часть выбранных записей больше недоступна. Проверьте выбор и повторите запуск."
                    )
                )
            yield rows[pk]


def _members(
    batch: GenerationBatch, records: Iterable[DataRecord], allow_partial: bool
) -> Iterator[GenerationBatchRecord]:
    seen: set[int] = set()
    config = batch.config_snapshot
    system = get_system_variables(date_format=config["date_format"])
    for pos, row in enumerate(records, 1):
        if not row.pk or row.data_source_id != batch.data_source_id or row.pk in seen:
            raise GenerationValidationError(
                _("Проверьте принадлежность и уникальность выбранных строк таблицы.")
            )
        if not allow_partial:
            _values, errors = MappingValidationService.evaluate_record_context(
                batch.mapping_config,
                row.data,
                row_number=row.row_number,
                rules_dict=config["rules"],
                template_vars=config["variables"],
                system_vars=system,
            )
            if errors:
                raise GenerationValidationError(
                    _(
                        "В выбранных строках обнаружены ошибки. Исключите проблемные строки или подтвердите формирование допустимой части."
                    )
                )
        seen.add(row.pk)
        yield GenerationBatchRecord(
            batch=batch,
            position=pos,
            data_record=row,
            original_record_id=row.pk,
            row_number=row.row_number,
            data_digest=digest([batch.config_snapshot["headers"], row.data]),
        )


def accept_launch(
    mapping_config: MappingConfig,
    records: Iterable[DataRecord],
    user: Any,
    *,
    expected_digest: str = "",
    direct: bool = False,
    allow_partial: bool = True,
    **fields: Any,
) -> tuple[GenerationBatch, list[GenerationBatchRecord], bytes]:
    """Read bytes outside locks. Verify the file binding again after locking the mapping."""
    if user is not None:
        require_permission(
            can_generate_documents(user) and can_view_mapping_config(user, mapping_config),
            _("Недостаточно прав для запуска генерации по выбранной схеме маппинга."),
        )
    if not isinstance(records, (QuerySet, SelectedDataRecords)):
        records = list(records)
    content = read_template(mapping_config.template)
    file_digest = hashlib.sha256(content).hexdigest()
    retained: list[GenerationBatchRecord] = []
    with transaction.atomic():
        # Editors take the same parent lock before replacing the rules. On SQLite
        # BEGIN IMMEDIATE serializes the whole read/validate/insert sequence.
        mapping = (
            MappingConfig.objects.select_for_update()
            .select_related("template", "data_source")
            .prefetch_related(Prefetch("rules", queryset=MappingRule.objects.select_for_update()))
            .filter(pk=mapping_config.pk)
            .first()
        )
        if mapping is None:
            raise GenerationValidationError(_("Схема удалена. Выберите другую схему."))
        if user is not None:
            user = get_user_model().objects.filter(pk=user.pk).first()
            require_permission(
                can_generate_documents(user) and can_view_mapping_config(user, mapping),
                _("Недостаточно прав для запуска генерации по выбранной схеме маппинга."),
            )
        snapshot = configuration(mapping, file_digest)
        if (
            mapping_config.template_id != mapping.template_id
            or mapping_config.template.file.name != mapping.template.file.name
            or mapping_config.data_source_id != mapping.data_source_id
            or (expected_digest and digest(snapshot) != expected_digest)
        ):
            raise GenerationValidationError(
                _("Параметры запуска изменились. Проверьте правила и выбранные строки ещё раз.")
            )
        valid, errors = MappingValidationService.validate_mapping_config(mapping)
        if not valid:
            raise GenerationValidationError("; ".join(map(str, errors)))
        snapshot["user_id"] = getattr(user, "pk", None)
        snapshot["language"] = (
            translation.get_language() or settings.LANGUAGE_CODE or "ru"
        ).strip()
        rows = _selected_rows(records, mapping.data_source_id, direct=direct)
        batch = GenerationBatch(
            template=mapping.template,
            data_source=mapping.data_source,
            mapping_config=mapping,
            initiated_by=user,
            config_snapshot=snapshot,
            **lease_fields(direct=direct),
            **fields,
        )
        # Keep the transaction small and avoid materializing a second copy of all row data.
        total = (
            records.count()
            if isinstance(records, (SelectedDataRecords, QuerySet))
            else len(records)
        )
        if not total:
            raise GenerationValidationError(
                _("Не выбрано ни одной записи для формирования документов.")
            )
        batch.total_records = total
        batch.save(force_insert=True)
        count = 0
        for group in batched(_members(batch, rows, allow_partial), 1000):
            GenerationBatchRecord.objects.bulk_create(group)
            count += len(group)
            if direct:
                retained.extend(group)
        if count != total:
            raise GenerationValidationError(_("Состав таблицы изменился. Проверьте выбор ещё раз."))
        if not direct:
            # Time spent persisting membership is not time waiting for a worker.
            GenerationBatch.objects.filter(pk=batch.pk).update(**renewal())
    return batch, retained, content


def verified_template(batch: GenerationBatch) -> bytes:
    """Recheck access, then pass the exact verified bytes to the sandbox."""
    snapshot = batch.config_snapshot
    mapping, user = batch.mapping_config, batch.initiated_by
    if (
        not batch.data_source
        or batch.data_source_id != snapshot["source_id"]
        or batch.data_source.status != DataSourceStatus.READY
    ):
        raise GenerationValidationError(
            _("Исходная таблица недоступна. Проверьте источник данных.")
        )
    if mapping is None or mapping.pk != snapshot["mapping_id"]:
        raise GenerationValidationError(_("Схема удалена. Выберите другую схему."))
    if snapshot["user_id"] is not None and (
        batch.initiated_by_id != snapshot["user_id"]
        or not can_generate_documents(user)
        or not can_view_mapping_config(user, mapping)
        or not can_view_data_source(user, batch.data_source)
    ):
        raise GenerationValidationError(
            _(
                "Учётная запись недоступна или права на генерацию отозваны. Обратитесь к администратору."
            )
        )
    if not batch.template or batch.template_id != snapshot["template_id"]:
        raise GenerationValidationError(_("Шаблон удалён. Проверьте схему и повторите запуск."))
    content = read_template(batch.template)
    if hashlib.sha256(content).hexdigest() != snapshot["template_digest"]:
        raise GenerationValidationError(
            _("Файл шаблона изменился. Проверьте шаблон и повторите запуск.")
        )
    return content


def verified_members(batch: GenerationBatch) -> Iterator[GenerationBatchRecord]:
    """Never re-fetch a row after checking its digest."""
    count = 0
    # Exhaust each cursor before rendering. An open SQLite WAL read snapshot
    # cannot be upgraded to a writer after a concurrent heartbeat commits.
    pages = (
        list(
            batch.records.select_related("data_record").filter(
                position__gte=start, position__lt=start + CHUNK_SIZE
            )
        )
        for start in range(1, batch.total_records + 1, CHUNK_SIZE)
    )
    for member in chain.from_iterable(pages):
        count += 1
        row = member.data_record
        if (
            member.position != count
            or row is None
            or row.pk != member.original_record_id
            or row.data_source_id != batch.data_source_id
            or row.row_number != member.row_number
            or digest([batch.data_source.headers, row.data]) != member.data_digest
        ):
            raise GenerationValidationError(
                _(
                    "Строка %(row)d изменена или удалена. Проверьте данные и повторите оставшиеся строки."
                )
                % {"row": member.row_number}
            )
        yield member
    if count != batch.total_records:
        raise GenerationValidationError(_("Состав пакета неполон. Проверьте выбор ещё раз."))
