# Руководство по развёртыванию Flowdow (Production и Air-Gapped)

Документ описывает развёртывание одного экземпляра **Flowdow** на сервере организации (включая закрытый контур без доступа к интернету), хранение файлов, а также резервное копирование и восстановление данных.

---

## 1. Требования к серверу

На целевом сервере не требуется устанавливать Python, PostgreSQL или Node.js вручную. Достаточно:
- Linux-сервер с установленным **Docker Engine** и плагином **Docker Compose v2** (`docker compose version`);
- минимум 2 vCPU, 2 ГБ RAM и дисковое пространство для шаблонов, таблиц и генерируемых архивов;
- при публикации по HTTPS — корпоративный reverse proxy (Nginx, Caddy, Apache, HAProxy) с TLS-сертификатом перед портом приложения.

---

## 2. Подготовка конфигурации Production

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

## 3. Сборка и запуск Production-стека

### Сценарий A: Сервер с доступом к registry/PyPI на этапе сборки

```bash
# Сборка production-образа и запуск PostgreSQL + Gunicorn
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build

# Создание первого администратора (роль ADMIN)
docker compose -f docker-compose.prod.yml --env-file .env.production exec web \
  python manage.py createsuperuser

# Проверка статуса и healthcheck контейнеров
docker compose -f docker-compose.prod.yml --env-file .env.production ps
```

### Сценарий B: Полностью изолированный сервер без интернета (Air-Gapped)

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

## 4. Архитектура контейнеров, сеть и хранение данных

- **`Dockerfile.prod`:** multi-stage сборка (`builder` + минимальный `runtime` с `libpq5`), отдельный системный пользователь `flowdow` (`UID/GID 10001`), без `tests/`, `examples/`, `dev`-инструментов (`pytest`, `ruff`) и без `.env` внутри образа. Статические файлы предварительно собраны и сжаты через `WhiteNoise` в `/app/staticfiles`.
- **Разделение сред:** development-конфигурация (`Dockerfile`, `docker-compose.yml`, `.env.example`, `runserver` с hot-reload) не затронута.
- **Изоляция сети:** сервис `db` (PostgreSQL 16) подключён только к внутренней сети `internal` (`internal: true`) и не публикует порт `5432` на хост.
- **Хранение данных (named volumes):**
  - `flowdow_postgres_data` -> `/var/lib/postgresql/data` (база данных PostgreSQL);
  - `flowdow_media_data` -> `/app/media` (загруженные DOCX-шаблоны, исходные CSV/XLSX-таблицы, сгенерированные DOCX и ZIP-архивы).
  - Каталог `/media/` не публикуется напрямую через URL — скачивание возможно только через авторизованные views Django.
- **Сохранность при перезапуске:** оба тома сохраняются при `docker compose ... restart`, `stop` и `down` (удаляются только при явном флаге `down -v`).

---

## 5. Проверка работоспособности после запуска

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

## 6. Резервное копирование и восстановление (Backup & Restore)

### Создание резервной копии (PostgreSQL + медиа-хранилище)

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

> Примечание: фактическое имя Docker volume зависит от имени каталога проекта (проверьте через `docker volume ls`). Если каталог называется `flowdow`, имя тома будет `flowdow_flowdow_media_data`; подставьте точное имя тома из `docker volume ls`. Образ `alpine:3.20` (или `postgres:16-alpine` / `busybox`, уже загруженный для offline-среды) можно заменить на `postgres:16-alpine`, чтобы не переносить лишний образ в air-gapped контур.

Вариант без дополнительного образа (через `postgres:16-alpine` и `tar` внутри `web`):

```bash
# Архив медиа-хранилища напрямую из контейнера web
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T web \
  tar -czf - -C /app/media . > "backups/flowdow_media_${BACKUP_TS}.tar.gz"
```

### Восстановление из резервной копии

```bash
# Задайте имена файлов нужного бэкапа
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

# 4. Очистите текущие файлы в /app/media и распакуйте архив (сохраняя владельца flowdow:10001)
docker compose -f docker-compose.prod.yml --env-file .env.production run --rm --no-deps \
  -T --entrypoint sh web -c 'find /app/media -mindepth 1 -delete && tar --no-same-owner -xzf - -C /app/media' \
  < "${MEDIA_ARCHIVE}"

# 5. Запустите веб-сервис (entrypoint автоматически применит актуальные миграции)
docker compose -f docker-compose.prod.yml --env-file .env.production up -d web
```
