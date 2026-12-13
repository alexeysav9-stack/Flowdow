"""Tests for Stage 2 launcher engine: port discovery, LAN ranking, runtime lifecycle, diagnostics, and ZIP backup/restore."""

from __future__ import annotations

import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

from config.runtime import resolve_app_version
from launcher import (
    BackupService,
    BackupUnsupportedDatabaseError,
    BackupValidationError,
    DatabaseLockedError,
    FlowdowRuntimeManager,
    PortUnavailableError,
    RestoreError,
    RuntimeConfig,
    ServerAlreadyRunningError,
    ServerStartupError,
    build_access_urls,
    collect_diagnostics,
    find_available_port,
    get_primary_lan_ip,
    is_port_available,
    list_lan_candidates,
)
from launcher import network as launcher_network

BASE_DIR = Path(__file__).resolve().parent.parent


def _reserve_port_block(count: int = 4) -> tuple[list[socket.socket], int]:
    """Allocates contiguous free ports safely avoiding high ephemeral / Hyper-V reserved ranges."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        base_port = int(probe.getsockname()[1])

    offset = 20000 + (base_port % 25000)
    candidate_starts = [
        *range(offset, 48000),
        *range(20000, offset),
        *range(48000, 65000 - count),
    ]
    for start in candidate_starts:
        socks: list[socket.socket] = []
        ok = True
        for i in range(count):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.bind(("127.0.0.1", start + i))
                socks.append(s)
            except OSError:
                s.close()
                ok = False
                break
        if ok:
            return socks, start
        for s in socks:
            s.close()
    raise RuntimeError("Could not reserve contiguous test ports")


def test_find_available_port_prefers_free_falls_back_and_errors():
    """find_available_port picks preferred_port if free, skips occupied ones, and raises when exhausted."""
    socks, start = _reserve_port_block(3)
    try:
        # Release all first -> picks start
        for s in socks:
            s.close()
        assert is_port_available("127.0.0.1", start) is True
        assert (
            find_available_port(
                host="127.0.0.1",
                preferred_port=start,
                fallback_start=start + 1,
                fallback_end=start + 2,
            )
            == start
        )

        # Occupy start and start+1 -> falls back to start+2
        occ1 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        occ2 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            occ1.bind(("127.0.0.1", start))
            occ1.listen(1)
            occ2.bind(("127.0.0.1", start + 1))
            occ2.listen(1)

            assert is_port_available("127.0.0.1", start) is False
            picked = find_available_port(
                host="127.0.0.1",
                preferred_port=start,
                fallback_start=start + 1,
                fallback_end=start + 2,
            )
            assert picked == start + 2

            # Occupy start+2 too -> PortUnavailableError
            occ3 = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                occ3.bind(("127.0.0.1", start + 2))
                occ3.listen(1)
                with pytest.raises(PortUnavailableError):
                    find_available_port(
                        host="127.0.0.1",
                        preferred_port=start,
                        fallback_start=start + 1,
                        fallback_end=start + 2,
                    )
            finally:
                occ3.close()
        finally:
            occ1.close()
            occ2.close()
    finally:
        for s in socks:
            s.close()

    with pytest.raises(PortUnavailableError):
        find_available_port(preferred_port=0)


def test_lan_candidate_ranking_prioritizes_gateway_and_deprioritizes_virtual_adapters(monkeypatch):
    """LAN IP selection puts default-gateway physical adapter first and ignores Docker/VPN/WSL switches."""
    assert launcher_network.is_virtual_interface_name("docker0") is True
    assert launcher_network.is_virtual_interface_name("vEthernet (WSL)") is True
    assert launcher_network.is_virtual_interface_name("Tailscale") is True
    assert launcher_network.is_virtual_interface_name("wg0") is True
    assert launcher_network.is_virtual_interface_name("Ethernet") is False
    assert launcher_network.is_virtual_interface_name("enp3s0") is False

    monkeypatch.setattr(launcher_network.sys, "platform", "linux")
    monkeypatch.setattr(launcher_network.os, "name", "posix")
    monkeypatch.setattr(launcher_network, "_linux_default_gateway_interfaces", lambda: {"enp3s0"})
    monkeypatch.setattr(
        launcher_network,
        "_linux_interface_ipv4s",
        lambda: [
            ("docker0", "172.17.0.1"),
            ("wg0", "10.66.0.2"),
            ("vEthernet (Hyper-V)", "172.25.0.1"),
            ("enp4s0", "192.168.50.10"),
            ("enp3s0", "192.168.1.45"),
            ("cgnat0", "100.64.5.6"),
            ("public0", "8.8.8.8"),
        ],
    )
    monkeypatch.setattr(launcher_network, "_probe_outbound_ipv4", lambda: "192.168.1.45")
    monkeypatch.setattr(launcher_network.socket, "getaddrinfo", lambda *a, **kw: [])

    candidates = list_lan_candidates()
    ips = [c.ip for c in candidates]
    assert ips == ["192.168.1.45", "192.168.50.10"]
    assert get_primary_lan_ip() == "192.168.1.45"

    local_url, lan_urls = build_access_urls("lan", 8015)
    assert local_url == "http://127.0.0.1:8015"
    assert lan_urls == ["http://192.168.1.45:8015", "http://192.168.50.10:8015"]

    desktop_local, desktop_lan = build_access_urls("desktop", 8015)
    assert desktop_local == "http://127.0.0.1:8015"
    assert desktop_lan == []


@pytest.mark.parametrize("lock_mode", ["EXCLUSIVE", "IMMEDIATE"])
def test_runtime_manager_migration_detects_sqlite_lock(tmp_path: Path, lock_mode: str):
    """run_migrations classifies SQLite lock contention (EXCLUSIVE or IMMEDIATE) into DatabaseLockedError."""
    data_dir = tmp_path / f"locked_data_{lock_mode.lower()}"
    cfg = RuntimeConfig(
        project_root=BASE_DIR,
        profile="desktop",
        data_dir=data_dir,
        extra_env={"SQLITE_TIMEOUT": "1"},
    )
    manager = FlowdowRuntimeManager(cfg)
    manager.run_migrations()

    # Hold a write/exclusive SQLite lock from another connection while invoking migrate
    db_path = data_dir / "flowdow.sqlite3"
    locker = sqlite3.connect(str(db_path), isolation_level=None)
    try:
        locker.execute(f"BEGIN {lock_mode}")
        with pytest.raises(DatabaseLockedError):
            manager.run_migrations()
    finally:
        locker.execute("ROLLBACK")
        locker.close()


def test_runtime_manager_start_fallback_diagnostics_restart_and_stop(tmp_path: Path):
    """Full runtime lifecycle: migration, port fallback, /health/, diagnostics, mode switch restart, and stop."""
    data_dir = tmp_path / "mgr_data"
    static_dir = tmp_path / "staticfiles"
    socks, start_port = _reserve_port_block(4)
    for s in socks:
        s.close()

    # Occupy start_port so runtime manager must fall back cleanly to start_port + 1
    occupier = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    occupier.bind(("127.0.0.1", start_port))
    occupier.listen(1)

    cfg = RuntimeConfig(
        project_root=BASE_DIR,
        profile="desktop",
        data_dir=data_dir,
        preferred_port=start_port,
        fallback_port_start=start_port + 1,
        fallback_port_end=start_port + 3,
        static_root=static_dir,
        startup_timeout=25.0,
    )
    manager = FlowdowRuntimeManager(cfg)

    try:
        status = manager.start()
        assert status.state == "running"
        assert status.profile == "desktop"
        assert status.port == start_port + 1
        assert status.healthy is True
        assert status.pid is not None
        assert status.local_url == f"http://127.0.0.1:{start_port + 1}"

        # Idempotent start in same profile returns existing instance
        again = manager.start(profile="desktop")
        assert again.pid == status.pid
        assert again.port == status.port

        # Switching profile without stop/restart raises ServerAlreadyRunningError
        with pytest.raises(ServerAlreadyRunningError):
            manager.start(profile="lan")

        # Diagnostics snapshot reports WAL mode, DB size, health, and logs
        diag = collect_diagnostics(cfg, status=status)
        assert diag["db_exists"] is True
        assert diag["sqlite_journal_mode"] == "wal"
        assert diag["health"]["healthy"] is True
        assert diag["disk_free_bytes"] > 0

        # Release occupier, restart into LAN profile -> creates .setup_token and binds 0.0.0.0
        occupier.close()
        lan_status = manager.restart(profile="lan", preferred_port=start_port)
        assert lan_status.state == "running"
        assert lan_status.profile == "lan"
        assert lan_status.host == "0.0.0.0"
        assert lan_status.port == start_port
        assert lan_status.healthy is True
        assert lan_status.setup_token_file is not None
        assert lan_status.setup_token_file.is_file()

        stopped = manager.stop()
        assert stopped.state == "stopped"
        assert stopped.pid is None
        assert is_port_available("0.0.0.0", start_port) is True
    finally:
        manager.stop()
        occupier.close()


def test_runtime_manager_early_exit_records_last_error(tmp_path: Path):
    """If the Waitress child process crashes immediately, start raises ServerStartupError with log tail."""
    data_dir = tmp_path / "crash_data"
    cfg = RuntimeConfig(
        project_root=BASE_DIR,
        profile="desktop",
        data_dir=data_dir,
        extra_env={"FLOWDOW_RUNTIME_PROFILE": "broken_invalid_profile"},
        startup_timeout=10.0,
    )
    manager = FlowdowRuntimeManager(cfg)

    with pytest.raises(ServerStartupError):
        manager.start(run_migrations=False)

    status = manager.get_status()
    assert status.state == "error"
    assert status.last_error


def test_backup_create_while_running_and_restore_cycle(tmp_path: Path):
    """Creates consistent WAL-safe ZIP backup while server runs, then restores DB & media with restart."""
    data_dir = tmp_path / "bkp_data"
    static_dir = tmp_path / "staticfiles"
    socks, port = _reserve_port_block(2)
    for s in socks:
        s.close()

    cfg = RuntimeConfig(
        project_root=BASE_DIR,
        profile="desktop",
        data_dir=data_dir,
        preferred_port=port,
        fallback_port_start=port + 1,
        fallback_port_end=port + 1,
        static_root=static_dir,
        startup_timeout=25.0,
    )
    manager = FlowdowRuntimeManager(cfg)

    try:
        status = manager.start()
        assert status.healthy is True

        # Seed an admin + organization + sample media file in data_dir
        seed_code = (
            "import django; django.setup(); "
            "from apps.core.setup import SetupService; "
            "SetupService.complete_initial_setup("
            "organization_name='Backup Org', username='bkpadmin', password='BackupStrong!2026')"
        )
        subprocess.run(
            [sys.executable, "-c", seed_code],
            cwd=BASE_DIR,
            env=manager._build_env(profile="desktop", port=status.port),
            check=True,
            capture_output=True,
            text=True,
        )
        sample_media = data_dir / "media" / "templates" / "contract.docx"
        sample_media.parent.mkdir(parents=True, exist_ok=True)
        sample_media.write_bytes(b"PK\x03\x04dummy-docx-content")

        # Create an online backup while Waitress is actively running and another thread reads/writes SQLite
        db_path = data_dir / "flowdow.sqlite3"
        writer_errors: list[Exception] = []
        stop_writer = threading.Event()

        def _bg_reader_writer():
            conn = sqlite3.connect(str(db_path), timeout=15.0)
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS _bkp_probe (id INTEGER PRIMARY KEY, n INT)"
                )
                conn.commit()
                idx = 0
                while not stop_writer.is_set():
                    conn.execute("INSERT INTO _bkp_probe (n) VALUES (?)", (idx,))
                    conn.commit()
                    idx += 1
                    time.sleep(0.02)
            except Exception as exc:
                writer_errors.append(exc)
            finally:
                conn.close()

        t = threading.Thread(target=_bg_reader_writer, daemon=True)
        t.start()
        time.sleep(0.08)
        try:
            backup_info = BackupService.create_backup(data_dir, profile="desktop")
        finally:
            stop_writer.set()
            t.join(timeout=5)

        assert not writer_errors
        assert backup_info.archive_path.is_file()
        assert backup_info.manifest.app_version == resolve_app_version()
        assert backup_info.manifest.media_files.get("templates/contract.docx")
        with zipfile.ZipFile(backup_info.archive_path, "r") as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            assert "db/flowdow.sqlite3" in names
            assert "media/templates/contract.docx" in names
            # Secrets, tokens, logs, and runtime state must NEVER be bundled
            assert not any(".secret_key" in n or ".setup_token" in n or "logs/" in n for n in names)

        # Mutate live state after backup: change org name, remove original media, add post-backup file
        mutate_code = (
            "import django; django.setup(); "
            "from apps.organizations.models import Organization; "
            "org = Organization.objects.get(); org.name = 'Mutated Later'; org.save()"
        )
        subprocess.run(
            [sys.executable, "-c", mutate_code],
            cwd=BASE_DIR,
            env=manager._build_env(profile="desktop", port=status.port),
            check=True,
            capture_output=True,
            text=True,
        )
        sample_media.unlink()
        extra_media = data_dir / "media" / "output" / "stale_post_backup.docx"
        extra_media.parent.mkdir(parents=True, exist_ok=True)
        extra_media.write_bytes(b"post-backup-garbage")

        # Restore backup: stops Waitress, cleans stale WAL/SHM, restores DB + media, migrates, restarts
        restored_manifest = BackupService.restore_backup(
            backup_info.archive_path,
            data_dir,
            runtime_manager=manager,
        )
        assert restored_manifest.db_sha256 == backup_info.manifest.db_sha256

        post_status = manager.get_status()
        assert post_status.state == "running"
        assert post_status.healthy is True
        assert sample_media.read_bytes() == b"PK\x03\x04dummy-docx-content"
        assert not extra_media.exists()

        verify_code = (
            "import django; django.setup(); "
            "from apps.organizations.models import Organization; "
            "print(Organization.objects.get().name)"
        )
        verify_res = subprocess.run(
            [sys.executable, "-c", verify_code],
            cwd=BASE_DIR,
            env=manager._build_env(profile="desktop", port=post_status.port),
            check=True,
            capture_output=True,
            text=True,
        )
        assert verify_res.stdout.strip() == "Backup Org"
    finally:
        manager.stop()


def test_backup_security_rejects_traversal_symlinks_tampered_hashes_and_postgres(tmp_path: Path):
    """Backup inspection/restore rejects PostgreSQL, Zip-Slip paths, symlinks, unlisted files, and tampered hashes."""
    pg_dir = tmp_path / "pg_data"
    pg_dir.mkdir(parents=True)
    (pg_dir / ".env").write_text("DB_ENGINE=django.db.backends.postgresql\n", encoding="utf-8")
    with pytest.raises(BackupUnsupportedDatabaseError):
        BackupService.create_backup(pg_dir)

    # Create a valid baseline backup first
    src_dir = tmp_path / "src_data"
    (src_dir / "media").mkdir(parents=True)
    db_file = src_dir / "flowdow.sqlite3"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE t (x INT)")
    conn.execute("INSERT INTO t VALUES (42)")
    conn.commit()
    conn.close()
    (src_dir / "media" / "ok.txt").write_text("hello", encoding="utf-8")

    bkp = BackupService.create_backup(src_dir, output_path=tmp_path / "valid.zip")
    valid_bytes = bkp.archive_path.read_bytes()

    # 1. Path traversal entry
    bad_trav = tmp_path / "trav.zip"
    with zipfile.ZipFile(bad_trav, "w") as zf:
        zf.writestr("../evil.txt", "x")
    with pytest.raises(BackupValidationError):
        BackupService.inspect_backup(bad_trav)

    # 2. Symlink entry
    bad_sym = tmp_path / "symlink.zip"
    with zipfile.ZipFile(bad_sym, "w") as zf:
        zi = zipfile.ZipInfo("media/link")
        zi.external_attr = (stat.S_IFLNK | 0o777) << 16
        zf.writestr(zi, "/etc/passwd")
    with pytest.raises(BackupValidationError):
        BackupService.inspect_backup(bad_sym)

    # 3. Unlisted file inside media/ not in manifest
    bad_extra = tmp_path / "extra_media.zip"
    bad_extra.write_bytes(valid_bytes)
    with zipfile.ZipFile(bad_extra, "a") as zf:
        zf.writestr("media/sneaky.txt", "unlisted")
    with pytest.raises(BackupValidationError):
        BackupService.inspect_backup(bad_extra)

    # 4. Tampered SQLite content (SHA-256 mismatch on restore)
    bad_hash = tmp_path / "tampered_db.zip"
    with (
        zipfile.ZipFile(bkp.archive_path, "r") as zin,
        zipfile.ZipFile(bad_hash, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "db/flowdow.sqlite3":
                data = b"corrupted-sqlite-bytes"
            zout.writestr(item.filename, data)

    restore_target = tmp_path / "restore_target"
    with pytest.raises(BackupValidationError):
        BackupService.restore_backup(bad_hash, restore_target, run_migrations=False)


def test_restore_rollback_preserves_live_data_if_migration_fails(tmp_path: Path):
    """If post-swap migration fails during restore, live SQLite and media roll back intact."""
    src_dir = tmp_path / "backup_src"
    (src_dir / "media").mkdir(parents=True)
    src_db = src_dir / "flowdow.sqlite3"
    c1 = sqlite3.connect(str(src_db))
    c1.execute("CREATE TABLE marker (name TEXT)")
    c1.execute("INSERT INTO marker VALUES ('from_backup')")
    c1.commit()
    c1.close()
    (src_dir / "media" / "restored.txt").write_text("restored-content", encoding="utf-8")
    bkp = BackupService.create_backup(src_dir, output_path=tmp_path / "good_bkp.zip")

    live_dir = tmp_path / "live_data"
    (live_dir / "media").mkdir(parents=True)
    live_db = live_dir / "flowdow.sqlite3"
    c2 = sqlite3.connect(str(live_db))
    c2.execute("CREATE TABLE marker (name TEXT)")
    c2.execute("INSERT INTO marker VALUES ('live_original')")
    c2.commit()
    c2.close()
    (live_dir / "media" / "live_important.txt").write_text("keep-me", encoding="utf-8")

    manager = FlowdowRuntimeManager(RuntimeConfig(project_root=BASE_DIR, data_dir=live_dir))
    with patch.object(manager, "run_migrations", side_effect=RuntimeError("Simulated failure")):
        with pytest.raises(RestoreError):
            BackupService.restore_backup(bkp.archive_path, live_dir, runtime_manager=manager)

    # Live DB and live media remain completely untouched after rollback
    assert (live_dir / "media" / "live_important.txt").read_text(encoding="utf-8") == "keep-me"
    assert not (live_dir / "media" / "restored.txt").exists()
    check_conn = sqlite3.connect(str(live_db))
    try:
        rows = check_conn.execute("SELECT name FROM marker").fetchall()
        assert rows == [("live_original",)]
    finally:
        check_conn.close()
    assert not list(live_dir.glob(".restore_rollback_*"))
    assert not list(live_dir.glob(".restore_staging_*"))


def test_windows_pid_termination_and_high_ephemeral_port_block_reservation(monkeypatch):
    """Detached Windows PID termination falls back to Win32 TerminateProcess + wait cleanly."""
    from unittest.mock import MagicMock

    from launcher import process as launcher_process

    fake_kernel32 = MagicMock()
    fake_kernel32.OpenProcess.return_value = 777
    pid_alive = iter([True, True, False])

    with (
        patch.object(launcher_process.os, "name", "nt"),
        patch.object(launcher_process.subprocess, "run") as mock_taskkill,
        patch.object(launcher_process, "_get_win32_kernel32", return_value=fake_kernel32),
        patch.object(
            launcher_process,
            "is_pid_running",
            side_effect=lambda _pid: next(pid_alive, False),
        ),
    ):
        launcher_process.terminate_managed_process(43210, proc=None, stop_timeout=2.0)

    mock_taskkill.assert_called_once()
    fake_kernel32.OpenProcess.assert_called_once_with(0x00100001, False, 43210)
    fake_kernel32.TerminateProcess.assert_called_once_with(777, 1)
    fake_kernel32.WaitForSingleObject.assert_called_once_with(777, 2000)
    fake_kernel32.CloseHandle.assert_called_once_with(777)

    # Simulate Windows ephemeral port >= 60000 in _reserve_port_block without raising
    class FakeProbeSocket:
        def __init__(self, *_a, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def bind(self, addr):
            self._port = 63500 if addr[1] == 0 else addr[1]

        def getsockname(self):
            return ("127.0.0.1", self._port)

        def close(self):
            pass

    monkeypatch.setattr(socket, "socket", FakeProbeSocket)
    socks, start = _reserve_port_block(4)
    assert len(socks) == 4
    assert 20000 <= start < 65000
