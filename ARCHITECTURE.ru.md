**🌐 Язык:** [🇬🇧 English](ARCHITECTURE.md) · **🇷🇺 Русский** | [⬅️ README](README.ru.md)

# Архитектура системы Flowdow

**Архитектурный паттерн:** Модульный монолит (Modular Monolith)  
**Тип приложения:** Self-Hosted веб-платформа и автономная Windows-сборка (Desktop / LAN)  
**Язык и среда выполнения:** Python 3.12+ / CPython  
**Фреймворк:** Django 5.1  
**Базы данных:** PostgreSQL 16+ (`psycopg` 3) и локальный SQLite (`WAL` + `IMMEDIATE`)  
**Веб-сервер / Статика:** Waitress + WhiteNoise (Windows Desktop/LAN) · Gunicorn + WhiteNoise (Docker Production)  
**Фронтенд:** Django Templates, локальные Bootstrap 5.3 и Bootstrap Icons, чистый Vanilla JS

---

## 1. Архитектурные принципы

1. **Модульный монолит:** Бизнес-домены разделены на независимые приложения в `apps/`. Каждый модуль инкапсулирует свои `models.py`, `services.py`, `forms.py`, `views.py` и `urls.py`. Прямые кросс-модульные мутации моделей запрещены.
2. **Строгий слой сервисов (`services.py`):** Контроллеры (`views.py`) отвечают только за HTTP-запросы, валидацию форм и редиректы; вся бизнес-логика, парсинг файлов, AST-анализ и генерация архивов изолированы в сервисном слое.
3. **Изоляция профилей запуска (`config/runtime/`):** Чёткое разделение режимов `prod` (PostgreSQL, строгие проверки секретов и HTTPS), `desktop` (`127.0.0.1` Waitress, локальный SQLite WAL и медиа в `%LOCALAPPDATA%\Flowdow`) и `lan` (`0.0.0.0` Waitress, токен-защита `/setup/`, служба Windows и брандмауэр, опциональный PostgreSQL).
4. **Однотенантная модель:** Один инстанс обслуживает одну организацию (`apps.organizations`), обеспечивая физическую изоляцию данных, шаблонов и секретов.
5. **Готовность к закрытому контуру (Air-Gapped, KISS):** Без Node.js/сборщиков фронтенда и без внешних CDN — все стили, шрифты, иконки и переводы (`RU`/`EN`) встроены локально.

---

## 2. Диаграмма архитектуры

```text
+-----------------------------------------------------------------------------------+
|                                ТОЧКИ ВХОДА                                        |
|   Браузер (локально / ЛВС)  |  Windows GUI (Tkinter / системный трей / WebView2)  |
+-----------------------------+-----------------------------------------------------+
                              | HTTP / Loopback                 | Управление runtime
                              v                                 v
+--------------------------------------+     +--------------------------------------+
|       ВЕБ-СЕРВЕР И СТАТИКА           |     |       ЛАУНЧЕР И АДМИНИСТРИРОВАНИЕ    |
|  Waitress / Gunicorn + WhiteNoise    |<----|  launcher/ (runtime, бэкапы, nssm,   |
|  (раздача staticfiles без интернета) |     |  pywin32, firewall, UAC admin_ops)   |
+------------------+-------------------+     +--------------------------------------+
                   |
                   v
+-----------------------------------------------------------------------------------+
|                  СЛОЙ ПРЕДСТАВЛЕНИЯ (Django Views, Forms & Templates)             |
|   FirstRunSetupMiddleware (/setup/ + .setup_token) | LocaleMiddleware (RU / EN)   |
+------------------+----------------------------------------------------------------+
                   |
                   v
+-----------------------------------------------------------------------------------+
|                 ПРИКЛАДНОЙ СЛОЙ СЕРВИСОВ (apps/*/services.py)                     |
|  core · accounts · organizations · documents · templates_manager                  |
|  data_sources · mapping · generation · audit                                      |
+------------------+----------------------------------------------------------------+
                   |
                   v
+-----------------------------------------------------------------------------------+
|                             ИНФРАСТРУКТУРНЫЙ СЛОЙ                                 |
|   PostgreSQL 16 (psycopg 3) / SQLite WAL  |  Медиа-хранилище  |  docxtpl/openpyxl |
+-----------------------------------------------------------------------------------+
```

---

## 3. Структура каталогов и модулей

```text
Flowdow/
├── config/
│   ├── settings.py             # Настройки Django с поддержкой runtime-профилей
│   ├── urls.py / wsgi.py / asgi.py
│   └── runtime/
│       ├── env.py              # Профили, FLOWDOW_DATA_DIR, автогенерация .secret_key, логи
│       ├── network.py          # Поиск LAN IP и контроль ALLOWED_HOSTS / CSRF_TRUSTED_ORIGINS
│       └── storage.py          # Защита от размещения SQLite на сетевых дисках (SMB/UNC/NFS)
├── apps/
│   ├── core/                   # TimeStampedModel, RBAC, мастер /setup/, run_waitress, /health/
│   ├── accounts/               # Кастомный User, аутентификация, UI управления ролями и паролями
│   ├── organizations/          # Профиль организации и виджет системного состояния
│   ├── documents/              # Справочник типов документов (DocumentType)
│   ├── templates_manager/      # Валидация DOCX, версионирование, AST-извлечение переменных
│   ├── data_sources/           # Парсеры CSV (кодировка/разделитель) и потокового XLSX
│   ├── mapping/                # Схемы MappingConfig / MappingRule, системные переменные, проверка
│   ├── generation/             # Одиночная и пакетная генерация DOCX с изоляцией ошибок и ZIP
│   └── audit/                  # Журнал аудита (AuditLog), фильтрация и экспорт в CSV
├── launcher/
│   ├── runtime.py / process.py # Запуск Waitress, миграции, preflight-проверка блокировок SQLite
│   ├── network.py / db_config.py / diagnostics.py
│   ├── backup.py / backup_security.py  # Консистентный ZIP-бэкап и восстановление с откатом
│   ├── service.py / service_runner.py / firewall.py / admin_ops.py / packaging_hooks.py
│   └── gui/                    # Tkinter-окно, системный трей (pystray), WebView2, RU/EN i18n
├── packaging/                  # Сборщик Python 3.12 Embeddable, smoke-тесты, Inno Setup (.iss)
├── scripts/                    # PowerShell-скрипты (Docker/локальный режим) и bootstrap админа
├── static/ / templates/ / locale/
├── docker/                     # Entrypoint и healthcheck для Docker-образов
└── tests/                      # 320+ автотестов (pytest, pytest-django)
```

