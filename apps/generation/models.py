"""Models for document generation batches and individual generated documents."""

import os
import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from apps.core.models import TimeStampedModel
from apps.data_sources.models import DataRecord, DataSource
from apps.mapping.models import MappingConfig
from apps.templates_manager.models import Template


def batch_output_path(instance: "GenerationBatch", filename: str) -> str:
    """Generates path for the batch archive."""
    ext = os.path.splitext(filename)[1].lower() or ".zip"
    folder = instance.attempt_id.hex if instance.attempt_id else timezone.now().strftime("%Y%m")
    return f"output/batches/{folder}/{uuid.uuid4().hex}{ext}"


def generated_document_path(instance: "GeneratedDocument", filename: str) -> str:
    """Keep attempt artifacts separate even when two workers overlap."""
    ext = os.path.splitext(filename)[1].lower() or ".docx"
    attempt = instance.batch.attempt_id
    folder = attempt.hex if attempt else timezone.now().strftime("%Y%m")
    return f"output/documents/{folder}/{uuid.uuid4().hex}{ext}"


class BatchStatus(models.TextChoices):
    PENDING = "PENDING", _("В очереди")
    PROCESSING = "PROCESSING", _("Обработка")
    COMPLETED = "COMPLETED", _("Завершено")
    FAILED = "FAILED", _("Ошибка")


class GenerationDocumentStatus(models.TextChoices):
    SUCCESS = "SUCCESS", _("Успешно")
    FAILED = "FAILED", _("Ошибка")


class GenerationBatch(TimeStampedModel):
    """Represents a single document generation batch run."""

    template = models.ForeignKey(
        Template,
        on_delete=models.SET_NULL,
        null=True,
        related_name="batches",
        verbose_name=_("Шаблон документа"),
    )
    data_source = models.ForeignKey(
        DataSource,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="batches",
        verbose_name=_("Источник данных"),
    )
    mapping_config = models.ForeignKey(
        MappingConfig,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="batches",
        verbose_name=_("Схема маппинга"),
    )
    initiated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generation_batches",
        verbose_name=_("Инициатор"),
    )
    status = models.CharField(
        max_length=20,
        choices=BatchStatus.choices,
        default=BatchStatus.PENDING,
        verbose_name=_("Статус"),
    )
    total_records = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Всего записей"),
    )
    processed_records = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Обработано записей"),
    )
    successful_records = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Успешно сформировано"),
    )
    failed_records = models.PositiveIntegerField(
        default=0,
        verbose_name=_("Ошибок при формировании"),
    )
    output_file = models.FileField(
        upload_to=batch_output_path,
        blank=True,
        null=True,
        verbose_name=_("Архив пакета (ZIP)"),
    )
    error_message = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Диагностика ошибок"),
    )
    launch_intent = models.CharField(
        max_length=64,
        unique=True,
        null=True,
        blank=True,
        verbose_name=_("Идентификатор намерения запуска"),
    )
    launch_fingerprint = models.CharField(
        max_length=64,
        blank=True,
        default="",
        verbose_name=_("Подпись состава запуска"),
    )

    config_snapshot = models.JSONField(
        default=dict, editable=False, verbose_name=_("Параметры запуска")
    )
    attempt_id = models.UUIDField(null=True, editable=False)
    lease_owner = models.CharField(max_length=64, default="", editable=False)
    lease_expires_at = models.DateTimeField(null=True, editable=False)
    heartbeat_at = models.DateTimeField(null=True, editable=False)
    started_at = models.DateTimeField(null=True, editable=False)
    finished_at = models.DateTimeField(null=True, editable=False)

    class Meta:
        indexes = [models.Index(fields=["status", "lease_expires_at"], name="gen_lease_idx")]
        verbose_name = _("Пакет генерации")
        verbose_name_plural = _("Пакеты генерации")
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Batch #{self.id} — {self.template_name} [{self.status}]"

    @property
    def template_name(self) -> str:
        return self.config_snapshot.get("template_name") or (
            self.template.name if self.template else "—"
        )

    @property
    def template_version(self) -> int | None:
        return self.config_snapshot.get("template_version") or (
            self.template.version if self.template else None
        )

    @property
    def source_name(self) -> str:
        return self.config_snapshot.get("source_name") or (
            self.data_source.name if self.data_source else "—"
        )

    @property
    def mapping_name(self) -> str:
        return self.config_snapshot.get("mapping_name") or (
            self.mapping_config.name if self.mapping_config else "—"
        )

    @property
    def display_error_message(self) -> str:
        if self.status == BatchStatus.COMPLETED and self.failed_records:
            return gettext("Часть документов сформирована с ошибками: %(failed)d из %(total)d.") % {
                "failed": self.failed_records,
                "total": self.total_records,
            }
        return gettext(self.error_message) if self.error_message else ""

    @property
    def unprocessed_records(self) -> int:
        return max(0, self.total_records - self.successful_records - self.failed_records)

    @property
    def progress_percent(self) -> int:
        if self.total_records == 0:
            return 100 if self.status == BatchStatus.COMPLETED else 0
        return int((self.processed_records / self.total_records) * 100)

    @property
    def success_rate_percent(self) -> int:
        if self.total_records == 0:
            return 0
        return int((self.successful_records / self.total_records) * 100)


