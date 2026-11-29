"""Reusable, configurable pagination helpers for list and detail views."""

from typing import Any

from django.conf import settings
from django.core.paginator import Page, Paginator
from django.db.models import QuerySet
from django.http import HttpRequest

DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 200


def get_configured_page_size(
    request: HttpRequest | None = None,
    *,
    setting_name: str = "FLOWDOW_DEFAULT_PAGE_SIZE",
    default_size: int | None = None,
    page_size_param: str = "page_size",
) -> int:
    """Resolves effective page size from view/settings config and optional request query param."""
    fallback = getattr(settings, "FLOWDOW_DEFAULT_PAGE_SIZE", DEFAULT_PAGE_SIZE)
    base_size = (
        default_size if default_size is not None else getattr(settings, setting_name, fallback)
    )
    try:
        resolved = int(base_size)
    except (TypeError, ValueError):
        resolved = DEFAULT_PAGE_SIZE
    resolved = max(1, min(resolved, MAX_PAGE_SIZE))

    if request is not None:
        raw_param = request.GET.get(page_size_param, "").strip()
        if raw_param.isdigit():
            max_allowed = int(getattr(settings, "FLOWDOW_MAX_PAGE_SIZE", MAX_PAGE_SIZE))
            resolved = max(1, min(int(raw_param), max(1, max_allowed)))
    return resolved


def paginate_queryset(
    queryset: QuerySet[Any] | list[Any],
    request: HttpRequest | None = None,
    *,
    page_number: int | str | None = None,
    page_size: int | None = None,
    setting_name: str = "FLOWDOW_DEFAULT_PAGE_SIZE",
    page_param: str = "page",
) -> Page[Any]:
    """Paginates a queryset or sequence with bounded, configurable page sizes."""
    effective_size = get_configured_page_size(
        request,
        setting_name=setting_name,
        default_size=page_size,
    )
    if page_number is None and request is not None:
        raw_page = request.GET.get(page_param, "1")
        page_number = int(raw_page) if str(raw_page).isdigit() else 1
    elif isinstance(page_number, str):
        page_number = int(page_number) if page_number.isdigit() else 1
    elif page_number is None:
        page_number = 1

    paginator = Paginator(queryset, effective_size)
    page_obj = paginator.get_page(page_number)
    if request is not None:
        query_params = request.GET.copy()
        query_params.pop(page_param, None)
        page_obj.query_suffix = query_params.urlencode()
    else:
        page_obj.query_suffix = ""
    return page_obj
