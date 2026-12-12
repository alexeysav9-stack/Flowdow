"""Forms for first-run web setup wizard."""

from __future__ import annotations

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import (
    password_validators_help_texts,
    validate_password,
)
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from apps.accounts.models import UserRole
from apps.core.form_a11y import AccessibleFormMixin


class SetupTokenForm(AccessibleFormMixin, forms.Form):
    """Form verifying the one-time setup token for remote LAN initialization."""

    setup_token = forms.CharField(
        label=_("Одноразовый токен настройки"),
        max_length=128,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control form-control-lg font-monospace",
                "placeholder": _("Вставьте токен из файла .setup_token или консоли сервера"),
                "autocomplete": "one-time-code",
                "autofocus": True,
            }
        ),
    )


class InitialSetupForm(AccessibleFormMixin, forms.Form):
    """Minimal first-run setup form creating the Organization and first ADMIN superuser."""

    organization_name = forms.CharField(
        label=_("Название организации"),
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": _("Например: ООО «Вектор» или Мой рабочий стол"),
                "autofocus": True,
            }
        ),
    )
    username = forms.CharField(
        label=_("Логин администратора"),
        max_length=150,
        validators=[UnicodeUsernameValidator()],
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": "admin",
                "autocomplete": "username",
            }
        ),
    )
    email = forms.EmailField(
        label=_("Email (необязательно)"),
        required=False,
        widget=forms.EmailInput(
            attrs={
                "class": "form-control",
                "placeholder": "admin@company.local",
                "autocomplete": "email",
            }
        ),
    )
    password1 = forms.CharField(
        label=_("Пароль"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
            }
        ),
    )

    @staticmethod
    def get_password_help_texts() -> list[str]:
        """Returns plain-text password validator hints for safe auto-escaped rendering."""
        return [str(hint) for hint in password_validators_help_texts()]

    password2 = forms.CharField(
        label=_("Подтверждение пароля"),
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "class": "form-control",
                "autocomplete": "new-password",
            }
        ),
    )

    def clean(self) -> dict:
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", _("Введённые пароли не совпадают."))
            return cleaned_data

        if password1:
            user_model = get_user_model()
            candidate = user_model(
                username=cleaned_data.get("username") or "",
                email=cleaned_data.get("email") or "",
                role=UserRole.ADMIN,
            )
            try:
                validate_password(password1, user=candidate)
            except ValidationError as exc:
                self.add_error("password1", exc)

        return cleaned_data
