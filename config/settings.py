"""Django settings for Flowdow project."""

import json
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from config.runtime import (
    build_logging_config,
    load_profile_dotenv,
    parse_env_bool,
    parse_env_port,
    resolve_app_version,
    resolve_data_dir,
    resolve_hosts_and_csrf,
    resolve_lan_remote_setup_mode,
    resolve_runtime_profile,
    resolve_secret_key,
    resolve_sqlite_db_name,
)

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent
APP_VERSION = resolve_app_version(BASE_DIR)

FLOWDOW_RUNTIME_PROFILE = resolve_runtime_profile()
FLOWDOW_DATA_DIR = resolve_data_dir(FLOWDOW_RUNTIME_PROFILE, BASE_DIR)

# Load profile-appropriate environment variables without leaking dev .env into desktop/lan
load_profile_dotenv(FLOWDOW_RUNTIME_PROFILE, BASE_DIR, FLOWDOW_DATA_DIR)

_env_bool = parse_env_bool


def _resolve_path_setting(env_name: str, default_subdir: str) -> Path:
    """Resolves a filesystem path setting relative to BASE_DIR when non-absolute."""
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return BASE_DIR / default_subdir
    candidate = Path(raw)
    return candidate if candidate.is_absolute() else BASE_DIR / candidate


INSECURE_SECRET_KEYS: frozenset[str] = frozenset(
    {
        "",
        "flowdow-dev-secret-key-insecure-replace-in-production-min-50-chars-here",
        "django-insecure-change-me",
        "change-me",
        "changeme",
        "secret",
    }
)
INSECURE_DB_PASSWORDS: frozenset[str] = frozenset(
    {
        "",
        "flowdow_secure_password",
        "flowdow",
        "postgres",
        "password",
        "changeme",
        "admin",
    }
)


def validate_production_settings(
    *,
    debug: bool,
    secret_key: str,
    allowed_hosts: list[str],
    db_engine: str,
    db_password: str,
) -> None:
    """Rejects unsafe secrets, hosts, or default DB credentials when DEBUG=False."""
    if debug:
        return

    cleaned_secret = (secret_key or "").strip()
    if (
        cleaned_secret in INSECURE_SECRET_KEYS
        or cleaned_secret.startswith("django-insecure-")
        or len(cleaned_secret) < 50
        or len(set(cleaned_secret)) < 5
    ):
        raise ImproperlyConfigured(
            "Production mode (DEBUG=False) requires a strong SECRET_KEY (>= 50 random chars)."
        )

    if not allowed_hosts or "*" in allowed_hosts or "0.0.0.0" in allowed_hosts:
        raise ImproperlyConfigured(
            "Production mode (DEBUG=False) requires explicit ALLOWED_HOSTS without '*' or '0.0.0.0'."
        )

    if "postgresql" in db_engine and (db_password or "").strip() in INSECURE_DB_PASSWORDS:
        raise ImproperlyConfigured(
            "Production mode (DEBUG=False) requires a non-default DB_PASSWORD for PostgreSQL."
        )


# Security settings: default DEBUG to False; enable explicitly in local .env/dev environments.
DEBUG = parse_env_bool("DEBUG", default=False)

SECRET_KEY = resolve_secret_key(
    profile=FLOWDOW_RUNTIME_PROFILE,
    debug=DEBUG,
    data_dir=FLOWDOW_DATA_DIR,
    explicit_secret=os.getenv("SECRET_KEY", ""),
    insecure_keys=INSECURE_SECRET_KEYS,
)

ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, _default_allowed_hosts = resolve_hosts_and_csrf(
    profile=FLOWDOW_RUNTIME_PROFILE,
    debug=DEBUG,
    raw_allowed_hosts=os.getenv("ALLOWED_HOSTS"),
    raw_csrf_origins=os.getenv("CSRF_TRUSTED_ORIGINS"),
    lan_auto_hosts=parse_env_bool("FLOWDOW_LAN_AUTO_HOSTS", default=True),
    port=parse_env_port(default=8000),
)

# Application definition
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-party apps
    "rest_framework",
    # Flowdow Domain Apps
    "apps.core",
    "apps.accounts",
    "apps.organizations",
    "apps.documents",
    "apps.templates_manager",
    "apps.data_sources",
    "apps.mapping",
    "apps.generation",
    "apps.audit",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.middleware.ContentSecurityPolicyMiddleware",
    "apps.core.middleware.FirstRunSetupMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.global_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Database configuration
# Defaults to PostgreSQL in prod, and isolated local-disk SQLite in desktop/lan profiles.
_default_db_engine = (
    "django.db.backends.sqlite3"
    if FLOWDOW_RUNTIME_PROFILE in ("desktop", "lan")
    else "django.db.backends.postgresql"
)
DB_ENGINE = os.getenv("DB_ENGINE", _default_db_engine)
DB_NAME = os.getenv("DB_NAME", "flowdow")
DB_USER = os.getenv("DB_USER", "flowdow")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "5432")

