"""Forms for Organization details and settings."""

from django import forms

from apps.organizations.models import Organization, OrganizationSettings


class OrganizationForm(forms.ModelForm):
    website = forms.URLField(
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


class OrganizationSettingsForm(forms.ModelForm):
    class Meta:
        model = OrganizationSettings
        fields = ["default_date_format", "default_currency", "retention_days"]
        widgets = {
            "default_date_format": forms.TextInput(attrs={"class": "form-control"}),
            "default_currency": forms.TextInput(attrs={"class": "form-control"}),
            "retention_days": forms.NumberInput(attrs={"class": "form-control"}),
        }
