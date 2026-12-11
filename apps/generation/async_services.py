"""Launch idempotency (intent_id), background execution, and status recovery."""

from __future__ import annotations

import atexit
import hashlib
import json
import logging
import threading
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import IntegrityError, connections, transaction
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.preflight_services import describe_batch_outcome
from apps.generation.services import (
    DocumentGenerationService,
    GenerationError,
    GenerationValidationError,
    SelectedDataRecords,
)
from apps.mapping.models import MappingConfig

logger = logging.getLogger(__name__)

INTENT_TOKEN_SALT = "generation.wizard.launch_intent"

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="flowdow-gen")
atexit.register(_EXECUTOR.shutdown, wait=False)

_ACTIVE_LOCK = threading.Lock()
_ACTIVE_FUTURES: dict[int, Future[Any]] = {}
_PROCESS_BOOT_TIME = timezone.now()
_BOOT_RECOVERY_LOCK = threading.Lock()
_BOOT_RECOVERED = False


@dataclass(frozen=True)
class LaunchClaimResult:
    """Result of atomically claiming or resolving a launch intent for GenerationBatch."""

    batch: GenerationBatch
    created: bool


class BatchLaunchService:
    """Provides atomic intent locking, background worker dispatch, and status polling."""

    @staticmethod
    def issue_intent_token(
        *,
        user_id: int,
        mapping_id: int,
        draft_id: str = "",
        revision: int = 0,
    ) -> str:
        """Generates a signed launch intent token bound to user, mapping, and draft revision."""
        return signing.dumps(
            {
                "iid": uuid4().hex,
                "uid": int(user_id),
                "mid": int(mapping_id),
                "did": str(draft_id or ""),
                "rev": int(revision),
            },
            salt=INTENT_TOKEN_SALT,
            compress=True,
        )

    @staticmethod
    def parse_intent_token(
        raw_token: str | None,
        *,
        user_id: int,
        mapping_id: int,
    ) -> str | None:
        """Verifies signed launch intent token and returns its opaque intent_id."""
        cleaned = (raw_token or "").strip()
        if not cleaned:
            return None
        try:
            payload = signing.loads(cleaned, salt=INTENT_TOKEN_SALT)
        except signing.BadSignature as exc:
            raise GenerationValidationError(
                _(
                    "Форма запуска устарела или недействительна. Обновите страницу и повторите запуск."
                )
            ) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("uid") != user_id
            or payload.get("mid") != mapping_id
            or not payload.get("iid")
        ):
            raise GenerationValidationError(
                _("Параметры запуска не совпадают с текущей формой. Обновите страницу.")
            )
        return str(payload["iid"])[:64]

    @staticmethod
    def build_request_fingerprint(
        *,
        user_id: int,
        mapping_id: int,
        draft_id: str = "",
        page_token: str = "",
        checked_ids: Iterable[str | int] = (),
        confirm_partial: bool = False,
        select_all: bool = False,
    ) -> str:
        """Builds canonical SHA-256 fingerprint of the user's confirmed launch payload."""
        canonical = json.dumps(
            {
                "uid": int(user_id),
                "mid": int(mapping_id),
                "did": str(draft_id or ""),
                "page_token": str(page_token or ""),
                "checked": sorted(str(item) for item in checked_ids),
                "confirm_partial": bool(confirm_partial),
                "select_all": bool(select_all),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @staticmethod
    def find_existing_by_intent(
        *,
        intent_id: str | None,
        user_id: int,
        mapping_id: int,
        request_fingerprint: str,
    ) -> GenerationBatch | None:
        """Resolves an already-claimed batch or rejects reused intent with changed selection."""
        cleaned_intent = (intent_id or "").strip()
        if not cleaned_intent:
            return None
        existing = (
            GenerationBatch.objects.select_related(
                "template", "data_source", "mapping_config", "initiated_by"
            )
            .filter(launch_intent=cleaned_intent)
            .first()
        )
        if existing is None:
            return None
        if existing.initiated_by_id != user_id or existing.mapping_config_id != mapping_id:
            raise GenerationValidationError(
                _("Этот идентификатор запуска уже использован с другими параметрами.")
            )
        if existing.launch_fingerprint != request_fingerprint:
            raise GenerationValidationError(
                _(
                    "Состав или условия запуска изменились относительно подтверждённого намерения. Проверьте выбор и запустите заново."
                )
            )
        return existing

    @staticmethod
    def _before_worker_execute(batch_id: int) -> None:
        """Hook for slow-stand diagnostics or controlled latency testing."""
        return None

    @classmethod
    def _worker_run_batch(
        cls,
        *,
        batch_id: int,
        mapping_id: int,
        record_ids: tuple[int, ...],
        user_id: int | None,
    ) -> None:
        """Executes batch generation inside a background worker thread with clean DB handles."""
        try:
            cls._before_worker_execute(batch_id)
            batch = GenerationBatch.objects.select_related(
                "template", "data_source", "mapping_config", "initiated_by"
            ).get(pk=batch_id)
            if batch.status not in (BatchStatus.PENDING, BatchStatus.PROCESSING):
                return
            mapping = MappingConfig.objects.select_related(
                "template", "data_source", "template__document_type"
            ).get(pk=mapping_id)
            user = get_user_model().objects.filter(pk=user_id).first() if user_id else None
            records = SelectedDataRecords(mapping.data_source, record_ids)
            _tpl, _ds, rules_dict, _total, record_iterator = (
                DocumentGenerationService._prepare_batch_inputs(mapping, records, user=user)
            )
            DocumentGenerationService.execute_batch_pipeline(
                batch=batch,
                mapping_config=mapping,
                record_iterator=record_iterator,
                rules_dict=rules_dict,
                user=user,
                sync_progress_on_flush=True,
            )
        except (GenerationError, GenerationValidationError) as err:
            logger.warning("Background generation batch #%s ended with error: %s", batch_id, err)
            batch = GenerationBatch.objects.filter(pk=batch_id).first()
            if batch and batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING):
                DocumentGenerationService._mark_batch_failed(
                    batch,
                    error_message=str(err),
                    processed_records=batch.processed_records,
                    successful_records=batch.successful_records,
                    failed_records=batch.failed_records,
                )
        except Exception:
            logger.exception("Unexpected error in background worker for batch #%s", batch_id)
            batch = GenerationBatch.objects.filter(pk=batch_id).first()
            if batch and batch.status in (BatchStatus.PENDING, BatchStatus.PROCESSING):
                DocumentGenerationService._mark_batch_failed(
                    batch,
                    error_message=str(
                        _("Внутренняя ошибка при фоновой обработке пакета генерации.")
                    ),
                    processed_records=batch.processed_records,
                    successful_records=batch.successful_records,
                    failed_records=batch.failed_records,
                )
        finally:
            with _ACTIVE_LOCK:
                _ACTIVE_FUTURES.pop(batch_id, None)
            connections.close_all()

    @classmethod
    def _dispatch_worker(
        cls,
        *,
        batch_id: int,
        mapping_id: int,
        record_ids: tuple[int, ...],
        user_id: int | None,
    ) -> None:
        with _ACTIVE_LOCK:
            future = _EXECUTOR.submit(
                cls._worker_run_batch,
                batch_id=batch_id,
                mapping_id=mapping_id,
                record_ids=record_ids,
                user_id=user_id,
            )
            _ACTIVE_FUTURES[batch_id] = future

    @classmethod
    def wait_for_batch(cls, batch_id: int, timeout: float = 15.0) -> None:
        """Waits for an active in-process background batch future (mainly for tests/diagnostics)."""
        with _ACTIVE_LOCK:
            future = _ACTIVE_FUTURES.get(batch_id)
        if future is not None:
            future.result(timeout=timeout)

    @classmethod
    def launch_with_intent(
        cls,
        *,
        mapping_config: MappingConfig,
        data_records: Iterable[Any],
        user: Any,
        intent_id: str | None = None,
        request_fingerprint: str = "",
        force_eager: bool | None = None,
    ) -> LaunchClaimResult:
        """Atomically claims launch_intent -> GenerationBatch before rendering, then runs or queues."""
        cleaned_intent = (intent_id or "").strip() or None
        user_id = getattr(user, "pk", None)

        if cleaned_intent is not None and user_id is not None:
            existing = cls.find_existing_by_intent(
                intent_id=cleaned_intent,
                user_id=user_id,
                mapping_id=mapping_config.pk,
                request_fingerprint=request_fingerprint,
            )
            if existing is not None:
                return LaunchClaimResult(batch=existing, created=False)

        template, data_source, rules_dict, total_records, record_iterator = (
            DocumentGenerationService._prepare_batch_inputs(mapping_config, data_records, user=user)
        )
        if isinstance(data_records, SelectedDataRecords):
            record_ids: tuple[int, ...] = tuple(data_records.ordered_ids)
        else:
            record_list = list(record_iterator)
            record_ids = tuple(r.pk for r in record_list)
            record_iterator = iter(record_list)

        try:
            with transaction.atomic():
                batch = GenerationBatch.objects.create(
                    template=template,
                    data_source=data_source,
                    mapping_config=mapping_config,
                    initiated_by=(
                        user if (user and getattr(user, "is_authenticated", False)) else None
                    ),
                    status=BatchStatus.PROCESSING,
                    total_records=total_records,
                    processed_records=0,
                    successful_records=0,
                    failed_records=0,
                    launch_intent=cleaned_intent,
                    launch_fingerprint=request_fingerprint if cleaned_intent else "",
                )
        except IntegrityError as exc:
            if cleaned_intent is None or user_id is None:
                raise
            existing = cls.find_existing_by_intent(
                intent_id=cleaned_intent,
                user_id=user_id,
                mapping_id=mapping_config.pk,
                request_fingerprint=request_fingerprint,
            )
            if existing is None:
                raise exc
            return LaunchClaimResult(batch=existing, created=False)

        eager = (
            force_eager
            if force_eager is not None
            else bool(getattr(settings, "FLOWDOW_GENERATION_EAGER", False))
        )
        if eager:
            DocumentGenerationService.execute_batch_pipeline(
                batch=batch,
                mapping_config=mapping_config,
                record_iterator=record_iterator,
                rules_dict=rules_dict,
                user=user,
                sync_progress_on_flush=True,
            )
            return LaunchClaimResult(batch=batch, created=True)

        dispatch_args = {
            "batch_id": batch.pk,
            "mapping_id": mapping_config.pk,
            "record_ids": record_ids,
            "user_id": user_id,
        }
        transaction.on_commit(lambda: cls._dispatch_worker(**dispatch_args))
        return LaunchClaimResult(batch=batch, created=True)

    @classmethod
    def recover_stale_batches(cls, *, before_time: Any | None = None) -> int:
        """Marks batches stranded in PENDING/PROCESSING from a prior process boot as FAILED."""
        cutoff = before_time or _PROCESS_BOOT_TIME
        with _ACTIVE_LOCK:
            active_ids = set(_ACTIVE_FUTURES.keys())
        stale_qs = GenerationBatch.objects.filter(
            status__in=[BatchStatus.PENDING, BatchStatus.PROCESSING],
            updated_at__lt=cutoff,
        )
        if active_ids:
            stale_qs = stale_qs.exclude(pk__in=active_ids)
        return stale_qs.update(
            status=BatchStatus.FAILED,
            error_message=str(
                _(
                    "Обработка пакета была прервана перезапуском приложения. Повторите запуск из карточки пакета."
                )
            ),
        )

    @classmethod
    def recover_stale_batches_once(cls) -> None:
        """Runs per-process startup recovery once safely when generation queries first run."""
        global _BOOT_RECOVERED
        if _BOOT_RECOVERED:
            return
        with _BOOT_RECOVERY_LOCK:
            if _BOOT_RECOVERED:
                return
            try:
                cls.recover_stale_batches()
            except Exception:
                logger.warning("Failed to recover stale PROCESSING batches on boot", exc_info=True)
            _BOOT_RECOVERED = True

    @classmethod
    def build_status_payload(cls, batch: GenerationBatch) -> dict[str, Any]:
        """Builds lightweight JSON polling payload for GenerationStatusView."""
        is_terminal = batch.status in (BatchStatus.COMPLETED, BatchStatus.FAILED)
        outcome = describe_batch_outcome(batch, verify_zip_contents=is_terminal)
        return {
            "id": batch.pk,
            "status": batch.status,
            "is_terminal": is_terminal,
            "total_records": batch.total_records,
            "processed_records": batch.processed_records,
            "successful_records": batch.successful_records,
            "failed_records": batch.failed_records,
            "progress_percent": batch.progress_percent,
            "success_rate_percent": batch.success_rate_percent,
            "error_message": batch.error_message,
            "outcome": {
                "status_key": outcome.status_key,
                "status_label": outcome.status_label,
                "badge_class": outcome.badge_class,
                "ready_summary": outcome.ready_summary,
                "error_summary": outcome.error_summary,
                "zip_document_count": outcome.zip_document_count,
                "zip_button_label": outcome.zip_button_label,
                "has_errors": outcome.has_errors,
            },
        }
