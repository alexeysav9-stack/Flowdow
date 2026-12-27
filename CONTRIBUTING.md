**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](CONTRIBUTING.ru.md) | [⬅️ README](README.md)

# Contributing to Flowdow

Thank you for your interest in contributing to **Flowdow**! We welcome community contributions, bug reports, and feature proposals.

---

## 1. Architectural Guidelines & Boundaries

Before writing code, please review [AGENTS.md](AGENTS.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

Key architectural invariants:
- **Modular Monolith:** Domain modules live under `apps/` (`core`, `accounts`, `organizations`, `documents`, `templates_manager`, `data_sources`, `mapping`, `generation`, `audit`), runtime profiles live under `config/runtime/`, and Windows/desktop management lives in `launcher/` and `packaging/`.
- **Strict Service Layer:** Views must remain thin HTTP controllers (under ~25 lines). Business operations, file parsing, and data validation belong in `services.py`.
- **Type Annotations:** All public service functions, methods, and helpers must include Python 3.12+ type hints.
- **Custom User Model:** Always reference `settings.AUTH_USER_MODEL` or `get_user_model()`. Never import `django.contrib.auth.models.User` directly.
- **Security First:** Never disable CSRF protection. Validate file headers/magic bytes and archive safety before parsing. Preserve Tkinter internal attributes (e.g., never overwrite `self._w` inside `tk.Frame` subclasses).
- **Clean Repo Root:** Packaging tools and tests stage `staticfiles/` inside isolated temporary/bundle directories — never commit or leave generated `staticfiles/` in the repository root.

---

## 2. Development Setup

### Prerequisites
- Python 3.12+
- PostgreSQL 16+ (optional — SQLite works out of the box via `DB_ENGINE=django.db.backends.sqlite3`)
- `uv` (recommended) or `pip` / `venv`
- Docker & Docker Compose (optional)

### Getting Started

**Linux / macOS:**
```bash
git clone https://github.com/<your-username>/Flowdow.git
cd Flowdow

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,desktop]"
cp .env.example .env

DB_ENGINE=django.db.backends.sqlite3 python manage.py migrate
DB_ENGINE=django.db.backends.sqlite3 pytest
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/<your-username>/Flowdow.git
cd Flowdow

python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev,desktop]"
Copy-Item .env.example .env

$env:DB_ENGINE = "django.db.backends.sqlite3"
python manage.py migrate
pytest
```

---

### Editor and trial DOCX checks

Run `python scripts/install_onlyoffice.py` and install `python -m pip install playwright`. Set `FLOWDOW_TEST_CHROMIUM` to the browser executable path. For Firefox, run `playwright install firefox` and set `FLOWDOW_TEST_FIREFOX=1`. Run `pytest tests/test_templates/test_editor_browser.py tests/test_generation/test_trial_browser.py`. The trial DOCX browser test uses Chromium.

---

## 3. Code Quality & Standards

Flowdow enforces strict linting and formatting via **Ruff**:

```bash
ruff check .
ruff format --check .

# Auto-fix & format
ruff check --fix .
ruff format .
```

---

## 4. Testing Requirements

- All pull requests must include automated tests under `tests/`.
- Run tests cleanly with `pytest`:
  ```bash
  DB_ENGINE=django.db.backends.sqlite3 pytest
  ```
- Coverage areas:
  - **Services & Launcher:** Business logic, edge cases, backup/restore, Windows firewall/service & packaging contracts.
  - **Models:** Model constraints, properties, migrations check (`python manage.py makemigrations --check --dry-run`).
  - **Views:** Authorization (`LoginRequiredMixin` / RBAC roles), form handling, setup wizard guards, and HTTP status codes.

---

## 5. Pull Request Process

1. Fork [alexeysav9-stack/Flowdow](https://github.com/alexeysav9-stack/Flowdow) and create a focused branch (`git checkout -b feat/your-feature`).
2. Follow [AGENTS.md](AGENTS.md).
3. Ensure `pytest`, `ruff check .`, `ruff format --check .`, and `makemigrations --check --dry-run` pass cleanly.
4. Submit a pull request targeting `main` describing the change and test coverage.
