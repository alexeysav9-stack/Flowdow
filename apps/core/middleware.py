"""Middleware enforcing first-run setup redirection and HTTP security headers."""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse

from apps.core.setup import SetupService

DEFAULT_CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "font-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)
ADMIN_CONTENT_SECURITY_POLICY = "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"


class ContentSecurityPolicyMiddleware:
    """Attaches strict Content-Security-Policy headers to Flowdow responses."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        if not getattr(settings, "FLOWDOW_ENABLE_CSP", True):
            return response
        if "Content-Security-Policy" in response:
            return response

        if request.path_info.startswith("/admin/"):
            policy = getattr(settings, "FLOWDOW_ADMIN_CSP_POLICY", ADMIN_CONTENT_SECURITY_POLICY)
        else:
            policy = getattr(settings, "FLOWDOW_CSP_POLICY", DEFAULT_CONTENT_SECURITY_POLICY)

        if policy:
            response["Content-Security-Policy"] = policy
        return response


class FirstRunSetupMiddleware:
    """Redirects uninitialized desktop/lan installations to /setup/ until an admin exists."""

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def _is_exempt_path(self, path_info: str) -> bool:
        static_url = getattr(settings, "STATIC_URL", "/static/") or "/static/"
        if not static_url.startswith("/"):
            static_url = f"/{static_url}"
        if path_info.startswith(static_url):
            return True

        exempt_paths = (
            reverse("core:setup"),
            reverse("core:health"),
            reverse("set_language"),
            "/favicon.ico",
        )
        return path_info in exempt_paths

    def __call__(self, request: HttpRequest) -> HttpResponse:
        if not SetupService.is_setup_required():
            return self.get_response(request)

        if self._is_exempt_path(request.path_info):
            return self.get_response(request)

        return redirect("core:setup")
