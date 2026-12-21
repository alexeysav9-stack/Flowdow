"""Forms for uploading and managing DOCX templates."""

from typing import Any

from django import forms
from django.forms.utils import ErrorDict, ErrorList
from django.utils.translation import gettext_lazy as _

from apps.documents.models import DocumentType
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
                    "placeholder": _("По умолчанию (из имени файла)"),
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

    def _get_validation_exclusions(self) -> set[str]:
        # Uploads intentionally allow choosing ACTIVE while another active version exists:
        # TemplateService defers activation to /templates/<pk>/activate/ confirmation preview.
        exclude = set(super()._get_validation_exclusions())
        exclude.update({"document_type", "status"})
        return exclude

    def clean_file(self):
        uploaded_file = self.cleaned_data.get("file")
        if not uploaded_file:
            raise forms.ValidationError(_("Пожалуйста, выберите DOCX-файл для загрузки."))

        try:
            DocxSecurityValidator.validate_file(uploaded_file, filename=uploaded_file.name)
        except TemplateValidationError as exc:
            raise forms.ValidationError(str(exc)) from exc

        return uploaded_file


class GlobalTemplateUploadForm(TemplateUploadForm):
    """Upload form used from the unified Templates catalog (supports existing or new document type)."""

    document_type = forms.ModelChoiceField(
        queryset=DocumentType.objects.order_by("name"),
        required=False,
        label=_("Тип документа"),
        empty_label=_("— Выберите тип —"),
        widget=forms.Select(attrs={"class": "form-select"}),
    )
    new_document_type_name = forms.CharField(
        max_length=150,
        required=False,
        label=_("Или создайте новый тип документа"),
        widget=forms.TextInput(
            attrs={
                "class": "form-control",
                "placeholder": _("Например: Трудовой договор"),
            }
        ),
    )

    class Meta(TemplateUploadForm.Meta):
        fields = [
            "document_type",
            "new_document_type_name",
            "name",
            "file",
            "status",
            "description",
        ]

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean()
        doc_type = cleaned_data.get("document_type")
        new_name = (cleaned_data.get("new_document_type_name") or "").strip()
        cleaned_data["new_document_type_name"] = new_name

        if not doc_type and not new_name:
            raise forms.ValidationError(
                _("Выберите существующий тип документа или укажите название нового типа.")
            )
        if not doc_type and new_name:
            if DocumentType.objects.filter(name__iexact=new_name).exists():
                self.add_error(
                    "new_document_type_name",
                    _("Тип документа с таким названием уже существует. Выберите его из списка."),
                )
        return cleaned_data

    def serialize_error_state(self) -> dict[str, Any]:
        """Serializes non-file values and validation errors for PRG catalog modal restoration."""
        state = super().serialize_error_state()
        state["data"]["document_type"] = str(self.data.get("document_type", ""))
        state["data"]["new_document_type_name"] = str(self.data.get("new_document_type_name", ""))
        return state


class EditorSaveForm(GlobalTemplateUploadForm):
    """An empty type selector creates a document type named after the template."""

    data_source = forms.ModelChoiceField(queryset=None, required=False)

    def __init__(self, *args, user, **kwargs):
        from apps.templates_manager.editor_services import ready_tables

        super().__init__(*args, **kwargs)
        self.fields["name"].required = True
        self.fields["status"].choices = [
            (TemplateStatus.ACTIVE, _("Активен")),
            (TemplateStatus.DRAFT, _("Черновик")),
        ]
        self.fields["data_source"].queryset = ready_tables(user)

    def clean(self) -> dict[str, Any]:
        if not self.cleaned_data.get("document_type"):
            name = self.cleaned_data.get("name", "")
            if len(name) > DocumentType._meta.get_field("name").max_length:
                self.add_error("name", _("Для нового типа сократите название до 120 символов."))
            self.cleaned_data["new_document_type_name"] = name
        return super().clean()
