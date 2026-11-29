"""URL routing for accounts module."""

from django.urls import path

from apps.accounts.admin_views import (
    UserCreateView,
    UserEditView,
    UserListView,
    UserPasswordResetView,
    UserToggleActiveView,
)
from apps.accounts.views import UserLoginView, UserLogoutView, UserProfileView

app_name = "accounts"
"""urls"""
urlpatterns = [
    path("login/", UserLoginView.as_view(), name="login"),
    path("logout/", UserLogoutView.as_view(), name="logout"),
    path("profile/", UserProfileView.as_view(), name="profile"),
    path("users/", UserListView.as_view(), name="user_list"),
    path("users/create/", UserCreateView.as_view(), name="user_create"),
    path("users/<int:pk>/edit/", UserEditView.as_view(), name="user_edit"),
    path(
        "users/<int:pk>/toggle-active/", UserToggleActiveView.as_view(), name="user_toggle_active"
    ),
    path(
        "users/<int:pk>/reset-password/",
        UserPasswordResetView.as_view(),
        name="user_password_reset",
    ),
]
