**🌐 Language:** **🇬🇧 English** · [🇷🇺 Русский](DEPLOYMENT.md) | [⬅️ README](README.md)

# Flowdow Deployment Guide (Windows Desktop/LAN, Docker Production & Air-Gapped Linux)

This guide covers deploying a single-tenant **Flowdow** instance on Windows (via the offline `Flowdow-Setup.exe` installer or portable bundle) as well as Linux Docker servers (including completely air-gapped networks), persistent storage, and backup/restore procedures.

---

## Upgrading to 0.5.0

Back up the database and media files. Stop Flowdow and install the new version. Windows applies `mapping.0004_variable_format` on startup. For a manual source deployment, run `python manage.py migrate` and `python manage.py collectstatic --noinput` in the application environment before restarting. Prepare ONLYOFFICE assets before collecting static files to enable the in-browser viewer.

New XLSX imports recognize common Excel masks including `00000`, `dd.mm.yyyy` and `0.00`. For previously imported tables, select a field format or import the original workbook again.

## Part I. Windows Deployment (`Flowdow-Setup.exe`)

### 1. Release Artifacts
Download the latest release from **[GitHub Releases](https://github.com/alexeysav9-stack/Flowdow/releases/latest)**:
- **`Flowdow-Setup.exe` (Recommended):** standalone Inno Setup 6 installer (`PrivilegesRequired=lowest`, non-admin per-user install into `%LOCALAPPDATA%\Programs\Flowdow` with **Flowdow** shortcuts in the Start Menu and on the Desktop).
- **`Flowdow-<version>-win64-portable.zip`:** extract anywhere and double-click `Flowdow.bat` (bundles Python 3.12 Embeddable + Tcl/Tk + `pywin32` + pre-collected static assets).

### 2. "This PC Only" Mode (`desktop`)
- Zero administrator rights, zero Docker, zero external Python required.
- Embedded **Waitress** + **WhiteNoise** server binds strictly to `127.0.0.1:<port>` (defaults to `8000` with automatic fallback across `8001–8030`).
- Data stays cleanly isolated in `%LOCALAPPDATA%\Flowdow`:
  - `flowdow.sqlite3` (SQLite in `WAL` mode, `PRAGMA synchronous=NORMAL`, `busy_timeout=15000`, `IMMEDIATE` transactions);
  - `media/` (uploaded templates, spreadsheets, generated DOCX & ZIP packages);
  - `.secret_key`, `launcher_prefs.json`, `logs/flowdow.log`, `logs/server.log`, `backups/`.

### 3. "Organization Server (LAN)" Mode (`lan`)
- Binds `0.0.0.0:<port>` and displays the top-ranked `http://<LAN-IP>:<port>` team URL (deprioritizing Docker/WSL/VPN virtual adapters).
- Remote `/setup/` initialization requires a one-time `.setup_token` (returns `403` without token; local `127.0.0.1` setup completes directly). Once initialized, `/setup/` permanently returns `404`.
- **24/7 Background Service & Firewall:** clicking **Configure Auto-Start & Network** triggers a single UAC prompt to install the **`FlowdowServer`** Windows Service (`Automatic` startup, failure restart recovery, `NSSM` or `pywin32` `pythonservice.exe` backend) and creates an inbound Windows Firewall rule strictly scoped to **`Private, Domain`** profiles (`Public` is never opened).
- **Optional External PostgreSQL:** open **Service & DB...** in the GUI launcher to switch from SQLite to an external PostgreSQL server (`psycopg` 3), test connectivity, and save connection details in `<FLOWDOW_DATA_DIR>\.env`.

### 4. Upgrades & Backups on Windows
- **Safe Upgrades:** run a newer `Flowdow-Setup.exe` over an existing installation. `launcher.packaging_hooks stop-before-update` cleanly stops active Waitress/service processes, replaces `app\` and `python\` while keeping `%LOCALAPPDATA%\Flowdow` and `%PROGRAMDATA%\Flowdow` untouched, and `post-update` restarts an `Automatic` service.
- **Backups:** click **Create Backup** in the launcher/tray for a consistent `sqlite3.Connection.backup()` + `media/` ZIP archive with SHA-256 verification, and **Restore Backup...** for integrity-checked rollback-safe restoration. (For external PostgreSQL deployments, use `pg_dump` / `pg_restore`.)

---

## Part II. Linux Docker Production & Air-Gapped Server Deployment

### 1. Server Prerequisites
No manual Python, PostgreSQL, or Node.js setup is required on the target server:
- Linux host with **Docker Engine** and **Docker Compose v2** (`docker compose version`);
- Minimum 2 vCPU, 2 GB RAM, and disk space for templates, spreadsheets, and generated archives;
- An HTTPS reverse proxy (Nginx, Caddy, Apache, HAProxy) with TLS certificates in front of Flowdow for production external/corporate access.

---

### 2. Production Configuration

1. Copy the production environment template (kept separate from dev `.env`):
   ```bash
   cp .env.production.example .env.production
   chmod 600 .env.production
   ```

2. Generate a cryptographically strong `SECRET_KEY` (50+ characters) and strong `DB_PASSWORD`:
   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
   # Or using openssl:
   openssl rand -base64 48 | tr -d '\n='
   ```

3. Populate required settings in `.env.production`:
   - `DEBUG=False`
   - `SECRET_KEY=<generated key >= 50 chars>`
   - `ALLOWED_HOSTS=<internal hostname or server IP>` (`*` and `0.0.0.0` are rejected)
   - `CSRF_TRUSTED_ORIGINS=https://<your-domain>`
   - `DB_PASSWORD=<unique PostgreSQL password>`
   - Cookie & TLS flags:
     - Behind HTTPS reverse proxy, keep secure defaults:
       `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`, `SECURE_SSL_REDIRECT=True`, `SECURE_HSTS_SECONDS=31536000`, `USE_X_FORWARDED_PROTO=True`.
     - For strict HTTP-only access inside a trusted isolated LAN without TLS:
       set `SESSION_COOKIE_SECURE=False`, `CSRF_COOKIE_SECURE=False`, `SECURE_SSL_REDIRECT=False`, `SECURE_HSTS_SECONDS=0`, `USE_X_FORWARDED_PROTO=False` and use `http://...` origins in `CSRF_TRUSTED_ORIGINS`.
   - Bind address defaults to `127.0.0.1:8000` (`APP_BIND_ADDRESS=127.0.0.1`). Set `APP_BIND_ADDRESS=0.0.0.0` only when publishing directly on a trusted LAN without a local proxy.

> With `DEBUG=False`, startup automatically refuses (`ImproperlyConfigured`) weak/known `SECRET_KEY` values, wildcard `ALLOWED_HOSTS`, or default PostgreSQL passwords.

---

### 3. Build & Launch Production Stack

> **Embedded ONLYOFFICE editor:** `static/vendor/onlyoffice/` is excluded from Git. To enable the editor inside the Docker image, run `python scripts/install_onlyoffice.py` **before** `docker compose build`. When configuring a reverse proxy (nginx/Caddy/Traefik), do **not** apply global `X-Frame-Options: DENY` or `Content-Security-Policy: frame-ancestors 'none'` headers to `/static/vendor/onlyoffice/` (they block the editor iframe), and serve `.wasm` files with MIME type `application/wasm`.

After updating source, apply migrations (including `mapping.0004_variable_format`) and refresh static assets. Verify template creation, versioned saves and trial DOCX preview with internet access disabled. Without ONLYOFFICE assets, template upload and trial DOCX download remain available.

#### Scenario A: Server with Registry/PyPI Build Access

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python manage.py createsuperuser
docker compose -f docker-compose.prod.yml --env-file .env.production ps
```

#### Scenario B: Air-Gapped / Offline Server

All frontend dependencies (`Bootstrap 5.3.3`, `Bootstrap Icons 1.11.3`, fonts, CSS, JS) live locally in `static/vendor/` and are pre-collected into the container image — zero external CDN requests happen at runtime.

**Step 1. On an online build machine matching target architecture (`linux/amd64`):**
```bash
docker compose -f docker-compose.prod.yml --env-file .env.production.example build
docker pull postgres:16-alpine
docker save -o flowdow-prod-image.tar flowdow:prod postgres:16-alpine
```

**Step 2. Transfer to the isolated server:**
`flowdow-prod-image.tar`, `docker-compose.prod.yml`, `.env.production.example`

**Step 3. On the isolated server:**
```bash
docker load -i flowdow-prod-image.tar
cp .env.production.example .env.production
chmod 600 .env.production
# Edit SECRET_KEY, DB_PASSWORD, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS

docker compose -f docker-compose.prod.yml --env-file .env.production up -d --no-build
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python manage.py createsuperuser
```

---

### 4. Container Hardening, Network & Persistent Volumes

- **`Dockerfile.prod`:** multi-stage build (`builder` + slim `runtime` with `libpq5`), dedicated non-root `flowdow` user (`UID/GID 10001`), excluding `tests/`, `examples/`, `dev` tools, and `.env` files. Pre-collected static assets served via `WhiteNoise`.
- **Network Isolation:** `db` (PostgreSQL 16) attaches strictly to `internal` (`internal: true`) and never exposes port `5432` to the host.
- **Persistent Named Volumes:**
  - `flowdow_postgres_data` → `/var/lib/postgresql/data`
  - `flowdow_media_data` → `/app/media` (accessible exclusively through authenticated Django views; `/media/` is never exposed raw).

---

### 5. Post-Startup Health Verification

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ps
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python /app/docker/healthcheck.py
docker compose -f docker-compose.prod.yml --env-file .env.production exec web id
docker compose -f docker-compose.prod.yml --env-file .env.production logs -f web
```

---

### 6. Backup & Restore (Docker PostgreSQL + Media)

#### Create Backup
```bash
mkdir -p backups
BACKUP_TS=$(date +%Y%m%d_%H%M%S)

# 1. PostgreSQL custom compressed dump
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "backups/flowdow_db_${BACKUP_TS}.dump"

# 2. Media archive directly from web container (requires no extra helper image)
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T web \
  tar -czf - -C /app/media . > "backups/flowdow_media_${BACKUP_TS}.tar.gz"
```

#### Restore Backup
```bash
DUMP_FILE="backups/flowdow_db_YYYYMMDD_HHMMSS.dump"
MEDIA_ARCHIVE="backups/flowdow_media_YYYYMMDD_HHMMSS.tar.gz"

docker compose -f docker-compose.prod.yml --env-file .env.production stop web
docker compose -f docker-compose.prod.yml --env-file .env.production up -d db

docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges' \
  < "${DUMP_FILE}"

docker compose -f docker-compose.prod.yml --env-file .env.production run --rm --no-deps \
  -T --entrypoint sh web -c 'find /app/media -mindepth 1 -delete && tar --no-same-owner -xzf - -C /app/media' \
  < "${MEDIA_ARCHIVE}"

docker compose -f docker-compose.prod.yml --env-file .env.production up -d web
```

