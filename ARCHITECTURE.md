**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](ARCHITECTURE.ru.md) | [⬅️ README](README.md)

# Flowdow Architecture Specification

**Architecture Pattern:** Modular Monolith  
**Application Type:** Self-Hosted Web Application & Offline Windows Desktop/LAN Distribution  
**Primary Language & Runtime:** Python 3.12+ / CPython  
**Framework:** Django 5.1  
**Databases:** PostgreSQL 16+ (`psycopg` 3) & Isolated Local-Disk SQLite (`WAL` + `IMMEDIATE`)  
**WSGI / Static Serving:** Waitress + WhiteNoise (Windows Desktop/LAN) · Gunicorn + WhiteNoise (Docker Prod)  
**Frontend Stack:** Django Templates, Locally Vendored Bootstrap 5.3 & Icons, Native Vanilla JS

---

## 1. Architectural Principles

1. **Modular Monolith:** Business domains reside under `apps/`. Every module encapsulates `models.py`, `services.py`, `forms.py`, `views.py`, and `urls.py`. Direct cross-module model mutations are prohibited.
2. **Strict Service Layer (`services.py`):** Views act strictly as thin HTTP controllers validating input forms, calling services, and returning responses/redirects. Business logic, AST inspection, parsing, and ZIP packaging stay inside services.
3. **Runtime Profile Isolation (`config/runtime/`):** Cleanly isolates `prod` (PostgreSQL, strict HTTPS/secret validation), `desktop` (`127.0.0.1` Waitress, `%LOCALAPPDATA%\Flowdow` SQLite WAL + media), and `lan` (`0.0.0.0` Waitress, `.setup_token` onboarding gate, Windows Service & Firewall automation, optional PostgreSQL).
4. **Single-Tenant Deployment Model:** Each installation serves one organization (`apps.organizations`), ensuring strict physical isolation of databases, templates, and secrets.
5. **Air-Gapped First (KISS):** Zero frontend build toolchain and zero external CDN requests — Bootstrap 5.3, Bootstrap Icons, fonts, and localized assets (`ru`/`en`) are bundled directly offline.

---

## 2. System Architecture Diagram

```text
+-----------------------------------------------------------------------------------+
|                               USER ENTRYPOINTS                                    |
|    Browser (LAN / Local)   |   Desktop GUI (Tkinter / Tray / Optional WebView2)   |
+----------------------------+------------------------------------------------------+
                             | HTTP / Local Loopback            | Controls Runtime
                             v                                  v
+--------------------------------------+     +--------------------------------------+
|       WSGI / STATIC SERVING          |     |       LAUNCHER & OPS ENGINE          |
|  Waitress / Gunicorn + WhiteNoise    |<----|  launcher/ (runtime, backup, nssm,   |
|  (serves bundled staticfiles offline)|     |  pywin32, firewall, UAC admin_ops)   |
+------------------+-------------------+     +--------------------------------------+
                   |
                   v
+-----------------------------------------------------------------------------------+
|                        PRESENTATION LAYER (Django Views & Forms)                  |
|      FirstRunSetupMiddleware (/setup/ + .setup_token) | LocaleMiddleware (RU/EN)  |
+------------------+----------------------------------------------------------------+
                   |
                   v
+-----------------------------------------------------------------------------------+
|                    APPLICATION / SERVICE LAYER (apps/*/services.py)               |
|  core · accounts · organizations · documents · templates_manager                  |
|  data_sources · mapping · generation · audit                                      |
+------------------+----------------------------------------------------------------+
                   |
                   v
+-----------------------------------------------------------------------------------+
|                              INFRASTRUCTURE LAYER                                 |
|   PostgreSQL 16 (psycopg 3) / SQLite WAL  |  Protected Media  |  docxtpl/openpyxl |
+-----------------------------------------------------------------------------------+
```

---

## 3. Repository & Directory Structure

```text
Flowdow/
├── config/
│   ├── settings.py             # Profile-aware Django configuration
│   ├── urls.py / wsgi.py / asgi.py
│   └── runtime/
│       ├── env.py              # Profile resolution, FLOWDOW_DATA_DIR, .secret_key, logging
│       ├── network.py          # LAN IP discovery & strict ALLOWED_HOSTS/CSRF resolution
│       └── storage.py          # Local-disk SQLite checks (rejects SMB/UNC/NFS paths)
├── apps/
│   ├── core/                   # TimeStampedModel, RBAC, setup wizard (/setup/), run_waitress, /health/
│   ├── accounts/               # Custom User model, auth, profile, admin user & role management UI
│   ├── organizations/          # Single-tenant organization settings & system health card
│   ├── documents/              # DocumentType catalog
│   ├── templates_manager/      # DOCX validation, version lifecycle, Jinja2 AST variable extraction
│   ├── data_sources/           # CSV (encoding/delimiter autodetect) & streaming XLSX ingestion
│   ├── mapping/                # MappingConfig / MappingRule binding, system vars & validation
│   ├── generation/             # Single & batch docxtpl rendering with error isolation + ZIP export
│   └── audit/                  # AuditLog trail UI & formula-safe UTF-8 BOM CSV export
├── launcher/
│   ├── runtime.py / process.py # Server lifecycle, migrations, preflight SQLite lock detection
│   ├── network.py / db_config.py / diagnostics.py
│   ├── backup.py / backup_security.py  # WAL-safe ZIP backup & rollback-safe restore
│   ├── service.py / service_runner.py / firewall.py / admin_ops.py / packaging_hooks.py
│   └── gui/                    # Tkinter wizard/control center, pystray, WebView2, RU/EN i18n
├── packaging/                  # Python 3.12 Embeddable bundle builder, smoke verifier, Inno Setup .iss
├── scripts/                    # PowerShell Windows Docker/local fallback setup & admin bootstrap
├── static/ / templates/ / locale/
├── docker/                     # Production Docker entrypoint & healthcheck
└── tests/                      # 320+ pytest & pytest-django tests (unit, security, E2E)
```

