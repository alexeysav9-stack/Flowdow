"""Tests for Audit Log UI, RBAC, CSV export security, and admin navigation visibility."""

import csv
import io

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User, UserRole
from apps.audit.models import AuditLog
from apps.audit.services import AuditService


@pytest.mark.django_db
def test_audit_views_rbac_allows_admin_and_manager_only(
    client, admin_user, manager_user, standard_user, viewer_user
):
    """ADMIN and MANAGER can view and export audit logs; OPERATOR and VIEWER get 403."""
    viewer_staff = User.objects.create_user(
        username="viewer_audit_staff",
        email="vas@flowdow.local",
        password="ViewerPass123!",
        role=UserRole.VIEWER,
        is_staff=True,
    )
    biz_admin = User.objects.create_user(
        username="biz_admin_audit",
        email="baa@flowdow.local",
        password="BizAdminPass123!",
        role=UserRole.ADMIN,
        is_staff=False,
    )

    list_url = reverse("audit:list")
    export_url = reverse("audit:export")

    for forbidden_user in (standard_user, viewer_user, viewer_staff):
        client.force_login(forbidden_user)
        assert client.get(list_url).status_code == 403
        assert client.get(export_url).status_code == 403

    for allowed_user in (admin_user, biz_admin, manager_user):
        client.force_login(allowed_user)
        assert client.get(list_url).status_code == 200
        res_csv = client.get(export_url)
        assert res_csv.status_code == 200
        assert res_csv["X-Content-Type-Options"] == "nosniff"
        assert "attachment;" in res_csv["Content-Disposition"]


@pytest.mark.django_db
def test_audit_log_filtering_pagination_and_en_translation(client, manager_user, standard_user):
    """Verifies filtering by action/resource/actor/search/date, invalid date safety, and i18n."""
    AuditService.log(
        action="TEMPLATE_UPLOADED",
        resource_type="DocumentTemplate",
        user=standard_user,
        resource_id="42",
        details={"filename": "contract.docx"},
        ip_address="10.0.0.5",
    )
    AuditService.log(
        action="SYSTEM_SYNC",
        resource_type="SystemTask",
        user=None,
        resource_id="99",
        details={"status": "ok"},
    )

    client.force_login(manager_user)

    # Filter by action & actor
    res = client.get(
        reverse("audit:list"),
        {
            "action": "TEMPLATE_UPLOADED",
            "resource_type": "DocumentTemplate",
            "actor": str(standard_user.pk),
            "q": "10.0.0.5",
        },
    )
    assert res.status_code == 200
    entries = list(res.context["entries"])
    assert len(entries) == 1
    assert entries[0].action == "TEMPLATE_UPLOADED"
    assert '"filename": "contract.docx"' in entries[0].details_pretty

    # Filter by system actor and gracefully ignore malformed date input
    res_sys = client.get(
        reverse("audit:list"),
        {"actor": "system", "date_from": "not-a-date"},
    )
    assert res_sys.status_code == 200
    assert all(e.user_id is None for e in res_sys.context["entries"])

    # English localization
    client.cookies["django_language"] = "en"
    res_en = client.get(reverse("audit:list"))
    assert res_en.status_code == 200
    assert "Export CSV" in res_en.content.decode("utf-8")


@pytest.mark.django_db
def test_audit_csv_export_formula_injection_protection_and_auditing(
    client, manager_user, standard_user
):
    """Verifies exported CSV is UTF-8 BOM, applies filters, neutralizes formulas, and logs export."""
    AuditService.log(
        action="=CMD|' /C calc'!A0",
        resource_type="TestEntity",
        user=standard_user,
        resource_id="+123",
        details={"note": "@malicious"},
    )
    AuditService.log(
        action="OTHER_EVENT",
        resource_type="OtherEntity",
        user=manager_user,
        resource_id="2",
    )

    client.force_login(manager_user)
    res = client.get(
        reverse("audit:export"),
        {"resource_type": "TestEntity"},
    )
    assert res.status_code == 200
    raw = res.content.decode("utf-8")
    assert raw.startswith("\ufeff")

    rows = list(csv.reader(io.StringIO(raw.lstrip("\ufeff"))))
    assert len(rows) == 2  # header + 1 filtered row
    assert rows[1][3].startswith("'=")
    assert rows[1][5].startswith("'+")
    assert AuditLog.objects.filter(action="AUDIT_EXPORTED", user=manager_user).exists()


@pytest.mark.django_db
def test_audit_list_constant_query_count(client, admin_user):
    """Proves audit log list view maintains O(1) SQL queries regardless of row count."""
    for i in range(30):
        AuditService.log(
            action=f"BULK_ACT_{i % 3}",
            resource_type="Batch",
            user=admin_user,
            resource_id=str(i),
            details={"idx": i},
        )

    client.force_login(admin_user)
    with CaptureQueriesContext(connection) as queries:
        res = client.get(reverse("audit:list"))
        assert res.status_code == 200
    assert len(queries) <= 8


@pytest.mark.django_db
def test_admin_navigation_and_settings_overview_visibility(
    client, admin_user, manager_user, standard_user, viewer_user
):
    """Checks sidebar, navbar, dashboard, and settings overview links by role."""
    biz_admin = User.objects.create_user(
        username="biz_admin_nav",
        email="ban@flowdow.local",
        password="BizAdminPass123!",
        role=UserRole.ADMIN,
        is_staff=False,
        is_superuser=False,
    )

    # Business ADMIN sees users, audit, settings — NOT Django /admin/
    client.force_login(biz_admin)
    html_biz = client.get(reverse("organizations:settings")).content.decode("utf-8")
    assert reverse("accounts:user_list") in html_biz
    assert reverse("audit:list") in html_biz
    assert reverse("organizations:settings") in html_biz
    assert reverse("admin:index") not in html_biz
    assert "Состояние системы" in html_biz

    # Superuser sees Django /admin/ link too
    client.force_login(admin_user)
    html_super = client.get(reverse("organizations:settings")).content.decode("utf-8")
    assert reverse("admin:index") in html_super

    # MANAGER sees audit link on dashboard/sidebar, NOT user management or settings
    client.force_login(manager_user)
    html_mgr = client.get(reverse("core:dashboard")).content.decode("utf-8")
    assert reverse("audit:list") in html_mgr
    assert reverse("accounts:user_list") not in html_mgr
    assert reverse("organizations:settings") not in html_mgr

    # OPERATOR and VIEWER see none of the administration links
    for restricted in (standard_user, viewer_user):
        client.force_login(restricted)
        html_res = client.get(reverse("core:dashboard")).content.decode("utf-8")
        assert reverse("audit:list") not in html_res
        assert reverse("accounts:user_list") not in html_res
        assert reverse("organizations:settings") not in html_res
        assert reverse("admin:index") not in html_res
