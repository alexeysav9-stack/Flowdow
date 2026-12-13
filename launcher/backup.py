"""One-click consistent ZIP backup and transactional restore for Flowdow SQLite data."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import dotenv_values

from config.runtime.env import ensure_data_dir_layout
from config.runtime.storage import assert_local_sqlite_storage
from config.runtime.version import resolve_app_version
from launcher.backup_security import (
    BACKUP_FORMAT_VERSION,
    DB_ARCHIVE_ENTRY,
    BackupManifest,
    sha256_file,
    stream_extract_verified,
    validate_and_parse_backup_zip,
    validate_sqlite_integrity,
)
from launcher.exceptions import (
    BackupError,
    BackupUnsupportedDatabaseError,
    BackupValidationError,
    RestoreError,
)

if TYPE_CHECKING:
    from launcher.runtime import FlowdowRuntimeManager


@dataclass(frozen=True, slots=True)
class BackupInfo:
    """Metadata describing a completed backup archive on disk."""

    archive_path: Path
    size_bytes: int
    manifest: BackupManifest


def _assert_sqlite_backup_supported(data_dir: Path) -> Path:
    data_env = data_dir / ".env"
    if data_env.is_file():
        values = dotenv_values(data_env)
        db_engine = str(values.get("DB_ENGINE") or "").strip()
        if db_engine and "sqlite3" not in db_engine:
            raise BackupUnsupportedDatabaseError(
                f"One-click ZIP backup supports SQLite only; configured DB_ENGINE is {db_engine!r}. "
                "Use pg_dump/pg_restore for PostgreSQL deployments."
            )

    db_path = data_dir / "flowdow.sqlite3"
    assert_local_sqlite_storage(db_path)
    return db_path


def _remove_sqlite_sidecars(db_path: Path) -> None:
    for suffix in ("-wal", "-shm", "-journal"):
        sidecar = db_path.with_name(f"{db_path.name}{suffix}")
        for attempt in range(10):
            try:
                sidecar.unlink(missing_ok=True)
                break
            except PermissionError:
                if attempt >= 9:
                    raise
                time.sleep(0.15)


def _move_with_retry(src: Path, dst: Path) -> None:
    for attempt in range(10):
        try:
            shutil.move(str(src), str(dst))
            return
        except PermissionError:
            if attempt >= 9:
                raise
            time.sleep(0.15)


class BackupService:
    """Creates consistent WAL-safe ZIP backups and performs rollback-safe restores."""

    @classmethod
    def create_backup(
        cls,
        data_dir: Path,
        output_path: Path | None = None,
        *,
        backup_dir: Path | None = None,
        profile: str = "desktop",
        app_version: str | None = None,
    ) -> BackupInfo:
        """Creates an atomic ZIP backup using sqlite3.Connection.backup() plus media files."""
        resolved_app_version = (app_version or "").strip() or resolve_app_version()
        resolved_data_dir = Path(data_dir)
        db_path = _assert_sqlite_backup_supported(resolved_data_dir)
        if not db_path.is_file():
            raise BackupError(f"SQLite database does not exist yet at '{db_path}'.")

        if output_path is not None:
            target_zip = Path(output_path)
        else:
            dest_dir = (
                Path(backup_dir) if backup_dir is not None else (resolved_data_dir / "backups")
            )
            stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            target_zip = dest_dir / f"flowdow_backup_{stamp}.zip"

        target_zip.parent.mkdir(parents=True, exist_ok=True)
        tmp_zip = target_zip.with_name(f".{target_zip.name}.tmp.{os.getpid()}")

        try:
            with tempfile.TemporaryDirectory(prefix="flowdow_bkp_") as tmp_dir_raw:
                staged_db = Path(tmp_dir_raw) / "flowdow.sqlite3"
                src_conn = sqlite3.connect(str(db_path), timeout=15.0)
                try:
                    dst_conn = sqlite3.connect(str(staged_db))
                    try:
                        src_conn.backup(dst_conn, pages=256, sleep=0.01)
                    finally:
                        dst_conn.close()
                finally:
                    src_conn.close()

                validate_sqlite_integrity(staged_db)
                db_sha256 = sha256_file(staged_db)

                media_dir = resolved_data_dir / "media"
                media_entries: list[tuple[Path, str]] = []
                media_hashes: dict[str, str] = {}
                if media_dir.is_dir():
                    for file_path in sorted(media_dir.rglob("*")):
                        if file_path.is_file() and not file_path.is_symlink():
                            rel_posix = file_path.relative_to(media_dir).as_posix()
                            media_hashes[rel_posix] = sha256_file(file_path)
                            media_entries.append((file_path, f"media/{rel_posix}"))

                manifest = BackupManifest(
                    format_version=BACKUP_FORMAT_VERSION,
                    app_name="Flowdow",
                    app_version=resolved_app_version,
                    created_at=datetime.now(UTC).isoformat(),
                    runtime_profile=profile,
                    db_engine="sqlite3",
                    db_entry=DB_ARCHIVE_ENTRY,
                    db_sha256=db_sha256,
                    media_files=media_hashes,
                )

                with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("manifest.json", json.dumps(asdict(manifest), indent=2))
                    zf.write(staged_db, arcname=DB_ARCHIVE_ENTRY)
                    for src_file, arcname in media_entries:
                        zf.write(src_file, arcname=arcname)

            os.replace(tmp_zip, target_zip)
        except Exception:
            tmp_zip.unlink(missing_ok=True)
            raise

        return BackupInfo(
            archive_path=target_zip,
            size_bytes=target_zip.stat().st_size,
            manifest=manifest,
        )

    @classmethod
    def inspect_backup(cls, archive_path: Path) -> BackupManifest:
        """Validates archive safety and manifest metadata without extracting files."""
        archive = Path(archive_path)
        if not archive.is_file():
            raise BackupValidationError(f"Backup archive not found: '{archive}'.")
        try:
            with zipfile.ZipFile(archive, "r") as zf:
                return validate_and_parse_backup_zip(zf)
        except zipfile.BadZipFile as exc:
            raise BackupValidationError(
                f"Corrupt or invalid ZIP archive '{archive}': {exc}"
            ) from exc

    @classmethod
    def restore_backup(
        cls,
        archive_path: Path,
        data_dir: Path,
        *,
        runtime_manager: FlowdowRuntimeManager | None = None,
        run_migrations: bool = True,
        restart_if_running: bool = True,
    ) -> BackupManifest:
        """Validates and restores DB + media from ZIP with automatic rollback on failure."""
        resolved_data_dir = Path(data_dir)
        ensure_data_dir_layout(resolved_data_dir)
        live_db = _assert_sqlite_backup_supported(resolved_data_dir)
        live_media = resolved_data_dir / "media"

        archive = Path(archive_path)
        manifest = cls.inspect_backup(archive)

        token_suffix = f"{os.getpid()}_{int(time.time() * 1000)}"
        staging_dir = resolved_data_dir / f".restore_staging_{token_suffix}"
        rollback_dir = resolved_data_dir / f".restore_rollback_{token_suffix}"
        staged_db = staging_dir / "flowdow.sqlite3"
        staged_media = staging_dir / "media"

        try:
            staging_dir.mkdir(parents=True, exist_ok=True)
            staged_media.mkdir(parents=True, exist_ok=True)

            with zipfile.ZipFile(archive, "r") as zf:
                db_info = zf.getinfo(DB_ARCHIVE_ENTRY)
                stream_extract_verified(
                    zf,
                    entry_name=DB_ARCHIVE_ENTRY,
                    dest_path=staged_db,
                    expected_sha256=manifest.db_sha256,
                    declared_size=db_info.file_size,
                )
                for rel_posix, expected_sha in manifest.media_files.items():
                    zip_entry = f"media/{rel_posix}"
                    entry_info = zf.getinfo(zip_entry)
                    stream_extract_verified(
                        zf,
                        entry_name=zip_entry,
                        dest_path=staged_media / rel_posix,
                        expected_sha256=expected_sha,
                        declared_size=entry_info.file_size,
                    )

            validate_sqlite_integrity(staged_db)

            was_running = False
            if runtime_manager is not None:
                status = runtime_manager.get_status()
                if status.state == "running":
                    was_running = True
                    runtime_manager.stop()

            rollback_dir.mkdir(parents=True, exist_ok=True)
            swapped = False
            try:
                if live_db.is_file():
                    _move_with_retry(live_db, rollback_dir / "flowdow.sqlite3")
                _remove_sqlite_sidecars(live_db)

                if live_media.exists():
                    _move_with_retry(live_media, rollback_dir / "media")

                swapped = True
                _move_with_retry(staged_db, live_db)
                _move_with_retry(staged_media, live_media)

                if run_migrations and runtime_manager is not None:
                    runtime_manager.run_migrations()
            except Exception as exc:
                if swapped:
                    _remove_sqlite_sidecars(live_db)
                    if live_db.exists():
                        live_db.unlink(missing_ok=True)
                    if live_media.exists():
                        shutil.rmtree(live_media, ignore_errors=True)
                    rb_db = rollback_dir / "flowdow.sqlite3"
                    if rb_db.is_file():
                        _move_with_retry(rb_db, live_db)
                    rb_media = rollback_dir / "media"
                    if rb_media.exists():
                        _move_with_retry(rb_media, live_media)
                shutil.rmtree(rollback_dir, ignore_errors=True)
                raise RestoreError(f"Failed to restore backup '{archive}': {exc}") from exc

            shutil.rmtree(rollback_dir, ignore_errors=True)

            if was_running and restart_if_running and runtime_manager is not None:
                runtime_manager.start(run_migrations=False)

            return manifest
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
