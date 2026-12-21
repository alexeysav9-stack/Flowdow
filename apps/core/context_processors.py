"""Global template context processors."""

from datetime import datetime

from django.conf import settings
from django.http import HttpRequest

from apps.core.permissions import build_user_permissions_context
from apps.organizations.services import OrganizationService
from config.runtime import resolve_app_version


def global_context(request: HttpRequest) -> dict:
    """Provides application-wide variables and permission flags to all rendered templates."""
    return {
        "APP_NAME": "Flowdow",
        "APP_VERSION": getattr(settings, "APP_VERSION", None)
        or resolve_app_version(getattr(settings, "BASE_DIR", None)),
        "CURRENT_YEAR": datetime.now().year,
        "ORGANIZATION_NAME": OrganizationService.get_workspace_display_name(),
        "DEBUG_MODE": settings.DEBUG,
        "onlyoffice_enabled": settings.ONLYOFFICE_ENABLED,
        "onlyoffice_api": settings.ONLYOFFICE_API,
        "user_permissions": build_user_permissions_context(getattr(request, "user", None)),
    }
