"""Organization service layer."""

from typing import Any

from django.conf import settings
from django.db import DatabaseError, transaction
from django.utils.translation import gettext_lazy as _

from apps.audit.services import AuditService
from apps.core.permissions import can_manage_organization_settings, require_permission
from apps.organizations.models import Organization, OrganizationSettings


class OrganizationService:
    """Service managing single-tenant workspace configuration."""

    DEFAULT_DATE_FORMAT = "DD.MM.YYYY"

    @classmethod
    def get_active_organization(cls) -> Organization | None:
        """Returns the current active workspace organization without auto-provisioning."""
        return Organization.objects.select_related("settings").order_by("id").first()

    @classmethod
    def get_workspace_display_name(cls) -> str:
        """Returns organization display name from workspace data with env fallback."""
        default_name = getattr(settings, "FLOWDOW_ORGANIZATION_NAME", "Flowdow Workspace")
        try:
            org_name = Organization.objects.order_by("id").values_list("name", flat=True).first()
            if org_name and org_name.strip():
                return org_name.strip()
        except DatabaseError:
            return default_name
        return default_name

    @classmethod
    def get_effective_date_format(cls) -> str:
        """Returns configured document date format from active OrganizationSettings."""
        try:
            configured = (
                OrganizationSettings.objects.order_by("id")
                .values_list("default_date_format", flat=True)
                .first()
            )
            if configured and configured.strip():
                return configured.strip()
        except DatabaseError:
            return cls.DEFAULT_DATE_FORMAT
        return cls.DEFAULT_DATE_FORMAT

    @classmethod
    def get_or_create_default(cls) -> Organization:
        """Retrieves or provisions the single primary organization and its settings safely."""
        default_name = getattr(settings, "FLOWDOW_ORGANIZATION_NAME", "Flowdow Workspace")
        with transaction.atomic():
            org = cls.get_active_organization()
            if org is None:
                org, _created = Organization.objects.get_or_create(
                    is_default=True,
                    defaults={"name": default_name},
                )
            OrganizationSettings.objects.get_or_create(organization=org)
            return Organization.objects.select_related("settings").get(pk=org.pk)

    @classmethod
    def save_settings_forms(
        cls,
        org_form: Any,
        settings_form: Any,
        user: Any | None = None,
        *,
        ip_address: str | None = None,
    ) -> Organization:
        """Persists validated organization and settings forms with RBAC enforcement and audit log."""
        if user is not None:
            require_permission(
                can_manage_organization_settings(user),
                _("Изменять настройки организации может только администратор."),
            )
        with transaction.atomic():
            org = org_form.save()
            settings_form.save()

        AuditService.log(
            action="SETTINGS_UPDATED",
            user=user,
            resource_type="Organization",
            resource_id=str(org.id),
            details={"organization_name": org.name},
            ip_address=ip_address,
        )
        return org

    @classmethod
    def update_organization(
        cls,
        org: Organization,
        name: str,
        legal_name: str = "",
        tax_id: str = "",
        email: str = "",
        phone: str = "",
        address: str = "",
        website: str = "",
        user: Any | None = None,
        *,
        ip_address: str | None = None,
    ) -> Organization:
        if user is not None:
            require_permission(
                can_manage_organization_settings(user),
                _("Изменять настройки организации может только администратор."),
            )
        org.name = name
        org.legal_name = legal_name
        org.tax_id = tax_id
        org.email = email
        org.phone = phone
        org.address = address
        org.website = website
        org.save()

        AuditService.log(
            action="SETTINGS_UPDATED",
            user=user,
            resource_type="Organization",
            resource_id=str(org.id),
            details={"organization_name": org.name},
            ip_address=ip_address,
        )
        return org
