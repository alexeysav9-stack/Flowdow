"""Private per-attempt storage and cleanup after ambiguous database commits."""

import logging
from uuid import UUID

from django.core.files.base import File
from django.db import DatabaseError
from django.db.models.fields.files import FieldFile

from apps.core.storage import delete_storage_file
from apps.generation.models import GeneratedDocument, GenerationBatch

logger = logging.getLogger(__name__)


def save_artifact(field: FieldFile, content: File) -> None:
    """Know our unique name even if a storage backend raises after writing it."""
    name = field.field.generate_filename(field.instance, content.name)
    try:
        stored = field.storage.save(name, content, max_length=field.field.max_length)
    except BaseException:
        delete_storage_file(field.storage, name)
        raise
    setattr(field.instance, field.field.attname, stored)


def discard_unpublished(batch_id: int, files: list[FieldFile]) -> None:
    """Lost commit acknowledgements must never destroy committed results."""
    if not files:
        return
    try:
        published = set(
            GeneratedDocument.objects.filter(batch_id=batch_id).values_list("file", flat=True)
        )
        published.update(
            GenerationBatch.objects.filter(pk=batch_id).values_list("output_file", flat=True)
        )
    except DatabaseError:
        logger.warning(
            "Cannot verify publication for batch #%s; retaining files", batch_id, exc_info=True
        )
        return
    for field in files:
        if field.name and field.name not in published:
            delete_storage_file(field.storage, field.name)


def clean_interrupted_attempt(batch_id: int, attempt: UUID) -> None:
    """After recovery has committed, no new references from this attempt can appear."""
    for model, column, directory in (
        (GeneratedDocument, "file", "documents"),
        (GenerationBatch, "output_file", "batches"),
    ):
        storage = model._meta.get_field(column).storage
        prefix = f"output/{directory}/{attempt.hex}"
        try:
            _, names = storage.listdir(prefix)
            if not names:
                continue
            qs = (
                model.objects.filter(batch_id=batch_id)
                if model is GeneratedDocument
                else model.objects.filter(pk=batch_id)
            )
            linked = set(qs.values_list(column, flat=True))
            for filename in names:
                name = f"{prefix}/{filename}"
                if name not in linked:
                    delete_storage_file(storage, name)
        except FileNotFoundError:
            pass
        except NotImplementedError:
            logger.info(
                "Storage backend %s does not implement listdir(); skipping sweep for batch #%s",
                type(storage).__name__,
                batch_id,
            )
        except Exception:
            logger.warning(
                "Cannot collect interrupted batch #%s artifacts", batch_id, exc_info=True
            )