validate_production_settings(
    debug=DEBUG,
    secret_key=SECRET_KEY,
    allowed_hosts=ALLOWED_HOSTS,
    db_engine=DB_ENGINE,
    db_password=DB_PASSWORD,
)

DB_CONN_MAX_AGE = int(os.getenv("DB_CONN_MAX_AGE", "60"))
SQLITE_TIMEOUT = max(1, int(os.getenv("SQLITE_TIMEOUT", "15")))
SQLITE_TRANSACTION_MODE = (
    os.getenv("SQLITE_TRANSACTION_MODE", "IMMEDIATE").strip().upper() or "IMMEDIATE"
)

if "sqlite3" in DB_ENGINE:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": resolve_sqlite_db_name(DB_NAME, BASE_DIR, FLOWDOW_DATA_DIR),
            "OPTIONS": {
                "timeout": SQLITE_TIMEOUT,
                "transaction_mode": SQLITE_TRANSACTION_MODE,
            },
        }
    }
else:
    _pg_config: dict = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": DB_NAME,
        "USER": DB_USER,
        "PASSWORD": DB_PASSWORD,
        "HOST": DB_HOST,
        "PORT": DB_PORT,
        "CONN_MAX_AGE": DB_CONN_MAX_AGE,
    }
    if DB_CONN_MAX_AGE > 0:
        _pg_config["CONN_HEALTH_CHECKS"] = True
    DATABASES = {"default": _pg_config}

# Custom User Model (Must be defined before first migration)
AUTH_USER_MODEL = "accounts.User"

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Authentication URLs
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

# Internationalization
LANGUAGE_CODE = "ru"
LANGUAGES = [
    ("ru", "Русский"),
    ("en", "English"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "Europe/Moscow"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images, Local Offline Vendor Assets)
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = _resolve_path_setting("STATIC_ROOT", "staticfiles")
ONLYOFFICE_API = "vendor/onlyoffice/web-apps/apps/api/documents/api.js"
ONLYOFFICE_REQUIRED_ASSETS = (
    ONLYOFFICE_API,
    "vendor/onlyoffice/sdkjs/word/sdk-all-min.js",
    "vendor/onlyoffice/sdkjs/word/sdk-all.js",
    "vendor/onlyoffice/sdkjs/common/wasm/x2t/x2t.wasm",
    "vendor/onlyoffice/web-apps/apps/documenteditor/main/locale/ru.json",
)
_onlyoffice_static_roots = STATICFILES_DIRS if DEBUG else [STATIC_ROOT, *STATICFILES_DIRS]
ONLYOFFICE_ENABLED = any(
    all((root / asset).is_file() for asset in ONLYOFFICE_REQUIRED_ASSETS)
    for root in _onlyoffice_static_roots
)

# Media files (Uploaded templates, data sources, generated documents)
MEDIA_URL = "/media/"
if os.getenv("MEDIA_ROOT", "").strip():
    MEDIA_ROOT = _resolve_path_setting("MEDIA_ROOT", "media")
elif FLOWDOW_DATA_DIR is not None:
    MEDIA_ROOT = FLOWDOW_DATA_DIR / "media"
else:
    MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_FILE_STORAGE_BACKEND = (
    os.getenv("DEFAULT_FILE_STORAGE", "django.core.files.storage.FileSystemStorage").strip()
    or "django.core.files.storage.FileSystemStorage"
)
_raw_storage_options = os.getenv("DEFAULT_FILE_STORAGE_OPTIONS", "").strip()
DEFAULT_FILE_STORAGE_OPTIONS: dict = {}
if _raw_storage_options:
    try:
        parsed_options = json.loads(_raw_storage_options)
        if not isinstance(parsed_options, dict):
            raise ImproperlyConfigured("DEFAULT_FILE_STORAGE_OPTIONS must be a JSON object.")
        DEFAULT_FILE_STORAGE_OPTIONS = parsed_options
    except json.JSONDecodeError as exc:
        raise ImproperlyConfigured("DEFAULT_FILE_STORAGE_OPTIONS contains invalid JSON.") from exc

_default_storage_config: dict = {"BACKEND": DEFAULT_FILE_STORAGE_BACKEND}
if DEFAULT_FILE_STORAGE_OPTIONS:
    _default_storage_config["OPTIONS"] = DEFAULT_FILE_STORAGE_OPTIONS

STORAGES = {
    "default": _default_storage_config,
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedStaticFilesStorage"
        ),
    },
}

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Upload memory thresholds (bounded above app-level file validators to prevent body DoS)
DATA_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("DATA_UPLOAD_MAX_MEMORY_SIZE", str(30 * 1024 * 1024)))
FILE_UPLOAD_MAX_MEMORY_SIZE = int(os.getenv("FILE_UPLOAD_MAX_MEMORY_SIZE", str(10 * 1024 * 1024)))

