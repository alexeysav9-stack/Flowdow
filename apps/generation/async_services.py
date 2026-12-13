"""Launch idempotency (intent_id), background execution, and status recovery."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import uuid4

from django.conf import settings
from django.core import signing
from django.db import IntegrityError, connections, transaction
from django.utils import translation
from django.utils.translation import gettext_lazy as _

from apps.generation.heartbeat import heartbeat
from apps.generation.lease_services import Lease, LostLease, recover_expired
from apps.generation.models import BatchStatus, GenerationBatch
from apps.generation.pipeline_services import run_pipeline
from apps.generation.preflight_services import describe_batch_outcome
from apps.generation.services import (
    DocumentGenerationService,
    GenerationError,
    GenerationValidationError,
)
from apps.generation.snapshot_services import accept_launch, verified_members, verified_template
from apps.mapping.models import MappingConfig

logger = logging.getLogger(__name__)

INTENT_TOKEN_SALT = "generation.wizard.launch_intent"


def _initialize_executor() -> None:
    global _EXECUTOR, _ACTIVE_LOCK, _ACTIVE_FUTURES
    _EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="flowdow-gen")
    _ACTIVE_LOCK = threading.Lock()
    _ACTIVE_FUTURES = {}


_ACTIVE_FUTURES: dict[int, Future[Any]]
_initialize_executor()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_initialize_executor)


def _language_context(language: str) -> AbstractContextManager[Any]:
    return translation.override(language) if language else nullcontext()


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
        config_digest: str = "",
    ) -> str:
        """Generates a signed launch intent token bound to user, mapping, and draft revision."""
        return signing.dumps(
            {
                "iid": uuid4().hex,
                "uid": int(user_id),
                "mid": int(mapping_id),
                "did": str(draft_id or ""),
                "rev": int(revision),
                "cfg": config_digest,
            },
            salt=INTENT_TOKEN_SALT,
            compress=True,
        )

    @staticmethod
    def parse_intent_token(raw_token: str | None, *, user_id: int, mapping_id: int) -> str | None:
        return BatchLaunchService.read_intent(raw_token, user_id=user_id, mapping_id=mapping_id)[0]

    @staticmethod
    def read_intent(
        raw_token: str | None,
        *,
        user_id: int,
        mapping_id: int,
        draft_id: str = "",
        revision: int = 0,
    ) -> tuple[str | None, str]:
        """Verifies signed launch intent token and returns its opaque intent_id."""
        cleaned = (raw_token or "").strip()
        if not cleaned and not draft_id:
            return None, ""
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
            or payload.get("did") != draft_id
            or payload.get("rev") != revision
            or (draft_id and not payload.get("cfg"))
            or not payload.get("iid")
        ):
            raise GenerationValidationError(
                _("Параметры запуска не совпадают с текущей формой. Обновите страницу.")
            )
        return str(payload["iid"])[:64], payload.get("cfg", "")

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
    def _execute(cls, queued: Lease, *, background: bool) -> None:
        lease = queued
        batch_language = ""
        try:
            lease = queued.acquire()
            if background or not transaction.get_connection().in_atomic_block:
                heartbeat.watch(lease)
            if background:
                cls._before_worker_execute(lease.batch_id)
            batch = (
                lease.owned()
                .select_related(
                    "template", "data_source", "mapping_config__data_source", "initiated_by"
                )
                .first()
            )
            if batch is None:
                raise LostLease
            batch_language = str((batch.config_snapshot or {}).get("language") or "").strip()
            with _language_context(batch_language):
                run_pipeline(
                    DocumentGenerationService,
                    batch,
                    verified_members(batch),
                    verified_template(batch),
                    lease,
                    chunk_size=min(20, DocumentGenerationService.GENERATED_DOCS_BULK_CHUNK_SIZE),
                )
        except LostLease:
            logger.info("Generation lease lost for batch #%s", lease.batch_id)
        except (GenerationError, GenerationValidationError) as err:
            logger.warning("Generation batch #%s stopped: %s", lease.batch_id, err)
            lease.fail(str(err))
        except Exception:
            logger.exception("Unexpected error in worker for batch #%s", lease.batch_id)
            with _language_context(batch_language):
                lease.fail(str(_("Внутренняя ошибка при фоновой обработке пакета генерации.")))
        finally:
            heartbeat.forget(lease)

    @classmethod
    def _worker_run_batch(cls, *, queued: Lease) -> None:
        try:
            cls._execute(queued, background=True)
        finally:
            connections.close_all()
            with _ACTIVE_LOCK:
                _ACTIVE_FUTURES.pop(queued.batch_id, None)

    @classmethod
    def _dispatch_worker(cls, queued: Lease) -> None:
        try:
            if not queued.refresh_pending():
                logger.info(
                    "Queued generation batch #%s is no longer pending; skipping dispatch",
                    queued.batch_id,
                )
                return
            with _ACTIVE_LOCK:
                heartbeat.watch(queued)
                _ACTIVE_FUTURES[queued.batch_id] = _EXECUTOR.submit(
                    cls._worker_run_batch, queued=queued
                )
        except Exception:
            heartbeat.forget(queued)
            logger.exception("Failed to enqueue batch #%s", queued.batch_id)
            queued.fail(
                str(_("Не удалось поставить пакет в очередь. Повторите запуск из карточки пакета."))
            )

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
        expected_digest: str = "",
        allow_partial: bool = True,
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

        try:
            batch, _members, _content = accept_launch(
                mapping_config,
                data_records,
                user,
                expected_digest=expected_digest,
                allow_partial=allow_partial,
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
        queued = Lease.from_batch(batch)
        if eager:
            cls._execute(queued, background=False)
            batch.refresh_from_db()
        else:
            transaction.on_commit(lambda: cls._dispatch_worker(queued))
        return LaunchClaimResult(batch=batch, created=True)

    @classmethod
    def recover_stale_batches(cls, *, before_time: datetime | None = None) -> int:
        return recover_expired(before_time)

    @classmethod
    def recover_stale_batches_once(cls) -> None:
        """Check each time the dashboard, history or status is polled, even after boot."""
        try:
            cls.recover_stale_batches()
        except Exception:
            logger.warning("Failed to recover expired generation leases", exc_info=True)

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
            "unprocessed_records": batch.unprocessed_records,
            "progress_percent": batch.progress_percent,
            "success_rate_percent": batch.success_rate_percent,
            "error_message": batch.display_error_message,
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
