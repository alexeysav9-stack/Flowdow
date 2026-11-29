"""Tests for built-in business Admin User & Role Management UI and service invariants."""

import pytest
from django.core.exceptions import PermissionDenied
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.models import User, UserRole
from apps.accounts.services import UserManagementError, UserService
from apps.audit.models import AuditLog


@pytest.fixture
def business_admin_user(db) -> User:
    """Creates a business ADMIN user without Django is_staff or is_superuser flags."""
    return User.objects.create_user(
        username="biz_admin",
        email="biz_admin@flowdow.local",
        password="BizAdminPass123!",
        role=UserRole.ADMIN,
        is_staff=False,
        is_superuser=False,
        first_name="Анна",
        last_name="Администратор",
    )


@pytest.mark.django_db
def test_user_management_rbac_blocks_non_admin_roles(
    client, viewer_user, standard_user, manager_user
):
    """Only ADMIN (or superuser) may access user management views, even if is_staff=True."""
    viewer_staff = User.objects.create_user(
        username="viewer_staff_um",
        email="vstaff@flowdow.local",
        password="ViewerPass123!",
        role=UserRole.VIEWER,
        is_staff=True,
    )
    list_url = reverse("accounts:user_list")
    create_url = reverse("accounts:user_create")
    edit_url = reverse("accounts:user_edit", args=[standard_user.pk])
    toggle_url = reverse("accounts:user_toggle_active", args=[standard_user.pk])
    reset_url = reverse("accounts:user_password_reset", args=[standard_user.pk])

    for role_user in (viewer_user, viewer_staff, standard_user, manager_user):
        client.force_login(role_user)
        for url in (list_url, create_url, edit_url, reset_url):
            assert client.get(url).status_code == 403
        assert client.post(create_url, {"username": "hacked"}).status_code == 403
        assert client.post(edit_url, {"role": UserRole.ADMIN}).status_code == 403
        assert client.post(toggle_url).status_code == 403
        assert (
            client.post(reset_url, {"new_password1": "X", "new_password2": "X"}).status_code == 403
        )

        with pytest.raises(PermissionDenied):
            UserService.create_managed_user(
                actor=role_user,
                username="blocked_service",
                email="b@flowdow.local",
                password="StrongPassword123!",
            )
        with pytest.raises(PermissionDenied):
            UserService.toggle_user_active(actor=role_user, target_user=standard_user)


@pytest.mark.django_db
def test_business_admin_without_is_staff_can_create_edit_toggle_and_reset_users(
    client, business_admin_user
):
    """Business ADMIN (is_staff=False) can manage lifecycle of non-superuser accounts."""
    client.force_login(business_admin_user)

    # 1. List view loads in RU and EN
    res_ru = client.get(reverse("accounts:user_list"))
    assert res_ru.status_code == 200
    assert "Пользователи и роли" in res_ru.content.decode("utf-8")

    client.cookies["django_language"] = "en"
    res_en = client.get(reverse("accounts:user_list"))
    assert res_en.status_code == 200
    assert "Users &amp; Roles" in res_en.content.decode(
        "utf-8"
    ) or "Users & Roles" in res_en.content.decode("utf-8")
    client.cookies["django_language"] = "ru"

    # 2. Create user (must receive is_staff=False, is_superuser=False and write AuditLog)
    res_create = client.post(
        reverse("accounts:user_create"),
        {
            "username": "new_operator",
            "email": "new_op@flowdow.local",
            "first_name": "Иван",
            "last_name": "Петров",
            "role": UserRole.OPERATOR,
            "job_title": "Юрист",
            "phone": "+79991112233",
            "password1": "OperatorPass123!",
            "password2": "OperatorPass123!",
            "is_active": "on",
        },
        follow=True,
    )
    assert res_create.status_code == 200
    created = User.objects.get(username="new_operator")
    assert created.role == UserRole.OPERATOR
    assert created.is_active is True
    assert created.is_staff is False
    assert created.is_superuser is False
    assert AuditLog.objects.filter(
        action="USER_CREATED", resource_type="User", resource_id=str(created.pk)
    ).exists()

    # 3. Edit user role & profile
    res_edit = client.post(
        reverse("accounts:user_edit", args=[created.pk]),
        {
            "email": "new_op@flowdow.local",
            "first_name": "Иван",
            "last_name": "Петров",
            "job_title": "Ведущий юрист",
            "phone": "+79991112233",
            "role": UserRole.MANAGER,
            "is_active": "on",
        },
        follow=True,
    )
    assert res_edit.status_code == 200
    created.refresh_from_db()
    assert created.role == UserRole.MANAGER
    assert created.job_title == "Ведущий юрист"
    update_log = AuditLog.objects.filter(
        action="USER_UPDATED", resource_type="User", resource_id=str(created.pk)
    ).latest("created_at")
    assert update_log.details["previous_role"] == UserRole.OPERATOR
    assert update_log.details["new_role"] == UserRole.MANAGER

    # 4. Toggle active (deactivate -> activate)
    toggle_url = reverse("accounts:user_toggle_active", args=[created.pk])
    assert client.post(toggle_url).status_code == 302
    created.refresh_from_db()
    assert created.is_active is False
    assert AuditLog.objects.filter(action="USER_DEACTIVATED", resource_id=str(created.pk)).exists()

    assert client.post(toggle_url).status_code == 302
    created.refresh_from_db()
    assert created.is_active is True
    assert AuditLog.objects.filter(action="USER_ACTIVATED", resource_id=str(created.pk)).exists()

    # 5. Reset password
    res_reset = client.post(
        reverse("accounts:user_password_reset", args=[created.pk]),
        {
            "new_password1": "BrandNewPass456!",
            "new_password2": "BrandNewPass456!",
        },
        follow=True,
    )
    assert res_reset.status_code == 200
    created.refresh_from_db()
    assert created.check_password("BrandNewPass456!")
    assert AuditLog.objects.filter(
        action="USER_PASSWORD_RESET", resource_id=str(created.pk)
    ).exists()


