"""Authentication, Profile, and Admin User Management forms for Accounts module."""

from django import forms
from django.contrib.auth.forms import (
    AuthenticationForm,
    SetPasswordForm,
    UserChangeForm,
    UserCreationForm,
)
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import User


class LoginForm(AuthenticationForm):
    """Standard B2B styled login form."""

    username = forms.CharField(
        label=_("Имя пользователя"),
        widget=forms.TextInput(
            attrs={
                "class": "form-control form-control-lg",
                "placeholder": _("Имя пользователя"),
                "autocomplete": "username",
                "autocorrect": "off",
                "autocapitalize": "none",
                "spellcheck": "false",
                "autofocus": True,
            }
        ),
    )
    password = forms.CharField(
        label=_("Пароль"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control form-control-lg",
                "placeholder": _("Пароль"),
                "autocomplete": "current-password",
            }
        ),
    )


class UserProfileForm(forms.ModelForm):
    """Form allowing users to update their personal profile info."""

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "job_title", "phone"]
        widgets = {
            "first_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "given-name"}
            ),
            "last_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "family-name"}
            ),
            "email": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
            "job_title": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "organization-title"}
            ),
            "phone": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "tel", "inputmode": "tel"}
            ),
        }


class AdminUserCreateForm(UserCreationForm):
    """Styled form for creating users from the Flowdow administration UI."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = (
            "username",
            "email",
            "first_name",
            "last_name",
            "role",
            "job_title",
            "phone",
            "is_active",
        )
        widgets = {
            "username": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "autocomplete": "username",
                    "autocapitalize": "none",
                    "spellcheck": "false",
                }
            ),
            "email": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
            "first_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "given-name"}
            ),
            "last_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "family-name"}
            ),
            "role": forms.Select(attrs={"class": "form-select"}),
            "job_title": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "organization-title"}
            ),
            "phone": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "tel", "inputmode": "tel"}
            ),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password1"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "new-password"}
        )
        self.fields["password2"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "new-password"}
        )
        self.fields["is_active"].initial = True
        self.fields["email"].required = True


class AdminUserEditForm(forms.ModelForm):
    """Styled form for updating user role, profile details, and active status."""

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "job_title", "phone", "role", "is_active"]
        widgets = {
            "first_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "given-name"}
            ),
            "last_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "family-name"}
            ),
            "email": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
            "job_title": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "organization-title"}
            ),
            "phone": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "tel", "inputmode": "tel"}
            ),
            "role": forms.Select(attrs={"class": "form-select"}),
            "is_active": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }


class AdminPasswordResetForm(SetPasswordForm):
    """Styled form allowing an administrator to set a new password for a user."""

    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        self.fields["new_password1"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "new-password"}
        )
        self.fields["new_password2"].widget.attrs.update(
            {"class": "form-control", "autocomplete": "new-password"}
        )
        self.fields["new_password1"].label = _("Новый пароль")
        self.fields["new_password2"].label = _("Подтверждение нового пароля")


class CustomUserCreationForm(UserCreationForm):
    """Admin form for user creation."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "first_name", "last_name", "role", "job_title")


class CustomUserChangeForm(UserChangeForm):
    """Admin form for editing user."""

    class Meta(UserChangeForm.Meta):
        model = User
        fields = "__all__"
