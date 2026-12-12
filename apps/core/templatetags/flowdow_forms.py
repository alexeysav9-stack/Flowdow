"""Template tags for accessible Flowdow form summaries and inline error blocks."""

from __future__ import annotations

from typing import Any

from django import template
from django.forms import BaseForm, BoundField

from apps.core.form_a11y import build_error_summary_items, compute_field_dom_id

register = template.Library()


@register.inclusion_tag("components/form_error_summary.html")
def error_summary(*target_forms: BaseForm | None) -> dict[str, Any]:
    """Renders an accessible top-of-form error summary linking back to invalid fields."""
    items = build_error_summary_items(*target_forms)
    return {
        "items": items,
        "total_count": len(items),
    }


@register.inclusion_tag("components/field_errors.html")
def field_errors(bound_field: BoundField) -> dict[str, Any]:
    """Renders inline validation messages with deterministic error IDs matching `aria-describedby`."""
    field_id = str(
        bound_field.id_for_label or compute_field_dom_id(bound_field.form, bound_field.name)
    )
    error_id = f"{field_id}_error" if field_id else ""
    return {
        "errors": list(bound_field.errors),
        "error_id": error_id,
    }
