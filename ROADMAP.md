**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](ROADMAP.ru.md) | [⬅️ README](README.md)

# Flowdow Development Roadmap

This document tracks **Flowdow**'s completed milestones and upcoming evolutionary phases.

---

## ✅ Phase 1: Foundation & Architecture (`v0.1.0`)
- [x] Modular Monolith structure across `apps/` (`core`, `accounts`, `organizations`, `documents`, `templates_manager`, `data_sources`, `mapping`, `generation`, `audit`).
- [x] Custom `accounts.User` model (`AUTH_USER_MODEL`) with role-based permissions (`ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`) and built-in user admin UI (`/accounts/users/`).
- [x] Strict Service Layer isolating business logic from HTTP views.
- [x] Locally vendored Bootstrap 5.3 + Bootstrap Icons (zero external CDN requests) and bilingual `RU` / `EN` UI.
- [x] Docker & Production Air-Gapped Compose stacks (`Dockerfile`, `Dockerfile.prod`, `docker-compose.prod.yml`).
- [x] Automated `pytest` suite and `ruff` checks in GitHub Actions.

---

## ✅ Phase 2: Template Management & DOCX Security (`v0.1.0`)
- [x] DOCX format validation (`PK\x03\x04` magic bytes, zip-bomb ratio limits, size checks, OpenXML integrity).
- [x] Safe Jinja2 AST variable extraction (`docxtpl`) handling Word split XML runs without code execution.
- [x] Versioned template lifecycle (`draft`, `active`, `archived`, `v1`/`v2`/...) with collision-proof paths.
- [ ] Custom placeholder labels/validation metadata and dummy-data preview rendering.

---

## ✅ Phase 3: CSV / XLSX Tabular Data Ingestion (`v0.1.0`)
- [x] CSV parser with auto delimiter (`,`, `;`, `\t`, `|`) & encoding (`utf-8`, `utf-8-sig`, `cp1251`) detection.
- [x] Streaming XLSX reader (`openpyxl` `read_only=True`, `data_only=True`) with multi-sheet selection.
- [x] Dynamic `DataRecord` JSON storage with size/row/column caps and cascading safe deletion.
- [ ] Column profiling statistics (empty counts, distinct values).

---

## ✅ Phase 4: Mapping Engine & Validation (`v0.1.0`)
- [x] Relational `MappingConfig` & `MappingRule` linking placeholders, spreadsheet headers, defaults, required flags, and system variables (`current_date`, `current_datetime`, `current_year`, `system_platform`).
- [x] Two-tier pre-flight validation (configuration readiness + per-row verification).
- [ ] Inline value transformations (uppercase, lowercase, date/currency formatting).

---

## ✅ Phase 5: Batch Document Generation, Audit & Export (`v0.1.0`)
- [x] Single & batch DOCX generation with per-row error isolation and automatic ZIP packaging.
- [x] Filterable compliance `AuditLog` UI (`/audit/`) and formula-safe UTF-8 BOM CSV export.

---

## ✅ Phase 6: Windows Desktop/LAN Edition & One-Click Installer (`v0.2.0`)
- [x] Isolated runtime profiles (`prod`, `desktop`, `lan`) with local-disk SQLite `WAL` enforcement (`IMMEDIATE` transactions) and `/setup/` onboarding wizard + one-time `.setup_token` for LAN installs.
- [x] Cross-platform runtime manager (`launcher/`): port discovery, LAN adapter priority ranking, diagnostics, and 1-click WAL-safe ZIP backup & rollback-safe restore.
- [x] Desktop GUI Control Center (`launcher/gui/`): Tkinter wizard/panel, system tray (`pystray`), optional Edge WebView2 (`pywebview`), RU/EN switching, and crash logging (`launcher_crash.log`).
- [x] Organization LAN automation: `FlowdowServer` 24/7 Windows Service (`NSSM` / `pywin32`), Windows Firewall inbound TCP (`Private, Domain` only) via single UAC helper, and external PostgreSQL connection support.
- [x] Self-contained Windows installer **`Flowdow-Setup.exe`** (Python 3.12 Embeddable + Inno Setup 6, `PrivilegesRequired=lowest`, Start Menu & Desktop shortcuts, upgrade hooks) + automated GitHub Releases build & live smoke verification.

---

## ✅ Current workflow improvements

- [x] Offline DOCX editor with variable insertion and versioned saves.
- [x] Value formats in field rules.
- [x] Trial DOCX before confirming batch generation.

---

## 🔜 Phase 7: REST API & External Integrations (`v0.3.0+`)
- [ ] Django REST Framework API endpoints (`/api/v1/templates/`, `/api/v1/data-sources/`, `/api/v1/mappings/`, `/api/v1/generate/`) with API token authentication.
- [ ] Webhook notifications on batch completion and OpenAPI/Swagger documentation (`drf-spectacular`).

---

## 🔮 Phase 8: Enterprise Scale-Out (`v1.0.0+`)
- [ ] Asynchronous background worker queue (Celery / Redis or Django-Q) for ultra-large batches.
- [ ] Optional PDF conversion via headless LibreOffice / Gotenberg.
- [ ] Enterprise SSO (OpenID Connect / SAML 2.0) and automated audit retention policies.