# Browser, Cookie, and Transport Security Headers
SESSION_COOKIE_HTTPONLY = _env_bool("SESSION_COOKIE_HTTPONLY", default=True)
CSRF_COOKIE_HTTPONLY = _env_bool("CSRF_COOKIE_HTTPONLY", default=True)
SESSION_COOKIE_SAMESITE = os.getenv("SESSION_COOKIE_SAMESITE", "Lax").strip() or "Lax"
CSRF_COOKIE_SAMESITE = os.getenv("CSRF_COOKIE_SAMESITE", "Lax").strip() or "Lax"
SESSION_COOKIE_AGE = int(os.getenv("SESSION_COOKIE_AGE", "28800"))
SESSION_EXPIRE_AT_BROWSER_CLOSE = _env_bool("SESSION_EXPIRE_AT_BROWSER_CLOSE", default=False)
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
FLOWDOW_ENABLE_CSP = _env_bool("FLOWDOW_ENABLE_CSP", default=True)

USE_X_FORWARDED_HOST = _env_bool("USE_X_FORWARDED_HOST", default=False)

if not DEBUG:
    _http_secure_default = FLOWDOW_RUNTIME_PROFILE == "prod"
    SESSION_COOKIE_SECURE = parse_env_bool("SESSION_COOKIE_SECURE", default=_http_secure_default)
    CSRF_COOKIE_SECURE = parse_env_bool("CSRF_COOKIE_SECURE", default=_http_secure_default)
    SECURE_SSL_REDIRECT = parse_env_bool("SECURE_SSL_REDIRECT", default=_http_secure_default)
    SECURE_REDIRECT_EXEMPT = [r"^health/?$"]
    SECURE_HSTS_SECONDS = int(
        os.getenv("SECURE_HSTS_SECONDS", "31536000" if _http_secure_default else "0")
    )
    SECURE_HSTS_INCLUDE_SUBDOMAINS = parse_env_bool(
        "SECURE_HSTS_INCLUDE_SUBDOMAINS", default=_http_secure_default
    )
    SECURE_HSTS_PRELOAD = parse_env_bool("SECURE_HSTS_PRELOAD", default=False)
    if not SESSION_COOKIE_SECURE and FLOWDOW_RUNTIME_PROFILE in ("desktop", "lan"):
        SECURE_CROSS_ORIGIN_OPENER_POLICY = None
    if parse_env_bool("USE_X_FORWARDED_PROTO", default=False):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Structured logging without SQL or credential exposure in production
LOGGING = build_logging_config(
    profile=FLOWDOW_RUNTIME_PROFILE,
    debug=DEBUG,
    data_dir=FLOWDOW_DATA_DIR,
)

# Flowdow Application Settings
FLOWDOW_ORGANIZATION_NAME = os.getenv("FLOWDOW_ORGANIZATION_NAME", "Flowdow Workspace")
FLOWDOW_DEFAULT_PAGE_SIZE = int(os.getenv("FLOWDOW_DEFAULT_PAGE_SIZE", "25"))
FLOWDOW_MAX_PAGE_SIZE = int(os.getenv("FLOWDOW_MAX_PAGE_SIZE", "200"))
FLOWDOW_GENERATION_EAGER = parse_env_bool("FLOWDOW_GENERATION_EAGER", default=False)

# First-Run Web Setup Wizard Settings
FLOWDOW_ENABLE_WEB_SETUP = parse_env_bool(
    "FLOWDOW_WEB_SETUP",
    default=(FLOWDOW_RUNTIME_PROFILE in ("desktop", "lan")),
)
FLOWDOW_LAN_REMOTE_SETUP = resolve_lan_remote_setup_mode()
FLOWDOW_SETUP_TOKEN = os.getenv("FLOWDOW_SETUP_TOKEN", "").strip()
FLOWDOW_SETUP_TOKEN_FILE = (
    (FLOWDOW_DATA_DIR / ".setup_token")
    if FLOWDOW_DATA_DIR is not None
    else (BASE_DIR / ".flowdow_setup_token")
)

# Database leases cover time spent queued as well as rendering and packaging.
FLOWDOW_GENERATION_LEASE_SECONDS = float(os.getenv("FLOWDOW_GENERATION_LEASE_SECONDS", "90"))
FLOWDOW_GENERATION_HEARTBEAT_SECONDS = float(
    os.getenv("FLOWDOW_GENERATION_HEARTBEAT_SECONDS", "15")
)
