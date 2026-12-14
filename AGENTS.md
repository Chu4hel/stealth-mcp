# AGENTS.md

## Назначение

`browser-stealth-mcp` предоставляет MCP-инструменты для последовательной работы с Chromium через Playwright и интеграцию `browser-stealth`.

## Архитектура

- `core/` — общие модели, контракты, ошибки и модели локаторов.
- `config/` — загрузка настроек и политики URL.
- `browser/` — база адаптера `base.py` (оркестрация поверх протокола и миксины `playwright_capabilities.py`, `playwright_assertions.py`, `playwright_tabs.py`, `playwright_actions.py`, `playwright_input.py`, `playwright_waits.py`, `session_state.py` — cookies и storage, `extract_mixin.py` — декларативное извлечение), бэкенды `playwright_backend.py`/`drivers/nodriver_backend.py`, подключение, прокси и выравнивание гео, сборка `fingerprint_chromium.py`, локаторы, vision, search и файловая политика.
- `browser/extract_*.py` — `browser_extract`: фиксированный JS (`extract_script.py`) по схеме `core/extract_models.py`, локале-осознанный разбор чисел, цен и дат (`extract_numbers.py`, `extract_dates.py`) и приведение значений (`extract_values.py`). Модель не пишет JavaScript.
- `browser/drivers/` — драйверы движков: `PlaywrightDriver` лежит в `browser/playwright_adapter.py` (адаптер — в `browser/playwright_backend.py`, вспомогательное — в `browser/playwright_support.py`), `NodriverDriver` — в `browser/drivers/nodriver.py` (адаптер — в `browser/drivers/nodriver_backend.py`, cookies и ввод — в `nodriver_cookies.py`, `nodriver_input.py`, локаторы, профиль и диалоги — в `nodriver_locators.py`, `nodriver_profile.py`, `nodriver_dialogs.py`). Драйвер — единственное место, где код знает про конкретный движок; всё остальное работает через протокол `browser/driver.py` (типы — `browser/driver_types.py`, локаторы — `browser/driver_locators.py`, диалоги и скачивания — `browser/driver_dialogs.py`).
- `services/` — валидация браузерных операций (`service.py`, действия — `action_operations.py`) и расширенных возможностей.
- `tasks/` — устойчивая SQLite-очередь, worker и публичный фасад.
- `scenarios/` — модели, runner, хранение и рендеринг отчётов.
- `parallel/` — изолированное выполнение сценариев и хранение агрегированных результатов.
- `observability/` — метрики, безопасная трассировка и редактирование секретов.
- `maintenance/` — очистка каталога состояния: устаревшие скриншоты, трейсы, загрузки, отчёты, параллельные прогоны и кэш профиля (`state_cleanup.py`), профили с куками не удаляются.
- `mcp/` — регистрация MCP-инструментов, состояние сервера и аннотации.
- `chutils` предоставляет логирование, атомарную запись файлов и UTC-время.

Зависимости направлены от `mcp/` к прикладным подпакетам, затем к `browser/`, `config/` и `core/`. Внутри подпакета используются относительные импорты, между подпакетами — абсолютные.

## Бэкенды

- Настройка `browser_backend` (env `BROWSER_STEALTH_MCP_BROWSER_BACKEND`) выбирает драйвер: `playwright` (по умолчанию) или `nodriver`.
- Адаптер создаётся только через `browser/factory.py: create_adapter`.
- Матрица возможностей — `browser/factory.py: CAPABILITIES`. nodriver не поддерживает вложенные фреймы, скачивание по клику, кадры WebGL-канваса и подключение к внешнему Chromium; такие вызовы завершаются `BrowserMcpError` с понятным текстом.
- Новая возможность сначала добавляется в протокол `browser/driver.py`, затем реализуется в каждом драйвере и отражается в матрице.
- Политику JS-диалогов задаёт MCP (`attach_dialogs` + `dialog_default_action`), поэтому автообработчик `browser-stealth` отключён через `launch_nodriver(auto_accept_dialogs=False)`.
- `fingerprint_chromium=true` переключает запуск на сборку fingerprint-chromium: бинарник ищется через библиотеку, установка — `browser-stealth-mcp --install-fingerprint-chromium`.

## Виртуальный курсор

- В видимом браузере (`headless=false` или attach к внешнему Chromium) каждая страница получает виртуальный курсор мыши; он двигается к точке клика, наведения и ввода текста.
- Курсор берётся из библиотеки `browser_stealth.humanize.virtual_cursor.VirtualCursor` (`install`/`move_to`/`remove`). Где библиотека не умеет нужного, MCP добавляет собственные JS-инъекции — они собраны в `browser/playwright_tabs.py`.
- Для собственного headless-браузера курсор не создаётся; при `close()` все курсоры удаляются со страниц.
- Внешний вид: форма Phosphor `cursor-fill` высотой 18 px с остриём в точке клика, след скрыт; позиция запоминается в `sessionStorage` и восстанавливается после загрузки документа, зависший контроллер сбрасывается перед установкой.
- Чего не хватает в библиотеке и что стоит перенести в неё — `docs/browser-stealth-diary.md`.

## Время жизни браузера

- Браузер живёт всё время работы MCP-сервера: `browser_launch` ленив и идемпотентен, между вызовами инструментов сессия не пересоздаётся, а закрывается только при `browser_close` или завершении сервера.
- Сторож простоя (`browser/idle_watchdog.py`) закрывает браузер после `idle_timeout_seconds` без обращений (по умолчанию 300, `0` выключает); отсчёт сбрасывает `ActivityLock` — блокировка, через которую проходит каждая операция адаптера.

## Проверки

- `uv sync`
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run mypy src`
- `uv run pytest -q` (покрытие statements и ветвлений не ниже 80%)
- `uv run chutils dev ai-lint --strict`

## Соглашения

- Python 3.11+, строгая типизация и русскоязычные сообщения об ошибках.
- Браузерные операции выполняются последовательно.
- Секреты не попадают в логи, статусы и публичные результаты задач.
- Cookie и storage доступны на обоих бэкендах; значения cookie и хранилищ возвращаются модели, но не пишутся в события и метрики.
- При attach сервер считает вкладки, открытые до подключения, пользовательскими: он их не закрывает и не переключает в них фокус. Свои вкладки ограничены `max_tabs` (по умолчанию 7) и закрываются при завершении сессии.
- Локальный `.env` не коммитить.
