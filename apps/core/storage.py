"""Storage-agnostic helpers decoupling Flowdow business logic from local filesystems."""

import logging
import os
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from django.core.files.storage import FileSystemStorage, Storage

logger = logging.getLogger(__name__)


def is_local_filesystem_storage(storage: Storage | None) -> bool:
    """Returns True when storage writes directly to the local OS filesystem."""
    return isinstance(storage, FileSystemStorage)


def get_storage_ref(file_field: Any) -> tuple[Storage | None, str]:
    """Captures (storage, name) safely for post-rollback file cleanup."""
    if not file_field:
        return None, ""
    name = getattr(file_field, "name", "") or ""
    storage = getattr(file_field, "storage", None)
    return storage, name


def storage_file_exists(file_field: Any) -> bool:
    """Checks file existence through Django Storage API without requiring a local path."""
    if not file_field:
        return False
    storage = getattr(file_field, "storage", None)
    name = getattr(file_field, "name", "") or ""
    if storage is not None and name:
        try:
            return bool(storage.exists(name))
        except Exception:
            logger.exception("Failed to check file existence in storage for %r", name)
            return False
    try:
        raw_path = getattr(file_field, "path", None)
        return bool(raw_path and os.path.exists(raw_path))
    except NotImplementedError:
        return False


def delete_storage_file(storage: Storage | None, file_name: str | None) -> None:
    """Deletes a file via Storage.delete() without assuming local filesystem access."""
    if storage is None or not file_name:
        return
    try:
        storage.delete(file_name)
    except Exception:
        logger.warning("Failed to delete storage object %r", file_name, exc_info=True)


def delete_field_file(file_field: Any) -> None:
    """Deletes a FieldFile using its configured Storage backend."""
    storage, name = get_storage_ref(file_field)
    if storage is not None and name:
        delete_storage_file(storage, name)
        return
    try:
        raw_path = getattr(file_field, "path", None)
        if raw_path and os.path.exists(raw_path):
            os.remove(raw_path)
    except (NotImplementedError, OSError):
        pass


@contextmanager
def open_for_processing(file_field: Any, *, suffix: str = "") -> Iterator[Any]:
    """Yields a local path for FileSystemStorage or a temporary local file/seekable stream for remote backends.

    Ensures parsers like openpyxl/docxtpl/zipfile work identically with local volumes and
    object storage (S3/MinIO) without copying local files or leaking temp files.
    """
    if not file_field:
        raise FileNotFoundError("Missing file field")

    storage = getattr(file_field, "storage", None)
    name = getattr(file_field, "name", "") or ""

    if storage is None or is_local_filesystem_storage(storage):
        try:
            local_path = file_field.path
            if local_path and os.path.exists(local_path):
                yield local_path
                return
        except NotImplementedError:
            pass

    if storage is None or not name or not storage.exists(name):
        raise FileNotFoundError(f"Storage file not found: {name!r}")

    with storage.open(name, "rb") as stream:
        if hasattr(stream, "seekable") and stream.seekable() and hasattr(stream, "tell"):
            yield stream
            return

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                prefix="flowdow_io_",
                suffix=suffix,
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                shutil.copyfileobj(stream, tmp_file, length=64 * 1024)
            yield tmp_path
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
