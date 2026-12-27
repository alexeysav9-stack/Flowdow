**🌐 Язык:** [🇬🇧 English](CHANGELOG.md) · **🇷🇺 Русский** | [⬅️ README](README.ru.md)

# История изменений (Changelog)

Все значимые изменения проекта **Flowdow** фиксируются в этом файле.

Формат основан на [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), проект придерживается [семантического версионирования](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

### Добавлено

- Автономный редактор DOCX с полями таблицы, системными и пользовательскими переменными, черновиками и сохранением новой версии.
- Форматы подстановки дат, чисел, сумм и кодов, учёт поддерживаемых форматов ячеек XLSX при импорте.
- Пробный DOCX для выбранной строки в мастере, просмотр в браузере при наличии ONLYOFFICE и скачивание.

## [0.4.0] - 2026-12-13

### Изменено

- Упрощены главная страница и боковое меню. Типы документов и шаблоны объединены в разделе «Шаблоны».
- Убраны дублирующие действия в источниках данных, сопоставлениях, управлении пользователями и выпуске документов. Доступные действия на страницах выпуска зависят от статуса пакета и прав пользователя.
- Версия приложения в интерфейсе определяется из метаданных проекта или манифеста установленного пакета.

### Исправлено

- Фоновый выпуск использует язык, выбранный при постановке пакета в очередь.

---

## [0.2.0] - 2026-12-06

### Релиз Windows Desktop / LAN и автономный установщик

#### Добавлено
- **Автономный установщик Windows (`Flowdow-Setup.exe`) и портативный бандл (`packaging/`):**
  - Сборщик автономного дистрибутива на базе официального Python 3.12 Embeddable (`x64`) со встроенным Tcl/Tk, `pywin32` (`pythonservice.exe` + DLL), предварительно собранными `staticfiles/`, иконкой `.ico` и лаунчером `Flowdow.bat`.
  - Скрипт Inno Setup 6 (`packaging/installer/flowdow.iss`) для установки без прав администратора (`PrivilegesRequired=lowest`), ярлыки **Flowdow** в меню «Пуск» и на Рабочем столе (запуск без окна консоли через `pythonw.exe -m launcher.gui`), RU/EN мастер и хуки безопасного обновления/удаления с сохранением пользовательских данных.
  - Автоматический релизный workflow GitHub Actions (`.github/workflows/release-windows.yml`): тесты Windows, живая проверка бандла (`packaging/verify_bundle.py`), проверка тихой установки/ярлыков/удаления `Flowdow-Setup.exe`, сборка portable ZIP, `SHA256SUMS.txt` и публикация в GitHub Releases по тегам `v*`.
- **Графический Центр управления и движок запуска (`launcher/`):**
  - Мастер первого запуска и панель управления (`launcher/gui/`) для режимов **«Только на этом ПК» (`desktop`)** и **«Сервер организации (ЛВС)» (`lan`)**, переключение RU/EN, иконка в системном трее (`pystray`), опциональное окно Edge WebView2 (`pywebview`) и лог сбоев `launcher_crash.log`.
  - Управление встроенным сервером **Waitress + WhiteNoise**, автоподбор портов (`8000` / `8001–8030`), приоритетное ранжирование LAN-интерфейсов и preflight-проверка блокировок SQLite.
  - ZIP-бэкапы базы SQLite + `media/` в 1 клик (`sqlite3.Connection.backup()`) и безопасное восстановление с проверкой SHA-256 и автоматическим откатом (`BackupService`).
  - Инструменты для офисной сети (`lan`): настройка службы Windows **`FlowdowServer`** 24/7 (`NSSM` / `pywin32`) и правила брандмауэра (`Private, Domain`) за один UAC-запрос (`launcher/admin_ops.py`), а также подключение внешнего PostgreSQL.
- **Изоляция runtime-профилей (`config/runtime/` и `apps/core/setup.py`):**
  - Профили `prod`, `desktop` и `lan`, режим SQLite `WAL` (`PRAGMA synchronous=NORMAL`, `busy_timeout=15000`, `IMMEDIATE`), запрет SQLite на сетевых дисках (UNC/SMB/NFS) и веб-мастер `/setup/` с защитой одноразовым `.setup_token` для удалённых клиентов.
- **Скрипты и документация:**
  - Корневой лаунчер [`Flowdow-GUI.bat`](Flowdow-GUI.bat) и секция `[build-system]` в `pyproject.toml`.
  - Полная двуязычная документация (RU / EN): `README`, `DEPLOYMENT`, `ARCHITECTURE`, `ROADMAP`, `CONTRIBUTING`, `CHANGELOG`, `examples/README`, `docs/WINDOWS_ACCEPTANCE_CHECKLIST`.

#### Исправлено
- Устранён конфликт атрибута `self._w` с внутренним API Tkinter в `ControlPanelView` (`self._widgets`).
- Исправлена проверка `errorlevel` в быстром запуске `Flowdow-GUI.bat` и порядок копирования `README.md` в `Dockerfile`.
- Исправлено RFC-экранирование `.as_uri()` для SQLite-путей с кириллицей, пробелами и `#`.
- Заданы явные 64-битные сигнатуры Win32 API (`ctypes.wintypes`) для проверки и завершения процессов, синхронное ожидание завершения PID, устойчивый выбор диапазона тестовых портов на Windows и защита от модального `MessageBoxW` в автотестах.

---

## [0.1.0] - 2026-11-22

### Первый open-source MVP-релиз

#### Добавлено
- Модульный монолит (`apps/`: `core`, `accounts`, `organizations`, `documents`, `templates_manager`, `data_sources`, `mapping`, `generation`, `audit`), кастомный `User` и ролевой доступ (`ADMIN`, `MANAGER`, `OPERATOR`, `VIEWER`).
- Безопасный парсинг DOCX (`docxtpl` + Jinja2 AST, защита от ZIP-бомб и XXE), потоковый импорт CSV/XLSX (`openpyxl`), маппинг переменных, пакетная генерация в ZIP и журнал аудита.
- Локальные Bootstrap-ассеты (RU/EN), Docker-образы для разработки и production air-gapped, тесты `pytest` и линтер `ruff`.

