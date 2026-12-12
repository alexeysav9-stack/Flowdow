"""Accessibility helpers and mixins for Django forms."""

from __future__ import annotations

from typing import Any

from django import forms
from django.forms.utils import ErrorList
from django.utils.translation import gettext_lazy as _


def compute_field_dom_id(form: forms.BaseForm, field_name: str) -> str:
    """Returns the rendered HTML `id` attribute for a bound or unbound form field."""
    field = form.fields.get(field_name)
    if field is not None and field.widget.attrs.get("id"):
        return str(field.widget.attrs["id"])
    auto_id = form.auto_id
    html_name = form.add_prefix(field_name)
    if isinstance(auto_id, str) and "%s" in auto_id:
        return auto_id % html_name
    if auto_id:
        return html_name
    return f"id_{html_name}"


def apply_form_error_attributes(form: forms.BaseForm) -> None:
    """Marks invalid widgets with `is-invalid`, `aria-invalid`, and preserved `aria-describedby`."""
    errors = getattr(form, "_errors", None)
    if not errors:
        return

    for field in form.fields.values():
        field.widget.attrs.pop("autofocus", None)

    for field_name in errors:
        if field_name == "__all__":
            continue
        field = form.fields.get(field_name)
        if field is None:
            continue

        attrs = field.widget.attrs
        css_classes = [cls for cls in str(attrs.get("class", "")).split() if cls]
        if "is-invalid" not in css_classes:
            css_classes.append("is-invalid")
        attrs["class"] = " ".join(css_classes)
        attrs["aria-invalid"] = "true"

        field_id = compute_field_dom_id(form, field_name)
        if field_id:
            error_id = f"{field_id}_error"
            described_by = [tok for tok in str(attrs.get("aria-describedby", "")).split() if tok]
            if error_id not in described_by:
                described_by.append(error_id)
            attrs["aria-describedby"] = " ".join(described_by)
            attrs["aria-errormessage"] = error_id


class AccessibleFormMixin:
    """Form mixin applying programmatic ARIA error associations after validation."""

    def full_clean(self) -> None:
        super().full_clean()  # type: ignore[misc]
        apply_form_error_attributes(self)  # type: ignore[arg-type]

    def add_error(self, field: str | None, error: Any) -> None:
        super().add_error(field, error)  # type: ignore[misc]
        apply_form_error_attributes(self)  # type: ignore[arg-type]


def build_error_summary_items(*target_forms: forms.BaseForm | None) -> list[dict[str, Any]]:
    """Collects ordered clickable error summary entries across one or more Django forms."""
    items: list[dict[str, Any]] = []
    for form in target_forms:
        if form is None or not form.is_bound or not form.errors:
            continue
        for message in form.non_field_errors():
            items.append({"field_id": "", "label": _("Общая ошибка"), "message": str(message)})
        for field_name, errors in form.errors.items():
            if field_name == "__all__":
                continue
            if field_name not in form.fields:
                for message in errors:
                    items.append({"field_id": "", "label": "", "message": str(message)})
                continue
            bound = form[field_name]
            label = str(bound.label or field_name)
            field_id = str(bound.id_for_label or compute_field_dom_id(form, field_name))
            err_list: ErrorList = errors
            for message in err_list:
                items.append({"field_id": field_id, "label": label, "message": str(message)})
    return items