class GenerationBatchRecord(TimeStampedModel):
    """Immutable position and identity, even after deletion of the source row."""

    batch = models.ForeignKey(GenerationBatch, on_delete=models.CASCADE, related_name="records")
    position = models.PositiveIntegerField()
    data_record = models.ForeignKey(
        DataRecord, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    original_record_id = models.PositiveBigIntegerField()
    row_number = models.PositiveIntegerField()
    data_digest = models.CharField(max_length=64)

    class Meta:
        verbose_name = _("Строка пакета")
        verbose_name_plural = _("Строки пакета")
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["batch", "position"], name="gen_record_position"),
            models.UniqueConstraint(
                fields=["batch", "original_record_id"], name="gen_record_identity"
            ),
        ]
        indexes = [models.Index(fields=["batch", "data_record"], name="gen_record_source_idx")]


class GeneratedDocument(TimeStampedModel):
    """Individual document produced during a batch run."""

    batch = models.ForeignKey(
        GenerationBatch,
        on_delete=models.CASCADE,
        related_name="documents",
        verbose_name=_("Пакет генерации"),
    )
    batch_record = models.OneToOneField(
        GenerationBatchRecord,
        null=True,
        blank=True,
        editable=False,
        related_name="result",
        on_delete=models.CASCADE,
    )
    data_record = models.ForeignKey(
        DataRecord,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="generated_documents",
        verbose_name=_("Запись данных"),
    )
    file = models.FileField(
        upload_to=generated_document_path,
        blank=True,
        null=True,
        verbose_name=_("Файл документа (DOCX)"),
    )
    original_filename = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Исходное имя файла"),
    )
    status = models.CharField(
        max_length=20,
        choices=GenerationDocumentStatus.choices,
        default=GenerationDocumentStatus.SUCCESS,
        verbose_name=_("Статус генерации"),
    )
    error_message = models.TextField(
        blank=True,
        default="",
        verbose_name=_("Сообщение об ошибке"),
    )
    record_identifier = models.CharField(
        max_length=255,
        blank=True,
        default="",
        verbose_name=_("Идентификатор записи"),
    )

    class Meta:
        verbose_name = _("Сформированный документ")
        verbose_name_plural = _("Сформированные документы")
        ordering = ["id"]
        indexes = [
            models.Index(fields=["batch", "status"], name="gendoc_batch_status_idx"),
        ]

    def __str__(self) -> str:
        return f"Doc #{self.id} (Batch #{self.batch_id}) [{self.status}]"
