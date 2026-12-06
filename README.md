<div align="center">

**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](README.ru.md)

# ⚡ Flowdow

### Self-Hosted Document Automation Platform — From `.docx` Templates & Spreadsheets to Ready Packages in Seconds

[![CI](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml)
[![Windows Installer Build](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml)
[![Latest Release](https://img.shields.io/github/v/release/alexeysav9-stack/Flowdow?label=Release&color=2563eb)](https://github.com/alexeysav9-stack/Flowdow/releases/latest)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.1-092e20.svg)](https://www.djangoproject.com/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

**Generate contracts, HR certificates, acts, invoices, and personalized document packs from Word (`.docx`) templates and Excel/CSV tables — completely privately on your own PC or office server.**

---

### ⬇️ Download for Windows — No Python or Docker Needed

[**📥 Download `Flowdow-Setup.exe` (Latest Release)**](https://github.com/alexeysav9-stack/Flowdow/releases/latest)

*Open the **[GitHub Releases](https://github.com/alexeysav9-stack/Flowdow/releases/latest)** page ➔ scroll to **Assets** ➔ download and run **`Flowdow-Setup.exe`**.*

</div>

> [!TIP]
> **What you get with `Flowdow-Setup.exe`:**
> - **One-time install, zero admin password required** (`PrivilegesRequired=lowest` → installs into `%LOCALAPPDATA%\Programs\Flowdow`).
> - **Start Menu & Desktop shortcuts (`Flowdow`)** — opens the **Flowdow Control Center** with system tray icon and **no black console window**.
> - **Works offline out of the box** — includes an embedded Python 3.12 runtime, Tcl/Tk, `waitress`, `whitenoise`, and all libraries.
> - **Also on the Releases page:** `Flowdow-0.2.0-win64-portable.zip` (unpack and double-click `Flowdow.bat`) + `SHA256SUMS.txt`.
> - *Windows SmartScreen notice:* if Windows warns about an unsigned open-source installer on first launch, click **More info** ➔ **Run anyway**.

<br>

![Flowdow Dashboard](docs/screenshots/dashboard.png)

---

## 🎯 Why Teams Choose Flowdow

| Manual Word Copy-Paste | Cloud SaaS Generators | ⚡ Flowdow |
|---|---|---|
| Hours spent replacing names, dates & amounts | Uploads sensitive HR/legal files to third-party servers | **100% on-premise & air-gapped ready** (even bundled Bootstrap assets — zero external CDN calls) |
| Broken formatting when editing XML/fields | Per-seat subscriptions and document quotas | **Exact `.docx` styling preserved** via `docxtpl` Jinja2 AST inspection |
| Mistakes in rows slip into final PDFs/DOCX | No control over local SQLite/PostgreSQL storage | **Pre-flight validation + per-row error isolation + full audit log** |

---

## 🖥️ Two Built-In Windows Modes (Switch Anytime)

When you launch **Flowdow** from the Start Menu or Desktop shortcut, the first-run wizard lets you choose how Flowdow runs:

| Feature | 🖥️ **This PC Only (`desktop`)** | 🏢 **Organization Server (`lan`)** |
|---|---|---|
| **Best for** | Personal work, evaluation, one specialist PC | Office teams opening Flowdow via browser over LAN |
| **Network binding** | Private `127.0.0.1` only | `0.0.0.0:<port>` with auto-discovered `http://<LAN-IP>:<port>` team link |
| **Admin rights** | **Never required** | Single UAC prompt to configure 24/7 **Windows Service** (`FlowdowServer`) + **Windows Firewall** (`Private, Domain` TCP) |
| **First-time security** | Opens `/setup/` locally to create workspace & admin | Remote `/setup/` is blocked (`403`) unless unlocked with a one-time `.setup_token` shown in the launcher |
| **Database** | Isolated local SQLite WAL (`%LOCALAPPDATA%\Flowdow`) | SQLite WAL on local disk (`%PROGRAMDATA%\Flowdow`) **or** external **PostgreSQL** (`Service & DB...`) |
| **Backup & Restore** | 1-click consistent ZIP backup & rollback-safe restore | 1-click ZIP backup (SQLite) or `pg_dump` / `pg_restore` (PostgreSQL) |

---

## ⚡ Try It in 60 Seconds

Ready-made Russian and English sample templates and spreadsheets live in [`examples/`](examples/) ([English guide](examples/README.md) · [Русская инструкция](examples/README.ru.md)):

1. **Create Document Type** (e.g. `Employment Certificate`) & upload [`examples/sample_certificate_eng.docx`](examples/sample_certificate_eng.docx) (or [`sample_certificate_ru.docx`](examples/sample_certificate_ru.docx)) — placeholders like `{{ full_name }}`, `{{ position }}`, `{{ salary }}`, `{{ current_date }}` are detected automatically.
2. **Import Dataset** from [`examples/sample_employees_eng.csv`](examples/sample_employees_eng.csv) / `.xlsx` (or [`sample_employees_ru.csv`](examples/sample_employees_ru.csv) / `.xlsx`).
3. **Map Variables** visually (`full_name` ➔ `Full Name`, `current_date` ➔ `_system:current_date`), optionally set fallback defaults and required rules.
4. **Generate** a single document or the entire batch and download one tidy ZIP archive of personalized `.docx` files.

---

## ✨ Key Capabilities

- **Template Version Control & Safe Parsing:** Draft → Active → Archived workflow per document type (`v1`, `v2`, …) with collision-free storage. Non-evaluating Jinja2 AST inspection (`find_undeclared_variables`) handles Microsoft Word's fragmented XML runs while blocking Python execution, dunder attributes, XXE, and ZIP bombs.
- **CSV & XLSX Streaming Ingestion:** Auto-detects delimiters (`,`, `;`, `\t`, `|`) and UTF-8 / UTF-8 BOM / Windows-1251 encodings for CSV; reads Excel sheets with `openpyxl` (`read_only=True`, `data_only=True`) and multi-sheet selection.
- **Dynamic JSON Record Storage:** Handles arbitrary organization-specific columns (`ФИО`, `Оклад`, `Contract Date`, etc.) without database migrations.
- **Pre-Flight Mapping & Batch Resilience:** Validates both mapping completeness and per-row constraints before rendering; isolates individual bad rows so the rest of the batch succeeds cleanly.
- **Role-Based Access & Compliance Audit:** Built-in user management (`/accounts/users/`) with `ADMIN`, `MANAGER`, `OPERATOR`, and `VIEWER` roles, plus filterable audit logs (`/audit/`) and formula-safe UTF-8 BOM CSV export.
- **Bilingual UI (EN / RU) & Air-Gapped Ready:** Switch languages cleanly inside both the web platform and the desktop launcher; locally vendored Bootstrap 5.3 & Bootstrap Icons require zero internet access.

---

## 📸 Screenshots Showcase

<details open>
<summary><strong>1. Template Version Control & Variable Extraction</strong></summary>

![Template Version Control and Variable Extraction](docs/screenshots/template-detail.png)

</details>

<details>
<summary><strong>2. Tabular Data Source Import (CSV / XLSX)</strong></summary>

![Data Source Preview](docs/screenshots/data-source.png)

</details>

<details>
<summary><strong>3. Visual Field Mapping & Pre-Flight Validation</strong></summary>

![Field Mapping Configuration](docs/screenshots/mapping-detail.png)

</details>

<details>
<summary><strong>4. Batch Document Generation & ZIP Packaging</strong></summary>

![Batch Generation Results](docs/screenshots/generation-batch.png)

</details>

<details>
<summary><strong>5. Compliance Audit Trail & CSV Export</strong></summary>

![Audit Trail](docs/screenshots/audit-log.png)

</details>

### Supported DOCX Template Syntax

```jinja2
{{ full_name }}
{{ position }}
{{ department }}
{{ salary }}
{{ current_date }}
```

---

## 🚀 Other Ways to Run Flowdow

### Option A — From Cloned Repository on Windows (`Flowdow-GUI.bat`)
Want to run directly from source with the GUI Control Center and tray icon? Double-click **[`Flowdow-GUI.bat`](Flowdow-GUI.bat)** — on the first run it creates `.venv`, installs GUI dependencies (and Python 3.12 via `winget` if absent), and starts the Control Center cleanly.

*(Legacy repository Docker/local script [`start_windows.bat`](start_windows.bat) / [`stop_windows.bat`](stop_windows.bat) is also available.)*

### Option B — Docker Compose (Linux / macOS / Windows Dev Stack)

```bash
git clone https://github.com/alexeysav9-stack/Flowdow.git
cd Flowdow
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```
Open **http://localhost:8000** (`http://localhost:8000/health/` returns `{"status": "healthy"}`).

> **Production & Air-Gapped Server Deployment:** Use [`Dockerfile.prod`](Dockerfile.prod), [`docker-compose.prod.yml`](docker-compose.prod.yml), [`.env.production.example`](.env.production.example), and follow **[DEPLOYMENT.en.md](DEPLOYMENT.en.md)** ([🇷🇺 DEPLOYMENT.md](DEPLOYMENT.md)).

### Option C — Local Python Development (Without Docker)

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,desktop]"
cp .env.example .env

# Run with SQLite (zero database setup)
DB_ENGINE=django.db.backends.sqlite3 python manage.py migrate
DB_ENGINE=django.db.backends.sqlite3 python manage.py createsuperuser
DB_ENGINE=django.db.backends.sqlite3 python manage.py runserver
```

Verify tests and code quality:

```bash
DB_ENGINE=django.db.backends.sqlite3 pytest
ruff check .
ruff format --check .
```

*(PostgreSQL concurrency tests in `tests/test_modules/test_audit_concurrency.py` skip automatically on SQLite and execute in full on PostgreSQL.)*

---

## 🗂️ Project Structure

```text
Flowdow/
├── Flowdow-GUI.bat            # Double-click Windows GUI launcher from repo
├── start_windows.bat          # Windows Docker / automatic local Python+SQLite setup script
├── stop_windows.bat           # Windows script stopper
├── launcher/                  # Desktop/LAN runtime, Waitress supervisor, ZIP backup, GUI, tray & Win32 service
├── packaging/                 # Portable Python 3.12 Embeddable bundler, smoke verifier & Inno Setup script
├── scripts/                   # Windows PowerShell helpers & admin bootstrap
├── config/                    # Django settings, runtime profile/network/storage modules, URLs, WSGI/ASGI
├── apps/                      # Modular monolith domain apps (core, accounts, organizations, documents,
│                              # templates_manager, data_sources, mapping, generation, audit)
├── examples/                  # 60-second demo DOCX/CSV/XLSX samples (EN / RU)
├── docs/                      # Screenshots & Windows acceptance checklist (EN / RU)
├── locale/                    # Gettext translation catalogs (EN / RU)
├── static/                    # Locally vendored Bootstrap 5.3, Bootstrap Icons, CSS & JS
├── templates/                 # Server-rendered Bootstrap 5 HTML templates
├── tests/                     # Comprehensive pytest & pytest-django suite (320+ tests)
├── docker/                    # Production container entrypoint & healthcheck
├── .github/workflows/         # CI checks & automated Flowdow-Setup.exe GitHub Release pipeline
├── Dockerfile / Dockerfile.prod
├── docker-compose.yml / docker-compose.prod.yml
└── pyproject.toml
```

---

## 📚 Documentation (English / Русский)

| Topic | 🇬🇧 English | 🇷🇺 Русский |
|---|---|---|
| **Overview & Quick Start** | [README.md](README.md) | [README.ru.md](README.ru.md) |
| **Deployment (Windows & Docker / Air-Gapped)** | [DEPLOYMENT.en.md](DEPLOYMENT.en.md) | [DEPLOYMENT.md](DEPLOYMENT.md) |
| **Windows Pre-Release Acceptance Checklist** | [docs/WINDOWS_ACCEPTANCE_CHECKLIST.en.md](docs/WINDOWS_ACCEPTANCE_CHECKLIST.en.md) | [docs/WINDOWS_ACCEPTANCE_CHECKLIST.md](docs/WINDOWS_ACCEPTANCE_CHECKLIST.md) |
| **System Architecture** | [ARCHITECTURE.md](ARCHITECTURE.md) | [ARCHITECTURE.ru.md](ARCHITECTURE.ru.md) |
| **Development Roadmap** | [ROADMAP.md](ROADMAP.md) | [ROADMAP.ru.md](ROADMAP.ru.md) |
| **Release Notes / Changelog** | [CHANGELOG.md](CHANGELOG.md) | [CHANGELOG.ru.md](CHANGELOG.ru.md) |
| **Contributing Guide** | [CONTRIBUTING.md](CONTRIBUTING.md) | [CONTRIBUTING.ru.md](CONTRIBUTING.ru.md) |
| **60-Second Demo Guide** | [examples/README.md](examples/README.md) | [examples/README.ru.md](examples/README.ru.md) |
| **Architectural Decisions & Rules** | [DECISIONS.md](DECISIONS.md) · [PRD.md](PRD.md) · [AGENTS.md](AGENTS.md) | — |

---

## 📄 License

This project is licensed under the **Apache 2.0 License** — see [LICENSE](LICENSE) for details.
