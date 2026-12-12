"""Filter forms for Audit Log inspection."""

from datetime import date
from typing import Any

from django import forms
from django.utils.translation import gettext_lazy as _


class AuditFilterForm(forms.Form):
    """Validates query parameters for filtering audit log records."""

    q = forms.CharField(
        required=False,
        widget=forms.TextInput(
            attrs={
                "id": "auditFilterQ",
                "class": "form-control form-control-sm",
                "placeholder": _("Название события, код, ресурс, пользователь..."),
            }
        ),
    )
    action = forms.CharField(required=False)
    resource_type = forms.CharField(required=False)
    actor = forms.CharField(required=False)
    date_from = forms.DateField(
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            attrs={
                "id": "auditFilterDateFrom",
                "type": "date",
                "class": "form-control form-control-sm",
            }
        ),
    )
    date_to = forms.DateField(
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(
            attrs={
                "id": "auditFilterDateTo",
                "type": "date",
                "class": "form-control form-control-sm",
            }
        ),
    )

    def extract_filters(self) -> dict[str, Any]:
        """Returns normalized filter values safely even if optional fields had invalid formats."""
        self.is_valid()
        cleaned = getattr(self, "cleaned_data", {})
        date_from: date | None = cleaned.get("date_from")
        date_to: date | None = cleaned.get("date_to")
        return {
            "search": (cleaned.get("q") or "").strip(),
            "action": (cleaned.get("action") or "").strip(),
            "resource_type": (cleaned.get("resource_type") or "").strip(),
            "actor_id": (cleaned.get("actor") or "").strip(),
            "date_from": date_from,
            "date_to": date_to,
        }
