"""Forms for Organization details and settings."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.core.form_a11y import AccessibleFormMixin
from apps.organizations.models import Organization, OrganizationSettings


class OrganizationForm(AccessibleFormMixin, forms.ModelForm):
    website = forms.URLField(
        label=_("Веб-сайт"),
        required=False,
        assume_scheme="https",
        widget=forms.URLInput(
            attrs={
                "class": "form-control",
                "autocomplete": "url",
                "placeholder": "https://example.org",
            }
        ),
    )

    class Meta:
        model = Organization
        fields = ["name", "legal_name", "tax_id", "email", "phone", "address", "website"]
        labels = {
            "name": _("Название воркспейса"),
            "legal_name": _("Юридическое наименование"),
            "tax_id": _("ИНН / ОГРН / Рег. номер"),
            "email": _("Контактный Email"),
            "phone": _("Телефон"),
            "address": _("Юридический адрес"),
        }
        widgets = {
            "name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "organization"}
            ),
            "legal_name": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "organization"}
            ),
            "tax_id": forms.TextInput(attrs={"class": "form-control", "autocomplete": "off"}),
            "email": forms.EmailInput(attrs={"class": "form-control", "autocomplete": "email"}),
            "phone": forms.TextInput(
                attrs={"class": "form-control", "autocomplete": "tel", "inputmode": "tel"}
            ),
            "address": forms.Textarea(
                attrs={"class": "form-control", "rows": 3, "autocomplete": "street-address"}
            ),
        }


class OrganizationSettingsForm(AccessibleFormMixin, forms.ModelForm):
    class Meta:
        model = OrganizationSettings
        fields = ["default_date_format"]
        labels = {
            "default_date_format": _("Формат даты"),
        }
        widgets = {
            "default_date_format": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "aria-describedby": "dateFormatPreviewHelp",
                }
            ),
        }
