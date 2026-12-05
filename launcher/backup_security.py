"""Security, ZIP-bomb, checksum, and SQLite integrity validation for Flowdow backups."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import stat
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from launcher.exceptions import BackupValidationError

BACKUP_FORMAT_VERSION = 1
MAX_BACKUP_ZIP_ENTRIES = 50_000
MAX_BACKUP_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
MAX_BACKUP_COMPRESSION_RATIO = 100
MAX_MANIFEST_BYTES = 16 * 1024 * 1024  # 16 MiB
DB_ARCHIVE_ENTRY = "db/flowdow.sqlite3"

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:")


@dataclass(frozen=True, slots=True)
class BackupManifest:
    """Validated metadata embedded in a Flowdow backup ZIP archive."""

    format_version: int
    app_name: str
    app_version: str
    created_at: str
    runtime_profile: str
    db_engine: str
    db_entry: str
    db_sha256: str
    media_files: dict[str, str]


def sha256_file(path: Path) -> str:
    """Computes lowercase hex SHA-256 digest of a file in bounded chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            digest.update(chunk)
    return digest.hexdigest()


def validate_sqlite_integrity(db_path: Path) -> None:
    """Runs SQLite PRAGMA integrity_check on an offline/staged database file."""
    if not db_path.is_file() or db_path.stat().st_size == 0:
        raise BackupValidationError(f"SQLite backup database file is missing or empty: {db_path}")
    try:
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            rows = conn.execute("PRAGMA integrity_check;").fetchall()
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise BackupValidationError(f"SQLite backup failed integrity check: {exc}") from exc

    if rows != [("ok",)]:
        raise BackupValidationError(f"SQLite backup integrity check reported errors: {rows[:5]}")


def is_safe_archive_relpath(raw_name: str) -> bool:
    """Returns True only for clean POSIX relative archive paths without traversal or symlinks."""
    if not raw_name or "\x00" in raw_name or "\\" in raw_name:
        return False
    if raw_name.startswith("/") or _DRIVE_PREFIX_RE.match(raw_name):
        return False
    parts = PurePosixPath(raw_name).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return False
    return True


def _validate_zip_info_safety(info: zipfile.ZipInfo) -> None:
    if info.flag_bits & 0x1:
        raise BackupValidationError(f"Encrypted ZIP entry is not supported: {info.filename}")
    mode = info.external_attr >> 16
    if stat.S_ISLNK(mode):
        raise BackupValidationError(f"Symlink ZIP entry is forbidden: {info.filename}")
    name = info.filename[:-1] if info.is_dir() and info.filename.endswith("/") else info.filename
    if not is_safe_archive_relpath(name):
        raise BackupValidationError(f"Unsafe ZIP entry path rejected: {info.filename!r}")
    if info.file_size > MAX_BACKUP_UNCOMPRESSED_BYTES:
        raise BackupValidationError(f"Backup entry exceeds max uncompressed limit: {info.filename}")
    if info.file_size > 1024 * 1024:
        ratio = info.file_size / max(info.compress_size, 1)
        if ratio > MAX_BACKUP_COMPRESSION_RATIO:
            raise BackupValidationError(
                f"Suspicious compression ratio ({ratio:.1f}x) on ZIP entry: {info.filename}"
            )


