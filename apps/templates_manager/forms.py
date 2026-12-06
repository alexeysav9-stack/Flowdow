"""Forms for uploading and managing DOCX templates."""

from typing import Any

from django import forms
from django.forms.utils import ErrorDict, ErrorList
from django.utils.translation import gettext_lazy as _

from apps.templates_manager.models import Template, TemplateStatus
from apps.templates_manager.services import DocxSecurityValidator, TemplateValidationError


class TemplateUploadForm(forms.ModelForm):
    """Form for uploading DOCX template files and specifying version parameters."""

    class Meta:
        model = Template
        fields = ["name", "file", "status", "description"]
        widgets = {
            "name": forms.TextInput(
                attrs={
                    "class": "form-control",
                    "placeholder": _("Необязательно (по умолчанию берется имя файла)"),
                }
            ),
            "file": forms.FileInput(
                attrs={
                    "class": "form-control",
                    "accept": ".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                }
            ),
            "status": forms.Select(
                attrs={
                    "class": "form-select",
                }
            ),
            "description": forms.Textarea(
                attrs={
                    "class": "form-control",
                    "rows": 2,
                    "placeholder": _("Что изменилось в этой версии шаблона..."),
                }
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["name"].required = False
        self.fields["status"].initial = TemplateStatus.ACTIVE

    def serialize_error_state(self) -> dict[str, Any]:
        """Serializes non-file values and validation errors for PRG modal restoration."""
        return {
            "data": {
                "name": str(self.data.get("name", "")),
                "status": str(self.data.get("status", TemplateStatus.ACTIVE)),
                "description": str(self.data.get("description", "")),
            },
            "errors": {field: [str(msg) for msg in msgs] for field, msgs in self.errors.items()},
        }

    @classmethod
    def restore_from_session_state(cls, state: dict[str, Any]) -> "TemplateUploadForm":
        """Rebuilds a form instance with preserved values and restored field errors."""
        data = state.get("data") or {}
        form = cls(initial=data)
        raw_errors = state.get("errors") or {}
        restored = ErrorDict()
        for field, msgs in raw_errors.items():
            restored[field] = ErrorList([str(msg) for msg in msgs])
        form._errors = restored
        return form

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        if not uploaded_file:
            raise forms.ValidationError(_("Пожалуйста, выберите DOCX-файл для загрузки."))

        try:
            DocxSecurityValidator.validate_file(uploaded_file, filename=uploaded_file.name)
        except TemplateValidationError as exc:
            raise forms.ValidationError(str(exc)) from exc

        return uploaded_file
