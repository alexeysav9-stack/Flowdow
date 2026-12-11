"""Shared date format resolution helpers for templates and organization settings."""

DATE_FORMAT_STRFTIME_MAP: dict[str, str] = {
    "DD.MM.YYYY": "%d.%m.%Y",
    "d.m.Y": "%d.%m.%Y",
    "YYYY-MM-DD": "%Y-%m-%d",
    "Y-m-d": "%Y-%m-%d",
    "DD/MM/YYYY": "%d/%m/%Y",
    "d/m/Y": "%d/%m/%Y",
    "MM/DD/YYYY": "%m/%d/%Y",
    "m/d/Y": "%m/%d/%Y",
}


def resolve_date_strftime(date_format: str | None = None) -> str:
    """Translates workspace date format labels to Python strftime directives."""
    if not date_format:
        return "%d.%m.%Y"
    cleaned = date_format.strip()
    if cleaned in DATE_FORMAT_STRFTIME_MAP:
        return DATE_FORMAT_STRFTIME_MAP[cleaned]
    if "%" in cleaned:
        return cleaned
    return "%d.%m.%Y"
