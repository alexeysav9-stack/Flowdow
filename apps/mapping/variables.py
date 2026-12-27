"""Stable, Jinja-safe names shared by the editor and the mapping suggestions."""

import re
import unicodedata

from apps.core.template_security import TemplateSecurityError, validate_template_identifier

MAX_NAME = 150  # MappingRule.template_variable


def field_name(label: str) -> str:
    """Produce a usable name even for a number, a reserved word or punctuation."""
    value = unicodedata.normalize("NFKC", label)
    name = re.sub(r"[^\w]+", "_", value).strip("_")[:MAX_NAME] or "field"
    if name == "not":  # Jinja treats this token as a unary operator.
        return "field_not"
    try:
        return validate_template_identifier(name)
    except TemplateSecurityError:
        # Numeric headings and reserved identifiers (including 'id') need a prefix.
        name = "".join(c if ("a" + c).isidentifier() else "_" for c in name)
        return validate_template_identifier(("field_" + name)[:MAX_NAME])


def column_fields(headers: list[str], system: set[str]) -> dict[str, str]:
    """Map identifiers to original headers without stealing exact matches or system keys."""
    names = [field_name(header) for header in headers]
    reserved = system.union(headers)
    fields = {}
    for header, name in zip(headers, names, strict=True):
        if name in system:
            name = ("field_" + name)[:MAX_NAME]
        candidate = name
        index = 1
        while candidate in fields or (candidate in reserved and candidate != header):
            index += 1
            suffix = f"_{index}"
            candidate = name[: MAX_NAME - len(suffix)] + suffix
        fields[candidate] = header
    return fields