@pytest.mark.django_db
def test_self_lockout_self_demotion_and_last_admin_protection(client, business_admin_user):
    """Prevents self-deactivation, self-demotion, and leaving zero active admins."""
    client.force_login(business_admin_user)

    # Cannot deactivate self via toggle endpoint
    res_toggle_self = client.post(
        reverse("accounts:user_toggle_active", args=[business_admin_user.pk]),
        follow=True,
    )
    assert res_toggle_self.status_code == 200
    business_admin_user.refresh_from_db()
    assert business_admin_user.is_active is True
    assert "Нельзя деактивировать собственную учётную запись." in res_toggle_self.content.decode(
        "utf-8"
    )

    # Cannot demote self from ADMIN via edit endpoint
    res_demote_self = client.post(
        reverse("accounts:user_edit", args=[business_admin_user.pk]),
        {
            "email": business_admin_user.email,
            "first_name": business_admin_user.first_name,
            "last_name": business_admin_user.last_name,
            "job_title": "",
            "phone": "",
            "role": UserRole.OPERATOR,
            "is_active": "on",
        },
    )
    assert res_demote_self.status_code == 200
    business_admin_user.refresh_from_db()
    assert business_admin_user.role == UserRole.ADMIN
    assert "Нельзя понизить собственную роль администратора." in res_demote_self.content.decode(
        "utf-8"
    )

    # Second admin cannot deactivate the last remaining active admin
    other_admin = User.objects.create_user(
        username="admin2",
        email="admin2@flowdow.local",
        password="Admin2Password123!",
        role=UserRole.ADMIN,
    )
    # Multi-admin demotion succeeds while another active admin remains
    UserService.update_managed_user(
        actor=other_admin,
        target_user=business_admin_user,
        first_name="Анна",
        last_name="Обычная",
        email=business_admin_user.email,
        job_title="",
        phone="",
        role=UserRole.OPERATOR,
        is_active=True,
    )
    business_admin_user.refresh_from_db()
    assert business_admin_user.role == UserRole.OPERATOR

    # Last active admin invariant refuses removing/deactivating the sole active admin
    with pytest.raises(UserManagementError, match="хотя бы один активный администратор"):
        UserService._ensure_safe_admin_invariants(
            actor=business_admin_user,
            target_user=other_admin,
            new_role=UserRole.VIEWER,
            new_is_active=True,
        )
    with pytest.raises(UserManagementError, match="хотя бы один активный администратор"):
        UserService._ensure_safe_admin_invariants(
            actor=business_admin_user,
            target_user=other_admin,
            new_role=UserRole.ADMIN,
            new_is_active=False,
        )


@pytest.mark.django_db
def test_non_superuser_admin_cannot_modify_superuser_account(
    client, business_admin_user, admin_user
):
    """Non-superuser ADMIN gets 403 when attempting to edit, toggle, or reset a superuser."""
    client.force_login(business_admin_user)

    assert client.get(reverse("accounts:user_edit", args=[admin_user.pk])).status_code == 403
    assert (
        client.post(
            reverse("accounts:user_edit", args=[admin_user.pk]),
            {"email": "x@flowdow.local", "role": UserRole.VIEWER},
        ).status_code
        == 403
    )
    assert (
        client.post(reverse("accounts:user_toggle_active", args=[admin_user.pk])).status_code == 403
    )
    assert (
        client.get(reverse("accounts:user_password_reset", args=[admin_user.pk])).status_code == 403
    )

    # Superuser itself CAN edit another superuser
    other_super = User.objects.create_superuser(
        username="super2",
        email="super2@flowdow.local",
        password="Super2Password123!",
        role=UserRole.ADMIN,
    )
    client.force_login(admin_user)
    assert client.get(reverse("accounts:user_edit", args=[other_super.pk])).status_code == 200


@pytest.mark.django_db
def test_user_list_filtering_and_constant_query_count(client, business_admin_user):
    """Verifies user search/role/status filtering and O(1) SQL query count."""
    for i in range(15):
        User.objects.create_user(
            username=f"bulk_op_{i}",
            email=f"op{i}@flowdow.local",
            password="BulkUserPass123!",
            role=UserRole.OPERATOR if i % 2 == 0 else UserRole.VIEWER,
            is_active=(i % 3 != 0),
        )

    client.force_login(business_admin_user)

    with CaptureQueriesContext(connection) as queries:
        res = client.get(reverse("accounts:user_list"))
        assert res.status_code == 200
    assert len(queries) <= 6

    res_filtered = client.get(
        reverse("accounts:user_list"),
        {"q": "bulk_op_1", "role": UserRole.VIEWER, "status": "active"},
    )
    assert res_filtered.status_code == 200
    usernames = [u.username for u in res_filtered.context["users"]]
    assert "bulk_op_1" in usernames
    assert all(u.role == UserRole.VIEWER and u.is_active for u in res_filtered.context["users"])