def validate_and_parse_backup_zip(zf: zipfile.ZipFile) -> BackupManifest:
    """Validates archive structure, ZIP-bomb bounds, manifest schema, and media parity."""
    infos = zf.infolist()
    if len(infos) > MAX_BACKUP_ZIP_ENTRIES:
        raise BackupValidationError(
            f"Backup archive has too many entries ({len(infos)} > {MAX_BACKUP_ZIP_ENTRIES})."
        )

    total_uncompressed = 0
    file_entries: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        _validate_zip_info_safety(info)
        total_uncompressed += info.file_size
        if total_uncompressed > MAX_BACKUP_UNCOMPRESSED_BYTES:
            raise BackupValidationError("Backup uncompressed size exceeds safety limit.")
        if not info.is_dir():
            if info.filename in file_entries:
                raise BackupValidationError(f"Duplicate ZIP entry detected: {info.filename}")
            file_entries[info.filename] = info

    manifest_info = file_entries.get("manifest.json")
    if manifest_info is None:
        raise BackupValidationError("Backup archive is missing required manifest.json.")
    if manifest_info.file_size > MAX_MANIFEST_BYTES:
        raise BackupValidationError("Backup manifest.json exceeds maximum allowed size.")

    try:
        raw_manifest = zf.read("manifest.json").decode("utf-8")
        data = json.loads(raw_manifest)
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupValidationError(f"Invalid manifest.json in backup archive: {exc}") from exc

    if not isinstance(data, dict):
        raise BackupValidationError("Backup manifest.json must be a JSON object.")

    if data.get("format_version") != BACKUP_FORMAT_VERSION:
        raise BackupValidationError(
            f"Unsupported backup format_version: {data.get('format_version')!r}"
        )
    if data.get("app_name") != "Flowdow":
        raise BackupValidationError(f"Unexpected backup app_name: {data.get('app_name')!r}")
    if data.get("db_engine") != "sqlite3" or data.get("db_entry") != DB_ARCHIVE_ENTRY:
        raise BackupValidationError("Backup manifest does not describe a valid Flowdow SQLite DB.")

    db_sha256 = str(data.get("db_sha256", "")).strip().lower()
    if not _SHA256_RE.match(db_sha256):
        raise BackupValidationError("Backup manifest contains an invalid db_sha256 digest.")
    if DB_ARCHIVE_ENTRY not in file_entries:
        raise BackupValidationError(f"Backup archive is missing {DB_ARCHIVE_ENTRY}.")

    raw_media = data.get("media_files")
    if not isinstance(raw_media, dict):
        raise BackupValidationError("Backup manifest media_files must be a JSON object.")

    validated_media: dict[str, str] = {}
    expected_media_entries: set[str] = set()
    for rel_key, digest in raw_media.items():
        if not isinstance(rel_key, str) or not is_safe_archive_relpath(rel_key):
            raise BackupValidationError(f"Invalid media path in manifest: {rel_key!r}")
        norm_digest = str(digest).strip().lower()
        if not _SHA256_RE.match(norm_digest):
            raise BackupValidationError(f"Invalid SHA-256 digest for media {rel_key!r}.")
        zip_entry = f"media/{rel_key}"
        if zip_entry not in file_entries:
            raise BackupValidationError(f"Media file listed in manifest is missing: {zip_entry}")
        validated_media[rel_key] = norm_digest
        expected_media_entries.add(zip_entry)

    actual_media_entries = {name for name in file_entries if name.startswith("media/")}
    if actual_media_entries != expected_media_entries:
        raise BackupValidationError("Archive contains unlisted media files outside manifest.json.")

    return BackupManifest(
        format_version=BACKUP_FORMAT_VERSION,
        app_name="Flowdow",
        app_version=str(data.get("app_version", "0.1.0")),
        created_at=str(data.get("created_at", "")),
        runtime_profile=str(data.get("runtime_profile", "desktop")),
        db_engine="sqlite3",
        db_entry=DB_ARCHIVE_ENTRY,
        db_sha256=db_sha256,
        media_files=validated_media,
    )


def stream_extract_verified(
    zf: zipfile.ZipFile,
    *,
    entry_name: str,
    dest_path: Path,
    expected_sha256: str,
    declared_size: int,
) -> int:
    """Extracts a ZIP entry in bounded chunks, enforcing declared size and SHA-256 match."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    written = 0
    max_allowed = min(max(0, declared_size) + 4096, MAX_BACKUP_UNCOMPRESSED_BYTES)

    with zf.open(entry_name, "r") as src, open(dest_path, "wb") as dst:
        while chunk := src.read(65536):
            written += len(chunk)
            if written > max_allowed or (
                declared_size > 0
                and written / max(zf.getinfo(entry_name).compress_size, 1)
                > MAX_BACKUP_COMPRESSION_RATIO
                and written > 1024 * 1024
            ):
                raise BackupValidationError(
                    f"Extracted size exceeded bounds for backup entry {entry_name}"
                )
            digest.update(chunk)
            dst.write(chunk)

    actual_sha = digest.hexdigest()
    if actual_sha != expected_sha256:
        raise BackupValidationError(
            f"Checksum mismatch for {entry_name}: expected {expected_sha256}, got {actual_sha}"
        )
    return written
