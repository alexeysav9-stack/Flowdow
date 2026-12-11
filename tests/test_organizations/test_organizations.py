"""Tests for organization management and settings."""

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.core.date_formats import resolve_date_strftime
from apps.organizations.models import Organization
from apps.organizations.services import OrganizationService


@pytest.mark.django_db
def test_get_or_create_default_organization():
    """Verifies provisioning the single organization and its settings."""
    assert Organization.objects.count() == 0
    org = OrganizationService.get_or_create_default()
    assert org is not None
    assert org.name == "Flowdow Workspace"
    assert hasattr(org, "settings")


@pytest.mark.django_db
def test_organization_settings_view(client, admin_user):
    """Verifies organization settings view loads for ADMIN in Russian and English."""
    client.force_login(admin_user)
    url = reverse("organizations:settings")

    # Russian
    response = client.get(url)
    assert response.status_code == 200
    assert "Настройки организации" in response.content.decode()

    # English
    client.cookies["django_language"] = "en"
    response_en = client.get(url)
    assert response_en.status_code == 200
    assert "Organization Settings" in response_en.content.decode()


@pytest.mark.django_db
def test_organization_settings_denied_for_non_admin_roles(
    client, viewer_user, standard_user, manager_user
):
    """SEC-003: Verifies only ADMIN can view or update organization settings."""
    url = reverse("organizations:settings")
    for role_user in (viewer_user, standard_user, manager_user):
        client.force_login(role_user)
        assert client.get(url).status_code == 403
        assert client.post(url, {"name": "Tampered Corp"}).status_code == 403


@pytest.mark.django_db
def test_ux14_settings_hides_unapplied_fields_preserves_db_values_and_previews_date(
    client, admin_user
):
    """UX-14: Saving organization settings keeps stored currency/retention and previews date format."""
    org = OrganizationService.get_or_create_default()
    org.settings.default_currency = "EUR"
    org.settings.retention_days = 120
    org.settings.default_date_format = "YYYY-MM-DD"
    org.settings.save()

    client.force_login(admin_user)
    url = reverse("organizations:settings")
    res_get = client.get(url)
    assert res_get.status_code == 200
    html = res_get.content.decode("utf-8")
    assert "Автоматическая очистка не настроена" in html
    assert 'name="default_currency"' not in html
    assert 'name="retention_days"' not in html
    expected_preview = timezone.localtime(timezone.now()).strftime(
        resolve_date_strftime("YYYY-MM-DD")
    )
    assert expected_preview in html

    # Saving organization details + date format preserves existing currency and retention_days
    res_post = client.post(
        url,
        {
            "name": "ООО Новое Имя",
            "default_date_format": "DD/MM/YYYY",
        },
        follow=True,
    )
    assert res_post.status_code == 200
    org.refresh_from_db()
    org.settings.refresh_from_db()
    assert org.name == "ООО Новое Имя"
    assert org.settings.default_date_format == "DD/MM/YYYY"
    assert org.settings.default_currency == "EUR"
    assert org.settings.retention_days == 120
    expected_new_preview = timezone.localtime(timezone.now()).strftime(
        resolve_date_strftime("DD/MM/YYYY")
    )
    assert expected_new_preview in res_post.content.decode("utf-8")
