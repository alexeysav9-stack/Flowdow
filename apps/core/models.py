"""Base abstract models and setup guard model for Flowdow."""

from django.conf import settings
from django.db import models
from django.utils import timezone


class TimeStampedModel(models.Model):
    """An abstract base class model that provides self-updating

    'created_at' and 'updated_at' fields.
    """

    created_at = models.DateTimeField(
        default=timezone.now,
        editable=False,
        verbose_name="Created At",
        help_text="Timestamp when the record was created.",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name="Updated At",
        help_text="Timestamp when the record was last updated.",
    )

    class Meta:
        abstract = True
        ordering = ["-created_at"]


class SetupCompletion(TimeStampedModel):
    """Singleton DB guard guaranteeing atomic, one-time initial administrator setup."""

    singleton_key = models.CharField(
        max_length=16,
        unique=True,
        default="default",
        editable=False,
        verbose_name="Singleton Key",
    )
    initialized_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="setup_completions",
        verbose_name="Initialized By",
    )

    class Meta:
        verbose_name = "Initial Setup Completion"
        verbose_name_plural = "Initial Setup Completions"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Setup initialized by {self.initialized_by_id} ({self.singleton_key})"
