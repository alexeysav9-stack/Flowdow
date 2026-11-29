"""Accounts business logic and service layer."""

from apps.accounts.services.auth import AuthProfileService
from apps.accounts.services.management import UserManagementError, UserManagementService


class UserService(AuthProfileService, UserManagementService):
    """Unified facade exposing authentication, profile, and admin user management operations."""


__all__ = ["UserManagementError", "UserService"]
