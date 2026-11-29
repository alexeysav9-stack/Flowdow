"""Logging and proxy-aware request helpers for local and cloud deployments."""

import json
import logging
from typing import Any

from django.conf import settings
from django.http import HttpRequest


class JsonLogFormatter(logging.Formatter):
    """Lightweight JSON log formatter for centralized SaaS/cloud log aggregation."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def get_client_ip(request: HttpRequest) -> str | None:
    """Extracts client IP safely, honoring X-Forwarded-For only when behind a configured trusted proxy."""
    trust_proxy = bool(
        getattr(settings, "SECURE_PROXY_SSL_HEADER", None)
        or getattr(settings, "USE_X_FORWARDED_HOST", False)
    )
    if trust_proxy:
        forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded_for:
            candidate = forwarded_for.split(",")[0].strip()
            if candidate:
                return candidate
    return request.META.get("REMOTE_ADDR")
