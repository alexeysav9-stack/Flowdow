<div align="center">

**🌐 Язык:** [🇬🇧 English](README.md) · **🇷🇺 Русский**

# ⚡ Flowdow

[![CI](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/ci.yml)
[![Windows Installer Build](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml/badge.svg)](https://github.com/alexeysav9-stack/Flowdow/actions/workflows/release-windows.yml)
[![Latest Release](https://img.shields.io/github/v/release/alexeysav9-stack/Flowdow?label=Release&color=2563eb)](https://github.com/alexeysav9-stack/Flowdow/releases/latest)
[![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12%2B-3776ab.svg)](https://www.python.org/)
[![Django](https://img.shields.io/badge/Django-5.1-092e20.svg)](https://www.djangoproject.com/)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)

**Flowdow заполняет шаблон Word данными из Excel или CSV и создаёт отдельный DOCX для каждой выбранной строки.**

Формируйте справки, договоры и приказы на своём компьютере или сервере организации. Готовые документы можно скачать по одному или в ZIP-архиве. Веб-интерфейс и панель управления Windows доступны на русском и английском языках.

[**Скачать для Windows**](https://github.com/alexeysav9-stack/Flowdow/releases/latest) · [Пример с пятью справками](examples/README.ru.md) · [Запуск из исходников](#source) · [Изменения в 0.5.0](CHANGELOG.ru.md)

</div>

![Пакет из пяти справок с кнопками скачивания DOCX и ZIP](docs/screenshots/ru/generation-batch.png)

## Установка на Windows x64

1. Откройте [последний релиз](https://github.com/alexeysav9-stack/Flowdow/releases/latest). В разделе **Assets** скачайте и запустите **`Flowdow-Setup.exe`**. Установка для текущего пользователя доступна без прав администратора. Python и Docker устанавливать отдельно не нужно.
2. Откройте **Flowdow** из меню «Пуск» и выберите режим работы.
3. Нажмите **Открыть Flowdow**. При первом запуске в мастере `/setup/` укажите название организации и создайте учётную запись администратора.

| Режим | Доступ и хранение данных |
|---|---|
| **Только на этом ПК** (`desktop`) | Доступ через `127.0.0.1`. По умолчанию база SQLite и файлы хранятся в `%LOCALAPPDATA%\Flowdow`. |
| **Сервер для организации (по сети)** (`lan`) | Сотрудники открывают в браузере ссылку из панели управления. При первичной настройке с другого ПК по умолчанию нужен одноразовый токен из этой панели. Можно использовать локальную SQLite или внешний PostgreSQL. |

Для установки службы Windows `FlowdowServer` и настройки брандмауэра нужны права администратора. В панели управления можно создать резервную копию SQLite вместе с файлами и восстановить её. Для PostgreSQL сохраняйте дамп базы и каталог `media/` отдельно. [Развёртывание и резервное копирование](DEPLOYMENT.md).

Для запуска без установки распакуйте `Flowdow-<версия>-win64-portable.zip` и откройте `Flowdow.bat`. Контрольные суммы обоих файлов приведены в `SHA256SUMS.txt` в том же релизе.

## Первые пять документов

На панели управления блок **Быстрый старт** подсказывает следующий шаг. Для примера возьмите файлы из [пошаговой инструкции](examples/README.ru.md).

1. **Шаблоны DOCX** → **Загрузить шаблон**. Выберите [шаблон справки](examples/sample_certificate_ru.docx). В этой же форме создайте тип документа «Справка с места работы» и оставьте статус **Активен**.
2. В разделе **Таблицы** импортируйте список сотрудников в формате [XLSX](examples/sample_employees_ru.xlsx) или [CSV](examples/sample_employees_ru.csv).
3. В разделе **Правила заполнения** нажмите **Связать поля**. Укажите шаблон и таблицу. Сопоставьте переменные со столбцами, например `{{ full_name }}` → «ФИО» и `{{ salary }}` → «Оклад». Оставьте `{{ current_date }}` без привязки, чтобы Flowdow подставил текущую дату. Сохраните правила.
4. Нажмите **Перейти к выбору строк** → **Выбрать весь набор**. Откройте или скачайте пробный DOCX, проверьте готовность пяти строк и нажмите **Создать 5 документов**. Скачайте ZIP из карточки пакета.

Для следующего выпуска нажмите **Создать документы** в боковом меню и выберите сохранённые правила. Поиск и переход между страницами сохраняют отмеченные строки.

## Форматы и пробный DOCX

В **Правилах заполнения** выберите **Формат** для каждого поля. Для готового текста, например «180 000 руб.», оставьте **Как в таблице**. Код дополняется нулями слева минимум до пяти цифр. Дату можно вывести как `22.12.2026` или `2026-12-22`, число как `1234,50`, сумму как `1 234,50`. Если значение не подходит, мастер укажет строку и поле.

Отметьте одну строку и нажмите **Открыть пробный DOCX** или **Скачать пробный DOCX**. Для просмотра в браузере нужен встроенный редактор. При выборе нескольких строк мастер показывает первые три из отмеченных в порядке таблицы. Пробный файл не создаёт пакет и не попадает в историю.

Новый импорт XLSX учитывает распространённые маски Excel, включая `00000`, `dd.mm.yyyy` и `0.00`. Для ранее загруженных таблиц выберите формат поля или повторно импортируйте исходный XLSX.

## Редактор DOCX в Flowdow

1. Нажмите **Шаблоны DOCX → Создать шаблон**. Кнопка с карандашом открывает существующую версию. Из карточки таблицы можно сразу открыть новый документ с её столбцами.
2. Наберите текст и выберите таблицу справа. Её можно загрузить в соседней вкладке. Перетащите «ФИО» в нужную строку или щёлкните по полю для вставки в позицию курсора. Поиск и Enter вставляют первое совпадение. Через **Добавить** можно задать своё поле без таблицы.
3. Нажмите **Ctrl+S** или **Сохранить**, укажите название. Для продолжения работы позже отметьте **Оставить в черновиках**. Правки сохраняются в новой версии. Публикацию поверх действующей версии нужно подтвердить. Для активного шаблона с полями и выбранной таблицей откроется проверка привязки столбцов.

В сборке с редактором обработка DOCX выполняется в браузере. Подключение к интернету и установка Document Server на рабочем месте не требуются. Используется [автономная сборка сообщества](https://github.com/sweetwisdom/onlyoffice-web-local/tree/075da64d993c6dc5d4920902410a71bf9782d308). Совместное редактирование, макросы и проверка орфографии отключены. Для части шрифтов используются открытые аналоги. Проверьте разбивку на страницы перед выпуском.

При установке из исходников выполните один раз с доступом к GitHub и установленным Git, затем перезапустите приложение.

```sh
python scripts/install_onlyoffice.py
python manage.py collectstatic --noinput
```

Для изолированного сервера можно заранее подготовить каталог `static/vendor/onlyoffice` на сборочной машине и перенести его перед сбором статики. Без ресурсов редактора остаётся доступна обычная загрузка DOCX. [Исходный код и лицензии редактора](scripts/onlyoffice/NOTICE.txt).

Для проверки ввода и сохранения DOCX установите Playwright. Для Chromium укажите путь к исполняемому файлу в `FLOWDOW_TEST_CHROMIUM`. Для Firefox выполните `playwright install firefox` и задайте `FLOWDOW_TEST_FIREFOX=1`. Команда `pytest tests/test_templates/test_editor_browser.py tests/test_generation/test_trial_browser.py` проверит редактор и пробный DOCX (для пробного DOCX нужен Chromium).

## Проверка и повторный выпуск

- Перед запуском мастер показывает пропуски в обязательных полях. Если часть строк готова, можно исключить строки с ошибками или подтвердить частичный выпуск с отчётом об ошибках.
- При подтверждении Flowdow фиксирует версию шаблона, правила заполнения и состав пакета. Выпуск идёт в фоне на выбранном языке интерфейса. За ходом работы можно следить в **Истории генераций**.
- В карточке пакета можно снова выбрать те же строки, только строки с ошибками или все оставшиеся, включая необработанные. Доступные действия зависят от результата и прав пользователя. Проверьте восстановленный выбор и актуальные правила. После подтверждения появится новый пакет, а исходный архив сохранится.

## Подготовка файлов и права доступа

| Ресурс | Что важно учесть |
|---|---|
| Шаблон Word | Файл `.docx` до 10 МБ. Переменные можно размещать в тексте и таблицах. Для каждого типа документа ведётся история версий. При смене активной версии можно перенести правила заполнения. |
| Таблица | Файл `.csv` или `.xlsx` до 20 МБ, до 50 000 строк данных и 200 столбцов. В первой непустой строке нужны уникальные непустые заголовки. Для Excel можно выбрать лист. CSV поддерживает UTF-8 с BOM или без него и Windows-1251. |
| Доступ | Администратор управляет пользователями и настройками. Менеджер и администратор видят данные организации и могут выгружать журнал аудита в CSV. Оператор работает со своими таблицами, правилами и пакетами. Наблюдатель просматривает каталог шаблонов. |

<details>
<summary><strong>Скриншоты интерфейса</strong></summary>

![Панель управления и быстрый запуск](docs/screenshots/ru/dashboard.png)

![Переменные и история версий шаблона](docs/screenshots/ru/template-detail.png)

![Столбцы и строки таблицы сотрудников](docs/screenshots/ru/data-source.png)

![Проверенные правила заполнения](docs/screenshots/ru/mapping-detail.png)

![Редактор DOCX с полями таблицы](docs/screenshots/ru/template-editor.png)

![Настройка формата значений](docs/screenshots/ru/mapping-form.png)

![Выбор строк и примеры подстановки перед выпуском](docs/screenshots/ru/generation-wizard.png)

![Пробный документ в браузере](docs/screenshots/ru/trial-preview.png)

![Фильтры и экспорт журнала аудита](docs/screenshots/ru/audit-log.png)

</details>

<a id="source"></a>

## Запуск из исходников

```bash
git clone https://github.com/alexeysav9-stack/Flowdow.git
cd Flowdow
```

На Windows откройте [`Flowdow-GUI.bat`](Flowdow-GUI.bat), чтобы запустить панель управления. Скрипт создаст `.venv` и установит зависимости. Если Python 3.12+ отсутствует, скрипт попробует установить его через `winget`. Для запуска и остановки из консоли есть [`start_windows.bat`](start_windows.bat) и [`stop_windows.bat`](stop_windows.bat).

Ниже приведены два варианта для разработки. Команды рассчитаны на Bash или Zsh в корне репозитория. Для нового окружения используйте [`.env.example`](.env.example). Если `.env` уже существует, проверьте настройки подключения к БД.

### Docker Compose и PostgreSQL

Для редактора DOCX заранее выполните `python scripts/install_onlyoffice.py` на машине сборки с доступом к GitHub. Ресурсы редактора будут доступны контейнеру.

```bash
test -f .env || cp .env.example .env
docker compose up -d --build
```

Сервис `web` применит миграции при запуске. Когда [проверка состояния](http://localhost:8000/health/) вернёт `"status": "healthy"`, создайте администратора для новой базы.

```bash
docker compose exec web python manage.py createsuperuser
```

### Python 3.12+ и SQLite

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

Команда `export` действует только в текущем терминале. Чтобы при следующих запусках использовать SQLite, задайте `DB_ENGINE=django.db.backends.sqlite3` в локальном `.env`. Для Docker Compose оставьте в `.env` настройки PostgreSQL.

### Вход и развёртывание

В обоих вариантах откройте [localhost:8000](http://localhost:8000/) и войдите под созданной учётной записью. Мастер настройки `/setup/` по умолчанию включён только в профилях `desktop` и `lan`.

Для рабочего сервера используйте [руководство по развёртыванию](DEPLOYMENT.md), [`docker-compose.prod.yml`](docker-compose.prod.yml) и [`.env.production.example`](.env.production.example).

### Проверки

Выполните команды в активированном виртуальном окружении. На SQLite тесты, которым нужен PostgreSQL, пропускаются. Если используете HTTP-прокси, добавьте `localhost`, `127.0.0.1` и адрес тестового компьютера в локальной сети в `NO_PROXY`, чтобы интеграционные тесты могли обращаться к локальным серверам напрямую.

```bash
export DB_ENGINE=django.db.backends.sqlite3
python manage.py check
pytest
ruff check .
ruff format --check .
```

Код модулей Django находится в [`apps/`](apps/), настройки и профили запуска в [`config/`](config/), интерфейс в [`templates/`](templates/) и [`static/`](static/). За запуск на Windows отвечает [`launcher/`](launcher/), за сборку дистрибутива — [`packaging/`](packaging/).

[Лендинг на русском и английском языках с интерактивным примером](landing/index.html) работает отдельно от Django. Для просмотра откройте файл в браузере. Для публикации разместите содержимое каталога `landing/` на статическом хостинге.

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
| **Примеры файлов и пошаговая инструкция** | [examples/README.ru.md](examples/README.ru.md) | [examples/README.md](examples/README.md) |
| **Архитектурные решения и правила** | — | [DECISIONS.md](DECISIONS.md) · [PRD.md](PRD.md) · [AGENTS.md](AGENTS.md) |

---

## 📄 Лицензия

Проект распространяется под лицензией **Apache 2.0 License** — см. файл [LICENSE](LICENSE).

