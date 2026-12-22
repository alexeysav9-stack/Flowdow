**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](CHANGELOG.ru.md) | [⬅️ README](README.md)

# Changelog

All notable changes to **Flowdow** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [0.5.0] - 2026-12-22

- Create and edit DOCX templates offline with ONLYOFFICE. Drag columns into the document to insert fields.
- Choose formats for codes, dates, numbers and amounts per field.
- Previews now follow selected rows across searches and pages.
- Open or download a sample DOCX before starting a batch.
- New XLSX imports recognize common Excel masks including `00000`, `dd.mm.yyyy` and `0.00`. For previously imported tables, select a field format or import the original workbook again.

## [0.4.0] - 2026-12-13

### Changed

- Simplified the dashboard and sidebar, and brought document types and templates together in the Templates section.
- Removed duplicate actions across data sources, mappings, user management, and generation. Generation pages show actions based on batch status and user permissions.
- Resolved the displayed application version from project metadata or the installed bundle manifest.

### Fixed

- Background generation uses the language selected when the batch was queued.

---

## [0.2.0] - 2026-12-06

### Windows Desktop & LAN Installer Release

#### Added
- **Offline Windows Installer (`Flowdow-Setup.exe`) & Portable Bundle (`packaging/`):**
  - Self-contained bundle builder powered by official Python 3.12 Embeddable (`x64`) with grafted Tcl/Tk runtime, `pywin32` (`pythonservice.exe` + DLLs), pre-collected `staticfiles/`, programmatic multi-resolution `.ico` badge, and portable `Flowdow.bat`.
  - Inno Setup 6 installer (`packaging/installer/flowdow.iss`) with non-admin per-user installation (`PrivilegesRequired=lowest`), Start Menu and Desktop shortcuts launching without a console window (`pythonw.exe -m launcher.gui`), RU/EN setup wizard, and upgrade/uninstall lifecycle hooks preserving user data directories.
  - Automated GitHub Actions release pipeline (`.github/workflows/release-windows.yml`) executing Windows unit/acceptance tests, live bundle smoke verification (`packaging/verify_bundle.py`), silent `Flowdow-Setup.exe` install/shortcut/uninstall verification, portable ZIP archival, `SHA256SUMS.txt`, and publishing to GitHub Releases on `v*` tags.
- **Desktop GUI Control Center & Runtime Engine (`launcher/`):**
  - First-run mode wizard and live control panel (`launcher/gui/`) supporting **This PC Only (`desktop`)** and **Organization LAN (`lan`)**, RU/EN UI toggle, `pystray` system tray integration, optional Edge WebView2 host (`pywebview`), and `launcher_crash.log` diagnostics.
  - Managed **Waitress + WhiteNoise** server lifecycle, automatic port discovery (`8000` with `8001–8030` fallback), prioritized LAN IP ranking (deprioritizing Docker/WSL/VPN interfaces), and preflight SQLite lock detection.
  - 1-click WAL-safe ZIP backup (`sqlite3.Connection.backup()` + media) and SHA-256 verified rollback-safe restore (`BackupService`).
  - Organization LAN tools: single-UAC elevated provisioning (`launcher/admin_ops.py`) for the `FlowdowServer` 24/7 Windows Service (`NSSM` / `pywin32`), `Private,Domain` Windows Firewall rules, and optional external PostgreSQL configuration & connection tester.
- **Backend Runtime Isolation (`config/runtime/` & `apps/core/setup.py`):**
  - Isolated `prod`, `desktop`, and `lan` profiles with SQLite `WAL` (`PRAGMA synchronous=NORMAL`, `busy_timeout=15000`, `IMMEDIATE` transactions), local-disk SQLite enforcement (rejecting UNC/SMB/NFS shares), and `/setup/` first-run onboarding protected by a one-time `.setup_token` for remote LAN clients.
- **Repository & Documentation Improvements:**
  - Root `Flowdow-GUI.bat` one-click repository GUI launcher and editable packaging `[build-system]` configuration in `pyproject.toml`.
  - Bilingual English and Russian documentation across `README`, `DEPLOYMENT`, `ARCHITECTURE`, `ROADMAP`, `CONTRIBUTING`, `CHANGELOG`, `examples/README`, and `docs/WINDOWS_ACCEPTANCE_CHECKLIST`.

#### Fixed
- Prevented `self._w` attribute collision with Tkinter internals in `ControlPanelView` (renamed to `self._widgets`).
- Fixed `Flowdow-GUI.bat` fast-path errorlevel handling and `Dockerfile` README copy order before `pip install ".[dev]"`.
- Fixed RFC `.as_uri()` SQLite path escaping for Cyrillic, spaces, and `#` characters.
- Enforced 64-bit Win32 `ctypes.wintypes` signatures (`HANDLE`, `DWORD`), synchronous Windows PID termination, non-Ephemeral port reservation in Windows CI tests, and headless-safe native crash dialog guards.

---

## [0.1.0] - 2026-11-22

### Initial MVP Open-Source Release

#### Added
- **Core Architecture & Foundation:**
  - Full support for Cyrillic / Russian variable names (e.g. `{{ фио }}`, `{{ должность }}`, `{{ сумма_договора }}`) in DOCX template inspection and generation.
  - Modular monolith architecture organized under `apps/` (`core`, `accounts`, `organizations`, `documents`, `templates_manager`, `data_sources`, `mapping`, `generation`, `audit`).
  - Custom User model (`accounts.User`) with role-based access control (`ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`).
  - Strict Service Layer separation (business operations isolated from HTTP views).
  - Modern responsive UI built on Bootstrap 5.3, Bootstrap Icons, and server-rendered Django templates.
  - Full internationalization support with Russian (RU) and English (EN) language switching.
  - Health check endpoint (`/health/`) monitoring application and database connectivity.
- **Document Types & Template Management:**
  - `DocumentType` catalog with auto-generated slugs and collision-proof versioned `.docx` storage (`v1`, `v2`, …).
  - Deep DOCX placeholder inspection via AST analysis (`docxtpl`), resolving Word's split XML runs safely with zip-bomb and path traversal validation.
- **Data Sources, Mapping & Generation:**
  - CSV/XLSX ingestion engine (encoding & delimiter autodetection, streaming `openpyxl`), dynamic JSON record storage, pre-flight mapping validation with system variables, single & batch DOCX generation with ZIP packaging, and audit logging.
- **DevOps, Docker & CI:**
  - Development and hardened air-gapped Docker Compose setups, `.env.example` / `.env.production.example`, and GitHub Actions CI (`pytest`, `ruff`).
