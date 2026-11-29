"""Models for document classification."""

import uuid

from django.db import IntegrityError, models, transaction
from django.utils.text import slugify

from apps.core.models import TimeStampedModel


class DocumentType(TimeStampedModel):
    """Categorizes documents (e.g. Employment Contract, NDA, Service Agreement)."""

    name = models.CharField(
        max_length=120,
        unique=True,
        verbose_name="Document Type Name",
    )
    slug = models.SlugField(
        max_length=140,
        unique=True,
        blank=True,
        verbose_name="Identifier Slug",
    )
    description = models.TextField(
        blank=True,
        default="",
        verbose_name="Description",
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name="Active",
    )

    class Meta:
        verbose_name = "Document Type"
        verbose_name_plural = "Document Types"
        ordering = ["name"]

    def save(self, *args, **kwargs):
        auto_generate_slug = not self.slug
        max_len = self._meta.get_field("slug").max_length
        if auto_generate_slug:
            base_slug = slugify(self.name, allow_unicode=True)
            if not base_slug:
                base_slug = f"type-{uuid.uuid4().hex[:8]}"
            base_slug = base_slug[:max_len]
            candidate = base_slug
            suffix = 2
            while DocumentType.objects.exclude(pk=self.pk).filter(slug=candidate).exists():
                suffix_str = f"-{suffix}"
                candidate = f"{base_slug[: max_len - len(suffix_str)]}{suffix_str}"
                suffix += 1
            self.slug = candidate

        if not auto_generate_slug:
            super().save(*args, **kwargs)
            return

        base_slug = self.slug
        for attempt in range(5):
            try:
                with transaction.atomic():
                    super().save(*args, **kwargs)
                return
            except IntegrityError:
                if DocumentType.objects.exclude(pk=self.pk).filter(name=self.name).exists():
                    raise
                if attempt == 4:
                    raise
                rand_suffix = f"-{uuid.uuid4().hex[:8]}"
                self.slug = f"{base_slug[: max_len - len(rand_suffix)]}{rand_suffix}"

    def __str__(self) -> str:
        return self.name

    @property
    def active_template(self):
        """Returns the currently active template for this document type, if any.

        Uses prefetched active/all templates cache when available to prevent N+1 queries.
        """
        if hasattr(self, "_prefetched_active_templates"):
            active = self._prefetched_active_templates
            return active[0] if active else None
        cache = getattr(self, "_prefetched_objects_cache", {})
        if "templates" in cache:
            active_versions = [tpl for tpl in cache["templates"] if tpl.status == "active"]
            return max(active_versions, key=lambda tpl: tpl.version, default=None)
        return self.templates.filter(status="active").order_by("-version").first()

    @property
    def total_templates(self) -> int:
        """Returns the total number of template versions without triggering N+1 queries."""
        annotated = getattr(self, "_total_templates_count", None)
        if annotated is not None:
            return int(annotated)
        cache = getattr(self, "_prefetched_objects_cache", {})
        if "templates" in cache:
            return len(cache["templates"])
        return self.templates.count()
