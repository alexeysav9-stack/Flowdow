<div align="center">

**🌐 Язык:** [🇬🇧 English](README.md) · **🇷🇺 Русский**

# ⚡ Flowdow

### Платформа автоматической подготовки документов из `.docx`-шаблонов и таблиц Excel / CSV — полностью на вашем ПК или сервере

[![CI](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml)
[![Windows Installer Build](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml)
[![Latest Release](https://img.shields.io/github/v/release/alexeysav9-stack/Flowdow?label=Release&color=2563eb)](https://github.com/alexeysav9-stack/Flowdow/releases/latest)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.1-092e20.svg)](https://www.djangoproject.com/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

**Формируйте договоры, справки, акты, приказы и пакеты персональных документов из шаблонов Word (`.docx`) и таблиц `.xlsx`/`.csv` — без облачных сервисов и без написания кода.**

---

### ⬇️ Скачать для Windows — без установки Python и Docker

[**📥 Скачать `Flowdow-Setup.exe` (Последний релиз)**](https://github.com/alexeysav9-stack/Flowdow/releases/latest)

*Откройте страницу **[GitHub Releases](https://github.com/alexeysav9-stack/Flowdow/releases/latest)** ➔ блок **Assets** внизу описания релиза ➔ скачайте и запустите **`Flowdow-Setup.exe`**.*

</div>

> [!TIP]
> **Что даёт установщик `Flowdow-Setup.exe`:**
> - **Установка один раз без прав администратора** (`PrivilegesRequired=lowest` → ставится в `%LOCALAPPDATA%\Programs\Flowdow`).
> - **Ярлыки в меню «Пуск» и на Рабочем столе (`Flowdow`)** — открывает графический **Центр управления Flowdow** со значком в трее и **без чёрного окна консоли**.
> - **Работает полностью автономно (без интернета)** — внутри уже упакован Python 3.12, Tcl/Tk, `waitress`, `whitenoise` и все библиотеки.
> - **На этой же странице Releases также доступны:** портативный архив `Flowdow-0.2.0-win64-portable.zip` (распакуйте и запустите `Flowdow.bat`) и файл контрольных сумм `SHA256SUMS.txt`.
> - *Подсказка про Windows SmartScreen:* поскольку это open-source релиз без платного сертификата подписи кода, при первом запуске может появиться предупреждение «Windows защитила ваш компьютер» — нажмите **«Подробнее»** ➔ **«Выполнить в любом случае»**.

<br>

![Панель управления Flowdow](docs/screenshots/dashboard.png)

---

## 🎯 Зачем нужен Flowdow

| Ручное копирование в Word | Облачные генераторы (SaaS) | ⚡ Flowdow |
|---|---|---|
| Часы ручной подстановки ФИО, дат и сумм | Персональные данные и договоры уходят на чужие серверы | **100% на вашем ПК или в закрытой сети** (включая локальные Bootstrap-ассеты — ноль запросов в интернет) |
| Поломка шрифтов и стилей документа | Подписки за каждого сотрудника и лимиты | **Полное сохранение дизайна `.docx`** через AST-анализ `docxtpl` / Jinja2 |
| Опечатки и пропуски уходят в печать | Нет контроля над БД и бэкапами | **Предпроверка сопоставлений + изоляция ошибок по строкам + журнал аудита** |

---

## 🖥️ Два режима работы на Windows (переключаются в любой момент)

При первом запуске **Flowdow** из меню «Пуск» или с Рабочего стола мастер предложит выбрать режим:

| Параметр | 🖥️ **Только на этом ПК (`desktop`)** | 🏢 **Сервер организации по сети (`lan`)** |
|---|---|---|
| **Для чего** | Личная работа, тестирование, 1 рабочее место | Общий доступ для команды в локальной сети офиса |
| **Сетевой доступ** | Только локально `127.0.0.1` | `0.0.0.0:<порт>` + готовая ссылка вида `http://<LAN-IP>:<порт>` |
| **Права администратора** | **Не нужны** | Один UAC-запрос для автозапуска **службы Windows** (`FlowdowServer`) и правила **брандмауэра** (`Private, Domain`) |
| **Защита первой настройки** | Сразу открывает `/setup/` локально | С другого ПК `/setup/` закрыт (`403`) без одноразового токена `.setup_token` из лаунчера |
| **База данных** | Изолированная локальная SQLite WAL (`%LOCALAPPDATA%\Flowdow`) | SQLite WAL на локальном диске (`%PROGRAMDATA%\Flowdow`) **или** внешний **PostgreSQL** (`Служба и БД...`) |
| **Резервные копии** | ZIP-бэкап и безопасное восстановление с откатом в 1 клик | ZIP-бэкап (SQLite) или `pg_dump` / `pg_restore` (PostgreSQL) |

---

## ⚡ Демо за 60 секунд

В папке [`examples/`](examples/) уже подготовлены русские и английские примеры шаблонов и таблиц ([🇷🇺 Пошаговый гайд](examples/README.ru.md) · [🇬🇧 English](examples/README.md)):

1. **Создайте тип документа** (например `Справка с места работы`) и загрузите [`examples/sample_certificate_ru.docx`](examples/sample_certificate_ru.docx) (или [`sample_certificate_eng.docx`](examples/sample_certificate_eng.docx)) — переменные `{{ full_name }}`, `{{ position }}`, `{{ department }}`, `{{ salary }}`, `{{ current_date }}` распознаются автоматически.
2. **Загрузите таблицу** [`examples/sample_employees_ru.csv`](examples/sample_employees_ru.csv) / `.xlsx` (или [`sample_employees_eng.csv`](examples/sample_employees_eng.csv) / `.xlsx`).
3. **Настройте сопоставление (маппинг)** в визуальной матрице (`full_name` ➔ `ФИО`, `current_date` ➔ `_system:current_date`).
4. **Сформируйте документы** — один конкретный или сразу пакет на всех сотрудников в едином ZIP-архиве!

---

## ✨ Ключевые возможности

- **Контроль версий шаблонов и защита от RCE:** статусы `Черновик` → `Активный` → `Архив` (`v1`, `v2`, …), уникальные пути хранения без перезаписи. AST-инспекция Jinja2 (`find_undeclared_variables`) корректно склеивает разорванные Word XML-теги и блокирует выполнение произвольного кода, XXE и ZIP-бомбы.
- **Умный импорт CSV и XLSX:** автоопределение разделителя (`,`, `;`, `\t`, `|`) и кодировок (UTF-8, UTF-8 BOM, Windows-1251 из 1С) для CSV; потоковое чтение `openpyxl` (`read_only=True`, `data_only=True`) и выбор листов для Excel.
- **Динамические колонки без миграций БД:** любые пользовательские столбцы (`ФИО`, `Оклад`, `Номер договора` и т.д.) хранятся в JSON-структуре `DataRecord.data`.
- **Предпроверка и отказоустойчивая генерация:** проверка обязательных полей и значений по умолчанию до старта генерации; ошибка в одной строке не прерывает остальные документы пакета.
- **Роли доступа и журнал аудита:** встроенное управление пользователями (`/accounts/users/`) с ролями `ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`, журнал событий (`/audit/`) и безопасный экспорт в CSV.
- **Двуязычный интерфейс (RU / EN) и работа без интернета:** переключение языка в веб-интерфейсе и в GUI-лаунчере; все скрипты и стили встроены локально.

---

## 📸 Скриншоты

<details open>
<summary><strong>1. Контроль версий шаблонов и извлечение переменных</strong></summary>

![Контроль версий шаблонов и извлечение переменных](docs/screenshots/template-detail.png)

</details>

<details>
<summary><strong>2. Импорт табличных данных (CSV / XLSX)</strong></summary>

![Просмотр источника данных](docs/screenshots/data-source.png)

</details>

<details>
<summary><strong>3. Визуальный маппинг полей и предпроверка</strong></summary>

![Настройка сопоставления полей](docs/screenshots/mapping-detail.png)

</details>

<details>
<summary><strong>4. Пакетная генерация и выгрузка ZIP</strong></summary>

![Результаты пакетной генерации](docs/screenshots/generation-batch.png)

</details>

<details>
<summary><strong>5. Журнал аудита и экспорт CSV</strong></summary>

![Журнал аудита](docs/screenshots/audit-log.png)

</details>

### Поддерживаемый синтаксис в `.docx`

```jinja2
{{ full_name }}
{{ position }}
{{ department }}
{{ salary }}
{{ current_date }}
```

---

## 🚀 Другие способы запуска

### Вариант А — Из клона репозитория на Windows (`Flowdow-GUI.bat`)
Дважды кликните по **[`Flowdow-GUI.bat`](Flowdow-GUI.bat)** — при первом запуске скрипт сам создаст `.venv`, установит Python 3.12 (при отсутствии, через `winget`) и GUI-зависимости, а затем откроет **Центр управления Flowdow** без консольного окна.

*(Также в репозитории сохранены скрипты Docker/локального запуска [`start_windows.bat`](start_windows.bat) и [`stop_windows.bat`](stop_windows.bat).)*

### Вариант Б — Docker Compose (Linux / macOS / dev-окружение)

```bash
git clone https://github.com/alexeysav9-stack/Flowdow.git
cd Flowdow
cp .env.example .env
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```
Откройте **http://localhost:8000** (`http://localhost:8000/health/` вернёт `{"status": "healthy"}`).

> **Боевое серверное развёртывание и закрытый контур (Air-Gapped):** используйте [`Dockerfile.prod`](Dockerfile.prod), [`docker-compose.prod.yml`](docker-compose.prod.yml), [`.env.production.example`](.env.production.example) и инструкцию **[DEPLOYMENT.md](DEPLOYMENT.md)** ([🇬🇧 DEPLOYMENT.en.md](DEPLOYMENT.en.md)).

### Вариант В — Локальная разработка на Python (без Docker)

```bash
python3 -m venv .venv
source .venv/bin/activate        # Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -e ".[dev,desktop]"
cp .env.example .env

# Быстрый старт на SQLite (без установки PostgreSQL)
DB_ENGINE=django.db.backends.sqlite3 python manage.py migrate
DB_ENGINE=django.db.backends.sqlite3 python manage.py createsuperuser
DB_ENGINE=django.db.backends.sqlite3 python manage.py runserver
```

Запуск тестов и линтера:

```bash
DB_ENGINE=django.db.backends.sqlite3 pytest
ruff check .
ruff format --check .
```

*(Специфичные тесты конкурентности PostgreSQL в `tests/test_modules/test_audit_concurrency.py` автоматически пропускаются при работе на SQLite и выполняются на PostgreSQL.)*

---

## 🗂️ Структура проекта

```text
Flowdow/
├── Flowdow-GUI.bat            # Быстрый запуск GUI-лаунчера из репозитория на Windows
├── start_windows.bat          # Скрипт развёртывания на Windows (Docker или локальный Python+SQLite)
├── stop_windows.bat           # Остановка серверов Windows-скрипта
├── launcher/                  # Движок Desktop/LAN, Waitress, ZIP-бэкапы, GUI, системный трей и служба Win32
├── packaging/                 # Сборщик автономного бандла Python 3.12 Embeddable, smoke-тесты и Inno Setup
├── scripts/                   # Вспомогательные PowerShell-модули и initial admin bootstrap
├── config/                    # Настройки Django, профили runtime/network/storage, URL, WSGI/ASGI
├── apps/                      # Модульный монолит (core, accounts, organizations, documents,
│                              # templates_manager, data_sources, mapping, generation, audit)
├── examples/                  # Демо-шаблоны и таблицы (RU / EN)
├── docs/                      # Скриншоты и чек-лист приёмки Windows (RU / EN)
├── locale/                    # Каталоги локализации Gettext (RU / EN)
├── static/                    # Встроенные Bootstrap 5.3, Bootstrap Icons, CSS и JS (без CDN)
├── templates/                 # HTML-шаблоны Bootstrap 5
├── tests/                     # Набор тестов pytest / pytest-django (320+ тестов)
├── docker/                    # Entrypoint и healthcheck контейнера
├── .github/workflows/         # CI-проверки и автосборка Flowdow-Setup.exe в GitHub Releases
├── Dockerfile / Dockerfile.prod
├── docker-compose.yml / docker-compose.prod.yml
└── pyproject.toml
```

---

## 📚 Документация (Русский / English)

| Раздел | 🇷🇺 Русский | 🇬🇧 English |
|---|---|---|
| **Обзор и быстрый старт** | [README.ru.md](README.ru.md) | [README.md](README.md) |
| **Развёртывание (Windows, Docker, Air-Gapped)** | [DEPLOYMENT.md](DEPLOYMENT.md) | [DEPLOYMENT.en.md](DEPLOYMENT.en.md) |
| **Чек-лист приёмки на Windows 10/11** | [docs/WINDOWS_ACCEPTANCE_CHECKLIST.md](docs/WINDOWS_ACCEPTANCE_CHECKLIST.md) | [docs/WINDOWS_ACCEPTANCE_CHECKLIST.en.md](docs/WINDOWS_ACCEPTANCE_CHECKLIST.en.md) |
| **Архитектура системы** | [ARCHITECTURE.ru.md](ARCHITECTURE.ru.md) | [ARCHITECTURE.md](ARCHITECTURE.md) |
| **Дорожная карта (Roadmap)** | [ROADMAP.ru.md](ROADMAP.ru.md) | [ROADMAP.md](ROADMAP.md) |
| **История версий (Changelog)** | [CHANGELOG.ru.md](CHANGELOG.ru.md) | [CHANGELOG.md](CHANGELOG.md) |
| **Руководство контрибьютора** | [CONTRIBUTING.ru.md](CONTRIBUTING.ru.md) | [CONTRIBUTING.md](CONTRIBUTING.md) |
| **Демо за 60 секунд** | [examples/README.ru.md](examples/README.ru.md) | [examples/README.md](examples/README.md) |
| **Архитектурные решения и правила** | — | [DECISIONS.md](DECISIONS.md) · [PRD.md](PRD.md) · [AGENTS.md](AGENTS.md) |

---

## 📄 Лицензия

Проект распространяется под лицензией **Apache 2.0 License** — см. файл [LICENSE](LICENSE).

