"""Database compare-and-set operations for queued and running generation attempts."""

import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any
from uuid import UUID, uuid4

from django.conf import settings
from django.db import transaction
from django.db.models import Q, QuerySet
from django.db.models.functions import Now
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit.services import AuditService
from apps.generation.artifact_services import clean_interrupted_attempt
from apps.generation.models import BatchStatus, GenerationBatch


class LostLease(Exception):
    """The operation lost its race with another worker or recovery."""


class DatabaseTime(Now):
    def as_postgresql(
        self, compiler: Any, connection: Any, **extra_context: Any
    ) -> tuple[str, list]:
        # A statement may wait on another writer past its lease deadline.
        return self.as_sql(compiler, connection, template="CLOCK_TIMESTAMP()", **extra_context)


def duration() -> timedelta:
    return timedelta(seconds=max(0.1, settings.FLOWDOW_GENERATION_LEASE_SECONDS))


def lease_fields(*, direct: bool) -> dict[str, Any]:
    now = timezone.now()
    # Generate the owner at admission, never at import (Gunicorn can preload and fork).
    return {
        "lease_owner": f"{os.getpid()}-{uuid4().hex}",
        "attempt_id": uuid4() if direct else None,
        "started_at": now if direct else None,
        "heartbeat_at": now,
        "lease_expires_at": now + duration(),
        "status": BatchStatus.PROCESSING if direct else BatchStatus.PENDING,
    }


@dataclass(frozen=True)
class Lease:
    batch_id: int
    owner: str
    attempt_id: UUID | None = None

    @classmethod
    def from_batch(cls, batch: GenerationBatch) -> "Lease":
        return cls(batch.pk, batch.lease_owner, batch.attempt_id)

    def owned(self) -> QuerySet[GenerationBatch]:
        return GenerationBatch.objects.filter(
            pk=self.batch_id,
            status=BatchStatus.PROCESSING if self.attempt_id else BatchStatus.PENDING,
            lease_owner=self.owner,
            attempt_id=self.attempt_id,
            lease_expires_at__gt=DatabaseTime(),
        )

    def refresh_pending(self) -> bool:
        """Re-arms a queued PENDING lease after commit if recovery has not intervened."""
        return bool(
            GenerationBatch.objects.filter(
                pk=self.batch_id,
                status=BatchStatus.PENDING,
                lease_owner=self.owner,
                attempt_id=None,
            ).update(updated_at=DatabaseTime(), **renewal())
        )

    def acquire(self) -> "Lease":
        attempt = uuid4()
        if self.attempt_id or not self.owned().update(
            status=BatchStatus.PROCESSING,
            attempt_id=attempt,
            started_at=DatabaseTime(),
            updated_at=DatabaseTime(),
            **renewal(),
        ):
            raise LostLease
        return Lease(self.batch_id, self.owner, attempt)

    def fail(self, message: str) -> None:
        self.owned().update(
            status=BatchStatus.FAILED,
            error_message=message,
            updated_at=DatabaseTime(),
            finished_at=DatabaseTime(),
            lease_expires_at=None,
        )

    def progress(self, batch: GenerationBatch) -> None:
        if not self.owned().update(
            processed_records=batch.processed_records,
            successful_records=batch.successful_records,
            failed_records=batch.failed_records,
            updated_at=DatabaseTime(),
            **renewal(),
        ):
            raise LostLease

    def publish(self, batch: GenerationBatch) -> None:
        # Publication and the terminal transition are a single conditional UPDATE.
        batch.finished_at = timezone.now()
        if not self.owned().update(
            status=batch.status,
            finished_at=batch.finished_at,
            lease_expires_at=None,
            error_message=batch.error_message,
            updated_at=DatabaseTime(),
            output_file=batch.output_file.name or "",
        ):
            raise LostLease
        batch.lease_expires_at = None


def renewal() -> dict[str, Any]:
    return {"heartbeat_at": DatabaseTime(), "lease_expires_at": DatabaseTime() + duration()}


def renew(leases: tuple[Lease, ...]) -> int:
    """The random per-admission owner also identifies queued work before acquisition."""
    if not leases:
        return 0
    matches = Q()
    for lease in leases:
        matches |= Q(
            pk=lease.batch_id,
            lease_owner=lease.owner,
            attempt_id=lease.attempt_id,
            status=BatchStatus.PROCESSING if lease.attempt_id else BatchStatus.PENDING,
        )
    return GenerationBatch.objects.filter(matches, lease_expires_at__gt=DatabaseTime()).update(
        **renewal()
    )


def recover_expired(before_time: datetime | None = None) -> int:
    # Old installations have neither a lease nor a manifest. Allow five minutes
    # after their last write before declaring pre-upgrade work interrupted.
    legacy = Q(
        lease_expires_at=None,
        attempt_id=None,
        lease_owner="",
        updated_at__lt=before_time or timezone.now() - timedelta(minutes=5),
    )
    candidates = GenerationBatch.objects.filter(
        Q(lease_expires_at__lte=DatabaseTime()) | legacy,
        status__in=[BatchStatus.PENDING, BatchStatus.PROCESSING],
    )
    recovered = 0
    for pk, owner, attempt in candidates.values_list("pk", "lease_owner", "attempt_id"):
        message = (
            _(
                "Исполнитель перестал отвечать. Проверьте готовые документы и повторите оставшиеся строки."
            )
            if owner
            else _(
                "Обработка пакета была прервана перезапуском приложения. Повторите запуск из карточки пакета."
            )
        )
        with transaction.atomic():
            if not candidates.filter(pk=pk, lease_owner=owner, attempt_id=attempt).update(
                status=BatchStatus.FAILED,
                error_message=message,
                finished_at=DatabaseTime(),
                updated_at=DatabaseTime(),
                lease_expires_at=None,
            ):
                continue
            entry = AuditService.log(
                action="GENERATION_BATCH_INTERRUPTED",
                resource_type="GenerationBatch",
                resource_id=str(pk),
                details={"attempt_id": str(attempt or "")},
            )
            if entry is None:
                raise RuntimeError("Unable to record batch interruption")
            if attempt:
                transaction.on_commit(partial(clean_interrupted_attempt, pk, attempt))
            recovered += 1
    return recovered