---

## 4. Module Responsibilities

### 4.1 `config.runtime` & `apps.core`
- **`config.runtime`:** Isolates `desktop` and `lan` data directories (`%LOCALAPPDATA%\Flowdow` / `%PROGRAMDATA%\Flowdow`) from dev `.env`, auto-persists `.secret_key`, and guards SQLite against UNC/SMB/network shares.
- **`apps.core`:** Provides `TimeStampedModel`, RBAC mixins (`ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`), `FirstRunSetupMiddleware` with token-protected remote setup in `lan` mode, `/health/` diagnostics JSON, and the `run_waitress` management command.

### 4.2 `apps.accounts` & `apps.organizations`
- **`apps.accounts`:** Defines custom `accounts.User` (`AUTH_USER_MODEL`), login/profile flows, and `/accounts/users/` RBAC management with self-lockout and last-admin safeguards.
- **`apps.organizations`:** Manages workspace branding, defaults, and organization settings.

### 4.3 `apps.documents` & `apps.templates_manager`
- **`DocumentType` & `Template`:** Separates document taxonomy from immutable template revisions (`v1`, `v2`, …) with `draft`, `active`, and `archived` states.
- **`DocxSecurityValidator` & `TemplateInspectionService`:** Enforces file size/magic byte/OpenXML/zip-bomb checks, merges fragmented Word XML runs, and extracts Jinja2 AST placeholders (`{{ variable }}`) safely without code evaluation.

- **Embedded editor:** `editor_views.py` and `editor_services.py` accept an ordinary DOCX produced by offline ONLYOFFICE in the browser and save a new revision through the template service. `apps.mapping.variables` generates safe field identifiers and column suggestions.

### 4.4 `apps.data_sources`, `apps.mapping`, `apps.generation`, `apps.audit`
- **Data Ingestion:** Streaming `openpyxl` (`read_only=True`, `data_only=True`) and multi-encoding CSV (`utf-8`, `utf-8-sig`, `cp1251`) stored dynamically in `DataRecord.data` JSON.
- **Mapping & Validation:** `MappingConfig` / `MappingRule` linking template variables, defaults, required toggles, and system variables (`current_date`, `current_datetime`, `current_year`, `system_platform`).
- **Generation & Audit:** Isolated per-row rendering via `docxtpl` with automated ZIP batch packaging and full `AuditLog` tracking + formula-safe CSV export.

- **Value formats:** `apps.core.value_formats` handles supported Excel masks and transforms values according to `MappingRule.value_format`. Preflight and generation share the substitution context.
- **Trial documents:** POST `/generation/wizard/trial/` checks access and row selection, renders a DOCX in memory and returns it to the browser. Batch history and stored files are created on launch.

### 4.5 `launcher` & `packaging` (Desktop & LAN Distribution)
- **`launcher`:** Manages Waitress subprocesses, SQLite WAL backup/restore (`BackupService`), external PostgreSQL `.env` config, Windows Service (`FlowdowServer` via NSSM or `pywin32`), Windows Firewall (`Private, Domain` TCP rules via single-UAC `admin_ops`), and Tkinter GUI + tray + optional Edge WebView2.
- **`packaging`:** Builds self-contained offline Windows distributions with Python 3.12 Embeddable + Tcl/Tk + `pywin32` + pre-collected `staticfiles`, compiles **`Flowdow-Setup.exe`** via Inno Setup 6, and runs automated CI install/shortcut verification.

---

## 5. Security & Data Integrity

1. **Authentication & RBAC:** Django session auth (`HttpOnly`, `SameSite=Lax`, secure cookies when TLS enabled) and role-gated access across every view.
2. **Upload & Archive Security:** Magic-byte validation, zip-bomb ratio limits, path-traversal checks, and strict Jinja2 AST sandbox (blocking dunder attributes and arbitrary Python execution).
3. **Zero Secret Leakage:** Passwords and tokens are never committed to Git or exposed in launcher diagnostics snapshots (`collect_diagnostics` masks DB credentials).
4. **Transactional Integrity:** Service operations wrap multi-table mutations in `transaction.atomic()`. SQLite runs in `WAL` mode with `BEGIN IMMEDIATE` and lock diagnostics.
