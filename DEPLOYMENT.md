**🌐 Язык:** [🇬🇧 English](DEPLOYMENT.en.md) · **🇷🇺 Русский** | [⬅️ README](README.ru.md)

# Руководство по развёртыванию Flowdow (Windows Desktop/LAN, Docker Production и Air-Gapped)

Документ описывает развёртывание одного экземпляра **Flowdow** как на Windows (через автономный установщик `Flowdow-Setup.exe`), так и на Linux-сервере в Docker (включая закрытый контур без доступа к интернету), хранение файлов, а также резервное копирование и восстановление данных.

---

## Обновление до 0.5.0

Сделайте резервную копию базы и файлов. Остановите Flowdow и установите новую версию. В Windows миграция `mapping.0004_variable_format` применяется при запуске. При ручном развёртывании из исходников выполните `python manage.py migrate` и `python manage.py collectstatic --noinput` в окружении приложения перед перезапуском. Для просмотра в браузере подготовьте ресурсы ONLYOFFICE до сборки статики.

Новый импорт XLSX учитывает распространённые маски Excel, включая `00000`, `dd.mm.yyyy` и `0.00`. Для ранее загруженных таблиц выберите формат поля или повторно импортируйте исходный XLSX.

## Часть I. Развёртывание на Windows (`Flowdow-Setup.exe`)

