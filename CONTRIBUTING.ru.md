**🌐 Язык:** [🇬🇧 English](CONTRIBUTING.md) · **🇷🇺 Русский** | [⬅️ README](README.ru.md)

# Руководство по участию в разработке Flowdow

Спасибо за интерес к развитию **Flowdow**! Мы приветствуем баг-репорты, идеи и Pull Request-ы.

---

## 1. Архитектурные границы и правила

Перед началом работы изучите [AGENTS.md](AGENTS.md) и [ARCHITECTURE.ru.md](ARCHITECTURE.ru.md).

Ключевые инварианты репозитория:
- **Модульный монолит:** Бизнес-домены находятся в `apps/` (`core`, `accounts`, `organizations`, `documents`, `templates_manager`, `data_sources`, `mapping`, `generation`, `audit`), профили среды — в `config/runtime/`, а настольный/сетевой лаунчер и упаковщик — в `launcher/` и `packaging/`.
- **Строгий слой сервисов:** Контроллеры `views.py` должны оставаться тонкими (до ~25 строк) и делегировать бизнес-логику, парсинг и валидацию в `services.py`.
- **Аннотации типов:** Все публичные функции и методы сервисов должны иметь type hints (Python 3.12+).
- **Кастомная модель пользователя:** Всегда используйте `settings.AUTH_USER_MODEL` или `get_user_model()` вместо прямого импорта `django.contrib.auth.models.User`.
- **Безопасность и стабильность:** Не отключайте CSRF, проверяйте magic bytes и целостность загружаемых архивов до парсинга. Не перекрывайте внутренние атрибуты Tkinter (например `self._w` в наследниках `tk.Frame`).
- **Чистота корня репозитория:** Сборка статики для тестов/бандлов выполняется только во временные каталоги — в корне проекта не должно оставаться папки `staticfiles/`.

---

## 2. Подготовка среды разработки

### Требования
- Python 3.12+
- PostgreSQL 16+ (опционально — для локальной разработки и тестов достаточно SQLite через `DB_ENGINE=django.db.backends.sqlite3`)
- `uv` (рекомендуется) или `pip` / `venv`
- Docker и Docker Compose (опционально)

### Быстрый старт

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

### Проверка редактора и пробного DOCX

Подготовьте `python scripts/install_onlyoffice.py` и установите `python -m pip install playwright`. Для Chromium задайте `FLOWDOW_TEST_CHROMIUM` с путём к браузеру. Для Firefox выполните `playwright install firefox` и задайте `FLOWDOW_TEST_FIREFOX=1`. Запустите `pytest tests/test_templates/test_editor_browser.py tests/test_generation/test_trial_browser.py`. Проверка пробного DOCX использует Chromium.

---

## 3. Стандарты кода и линтер

В проекте настроена строгая проверка **Ruff**:

```bash
ruff check .
ruff format --check .

# Автоисправление и форматирование
ruff check --fix .
ruff format .
```

---

## 4. Тестирование

- Любой PR должен сопровождаться автотестами в `tests/`.
- Прогон тестов:
  ```bash
  DB_ENGINE=django.db.backends.sqlite3 pytest
  ```
- Обязательно проверяйте:
  - **Сервисы и лаунчер:** граничные случаи, резервные копии, контракты службы Windows/брандмауэра и упаковки.
  - **Модели и миграции:** `python manage.py makemigrations --check --dry-run`.
  - **Представления:** права доступа (`LoginRequiredMixin` / роли RBAC), формы и статус-коды.

---

## 5. Отправка Pull Request

1. Сделайте форк [alexeysav9-stack/Flowdow](https://github.com/alexeysav9-stack/Flowdow) и создайте ветку (`git checkout -b feat/your-feature`).
2. Проверьте соответствие правилам [AGENTS.md](AGENTS.md).
3. Убедитесь, что `pytest`, `ruff check .`, `ruff format --check .` и `makemigrations --check --dry-run` проходят без ошибок.
4. Создайте Pull Request в `main` с понятным описанием изменений и тестов.

