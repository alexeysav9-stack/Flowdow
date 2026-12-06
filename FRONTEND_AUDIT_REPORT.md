# Независимый аудит веб-фронтенда Flowdow

**Дата аудита:** 2026-12-06  
**Периметр:** Веб-интерфейс Flowdow (`templates/`, `static/`, формы `apps/*/forms.py`, UI-контроллеры `apps/*/views.py`, `apps/accounts/admin_views.py`, `apps/core/context_processors.py`, `apps/core/permissions.py`, `apps/data_sources/templatetags/`, локализация `locale/`).  
**Вне периметра:** Десктопный лаунчер (`launcher/gui/`), за исключением учёта целевого окна WebView2 (`min_size=(960, 640)`).  
**Архитектурные ограничения:** Сохранение стека `Django SSR + локальный Bootstrap 5.3.3 + Vanilla JS`, 100% offline/air-gapped режим (без CDN и Node-сборки); допускаются точечные локально вендоренные библиотеки (например, `htmx`) только там, где это действительно оправдано.

---

## 1. Методика и сводка проверок

Аудит выполнен в два этапа без изменения исходного кода приложения:

1. **Полный статический анализ исходников (100% покрытие веб-слоя):**
   - Изучены все 30 HTML-шаблонов (`templates/`), стили (`static/css/app.css`), клиентский JS (`static/js/app.js`), локальные вендорные ресурсы (`static/vendor/bootstrap` v5.3.3, `bootstrap-icons`), формы, UI-views, `context_processors.py`, `permissions.py`, `config/settings.py`, `config/urls.py` и каталоги переводов `locale/`.
   - Проверена согласованность с чек-листами **Modern Web Guidance** (`accessibility`, `forms`, `security`, `responsive-design`, `responsive-table`, `navigation-drawer`, `dialog`).
2. **Тестовый и живой браузерный прогон (Google Chrome через DevTools MCP):**
   - Запущен профильный набор `pytest` на изолированной SQLite-базе (`229 passed, 4 failed`: 3 сбоя в `tests/test_generation/test_generation_services.py` из-за сохранения активной локали `en` между тестами в процессе; 1 таймаут запуска Gunicorn в `tests/test_production_airgapped.py` внутри сетевой песочницы).
   - Поднят изолированный локальный сервер с тестовыми данными (`ADMIN`, `OPERATOR`, `VIEWER`, шаблоны и наборы данных из `examples/`).
   - В реальном Chrome проверен 21 маршрут веб-приложения на разрешениях **Desktop (`1280×840`)**, **WebView2 min (`960×640`)** и **Mobile (`375×812`)**, включая редирект входа, модальные окна, формы, валидацию, переключение RU/EN, консоль/сеть, DevTools Issues, контрастность и доступность.

### Итоговая карта находок

| Уровень | Количество | Ключевые проблемы |
|---|---:|---|
| **P0 (Критические)** | 0 | Прямого DOM XSS (`innerHTML`, `|safe`) и утечек секретов не обнаружено |
| **P1 (Высокие)** | 6 | Поломка мобильной вёрстки и необратимое скрытие сайдбара, неработающая кнопка `×` в модалке (`TypeError`), скрытие ошибок валидации форм, потеря `?next=` при входе, устаревшая матрица маппинга, несовместимость со строгой CSP |
| **P2 (Средние)** | 6 | Массовые orphaned-поля форм (нет `<label for>`), отсутствие `<h1>`/landmarks/`aria-label`, сломанный `.btn-group` вокруг `<form>`, провалы контраста WCAG AA (`3.42:1–4.27:1`), модалки внутри таблиц и автозакрытие ошибок, неполный EN-перевод и эмодзи-флаги, UX мастера генерации и рассинхрон RBAC-счётчиков |
| **P3 (Низкие)** | 1 | Двойной `<title>` (`— Flowdow — Flowdow`), 404 на `/favicon.ico`, несуществующий класс `.font-sans-serif`, дублирование UI-фрагментов, `RemovedInDjango60Warning` |

---

## 2. Детальные находки аудита

### P1 — Высокий приоритет