### 1. Варианты поставки
Скачайте релиз со страницы **[GitHub Releases](https://github.com/alexeysav9-stack/Flowdow/releases/latest)**:
- **`Flowdow-Setup.exe` (рекомендуется)** — автономный установщик Inno Setup 6 (`PrivilegesRequired=lowest`, установка без прав администратора в `%LOCALAPPDATA%\Programs\Flowdow`, ярлыки **Flowdow** в меню «Пуск» и на Рабочем столе).
- **`Flowdow-<версия>-win64-portable.zip`** — портативный архив со встроенным Python 3.12 Embeddable; запуск двойным кликом по `Flowdow.bat`.

### 2. Режим «Только на этом ПК» (`desktop`)
- Не требует прав администратора, Docker или отдельно установленного Python.
- Встроенный WSGI-сервер **Waitress** + **WhiteNoise** слушает строго `127.0.0.1:<порт>` (`8000` по умолчанию с автопоиском `8001–8030`).
- Все пользовательские данные хранятся изолированно в `%LOCALAPPDATA%\Flowdow`:
  - `flowdow.sqlite3` (SQLite в режиме `WAL`, `PRAGMA synchronous=NORMAL`, `busy_timeout=15000`, `IMMEDIATE`-транзакции);
  - `media/` (шаблоны, CSV/XLSX, сгенерированные DOCX/ZIP);
  - `.secret_key`, `launcher_prefs.json`, `logs/flowdow.log`, `logs/server.log`, `backups/`.

### 3. Режим «Сервер организации по сети» (`lan`)
- Слушает `0.0.0.0:<порт>` и отображает приоритетную LAN-ссылку вида `http://<LAN-IP>:<порт>` (виртуальные адаптеры Docker/WSL/VPN понижаются в приоритете).
- Первый вход с удалённого ПК в ЛВС на `/setup/` защищён одноразовым токеном `.setup_token` (403 без токена; локальный доступ с `127.0.0.1` проходит напрямую). После создания первого администратора `/setup/` закрывается (`404`).
- **Автозапуск 24/7 (Служба Windows + Брандмауэр):** кнопка **«Настроить автозапуск и сеть»** за один запрос UAC регистрирует службу **`FlowdowServer`** (`Automatic`, политика перезапуска при сбоях, бэкенд `NSSM` или `pywin32` через `pythonservice.exe`) и открывает входящий TCP-порт в брандмауэре Windows строго для профилей **`Private, Domain`** (профиль `Public` не разрешается).
- **Внешний PostgreSQL (опционально):** в окне **«Служба и БД...»** можно переключиться со встроенной SQLite на внешний сервер PostgreSQL (`psycopg` 3), проверить подключение и сохранить настройки в `<FLOWDOW_DATA_DIR>\.env`.

### 4. Обновление и резервные копии на Windows
- **Обновление:** запустите новый `Flowdow-Setup.exe` поверх установленной версии — хук `launcher.packaging_hooks stop-before-update` остановит процессы/службу, обновит `app\` и `python\`, не затрагивая `%LOCALAPPDATA%\Flowdow` и `%PROGRAMDATA%\Flowdow`, а `post-update` перезапустит службу при автозапуске.
- **Бэкап SQLite:** в окне лаунчера или в трее нажмите **«Создать бэкап»** (консистентная копия через `sqlite3.Connection.backup()` + файлы `media/` в ZIP с SHA-256 манифестом) и **«Восстановить бэкап...»** (проверка SHA-256 и ZIP-Slip + автоматический откат при сбое миграций). Для внешнего PostgreSQL используйте `pg_dump` / `pg_restore`.

---

## Часть II. Серверное развёртывание в Docker (Production и Air-Gapped Linux)

### 1. Требования к серверу

На целевом сервере не требуется устанавливать Python, PostgreSQL или Node.js вручную. Достаточно:
- Linux-сервер с установленным **Docker Engine** и плагином **Docker Compose v2** (`docker compose version`);
- минимум 2 vCPU, 2 ГБ RAM и дисковое пространство для шаблонов, таблиц и генерируемых архивов;
- при публикации по HTTPS — корпоративный reverse proxy (Nginx, Caddy, Apache, HAProxy) с TLS-сертификатом перед портом приложения.

---

### 2. Подготовка конфигурации Production

1. Скопируйте шаблон production-переменных (отдельный от `.env` для разработки):
   ```bash
   cp .env.production.example .env.production
   chmod 600 .env.production
   ```

2. Сгенерируйте криптостойкий `SECRET_KEY` (минимум 50 символов) и задайте надёжный `DB_PASSWORD`:
   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(48))'
   ```
   Если Python не установлен на целевом сервере, используйте `openssl`:
   ```bash
   openssl rand -base64 48 | tr -d '\n='
   ```

3. Заполните ключевые параметры в `.env.production`:
   - `DEBUG=False`
   - `SECRET_KEY=<сгенерированный ключ >= 50 символов>`
   - `ALLOWED_HOSTS=<внутреннее доменное имя или IP сервера>` (запрещены `*` и `0.0.0.0`)
   - `CSRF_TRUSTED_ORIGINS=https://<ваш-домен>`
   - `DB_PASSWORD=<уникальный пароль PostgreSQL>`
   - Параметры TLS/cookie:
     - За HTTPS reverse proxy оставьте значения по умолчанию:
       `SESSION_COOKIE_SECURE=True`, `CSRF_COOKIE_SECURE=True`, `SECURE_SSL_REDIRECT=True`, `SECURE_HSTS_SECONDS=31536000`, `USE_X_FORWARDED_PROTO=True`.
     - Если развёртывание работает строго по HTTP внутри изолированной доверенной ЛВС без TLS:
       установите `SESSION_COOKIE_SECURE=False`, `CSRF_COOKIE_SECURE=False`, `SECURE_SSL_REDIRECT=False`, `SECURE_HSTS_SECONDS=0`, `USE_X_FORWARDED_PROTO=False` и укажите `http://...` в `CSRF_TRUSTED_ORIGINS`.
   - Порт публикации: по умолчанию приложение слушает `127.0.0.1:8000` (`APP_BIND_ADDRESS=127.0.0.1`). Для прямого доступа из локальной сети без локального прокси задайте `APP_BIND_ADDRESS=0.0.0.0`.

> При запуске `DEBUG=False` приложение автоматически отклонит запуск (`ImproperlyConfigured`) при слабом/известном `SECRET_KEY`, пустом/`*`/`0.0.0.0` в `ALLOWED_HOSTS` или стандартном пароле PostgreSQL.

---

### 3. Сборка и запуск Production-стека

> **Встроенный редактор ONLYOFFICE:** каталог `static/vendor/onlyoffice/` не хранится в Git. Чтобы включить редактор в Docker-образе, выполните `python scripts/install_onlyoffice.py` **до** `docker compose build`. При настройке reverse proxy (nginx/Caddy/Traefik) **не задавайте** глобально `X-Frame-Options: DENY` или `Content-Security-Policy: frame-ancestors 'none'` на `/static/vendor/onlyoffice/` (это заблокирует iframe редактора) и отдавайте `.wasm` с MIME-типом `application/wasm`.

После обновления исходников примените миграции (в том числе `mapping.0004_variable_format`) и обновите статику. Проверьте создание шаблона, сохранение версии и открытие пробного DOCX без интернета. Без ресурсов ONLYOFFICE доступны загрузка шаблона и скачивание пробного DOCX.

#### Сценарий A: Сервер с доступом к registry/PyPI на этапе сборки

```bash
# Сборка production-образа и запуск PostgreSQL + Gunicorn
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build

# Создание первого администратора (роль ADMIN)
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python manage.py createsuperuser

# Проверка статуса и healthcheck контейнеров
docker compose -f docker-compose.prod.yml --env-file .env.production ps
```

#### Сценарий B: Полностью изолированный сервер без интернета (Air-Gapped)

Все фронтенд-ресурсы (`Bootstrap 5.3.3`, `Bootstrap Icons 1.11.3`, шрифты и стили) уже размещены локально в `static/vendor/` и собираются в контейнер статических файлов на этапе сборки образа — обращений во внешнюю сеть интерфейс не совершает.

**Шаг 1. На сборочной машине с доступом в сеть (одной архитектуры с сервером, например `linux/amd64`):**

```bash
# 1. Собрать production-образ Flowdow и загрузить образ PostgreSQL
docker compose -f docker-compose.prod.yml --env-file .env.production.example build
docker pull postgres:16-alpine

# 2. Выгрузить образы в tar-архивы для переноса
docker save -o flowdow-prod-image.tar flowdow:prod postgres:16-alpine
```

**Шаг 2. Перенести на изолированный сервер:**
- `flowdow-prod-image.tar`
- `docker-compose.prod.yml`
- `.env.production.example` (настроить на сервере как `.env.production`)

**Шаг 3. На изолированном сервере:**

```bash
# 1. Импортировать Docker-образы
docker load -i flowdow-prod-image.tar

# 2. Настроить .env.production
cp .env.production.example .env.production
chmod 600 .env.production
# Заполнить SECRET_KEY, DB_PASSWORD, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS

# 3. Запустить стек без обращения в сеть (--no-build)
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --no-build

# 4. Создать администратора (при первом развёртывании)
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python manage.py createsuperuser
```

---

### 4. Архитектура контейнеров, сеть и хранение данных

- **`Dockerfile.prod`:** multi-stage сборка (`builder` + минимальный `runtime` с `libpq5`), отдельный системный пользователь `flowdow` (`UID/GID 10001`), без `tests/`, `examples/`, `dev`-инструментов (`pytest`, `ruff`) и без `.env` внутри образа. Статические файлы предварительно собраны и сжаты через `WhiteNoise` в `/app/staticfiles`.
- **Разделение сред:** development-конфигурация (`Dockerfile`, `docker-compose.yml`, `.env.example`, `runserver` с hot-reload) не затронута.
- **Изоляция сети:** сервис `db` (PostgreSQL 16) подключён только к внутренней сети `internal` (`internal: true`) и не публикует порт `5432` на хост.
- **Хранение данных (named volumes):**
  - `flowdow_postgres_data` -> `/var/lib/postgresql/data` (база данных PostgreSQL);
  - `flowdow_media_data` -> `/app/media` (загруженные DOCX-шаблоны, исходные CSV/XLSX-таблицы, сгенерированные DOCX и ZIP-архивы).
  - Каталог `/media/` не публикуется напрямую через URL — скачивание возможно только через авторизованные views Django.
- **Сохранность при перезапуске:** оба тома сохраняются при `docker compose ... restart`, `stop` и `down` (удаляются только при явном флаге `down -v`).

---

### 5. Проверка работоспособности после запуска

```bash
# Состояние сервисов (должен быть статус healthy)
docker compose -f docker-compose.prod.yml --env-file .env.production ps

# Проверка healthcheck внутри сети приложения
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python /app/docker/healthcheck.py

# Проверка пользователя процесса (должен вернуть flowdow, uid=10001)
docker compose -f docker-compose.prod.yml --env-file .env.production exec web id

# Просмотр логов Gunicorn / Django
docker compose -f docker-compose.prod.yml --env-file .env.production logs -f web
```

---

### 6. Резервное копирование и восстановление (Backup & Restore)

#### Создание резервной копии (PostgreSQL + медиа-хранилище)

```bash
mkdir -p backups
BACKUP_TS=$(date +%Y%m%d_%H%M%S)

# 1. Логический дамп PostgreSQL в бинарном сжатом формате custom
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "backups/flowdow_db_${BACKUP_TS}.dump"

# 2. Архив файлового хранилища (шаблоны, CSV/XLSX, сгенерированные DOCX и ZIP)
docker run --rm \
  -v flowdow_flowdow_media_data:/source:ro \
  -v "$(pwd)/backups:/backup" \
  alpine:3.20 \
  tar -czf "/backup/flowdow_media_${BACKUP_TS}.tar.gz" -C /source .
```

> Примечание: фактическое имя Docker volume зависит от имени каталога проекта (проверьте через `docker volume ls`). Если каталог называется `flowdow`, имя тома будет `flowdow_flowdow_media_data`. В полностью изолированном окружении можно выгрузить архив напрямую через `web` без дополнительного образа:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T web \
  tar -czf - -C /app/media . > "backups/flowdow_media_${BACKUP_TS}.tar.gz"
```

#### Восстановление из резервной копии

```bash
DUMP_FILE="backups/flowdow_db_YYYYMMDD_HHMMSS.dump"
MEDIA_ARCHIVE="backups/flowdow_media_YYYYMMDD_HHMMSS.tar.gz"

# 1. Остановите веб-сервис на время консистентного восстановления
docker compose -f docker-compose.prod.yml --env-file .env.production stop web

# 2. Убедитесь, что PostgreSQL запущен и готов
docker compose -f docker-compose.prod.yml --env-file .env.production up -d db

# 3. Восстановите базу данных
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T db \
  sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --no-privileges' \
  < "${DUMP_FILE}"

# 4. Очистите /app/media и распакуйте архив (сохраняя владельца flowdow:10001)
docker compose -f docker-compose.prod.yml --env-file .env.production run --rm --no-deps \
  -T --entrypoint sh web -c 'find /app/media -mindepth 1 -delete && tar --no-same-owner -xzf - -C /app/media' \
  < "${MEDIA_ARCHIVE}"

# 5. Запустите веб-сервис (entrypoint автоматически применит актуальные миграции)
docker compose -f docker-compose.prod.yml --env-file .env.production up -d web
```
