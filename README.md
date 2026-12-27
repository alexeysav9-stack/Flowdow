<div align="center">

**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](README.ru.md)

# ⚡ Flowdow

[![CI](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml)
[![Windows Installer Build](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml)
[![Latest Release](https://img.shields.io/github/v/release/alexeysav9-stack/Flowdow?label=Release&color=2563eb)](https://github.com/alexeysav9-stack/Flowdow/releases/latest)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.1-092e20.svg)](https://www.djangoproject.com/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

**Flowdow fills a Word template with Excel or CSV data and creates one DOCX file per selected row.**

Generate contracts, certificates, or invoices on your own PC or office server. Download individual documents or the whole batch as a ZIP archive. Both the web interface and the Windows launcher support English and Russian.

[**Download for Windows**](https://github.com/alexeysav9-stack/Flowdow/releases/latest) · [Try five sample certificates](examples/README.md) · [Run from source](#source) · [Changes in 0.5.0](CHANGELOG.md)

</div>

![Five completed employment certificates with DOCX and ZIP download options](docs/screenshots/generation-batch.png)

## Install on Windows x64

1. Open the [latest release](https://github.com/alexeysav9-stack/Flowdow/releases/latest). Under **Assets**, download and run **`Flowdow-Setup.exe`**. The per-user installation runs without administrator privileges. You don't need a separate Python or Docker installation.
2. Open **Flowdow** from the Start menu and choose a mode.
3. Click **Open Flowdow**. On first launch, use the `/setup/` wizard to name your organization and create an administrator account.

| Mode | Access and storage |
|---|---|
| **This PC Only** (`desktop`) | Access Flowdow through `127.0.0.1`. The SQLite database and files live in `%LOCALAPPDATA%\Flowdow` by default. |
| **Organization Server (LAN)** (`lan`) | Team members open the link shown in the launcher. By default, first-time setup from another PC requires the one-time token displayed there. Use SQLite on the server's local disk or an external PostgreSQL database. |

Installing the `FlowdowServer` Windows service and configuring the firewall require administrator privileges. The launcher can back up and restore SQLite and uploaded files together. For PostgreSQL, back up the database and the `media/` directory separately. See the [deployment and backup guide](DEPLOYMENT.en.md).

For a portable installation, unpack `Flowdow-<version>-win64-portable.zip` and run `Flowdow.bat`. The release includes `SHA256SUMS.txt` with checksums for both downloads.

## Generate your first five documents

The dashboard's quick start guide suggests the next step. The [sample walkthrough](examples/README.md) includes the files and a complete field mapping.

1. Go to **DOCX Templates** → **Upload Template**. Choose the [employment certificate](examples/sample_certificate_eng.docx). In the same form, create a document type named “Employment Certificate” and leave the status set to **Active**.
2. In **Tables**, import the employee list as [XLSX](examples/sample_employees_eng.xlsx) or [CSV](examples/sample_employees_eng.csv).
3. Go to **Field Rules** → **Link Fields**. Select the template and table. For example, link `{{ full_name }}` to “Full Name” and `{{ salary }}` to “Salary”. Leave `{{ current_date }}` unmapped to insert today's date automatically. Save the rules.
4. Click **Select Rows** → **Select the entire data set**. Open or download a trial DOCX, check that all five rows are ready, then click **Create 5 documents**. Download the ZIP from the batch page.

For the next batch, click **Create Documents** in the sidebar and choose your saved rules. Selected rows stay checked as you search and move between pages.

## Field formats and sample DOCX

In **Field Rules**, choose a **Format** for each field. Keep **As imported** for text that already includes a currency symbol. Codes are padded on the left to at least five digits. Dates can use `22.12.2026` or `2026-12-22`. Numbers appear as `1234,50` and amounts as `1 234,50`. The wizard identifies the row and field if a value cannot be formatted.

Select one row and choose **Open sample DOCX** or **Download sample DOCX**. In-browser viewing requires the built-in editor. When you select multiple rows, the wizard previews up to three in spreadsheet order. A sample does not create a batch or appear in history.

New XLSX imports recognize common Excel masks including `00000`, `dd.mm.yyyy` and `0.00`. For previously imported tables, select a field format or import the original workbook again.

## Create DOCX templates in Flowdow

Open **DOCX templates → Create template**, use the pencil next to a version, or start from a table. Write in the document, then drag a column or a system field into the text. Click to insert at the cursor, press Enter to insert the first search result, or use **Add** for custom fields. A table imported in a separate tab becomes available when you return.

Press **Ctrl+S** to name the template and save a new version. Choose **Keep as draft** to finish it later. Replacing an active template requires confirmation. When a table is selected, review the suggested mappings after saving an active template with variables.

This integration uses a pinned [community offline build](https://github.com/sweetwisdom/onlyoffice-web-local/tree/075da64d993c6dc5d4920902410a71bf9782d308) of the ONLYOFFICE document editor. DOCX conversion runs in the browser without a Document Server or internet access. Co-editing, macros and spelling are disabled. Some fonts have open substitutes, so review pagination before issuing documents.

When building from source, run these commands once with Git and access to GitHub, then restart Flowdow.

```sh
python scripts/install_onlyoffice.py
python manage.py collectstatic --noinput
```

For an offline server, copy the prepared `static/vendor/onlyoffice` directory from your build machine before collecting static files. The usual upload workflow is available without the editor assets. See [editor sources and licenses](scripts/onlyoffice/NOTICE.txt). For the optional browser tests, install Playwright. Set `FLOWDOW_TEST_CHROMIUM` to the Chromium executable path. For Firefox, run `playwright install firefox` and set `FLOWDOW_TEST_FIREFOX=1`. Run `pytest tests/test_templates/test_editor_browser.py tests/test_generation/test_trial_browser.py` to check the editor and trial DOCX (the trial test requires Chromium).

## Validation and retries

- Before generation, the wizard flags missing required values. If some rows are ready, you can exclude invalid rows or confirm a partial batch that lists errors in the report.
- When you confirm a batch, Flowdow records the template version, field rules, and selected rows. Generation runs in the background using the interface language selected at launch. Track progress in **Generation History**.
- From the batch page, you can select the same rows, failed rows only, or all remaining rows including unprocessed ones. Available actions depend on the outcome and your permissions. Review the restored selection and current rules before confirming a new batch. The original archive stays available.

## File requirements and access

| Resource | Details |
|---|---|
| Word template | Upload a `.docx` file up to 10 MB. Use variables in paragraphs and table cells. Flowdow tracks versions by document type and can carry field rules over to a new active version. |
| Spreadsheet | Upload a `.csv` or `.xlsx` file up to 20 MB with up to 50,000 data rows and 200 columns. The first nonempty row must contain unique, nonempty headers. Choose a worksheet for Excel. CSV supports UTF-8 with or without a BOM and Windows-1251. |
| Access | Administrators manage users and settings. Managers and administrators can view data across the organization and export the audit trail to CSV. Operators work with their own tables, rules, and batches. Viewers can browse the template catalog. |

<details>
<summary><strong>Interface screenshots</strong></summary>

![Dashboard with shortcuts to saved rules](docs/screenshots/dashboard.png)

![Template variables and version history](docs/screenshots/template-detail.png)

![Imported employee spreadsheet](docs/screenshots/data-source.png)

![Validated field rules](docs/screenshots/mapping-detail.png)

![DOCX editor with table fields](docs/screenshots/template-editor.png)

![Field value format settings](docs/screenshots/mapping-form.png)

![Selected rows and sample substitutions before generation](docs/screenshots/generation-wizard.png)

![Trial DOCX in the browser](docs/screenshots/trial-preview.png)

![Audit trail filters and export](docs/screenshots/audit-log.png)

</details>

<a id="source"></a>

## Run from source

```bash
git clone https://github.com/alexeysav9-stack/Flowdow.git
cd Flowdow
```

On Windows, open [`Flowdow-GUI.bat`](Flowdow-GUI.bat) to start the graphical launcher. The script creates `.venv` and installs dependencies. If Python 3.12+ is missing, it tries to install Python via `winget`. For command-line use, see [`start_windows.bat`](start_windows.bat) and [`stop_windows.bat`](stop_windows.bat).

For development, choose one of the following options. Run the commands in Bash or Zsh from the repository root. Use [`.env.example`](.env.example) for a new environment. If you already have a `.env` file, check its database settings first.

### Docker Compose and PostgreSQL

For the DOCX editor, first run `python scripts/install_onlyoffice.py` on a build machine with GitHub access. The editor assets will be available to the container.

```bash
test -f .env || cp .env.example .env
docker compose up -d --build
```

The `web` service applies migrations on startup. Once the [health check](http://localhost:8000/health/) returns `"status": "healthy"`, create an administrator for the new database.

```bash
docker compose exec web python manage.py createsuperuser
```

### Python 3.12+ and SQLite

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
test -f .env || cp .env.example .env
export DB_ENGINE=django.db.backends.sqlite3
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

The `export` command applies to the current shell. To keep using SQLite in future sessions, set `DB_ENGINE=django.db.backends.sqlite3` in your local `.env`. For Docker Compose, keep the PostgreSQL settings in `.env`.

### Sign in and deploy

For either option, open [localhost:8000](http://localhost:8000/) and sign in with the account you created. Only the `desktop` and `lan` profiles enable the `/setup/` wizard by default.

For production, follow the [deployment guide](DEPLOYMENT.en.md) and use [`docker-compose.prod.yml`](docker-compose.prod.yml) and [`.env.production.example`](.env.production.example).

### Checks

Run these commands in the activated virtual environment. Tests that require PostgreSQL are skipped on SQLite. If you use an HTTP proxy, include `localhost`, `127.0.0.1`, and the test machine's LAN address in `NO_PROXY` so integration tests can reach their local servers.

```bash
export DB_ENGINE=django.db.backends.sqlite3
python manage.py check
pytest
ruff check .
ruff format --check .
```

Django modules live in [`apps/`](apps/), settings and runtime profiles in [`config/`](config/), and the web interface in [`templates/`](templates/) and [`static/`](static/). See [`launcher/`](launcher/) for the Windows runtime and [`packaging/`](packaging/) for the installer build.

The standalone Russian and English [landing page](landing/index.html) includes an interactive demo. Open the file locally or serve the contents of `landing/` on a static host. It runs independently of Django.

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
| **Sample files and walkthrough** | [examples/README.md](examples/README.md) | [examples/README.ru.md](examples/README.ru.md) |
| **Architectural Decisions & Rules** | [DECISIONS.md](DECISIONS.md) · [PRD.md](PRD.md) · [AGENTS.md](AGENTS.md) | — |

---

## 📄 License

This project is licensed under the **Apache 2.0 License** — see [LICENSE](LICENSE) for details.