---

## 4. Ответственность подсистем

### 4.1 `config.runtime` и `apps.core`
- **`config.runtime`:** Изолирует рабочие данные режимов `desktop` / `lan` (`%LOCALAPPDATA%\Flowdow` / `%PROGRAMDATA%\Flowdow`) от dev-окружения `.env`, управляет ключами шифрования и запрещает SQLite на сетевых шарах (`UNC`/`SMB`/`NFS`).
- **`apps.core`:** Предоставляет базовую модель `TimeStampedModel`, ролевые проверки (`ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`), `FirstRunSetupMiddleware` (первичная настройка через `/setup/` с защитой одноразовым `.setup_token` в `lan`), `/health/` и команду `run_waitress`.

### 4.2 `apps.accounts` и `apps.organizations`
- **`apps.accounts`:** Реализует кастомную модель `accounts.User` (`AUTH_USER_MODEL`), вход/профиль и панель пользователей `/accounts/users/` с защитой от самоблокировки и удаления последнего администратора.
- **`apps.organizations`:** Хранит реквизиты и настройки организации, а также показатели системного здоровья.

### 4.3 `apps.documents` и `apps.templates_manager`
- **`DocumentType` и `Template`:** Отделяют тип документа от его версий (`v1`, `v2`, …) со статусами `draft`, `active`, `archived` и уникальными путями хранения.
- **`DocxSecurityValidator` и `TemplateInspectionService`:** Проверяют размер, сигнатуру `PK\x03\x04`, защиту от ZIP-бомб и XXE, объединяют разорванные XML-пробелы Word и безопасно извлекают переменные `{{ ... }}` через AST Jinja2 без выполнения кода.

- **Встроенный редактор:** `editor_views.py` и `editor_services.py` принимают обычный DOCX, сформированный автономным ONLYOFFICE в браузере, и сохраняют новую версию через сервис шаблонов. `apps.mapping.variables` формирует безопасные имена полей и подсказки для столбцов.

### 4.4 `apps.data_sources`, `apps.mapping`, `apps.generation`, `apps.audit`
- **Табличные данные:** Потоковый `openpyxl` (`read_only=True`, `data_only=True`) и CSV (`utf-8`, `utf-8-sig`, `cp1251`) с сохранением динамических колонок в `DataRecord.data`.
- **Маппинг и валидация:** Связка плейсхолдеров шаблона, колонок таблицы, значений по умолчанию, флагов обязательности и системных переменных (`current_date`, `current_datetime`, `current_year`, `system_platform`).
- **Генерация и аудит:** Рендеринг через `docxtpl`, упаковка успешных документов в ZIP, изоляция сбоев по строкам и запись действий в `AuditLog` с защищённым от формульных инъекций CSV-экспортом.

- **Форматы:** `apps.core.value_formats` обрабатывает поддерживаемые маски Excel и преобразует значения по правилам `MappingRule.value_format`. Проверка и выпуск используют общий контекст подстановки.
- **Пробный документ:** POST `/generation/wizard/trial/` проверяет доступ и выбранную строку, формирует DOCX в памяти и возвращает его браузеру. История и файлы пакета создаются при запуске выпуска.

### 4.5 `launcher` и `packaging` (Настольный и сетевой запуск Windows)
- **`launcher`:** Управляет процессами Waitress, ZIP-бэкапами (`BackupService`), настройками внешнего PostgreSQL, службой Windows (`FlowdowServer` через NSSM или `pywin32`), правилами брандмауэра (`Private, Domain` через один UAC-запрос в `admin_ops`) и графическим интерфейсом (Tkinter + трей + WebView2).
- **`packaging`:** Собирает автономный Windows-бандл на базе Python 3.12 Embeddable + Tcl/Tk + `pywin32`, прогоняет smoke-проверки, компилирует **`Flowdow-Setup.exe`** в Inno Setup 6 и тестирует тихую установку/удаление в CI.

---

## 5. Безопасность и целостность данных

1. **Аутентификация и RBAC:** Сессионная защита Django (`HttpOnly`, `SameSite=Lax`), ролевое разграничение прав во всех представлениях.
2. **Контроль файлов и шаблонов:** Проверка magic bytes, защита от directory traversal и ZIP-бомб, строгая песочница Jinja2 AST (запрет dunder-атрибутов и вызова произвольных функций).
3. **Защита секретов:** Секреты не хранятся в Git и маскируются в диагностическом отчёте лаунчера (`collect_diagnostics`).
4. **Транзакции и конкурентность:** Многотабличные операции обёрнуты в `transaction.atomic()`; локальная SQLite работает в `WAL` с `BEGIN IMMEDIATE`.