#### [FE-001] Поломанная мобильная навигация и необратимое исчезновение сайдбара при ресайзе
- **Где:** [templates/components/sidebar.html](file:///home/oliver/Projects/Flowdow/templates/components/sidebar.html#L2), [templates/components/navbar.html](file:///home/oliver/Projects/Flowdow/templates/components/navbar.html#L4-L6), [static/css/app.css](file:///home/oliver/Projects/Flowdow/static/css/app.css#L30-L43), [static/js/app.js](file:///home/oliver/Projects/Flowdow/static/js/app.js#L16-L23)
- **Что происходит (подтверждено в Chrome при `375×812`):**
  1. `<aside class="fd-sidebar" id="sidebar">` не имеет адаптивного скрытия на малых экранах (`display: flex; width: 260px; position: sticky` активно на всех ширинах). При открытии `/` или `/data-sources/` на `375×812` сайдбар занимает 260 px, сжимая `.fd-main` до **100 px**, карточки до **44 px**, а кнопку «Загрузить данные» в `/generation/wizard/` до **26 px** (горизонтальный перелив `scrollWidth = 578–591 px` при `innerWidth = 375`).
  2. Первое нажатие на `#sidebarToggle` добавляет класс `.d-none` (прячет открытый сайдбар вместо того, чтобы открывать меню).
  3. Если скрыть сайдбар на мобильном (`class="fd-sidebar d-none"`), а затем расширить окно до `1280×840`, сайдбар **остаётся скрытым** (`display: none`), а кнопка `#sidebarToggle` (`d-md-none`) исчезает — пользователь полностью теряет навигацию до перезагрузки страницы.
  4. Отсутствуют затемняющий backdrop, кнопка закрытия, закрытие по `Escape`, атрибуты `aria-expanded` / `aria-controls` и управление фокусом.
- **Рекомендация:** Перевести сайдбар на нативный паттерн Bootstrap 5.3 **`offcanvas-md`** (или адаптивный `position: fixed` drawer с `backdrop`, `Escape`, `aria-expanded`, `aria-controls` и медиаправилом `@media (min-width: 768px)`), полностью отказавшись от переключения `.d-none` в JS.

#### [FE-002] Неработающая кнопка закрытия модального окна удаления источника данных (`Uncaught TypeError`)
- **Где:** [templates/data_sources/list.html](file:///home/oliver/Projects/Flowdow/templates/data_sources/list.html#L117) (для сравнения, на [templates/data_sources/detail.html](file:///home/oliver/Projects/Flowdow/templates/data_sources/detail.html#L195) указано корректно)
- **Что происходит (подтверждено в Chrome):**
  - У кнопки закрытия в шапке модалки `#deleteDsModal{{ ds.pk }}` указан ошибочный атрибут `data-bs-toggle="modal"` вместо `data-bs-dismiss="modal"` (без `data-bs-target`).
  - При клике на `×` модалка **не закрывается** (`show === true`), а в консоль браузера падает неперехваченное исключение:
    `Uncaught TypeError: Cannot read properties of undefined (reading 'backdrop')` (`bootstrap.bundle.min.js`, `_initializeBackDrop`).
- **Рекомендация:** Заменить `data-bs-toggle="modal"` на `data-bs-dismiss="modal"` и перевести кнопку на доступный label (`aria-label="{% trans 'Закрыть' %}"`).

#### [FE-003] Скрытие ошибок валидации в профиле, настройках организации и модалке загрузки шаблона
- **Где:** [templates/accounts/profile.html](file:///home/oliver/Projects/Flowdow/templates/accounts/profile.html#L15-L38), [templates/organizations/settings.html](file:///home/oliver/Projects/Flowdow/templates/organizations/settings.html#L9-L76), [templates/documents/detail.html](file:///home/oliver/Projects/Flowdow/templates/documents/detail.html#L224-L285), [apps/templates_manager/views.py](file:///home/oliver/Projects/Flowdow/apps/templates_manager/views.py#L54-L84)
- **Что происходит (подтверждено в Chrome):**
  1. На `/accounts/profile/` и `/settings/` шаблоны **не выводят ни `non_field_errors`, ни `<field>.errors`**. При отправке невалидных значений (`not-an-email`, `not-a-url`, `retention_days = -5`) в обход нативной HTML5-валидации (или при ошибках серверных валидаторов, не выражаемых HTML-атрибутами) Django рендерит поля с `aria-invalid="true"`, но пользователь видит **0 сообщений об ошибках** — форма молча перерисовывается без объяснений.
  2. На `/documents/<pk>/` в `#uploadTemplateModal` также отсутствует вывод `upload_form.errors` и `non_field_errors`. При ошибке формы `TemplateUploadView.post()` рендерит страницу на URL `/documents/<pk>/templates/upload/` с **закрытой** модалкой и общим flash-сообщением вверху страницы (`"Обязательное поле."` без указания поля). При попытке обновить страницу (`F5`) или переключить язык на этом URL пользователь получает **HTTP 405 Method Not Allowed**, так как у `TemplateUploadView` нет метода `get()`.
- **Рекомендация:**
  - Вывести единый partial/блок отображения `non_field_errors` и ошибок каждого поля (`is-invalid` + `.invalid-feedback`) на всех формах (`profile.html`, `settings.html`, `uploadTemplateModal`).
  - Для `TemplateUploadView` возвращать PRG-редирект (или показывать ошибки прямо внутри открываемого `#uploadTemplateModal` с сохранением корректного GET-URL `/documents/<pk>/`).

#### [FE-004] Потеря параметра `?next=` после входа и некорректный плейсхолдер логина
- **Где:** [templates/accounts/login.html](file:///home/oliver/Projects/Flowdow/templates/accounts/login.html#L51-L72), [apps/accounts/forms.py](file:///home/oliver/Projects/Flowdow/apps/accounts/forms.py#L15-L35)
- **Что происходит (подтверждено в Chrome):**
  1. При открытии защищённой страницы без авторизации (`/mapping/create/`) пользователь перенаправляется на `/accounts/login/?next=/mapping/create/`. Однако форма в `login.html` отправляется на `action="{% url 'accounts:login' %}"` без `<input type="hidden" name="next" value="{{ next }}">`. После успешного входа происходит редирект на `/`, а целевой URL `/mapping/create/` теряется.
  2. `LoginForm` задаёт нелокализуемые английские плейсхолдеры `"Username or Email"` и `"Password"`, хотя вход по email не настроен (стандартный `ModelBackend` аутентифицирует только по `username`), а также не содержит `autocomplete="username"` и `autocomplete="current-password"` (подтверждено DevTools Issue).
  3. Блок ошибок `{% if form.errors %}` в `login.html` заменяет любые ошибки формы одной жёсткой строкой про неверный пароль, скрывая сообщения о неактивной учётной записи или пустых полях.
- **Рекомендация:** Добавить `{% if next %}<input type="hidden" name="next" value="{{ next }}">{% endif %}`, локализовать плейсхолдеры и убрать упоминание Email (либо реализовать вход по email на бэкенде), добавить `autocomplete="username"` / `autocomplete="current-password"`, выводить `form.non_field_errors` и ошибки полей.

#### [FE-005] Неактуальная таблица переменных в конструкторе маппинга и отсутствие редактирования схем
- **Где:** [templates/mapping/create.html](file:///home/oliver/Projects/Flowdow/templates/mapping/create.html#L155-L178), [templates/mapping/create.html](file:///home/oliver/Projects/Flowdow/templates/mapping/create.html#L199-L230), [apps/mapping/views.py](file:///home/oliver/Projects/Flowdow/apps/mapping/views.py#L60-L240), [apps/mapping/services.py](file:///home/oliver/Projects/Flowdow/apps/mapping/services.py#L65-L88)
- **Что происходит (подтверждено в Chrome):**
  1. Скрипт `checkAutoReload()` содержит условие `if (!table) { reloadWithSelection(); }`. После первичного выбора шаблона и источника данных таблица `.table-responsive` появляется в DOM, и **последующее переключение `#id_data_source` или `#id_template` ничего не перезагружает** — интерфейс продолжает показывать колонки старого источника (проверено переключением на `Сотрудники оператора`: URL и список колонок остались от первого набора).
  2. Нажатие кнопки «Обновить переменные» выполняет полный `window.location.href = ...` с передачей `name` и `description` в query string и **безвозвратно сбрасывает** уже выбранные правила в таблице (`col_*`, `def_*`, `req_*`). Если сохранить форму без повторного нажатия «Обновить переменные», сервер обработает новые поля и потеряет/исказит сопоставление.
  3. Справка в правой колонке (`mapping/create.html:174-177`) перечисляет лишь 4 системные переменные из 8 реализованных в `get_system_variables()` (отсутствуют `current_date_iso`, `current_datetime_iso`, `current_month`, `current_day`).
  4. Хотя `MappingService.create_or_update_mapping_config(..., config_id=...)` поддерживает обновление, в UI отсутствует страница редактирования существующей схемы сопоставления.
- **Рекомендация:** Именно здесь (и для динамического предпросмотра строк в мастере генерации) оправдано либо точечное внедрение локально вендоренного **`htmx`**, либо чистый `fetch()`-эндпоинт фрагмента таблицы правил, обновляющий только матрицу без потери введённого имени/описания и совпавших правил. Актуализировать список 8 системных переменных и добавить UI редактирования схемы.

#### [FE-006] Отсутствие политики CSP и блокирующие её inline-скрипты и inline-обработчики
- **Где:** [config/settings.py](file:///home/oliver/Projects/Flowdow/config/settings.py#L309-L340), [templates/mapping/create.html](file:///home/oliver/Projects/Flowdow/templates/mapping/create.html#L155), [templates/mapping/create.html](file:///home/oliver/Projects/Flowdow/templates/mapping/create.html#L199-L230), [templates/generation/wizard.html](file:///home/oliver/Projects/Flowdow/templates/generation/wizard.html#L32), [templates/generation/wizard.html](file:///home/oliver/Projects/Flowdow/templates/generation/wizard.html#L95), [templates/generation/wizard.html](file:///home/oliver/Projects/Flowdow/templates/generation/wizard.html#L149-L167), [templates/500.html](file:///home/oliver/Projects/Flowdow/templates/500.html#L7-L47)
- **Что происходит:**
  - В конфигурации Django не формируется заголовок `Content-Security-Policy` (включая `script-src`, `object-src 'none'`, `base-uri 'none'`, `frame-ancestors 'none'`).
  - Включение строгой CSP (`script-src 'self'`) сломает ключевые сценарии: `mapping/create.html` использует `onclick="reloadWithSelection()"` и inline `<script>`, а `generation/wizard.html` — `onchange="this.form.submit()"`, `onclick="toggleAllRecords(this)"` и inline `<script>`. Также в шаблонах обнаружено **37** inline-атрибутов `style="..."` и один `<style>`-блок (`500.html`).
- **Рекомендация:** Вынести логику `mapping/create.html` и `generation/wizard.html` в модули внутри `static/js/` с `data-*`-атрибутами и `addEventListener`, заменить `style="..."` на классы в `static/css/app.css` и включить базовую строгую CSP (`default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'`).

---

### P2 — Средний приоритет

#### [FE-007] Массовые нарушения доступности форм: orphaned `<label>`, отсутствие `aria-label` и `autocomplete`
- **Где:** [templates/accounts/profile.html](file:///home/oliver/Projects/Flowdow/templates/accounts/profile.html#L19-L36), [templates/accounts/user_form.html](file:///home/oliver/Projects/Flowdow/templates/accounts/user_form.html#L46-L112), [templates/accounts/user_list.html](file:///home/oliver/Projects/Flowdow/templates/accounts/user_list.html#L69-L83), [templates/accounts/user_password_reset.html](file:///home/oliver/Projects/Flowdow/templates/accounts/user_password_reset.html#L38-L46), [templates/audit/list.html](file:///home/oliver/Projects/Flowdow/templates/audit/list.html#L22-L63), [templates/organizations/settings.html](file:///home/oliver/Projects/Flowdow/templates/organizations/settings.html#L18-L65), [templates/mapping/create.html](file:///home/oliver/Projects/Flowdow/templates/mapping/create.html#L119-L134), [templates/generation/wizard.html](file:///home/oliver/Projects/Flowdow/templates/generation/wizard.html#L32-L108)
- **Что подтверждено в Chrome:**
  - Все `<label>` в `profile.html` (**5/5**), `settings.html` (**10/10** — DevTools Issue `No label associated with a form field`), `user_form.html` (**9/9** при создании, **6/6** при редактировании), `user_password_reset.html` (**2/2**), `user_list.html` (**3**) и `audit/list.html` (**6**) написаны **без атрибута `for="{{ field.id_for_label }}"`** (либо у `<select>` фильтров в `user_list.html` и `audit/list.html` вообще отсутствуют `id`). Клик по подписи не фокусирует поле, скринридеры не связывают подпись с контролом.
  - В `mapping/create.html` все динамические поля таблицы (`15` элементов при 5 переменных: `select[name="col_*"]`, `input[name="def_*"]`, `input[name="req_*"]`) и в `generation/wizard.html` селект `mapping_id`, `#masterCheckbox` и чекбоксы `record_ids` не имеют ни `<label>`, ни `aria-label`.
  - В `user_form.html`, `user_password_reset.html`, `profile.html` и `organizations/forms.py` отсутствуют `autocomplete`-атрибуты (`email`, `tel`, `given-name`, `family-name`, `new-password`, `organization`, `url`) — DevTools Issues зафиксировали 4 предупреждения только на `/settings/`.
- **Рекомендация:** Привязать каждый `<label>` через `for="{{ field.id_for_label }}"`, добавить `id`/`for` фильтрам и `aria-label` табличным контролам (`Выбрать все строки`, `Выбрать строку №...`, `Колонка для переменной {{ item.name }}`), а также выставить корректные `autocomplete` в виджетах `forms.py`.

#### [FE-008] Нарушения семантики: отсутствие `<h1>`, дублирующиеся `<nav>` без `aria-label`, иконки без текста и сломанный `.btn-group`
- **Где:** [templates/base.html](file:///home/oliver/Projects/Flowdow/templates/base.html#L21-L38), [templates/components/sidebar.html](file:///home/oliver/Projects/Flowdow/templates/components/sidebar.html#L10-L82), [templates/components/navbar.html](file:///home/oliver/Projects/Flowdow/templates/components/navbar.html#L2-L55), [templates/documents/detail.html](file:///home/oliver/Projects/Flowdow/templates/documents/detail.html#L176-L200), списочные шаблоны
- **Что подтверждено в Chrome:**
  1. **Иерархия заголовков:** Ни на одной стандартной странице нет `<h1>`. Верхняя панель использует `<h5>`, заголовки внутри контента используют `<h4>`, а на `/`, `/accounts/profile/`, `/mapping/create/`, `/settings/` заголовка в `<main>` нет вообще — дерево заголовков состоит из единственного `<h5>` в шапке.
  2. **Ориентиры (Landmarks):** Два элемента `<nav>` (`nav.fd-nav` и `nav.fd-topbar`) не имеют различающих `aria-label`; отсутствуют `<header>` (вместо него используется `<nav class="fd-topbar">` с кнопкой меню и профилем) и skip-link «Перейти к содержимому» к `<main id="main-content">`.
  3. **Кнопки-иконки:** Кнопки и ссылки только с иконками (выход в сайдбаре, `#sidebarToggle` на мобильном, действия в таблицах `user_list.html`, `templates_manager/list.html`, `data_sources/list.html`, `mapping/list.html`, `generation/list.html`) используют только `title="..."` (либо вообще не имеют имени, как `#sidebarToggle`), оставаясь пустыми для клавиатурных пользователей и скринридеров.
  4. **Поломка `.btn-group` в `documents/detail.html:176-200`:** Прямые дочерние `<form class="d-inline">` внутри `.btn-group.btn-group-sm` нарушают CSS-селекторы `.btn-group > .btn`. В Chrome в строке `v2` первая ссылка имеет `32×62 px` и `border-radius: 4px 0 0 4px`, кнопка «Активировать» переносится на две строки (`130.73×62 px`, `border-radius: 6px`), а кнопка архивации имеет размер `42×38 px` и `border-radius: 6px`.
- **Рекомендация:** Сделать заголовок страницы семантическим `<h1>` (визуально стилизованным как `fs-5`/`h4`), обернуть верхнюю панель в `<header class="fd-topbar">` и задать `aria-label` для `<nav class="fd-nav">`, добавить `.visually-hidden-focusable` skip-link, продублировать `title` в `aria-label` (или `.visually-hidden`) у всех иконочных кнопок, а в `documents/detail.html` заменить `.btn-group` с вложенными `<form>` на `d-inline-flex gap-1` (с `text-nowrap`).

#### [FE-009] Недостаточный цветовой контраст (WCAG AA < 4.5:1) в сайдбаре и бейджах
- **Где:** [templates/components/sidebar.html](file:///home/oliver/Projects/Flowdow/templates/components/sidebar.html#L11,L46), [templates/documents/detail.html](file:///home/oliver/Projects/Flowdow/templates/documents/detail.html#L19), [templates/accounts/user_list.html](file:///home/oliver/Projects/Flowdow/templates/accounts/user_list.html#L136-L165), [templates/audit/list.html](file:///home/oliver/Projects/Flowdow/templates/audit/list.html#L116-L122), [templates/generation/list.html](file:///home/oliver/Projects/Flowdow/templates/generation/list.html#L64-L86)
- **Что измерено в Chrome (обычный текст `10.5–12 px`, порог WCAG AA = `4.5:1`):**
  - Заголовки разделов сайдбара «ОПЕРАЦИИ» и «АДМИНИСТРИРОВАНИЕ» (`#64748b` на `#0f172a`): **`3.75:1`** (не проходит AA).
  - Бейджи `.bg-primary-subtle.text-primary` (`#0d6efd` на `#cfe2ff`): **`3.42:1`** (не проходит AA).
  - Бейджи `.bg-success-subtle.text-success` (`#198754` на `#d1e7dd`): **`3.49:1`** (не проходит AA).
  - Элемент `<code>` внутри бейджа slug на `/documents/1/` (`#d63384` на `#f8f9fa`): **`4.27:1`** (не проходит AA).
- **Рекомендация:** Использовать в сайдбаре цвет не темнее `#94a3b8` (`6.1–6.6:1` на `#0f172a`), во всех `-subtle` бейджах заменить `text-primary` / `text-success` / `text-danger` / `text-info` на встроенные в Bootstrap 5.3 классы `text-primary-emphasis`, `text-success-emphasis`, `text-danger-emphasis`, `text-info-emphasis`, а внутри бейджей не оборачивать текст в розовое оформление `<code>` по умолчанию.

#### [FE-010] Модалки внутри таблиц, предупреждение `aria-hidden` при закрытии и автоскрытие ошибок
- **Где:** [templates/accounts/user_list.html](file:///home/oliver/Projects/Flowdow/templates/accounts/user_list.html#L198-L230), [templates/audit/list.html](file:///home/oliver/Projects/Flowdow/templates/audit/list.html#L138-L158), [templates/data_sources/list.html](file:///home/oliver/Projects/Flowdow/templates/data_sources/list.html#L110-L134), [templates/mapping/list.html](file:///home/oliver/Projects/Flowdow/templates/mapping/list.html#L91-L114), [static/js/app.js](file:///home/oliver/Projects/Flowdow/static/js/app.js#L5-L14)
- **Что происходит:**
  1. На всех 4 табличных страницах модальные окна сгенерированы прямо внутри `<td>` внутри `.table-responsive`. При 25 строках на странице в DOM рендерится 25 полных модалок, а вложение `.modal` внутрь скроллируемого контейнера противоречит рекомендациям Bootstrap (риск клиппинга/stacking-context при смене CSS).
  2. При закрытии Bootstrap-модалок Chrome выводит предупреждение: `Blocked aria-hidden on an element because its descendant retained focus` (Bootstrap 5.3.3 проставляет `aria-hidden="true"` до возврата фокуса на триггер).
  3. `app.js` через `setTimeout(..., 5000)` принудительно закрывает **все** `.alert-dismissible`, включая `alert-danger` (ошибки загрузки/генерации). Пользователь не успевает прочитать длинную диагностику, а паузы при наведении/фокусе нет (WCAG 2.2.1 Timing Adjustable).
- **Рекомендация:** Вынести модалки за пределы таблиц (или перейти к одной переиспользуемой модалке / нативному `<dialog>` с заполнением через `data-*`), снимать фокус перед `aria-hidden` на событии `hide.bs.modal`, и **не** автозакрывать `alert-danger` / `alert-warning` (либо добавить паузу по hover/focus).

#### [FE-011] Пробелы в локализации (`i18n` RU/EN), рассинхрон `.po`/`.mo` и эмодзи-флаги на Windows
- **Где:** [apps/core/views.py](file:///home/oliver/Projects/Flowdow/apps/core/views.py#L30), [locale/en/LC_MESSAGES/django.po](file:///home/oliver/Projects/Flowdow/locale/en/LC_MESSAGES/django.po), [locale/ru/LC_MESSAGES/django.mo](file:///home/oliver/Projects/Flowdow/locale/ru/LC_MESSAGES/django.mo), [templates/500.html](file:///home/oliver/Projects/Flowdow/templates/500.html), [templates/components/navbar.html](file:///home/oliver/Projects/Flowdow/templates/components/navbar.html#L25,L36), [templates/accounts/login.html](file:///home/oliver/Projects/Flowdow/templates/accounts/login.html#L23,L34), [templates/components/pagination.html](file:///home/oliver/Projects/Flowdow/templates/components/pagination.html#L6), [templates/generation/wizard.html](file:///home/oliver/Projects/Flowdow/templates/generation/wizard.html#L69,L127), [templates/documents/detail.html](file:///home/oliver/Projects/Flowdow/templates/documents/detail.html#L89,L239)
- **Что подтверждено проверкой каталогов и Chrome:**
  1. `DashboardView` ([apps/core/views.py](file:///home/oliver/Projects/Flowdow/apps/core/views.py#L30)) жёстко задаёт `"title": "Dashboard"` без `_("...")` — в русском интерфейсе шапка главной страницы отображает английское слово `Dashboard`.
  2. Более 35 строк из `templates/` и `apps/*/views.py` отсутствуют в скомпилированном английском каталоге `locale/en/LC_MESSAGES/django.mo`: в том числе flash-сообщения `apps/accounts/views.py` (в Chrome после входа под EN отобразилось русское `"Добро пожаловать, audit_admin!"`), все тексты в `403.html` и `404.html`, `"страница"` в `pagination.html`, `"Завершено с ошибками"` и `"Предупреждение пакета"` в `generation/list.html` и `generation/detail.html`, а также сообщения ошибок RBAC в `data_sources`, `mapping`, `generation`, `documents`, `organizations`.
  3. `locale/ru/LC_MESSAGES/django.mo` (518 байт, от 22 ноя) не соответствует обновлённому `django.po` (57 КБ, от 29 ноя; 1 fuzzy, 418 пустых записей).
  4. `templates/500.html` написан исключительно на русском (`lang="ru"`).
  5. В ряде шаблонов предложения разорваны между несколькими `{% trans %}` (например, `{% trans "Показаны первые 100 строк. Для генерации всех" %} {{ ... }} {% trans "строк набора отметьте флаг ниже:" %}`), что нарушает согласование и порядок слов при переводе вместо `{% blocktrans %}`.
  6. В `navbar.html` и `login.html` используются Unicode-эмодзи флагов (`🇷🇺`, `🇬🇧`), тогда как в `setup.html` — текстовые коды (`RU`, `EN`). На целевой платформе Windows / Edge WebView2 шрифт Segoe UI Emoji не отображает цветные флаги стран, подставляя буквенные пары `RU`/`GB`.
- **Рекомендация:** Обернуть `"title": _("Панель управления")` в `DashboardView`, прогнать `makemessages`/`compilemessages` для `en` и `ru` и доперевести все недостающие строки, заменить составные `{% trans %}` на `{% blocktrans %}`, унифицировать переключатель языка через единый partial с `RU` / `EN` без эмодзи-флагов.

#### [FE-012] Непрозрачность ограничений в мастере генерации и рассинхрон RBAC-метрик дашборда
- **Где:** [templates/generation/wizard.html](file:///home/oliver/Projects/Flowdow/templates/generation/wizard.html#L32,L98-L135), [apps/core/services.py](file:///home/oliver/Projects/Flowdow/apps/core/services.py#L27-L49), [templates/core/dashboard.html](file:///home/oliver/Projects/Flowdow/templates/core/dashboard.html#L7-L55)
- **Что подтверждено в Chrome:**
  1. В мастере генерации таблица молча обрезает колонки после 5-й (`headers|slice:":5"`) без индикатора скрытых столбцов; `<select name="mapping_id">` с `onchange="this.form.submit()"` вызывает перезагрузку страницы прямо при клавиатурной прокрутке; чекбокс `#selectAllEntireDs` (при `row_count > 100`) не отключает/не синхронизирует индивидуальные чекбоксы строк, создавая неоднозначность того, что будет отправлено.
  2. На главной странице `/` `DashboardService.get_metrics` передаёт общие по организации счётчики `total_data_sources` (в тесте = `2`) и `total_templates` для всех ролей:
     - `OPERATOR` видит в KPI-карточке `ИСТОЧНИКИ ДАННЫХ: 2`, хотя в разделе `/data-sources/` у него доступен только `1` собственный набор;
     - `VIEWER` видит карточки `ИСТОЧНИКИ ДАННЫХ: 2` и `ЗАПУСКИ ГЕНЕРАЦИЙ: 0`, хотя не имеет прав доступа ни к источникам данных, ни к генерации (`/data-sources/` возвращает `403`).
- **Рекомендация:** Вывести в `wizard.html` пометку о скрытых колонках (`+N колонок`), убрать авто-submit по `onchange` (рядом уже есть кнопка «Загрузить данные») и отключать чекбоксы строк при активном `#selectAllEntireDs`. На дашборде скрывать карточки, к которым у роли нет доступа (`can_manage_data_sources`, `can_generate_documents`), и для `OPERATOR` считать `total_data_sources` через `scope_data_sources(...)`.

---

### P3 — Низкий приоритет / Технический долг

#### [FE-013] Дублирование `<title>`, 404 на `/favicon.ico`, несуществующий класс `.font-sans-serif` и косметические дефекты
- **Двойной суффикс `<title>`:** В [templates/base.html](file:///home/oliver/Projects/Flowdow/templates/base.html#L7) уже добавляется `— {{ APP_NAME }}`, но 21 дочерний шаблон повторно дописывает `— Flowdow` или `— {{ APP_NAME }}` в `{% block title %}`, из-за чего вкладка браузера показывает `Панель управления — Flowdow — Flowdow`.
- **Отсутствует `<link rel="icon">`:** Каждый заход на страницу в Chrome сопровождается 404-ошибкой сети и консоли на `GET /favicon.ico`. Достаточно добавить локальный SVG-favicon в `static/` и `<link rel="icon">`.
- **Несуществующий CSS-класс `.font-sans-serif`:** В [templates/generation/list.html](file:///home/oliver/Projects/Flowdow/templates/generation/list.html#L59,L119) используется класс `font-sans-serif`, которого нет ни в Bootstrap 5.3.3, ни в `app.css` — названия схем и empty-state в таблице остаются моноширинными.
- **Типографика KPI и пустая страховка FK:** В [templates/mapping/detail.html](file:///home/oliver/Projects/Flowdow/templates/mapping/detail.html#L72,L84) длинные имена шаблона и источника выводятся классом `.fd-stat-number` (`1.75rem`) с `max-width: 140px`, что вызывает жёсткое обрезание, а в [templates/data_sources/detail.html](file:///home/oliver/Projects/Flowdow/templates/data_sources/detail.html#L75) этим же классом выводится слово «Готов». В [templates/templates_manager/list.html](file:///home/oliver/Projects/Flowdow/templates/templates_manager/list.html#L98) отсутствует проверка `{% if template.document_type %}`, присутствующая на строке 44.
- **Предупреждения и дублирование:** `URLField` в [apps/organizations/forms.py](file:///home/oliver/Projects/Flowdow/apps/organizations/forms.py#L19) вызывает `RemovedInDjango60Warning` (`assume_scheme`); разметка переключателя языка дублируется в 3 шаблонах (`navbar.html`, `login.html`, `setup.html`); в `static/css/app.css` используются `transition: all` без `@media (prefers-reduced-motion: reduce)` и отсутствуют явные стили `:focus-visible` для тёмного сайдбара.

---

## 3. Оценка архитектуры фронтенда и целесообразности новых инструментов

Текущая архитектура **Django SSR + локальный Bootstrap 5.3.3 + Vanilla JS** полностью оправдана для on-premise / air-gapped B2B-инструмента и соответствует принципу KISS: она не требует Node.js-пайплайна сборки, быстро работает через WhiteNoise и легко поддерживается backend-разработчиками. Переписывать проект на SPA (React/Vue) или добавлять сборщик (Vite/Webpack) **нецелесообразно**.

Вместе с тем, в двух конкретных сценариях чистый full-page SSR создаёт заметное трение UX:
1. **Конструктор маппинга (`/mapping/create/` и будущий edit):** обновление матрицы переменных и колонок при смене шаблона или источника данных без перезагрузки страницы и потери заполненных полей (`FE-005`).
2. **Мастер генерации и асинхронный прогресс (`/generation/wizard/`, `/generation/<id>/`):** фильтрация/пагинация таблицы записей (сейчас жёстко ограничена первыми 100 строками) и live-polling статуса пакета на будущее (Roadmap Phase 7–8).

**Рекомендация по инструментарию:** В обоих этих местах достаточно либо 30–50 строк чистого `fetch()` к Django partial-view, либо подключения **одного локально вендоренного файла `htmx.min.js`** (~14 КБ gzip, без Node-сборки, 100% совместимость с offline-тестом и строгой CSP при выносе атрибутов/конфига). Для всех остальных разделов (CRUD типов документов, списки, аудит, профиль, настройки, пользователи) достаточно исправления HTML-шаблонов, `static/css/app.css` и модульного Vanilla JS в `static/js/`.

---

## 4. Приоритизированный план исправлений

1. **Волна 1 — Блокеры сценариев и безопасности (P1):**
   - Исправить `data-bs-dismiss="modal"` в `templates/data_sources/list.html` (`FE-002`).
   - Исправить редирект `?next=`, плейсхолдеры и `autocomplete` на странице входа (`FE-004`).
   - Добавить вывод `non_field_errors` и ошибок полей в `profile.html`, `settings.html` и `uploadTemplateModal` + исправить POST-перерисовку загрузки шаблона (`FE-003`).
   - Перевести мобильный сайдбар на Bootstrap `offcanvas-md` с очисткой `app.js` (`FE-001`).
   - Исправить автообновление матрицы в `mapping/create.html` и вынести все inline-скрипты/обработчики во внешние `static/js/` с подготовкой `Content-Security-Policy` (`FE-005`, `FE-006`).
2. **Волна 2 — Доступность WCAG AA, i18n и UX-консистентность (P2):**
   - Проставить `for="{{ field.id_for_label }}"`, `aria-label` и `autocomplete` во всех формах и табличных контролах (`FE-007`).
   - Выстроить иерархию `<h1>`–`<h2>`, заменить `<nav class="fd-topbar">` на `<header>`, добавить skip-link, `aria-label` на `<nav>`, доступные имена иконочным кнопкам и починить `.btn-group` в `documents/detail.html` (`FE-008`).
   - Повысить контрастность сайдбара и `-subtle` бейджей через `text-*-emphasis` (`FE-009`).
   - Вынести модалки из `<td>`, устранить warning `aria-hidden`, отключить автоскрытие `alert-danger` (`FE-010`).
   - Обновить `DashboardView`, доперевести и пересобрать `locale/en` и `locale/ru` (`django.mo`), заменить составные `{% trans %}` на `{% blocktrans %}`, убрать эмодзи-флаги (`FE-011`).
   - Синхронизировать `wizard.html` и RBAC-счётчики дашборда (`FE-012`).
3. **Волна 3 — Полировка и автотесты (P3):**
   - Убрать двойной `— Flowdow`, добавить локальный `favicon`, удалить `.font-sans-serif`, вынести inline `style=` в `app.css`, добавить `prefers-reduced-motion` (`FE-013`).
   - Закрепить проверки в `pytest`: наличие `<label for>`, отсутствие невалидного `data-bs-toggle="modal"` на `.btn-close`, сохранение `?next=` при логине, рендер ошибок в `profile`/`settings`, отсутствие двойного `— Flowdow` в `<title>` и полноту `.mo`-переводов.

