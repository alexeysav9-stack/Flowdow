# Flowdow — Open-Source Document Automation Platform

[![CI](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-blue.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.1-green.svg)](https://www.djangoproject.com/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

**Flowdow** is a self-hosted, open-source web platform that automates repetitive document preparation from custom Word (`.docx`) templates and tabular datasets (`.csv`, `.xlsx`).

Designed for HR, legal, sales, finance, and operations teams, Flowdow empowers non-technical users to visually map variables, validate datasets, and generate individual or bulk document packages without writing code.

![Flowdow Dashboard](docs/screenshots/dashboard.png)

---

## ⚡ Quick Start (Ready-to-Use Full Stack)

Pre-built sample files are provided in [`examples/`](examples/).

### Windows (Desktop / LAN GUI Installer & One-Click Scripts)

#### Option 1 — Windows Installer (`Flowdow-Setup.exe`) or Repo Double-Click (`Flowdow-GUI.bat`)
No Docker, terminal commands, or manual `.env` editing required:

- **Recommended — One-time installer (`Flowdow-Setup.exe`):** download from GitHub Releases (built & verified by [`.github/workflows/release-windows.yml`](.github/workflows/release-windows.yml)) — installs per-user with zero administrator rights (`PrivilegesRequired=lowest`) into `%LOCALAPPDATA%\Programs\Flowdow` and adds **Flowdow** to the **Start Menu** and **Desktop** (`pythonw.exe -m launcher.gui`, zero terminal window). Also available as `Flowdow-<version>-win64-portable.zip` (launch via `Flowdow.bat`).
- **From this repository folder (instant double-click):** double-click **[`Flowdow-GUI.bat`](Flowdow-GUI.bat)** — on the first run it sets up `.venv` with GUI dependencies automatically (installing Python 3.12 via `winget` if needed) and on every launch opens the **Flowdow Control Center** with system tray and no terminal window.
- **Two modes inside the GUI:**
  - **This PC Only (`desktop`):** runs privately on `127.0.0.1` (Waitress + WhiteNoise + isolated SQLite WAL database in `%LOCALAPPDATA%\Flowdow`) with zero administrator prompts and one-click ZIP backup/restore.
  - **Organization LAN Server (`lan`):** shares `http://<LAN-IP>:<port>` with team PCs, protects remote `/setup/` initialization with a one-time `.setup_token`, configures the `FlowdowServer` Windows background service (`Automatic` startup + crash recovery) and Windows Firewall rule (`Private, Domain` TCP port) via a single UAC prompt, and optionally connects to an external **PostgreSQL** server in **Service & DB...** settings.
- For manual pre-release acceptance steps on clean Windows 10/11 VMs, see [`docs/WINDOWS_ACCEPTANCE_CHECKLIST.md`](docs/WINDOWS_ACCEPTANCE_CHECKLIST.md).

#### Option 2 — Repository Script Setup (`start_windows.bat`)

No prior Docker, Python, or terminal experience required:

1. Download the repository ZIP (`Code` ➔ `Download ZIP` on GitHub) and **extract it** into a normal folder (for example `C:\Flowdow`) — or clone it with Git:
   ```powershell
   git clone https://github.com/alexeysav9-stack/Flowdow.git
   ```
2. Double-click **[`start_windows.bat`](start_windows.bat)** in the extracted folder.
   - **Docker mode (when Docker is healthy):** On 64-bit Windows 10/11 (build 19044+) with hardware virtualization, [`scripts/windows_setup.ps1`](scripts/windows_setup.ps1) detects the installed Docker Desktop, checks its version, Compose (v2 or legacy v1) and engine state, upgrades Docker when administrator rights are available, starts **PostgreSQL + Flowdow**, applies migrations, prompts to create an administrator account, and opens your browser.
   - **Outdated or broken Docker:** If Docker Desktop is too old, Compose is missing, the engine cannot start, or the current user is not allowed to use Docker, the script reports the exact reason and automatically retries in Local Mode instead of failing.
   - **Automatic Local Mode (always available):** On older Windows builds, Windows Server, 32-bit Windows, VMs without nested virtualization, unavailable WSL 2, or if UAC is declined, the script switches to standalone **Local Mode (Python 3.12 + SQLite)** — installing Python per-user, setting up `.venv`, running migrations, creating the admin user, and starting Flowdow locally with zero manual steps.
   - **No administrator password?** Local Mode installs everything for the current user and needs **no administrator rights**. Run `start_windows.bat -Mode local` to skip Docker entirely; the script will not request elevation in that mode.
   - **First run failed?** `start_windows.bat` offers an automatic retry in Local Mode, which works independently of Docker and admin rights.
   - **Stop Flowdow anytime:** Double-click **[`stop_windows.bat`](stop_windows.bat)**.
   - **Optional flags:** `start_windows.bat -Mode local` (skip Docker completely), `start_windows.bat -Mode docker` (require Docker), `start_windows.bat -Lang en`, `start_windows.bat -NoBrowser`.
   - **Manual IDE + Docker launch (no scripts):** See [Windows 10 / 11 (VS Code / IDE + Docker Desktop)](#windows-10--11) below.
   - *Note:* If Windows asks to reboot after installing WSL 2 / Docker Desktop, the script continues in Local Mode without rebooting; the reboot is only needed before using Docker mode again.

### Linux & macOS (Docker Compose)

1. Clone the repository and enter the directory:
   ```bash
   git clone https://github.com/alexeysav9-stack/Flowdow.git
   cd Flowdow
   cp .env.example .env
   ```
2. Ensure Docker is running (**Docker Desktop** on macOS; **Docker Engine + Compose v2** on Linux).
3. Start PostgreSQL and Flowdow:
   ```bash
   docker compose up -d --build
   ```
4. Wait until the app finishes initializing (`http://localhost:8000/health/` returns `{"status": "healthy"}`), then create an administrator account:
   ```bash
   docker compose exec web python manage.py createsuperuser
   ```
5. Open **http://localhost:8000** and log in.

### Try the Built-In Demo in 60 Seconds

1. **Upload Template:** Create document type `Employment Certificate` and upload [`examples/sample_certificate_eng.docx`](examples/sample_certificate_eng.docx) (or Russian [`examples/sample_certificate_ru.docx`](examples/sample_certificate_ru.docx)). Flowdow automatically detects `full_name`, `position`, `department`, `salary`, and `current_date`.
2. **Import Data:** Upload English dataset [`examples/sample_employees_eng.csv`](examples/sample_employees_eng.csv) / `.xlsx` (or Russian [`examples/sample_employees_ru.csv`](examples/sample_employees_ru.csv) / `.xlsx`).
3. **Create Mapping:** Map variables to table columns (`full_name` ➔ `Full Name` or `ФИО`, etc.) and system variables (`current_date` ➔ `_system:current_date`).
4. **Generate:** Generate certificates for all rows and download a single ZIP package containing personalized `.docx` files!

See [`examples/README.md`](examples/README.md) for detailed step-by-step guidelines.

---

## Key Features

- **Document & Template Management:** Create document types, upload `.docx` templates with auto-incrementing version control (`v1`, `v2`, ...), and manage lifecycles (`draft`, `active`, `archived`).
- **Deep Variable Discovery & Security:** Non-evaluating Jinja2 AST inspection (`find_undeclared_variables`) resolving Microsoft Word's split XML runs while rejecting arbitrary Python execution, dunder attributes, XXE, and ZIP bombs.
- **Tabular Data Ingestion (CSV & XLSX):**
  - **CSV:** Auto-detects delimiters (`,`, `;`, `\t`, `|`), handles UTF-8 / UTF-8 BOM, and gracefully falls back to Windows-1251.
  - **XLSX:** Memory-efficient streaming parser (`openpyxl` with `read_only=True`) supporting multi-sheet selection.
- **Dynamic Schema Storage:** Uses PostgreSQL `jsonb` (`DataRecord.data`) allowing arbitrary column layouts without running database migrations.
- **Visual Mapping & Pre-Flight Validation:** Pair template variables to dataset columns, configure fallback defaults, enforce required fields, and use safe system variables (`current_date`, `current_datetime`, `current_year`, `system_platform`).
- **Resilient Batch Generation:** Single document rendering or bulk generation with row-level error isolation and automated ZIP packaging.
- **Built-In Admin UI & Audit Trail:**
  - **Users & Roles (`/accounts/users/`):** Create and edit employee accounts, assign roles (`ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`), activate/deactivate users, and reset passwords with self-lockout and last-admin safeguards.
  - **Audit Log UI & Export (`/audit/`):** Paginated, filterable compliance log for `ADMIN` and `MANAGER` with JSON detail inspection and formula-safe UTF-8 BOM CSV export.
  - **Workspace Settings & Health (`/settings/`):** Organization profile, formatting defaults, retention settings, and live System Health summary.
- **Multilingual UI (RU / EN) & Air-Gapped Ready:** Seamless language switching with locally vendored Bootstrap 5.3 & Bootstrap Icons (zero external CDN requests).

---

## 📸 Screenshots

### 1. Template Version Control & Variable Extraction
Upload `.docx` templates per document type, keep version history (`draft`, `active`, `archived`), and inspect automatically detected Jinja2 placeholders.

![Template Version Control and Variable Extraction](docs/screenshots/template-detail.png)

### 2. Tabular Data Source Import (CSV / XLSX)
Parse spreadsheets into structured rows with column detection, encoding/delimiter handling, and paginated record previews.

![Data Source Preview](docs/screenshots/data-source.png)

### 3. Visual Field Mapping & Pre-Flight Validation
Map template variables to dataset columns, assign default fallback values, and bind built-in system variables (`current_date`, etc.) with pre-flight validation.

![Field Mapping Configuration](docs/screenshots/mapping-detail.png)

### 4. Batch Document Generation & ZIP Packaging
Generate personalized `.docx` files across all dataset rows with per-row status tracking and one-click ZIP archive download.

![Batch Generation Results](docs/screenshots/generation-batch.png)

### 5. Compliance Audit Trail & CSV Export
Filterable activity log tracking logins, template uploads, data imports, mapping changes, and generation batches with JSON details and CSV export.

![Audit Trail](docs/screenshots/audit-log.png)

---

### Supported DOCX Template Syntax

Flowdow processes Word `.docx` documents using `docxtpl`. Simple Jinja2 placeholder variables are supported:

```jinja2
{{ full_name }}
{{ position }}
{{ department }}
{{ salary }}
{{ current_date }}
```

---

## Tech Stack

- **Backend:** Python 3.12+, Django 5.1
- **Database:** PostgreSQL 16+ (via `psycopg` 3) / SQLite (for fast local evaluation & CI)
- **Document Engine:** `docxtpl`, `python-docx`, `openpyxl`, `lxml`
- **Frontend:** Django Templates, Local Bootstrap 5.3, Bootstrap Icons, Vanilla JS
- **Containerization:** Docker, Docker Compose
- **Quality & Testing:** `pytest`, `pytest-django`, `ruff`

---

## Platform-Specific Docker Setup Details

### Windows 10 / 11
- **Automatic (Recommended):** Run [`start_windows.bat`](start_windows.bat).
- **Manual via VS Code / IDE + Docker Desktop (No Scripts):**
  1. Launch **[Docker Desktop](https://www.docker.com/products/docker-desktop/)** and wait until it shows **Engine running** (WSL 2 backend enabled; hardware virtualization VT-x / AMD-V enabled in BIOS/UEFI).
  2. Open the `Flowdow` folder in **VS Code** (or any IDE) and open the integrated terminal (`Ctrl + ~` in VS Code).
  3. Create `.env` from [`.env.example`](.env.example):
     - **PowerShell:** `Copy-Item .env.example .env`
     - **CMD:** `copy .env.example .env`
     - **Linux / macOS / Git Bash:** `cp .env.example .env`
     *(If `.env` already exists from a local SQLite run, make sure `DB_ENGINE=django.db.backends.postgresql`. If port `8000` or `5432` is already occupied, add `APP_PORT=8001` and/or `HOST_DB_PORT=5433` in `.env`.)*
  4. Build and start the stack (`db` + `web`, migrations run automatically):
     ```powershell
     docker compose up -d --build
     ```
     *(Or right-click [`docker-compose.yml`](docker-compose.yml) in VS Code with the Docker / Container Tools extension and select **Compose Up**.)*
  5. Verify startup logs or healthcheck, then create an administrator account (first run only):
     ```powershell
     docker compose logs -f web
     # Wait for "Starting development server at http://0.0.0.0:8000/" (Ctrl+C to exit logs)
     docker compose exec web python manage.py createsuperuser
     ```
  6. Open **http://localhost:8000** (healthcheck: `http://localhost:8000/health/`).
  7. **Daily management commands:**
     ```powershell
     docker compose up -d              # Start again without rebuilding
     docker compose down               # Stop containers (data persists in volumes)
     docker compose ps                 # Check container status
     docker compose logs --tail=50 web db
     ```

### macOS (Apple Silicon & Intel)
1. Install **[Docker Desktop for Mac](https://www.docker.com/products/docker-desktop/)** (or `brew install --cask docker`) and launch Docker Desktop until it reports *Engine running*.
2. Clone, configure, and start:
   ```bash
   git clone https://github.com/alexeysav9-stack/Flowdow.git
   cd Flowdow
   cp .env.example .env
   docker compose up -d --build
   docker compose exec web python manage.py createsuperuser
   ```

### Linux (Ubuntu / Debian / Fedora / Arch)
1. Install Docker Engine and the Docker Compose v2 plugin (`docker compose version`):
   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2
   sudo usermod -aG docker "$USER"
   # Log out and log back in (or run: newgrp docker) so you can run docker without sudo
   ```
2. Clone, configure, and start:
   ```bash
   git clone https://github.com/alexeysav9-stack/Flowdow.git
   cd Flowdow
   cp .env.example .env
   docker compose up -d --build
   docker compose exec web python manage.py createsuperuser
   ```

> **Production & Air-Gapped Server Deployment:** Use [`Dockerfile.prod`](Dockerfile.prod), [`docker-compose.prod.yml`](docker-compose.prod.yml), [`.env.production.example`](.env.production.example), and follow step-by-step instructions (including offline bundle transfer and PostgreSQL/media backup & restore) in [`DEPLOYMENT.md`](DEPLOYMENT.md).

---

## Local Development Setup (Without Docker)

### 1. Prerequisites
- Python 3.12+
- PostgreSQL 16+ (optional — you can use zero-setup SQLite instead)
- `uv` (recommended) or `pip` / `venv`

### 2. Virtual Environment & Dependencies

**Linux / macOS:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
```
*(If PowerShell blocks script activation, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once or use Windows CMD below.)*

**Windows (CMD):**
```bat
python -m venv .venv
.venv\Scripts\activate.bat
pip install -e ".[dev]"
copy .env.example .env
```

### 3. Database Migrations & Run

**Option A — PostgreSQL (matches `.env.example` defaults):**
```bash
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

**Option B — Standalone SQLite (zero database setup required):**
* **Linux / macOS:**
  ```bash
  DB_ENGINE=django.db.backends.sqlite3 python manage.py migrate
  DB_ENGINE=django.db.backends.sqlite3 python manage.py createsuperuser
  DB_ENGINE=django.db.backends.sqlite3 python manage.py runserver
  ```
* **Windows (PowerShell):**
  ```powershell
  $env:DB_ENGINE="django.db.backends.sqlite3"
  python manage.py migrate
  python manage.py createsuperuser
  python manage.py runserver
  ```
* **Windows (CMD):**
  ```bat
  set DB_ENGINE=django.db.backends.sqlite3
  python manage.py migrate
  python manage.py createsuperuser
  python manage.py runserver
  ```

Open **http://127.0.0.1:8000** in your browser.

---

## Running Tests & Code Quality

Flowdow uses `pytest` and `ruff`:

* **Linux / macOS:**
  ```bash
  DB_ENGINE=django.db.backends.sqlite3 pytest
  ruff check .
  ruff format --check .
  ```
* **Windows (PowerShell):**
  ```powershell
  $env:DB_ENGINE="django.db.backends.sqlite3"
  pytest
  ruff check .
  ruff format --check .
  ```
* **Windows (CMD):**
  ```bat
  set DB_ENGINE=django.db.backends.sqlite3
  pytest
  ruff check .
  ruff format --check .
  ```

*(Note: PostgreSQL-specific concurrency tests in `tests/test_modules/test_audit_concurrency.py` are skipped automatically when running on SQLite and run in full against PostgreSQL.)*

---

## Project Structure

```
Flowdow/
├── Flowdow-GUI.bat            # Double-click Windows GUI launcher (desktop/LAN + system tray)
├── start_windows.bat          # One-click Windows launcher (Docker or automatic local Python+SQLite)
├── stop_windows.bat           # One-click Windows stopper (Docker or local background server)
├── launcher/                  # Cross-platform runtime engine, ZIP backup, GUI launcher, tray & Win32 service
├── packaging/                 # Portable Python 3.12 Embeddable bundle builder & Inno Setup script
├── scripts/                   # Platform setup helpers (windows_setup.ps1, windows/, admin_bootstrap.py)
├── config/                    # Core project configuration (settings, routing, wsgi, asgi)
├── apps/
│   ├── core/                  # Base models, RBAC permissions, pagination, security, health check
│   ├── accounts/              # Custom User model, auth, profile, built-in user & role admin UI
│   ├── organizations/         # Single-tenant organization profile, settings & health overview
│   ├── documents/             # Document types catalog
│   ├── templates_manager/     # DOCX template storage & variable inspection
│   ├── data_sources/          # CSV / XLSX tabular data parser
│   ├── mapping/               # Variable-to-column mapping & validation
│   ├── generation/            # Single & batch document generation
│   └── audit/                 # System audit trails, web UI & CSV export
├── examples/                  # Ready-to-use sample templates & datasets (RU / EN)
├── docs/                      # Documentation media & README screenshots
├── locale/                    # Gettext translation catalogs (RU / EN)
├── static/                    # CSS, JS, and locally vendored Bootstrap 5.3 + Icons
├── templates/                 # Bootstrap 5 server-rendered HTML templates
├── tests/                     # Pytest test suite (270+ tests)
├── docker/                    # Production container entrypoint & healthcheck scripts
├── .github/workflows/         # GitHub Actions CI pipeline
├── Dockerfile                 # Development container specification
├── Dockerfile.prod            # Hardened multi-stage production container
├── docker-compose.yml         # Development Docker Compose stack
├── docker-compose.prod.yml    # Hardened production Docker Compose stack
├── DEPLOYMENT.md              # Production & Air-Gapped deployment guide
└── pyproject.toml             # Build metadata, dependencies & tool configs
```

---

## Documentation

- [DEPLOYMENT.md](DEPLOYMENT.md) — Production & Air-Gapped Deployment, Storage, Backup & Restore Guide
- [docs/WINDOWS_ACCEPTANCE_CHECKLIST.md](docs/WINDOWS_ACCEPTANCE_CHECKLIST.md) — Windows 10 / 11 Offline, Cyrillic Paths, LAN Service & Upgrade Acceptance Checklist
- [ARCHITECTURE.md](ARCHITECTURE.md) — System Architecture, Boundaries & Layering
- [PRD.md](PRD.md) — Product Requirements Document
- [ROADMAP.md](ROADMAP.md) — Development Roadmap & Horizons
- [CONTRIBUTING.md](CONTRIBUTING.md) — Contribution Guidelines
- [CHANGELOG.md](CHANGELOG.md) — Release Notes & Version History
- [DECISIONS.md](DECISIONS.md) — Architecture Decision Records (ADRs)
- [AGENTS.md](AGENTS.md) — Architectural Rules for Developers & AI Agents

---

## License

This project is licensed under the Apache 2.0 License. See [LICENSE](LICENSE) for details.
