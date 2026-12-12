"""Forms for document generation batches."""

from django import forms
from django.utils.translation import gettext_lazy as _

from apps.mapping.models import MappingConfig

MAX_SEARCH_LENGTH = 200


class WizardMappingForm(forms.Form):
    mapping_id = forms.IntegerField(min_value=1, max_value=2**63 - 1)


class WizardSelectionForm(forms.Form):
    page_token = forms.CharField(max_length=8192)
    intent_token = forms.CharField(required=False, max_length=2048)
    search = forms.CharField(required=False, max_length=MAX_SEARCH_LENGTH)
    target_page = forms.IntegerField(required=False, min_value=1, max_value=2**31 - 1)
    confirm_partial = forms.BooleanField(required=False)
    action = forms.ChoiceField(
        required=False,
        choices=[
            (action, action)
            for action in (
                "search",
                "reset_search",
                "select_matches",
                "select_all",
                "exclude_invalid",
                "clear",
                "save",
                "launch",
            )
        ],
    )

    def clean(self) -> dict:
        data = super().clean()
        if not self.errors and bool(data["action"]) == bool(data["target_page"]):
            raise forms.ValidationError(_("Выберите действие для текущего набора записей."))
        return data


class BatchRestoreForm(forms.Form):
    """Validates request parameters when restoring rows from an existing batch into wizard."""

    mode = forms.ChoiceField(
        choices=[("all", "all"), ("failed", "failed"), ("remaining", "remaining")]
    )
    target_mapping_id = forms.IntegerField(required=False, min_value=1, max_value=2**63 - 1)


class BatchLaunchForm(forms.Form):
    """Form for selecting mapping and initiating batch generation."""

    mapping_config = forms.ModelChoiceField(
        queryset=MappingConfig.objects.select_related("template", "data_source"),
        label=_("Схема сопоставления (Mapping)"),
        widget=forms.Select(attrs={"class": "form-select"}),
        help_text=_("Выберите конфигурацию сопоставления шаблона и источника данных."),
    )
