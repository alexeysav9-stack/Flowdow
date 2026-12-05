"""Domain exceptions for the Flowdow launcher runtime, diagnostics, and backup engine."""

from __future__ import annotations


class LauncherError(RuntimeError):
    """Base error raised by Flowdow launcher runtime operations."""


class PortUnavailableError(LauncherError):
    """Raised when no free TCP port is available in the configured port range."""


class MigrationError(LauncherError):
    """Raised when pre-startup database migrations fail."""


class DatabaseLockedError(MigrationError):
    """Raised when SQLite database is locked by another running process."""


class ServerStartupError(LauncherError):
    """Raised when the managed Waitress server fails to start or become healthy."""


class ServerAlreadyRunningError(LauncherError):
    """Raised when trying to start a conflicting Flowdow runtime instance."""


class BackupError(LauncherError):
    """Base error for Flowdow backup and restore operations."""


class BackupValidationError(BackupError):
    """Raised when a backup archive fails integrity or security checks."""


class BackupUnsupportedDatabaseError(BackupError):
    """Raised when one-click SQLite backup is invoked on an unsupported DB backend."""


class RestoreError(BackupError):
    """Raised when restoring a backup archive fails."""


class ServiceError(LauncherError):
    """Base error for Windows service lifecycle and registration operations."""


class ServiceBackendUnavailableError(ServiceError):
    """Raised when neither NSSM nor pywin32 is available to host the Windows service."""


class ServicePermissionError(ServiceError):
    """Raised when Windows service or firewall setup requires UAC elevation or is denied."""


class FirewallError(LauncherError):
    """Raised when reading or updating Windows Firewall rules fails."""


class DatabaseConfigError(LauncherError):
    """Raised when external database configuration or connection validation fails."""
