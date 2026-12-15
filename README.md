# stealth-mcp-server

MCP-сервер для браузерной автоматизации ИИ-агентов: последовательная работа с Chromium через **Playwright** или **nodriver**, интеграция [`browser-stealth`](https://pypi.org/project/browser-stealth/), декларативное извлечение данных, скрипты-сценарии и наблюдаемость.

> Пакет на PyPI называется [`stealth-mcp-server`](https://pypi.org/project/stealth-mcp-server/). Имена `browser-stealth-mcp` и `stealth-mcp` PyPI отклоняет: он сравнивает имена после удаления разделителей и замены похожих букв, поэтому `browser-stealth-mcp` совпадает с `browserstealthmcp`, а `stealth-mcp` — с `stealthmcp`. Консольные команды — `stealth-mcp-server`, `stealth-mcp` и `browser-stealth-mcp` (все три ставит пакет), Python-модуль `browser_stealth_mcp` и переменные окружения не переименованы.

Сервер держит один браузер на всё время работы: `browser_launch` ленив и идемпотентен, между вызовами инструментов сессия не пересоздаётся, а закрывается по `browser_close`, сторожу простоя или завершению сервера.

---

## Возможности

- **60 MCP-инструментов**: навигация, DOM-снимки и поиск локаторов, клики/ввод/скролл с человекоподобной эмуляцией, вкладки, куки и storage, загрузка и скачивание файлов, OCR-поиск по скриншоту.
- **Два движка** — `playwright` (по умолчанию) и `nodriver`; матрица возможностей и понятные ошибки для неподдерживаемых операций.
- **Антидетект**: fingerprint-chromium со сборкой флагов по гео/локали/железу, прокси с выравниванием гео, виртуальный курсор в видимом браузере.
- **Декларативное извлечение** (`browser_extract`): фиксированный JS по схеме, локале-осознанный разбор чисел, цен и дат — модель не пишет JavaScript.
- **Сценарии и очередь**: валидация и запуск сценариев, повторное воспроизведение, устойчивая SQLite-очередь `browser_task_*` с ретраями.
- **Параллельный запуск** изолированных сессий (`browser_parallel_*`) и **наблюдаемость**: метрики, безопасная трассировка, редактирование секретов в логах.
- **Профили**: сохранение и загрузка cookies/storage, подключение к уже запущенному Chromium по CDP.

## Требования

- Python 3.11+
- Chromium для Playwright: `playwright install chromium` (для `uvx`-запуска: `uvx --from playwright playwright install chromium`)
- Опционально:
  - Chrome или Edge — для `BROWSER_STEALTH_MCP_BROWSER_CHANNEL=chrome|msedge` или подключения к внешнему Chromium;
  - [Tesseract](https://github.com/UB-Mannheim/tesseract/wiki) — для `browser_vision_locate` и `BROWSER_STEALTH_MCP_VISION_FALLBACK=true`;
  - сборка fingerprint-chromium — `stealth-mcp --install-fingerprint-chromium`; качается с GitHub Releases в системный каталог: `%LOCALAPPDATA%/fingerprint-chromium` на Windows, `~/.local/share/fingerprint-chromium` на POSIX.

## Установка

Разовый запуск без установки:

```bash
uvx stealth-mcp-server --check
```

Постоянная установка CLI:

```bash
uv tool install stealth-mcp-server
# либо
pip install stealth-mcp-server
```

Из исходников:

```bash
git clone https://github.com/Chu4hel/stealth-mcp.git
cd stealth-mcp
uv pip install .
stealth-mcp --check
```

Для разработки самого проекта достаточно `uv sync` — `browser-stealth` ставится из PyPI:

```bash
uv sync
uv run stealth-mcp --check
```

Чтобы проверить правки самой библиотеки, поставьте её локально поверх: `uv pip install -e ../browser-stealth`.

`--check` проверяет конфигурацию и печатает список зарегистрированных инструментов — удобно, чтобы убедиться, что сервер стартует.

## Подключение к ИИ-агенту

Сервер работает по `stdio`. Пример конфигурации MCP-клиента (Claude Desktop, Cursor, VS Code и другие) — в [`examples/mcp-config.json`](examples/mcp-config.json):

```json
{
  "mcpServers": {
    "browser-stealth": {
      "command": "uvx",
      "args": ["stealth-mcp-server"],
      "env": {
        "BROWSER_STEALTH_MCP_HEADLESS": "false"
      }
    }
  }
}
```

Если пакет установлен как инструмент, вместо `uvx` можно указать `stealth-mcp` (или `stealth-mcp-server`, или `browser-stealth-mcp`) в `command` без аргументов.

## Настройка

Настройки читаются из переменных окружения с префиксом `BROWSER_STEALTH_MCP_` и из `.env` (свой файл — флагом `--env-file path/to/.env`). Значения по умолчанию рассчитаны на безопасный локальный запуск.

| Переменная | По умолчанию | Назначение |
| --- | --- | --- |
| `HEADLESS` | `true` | Запуск без окна; видимый режим включает виртуальный курсор |
| `BROWSER_BACKEND` | `playwright` | Движок: `playwright` или `nodriver` |
| `BROWSER_CHANNEL` | — | `chromium`, `chrome`, `msedge` |
| `CONNECTION_MODE` | `launch` | `launch`, `attach` (к внешнему Chromium) или `auto` |
| `CDP_ENDPOINT` | — | CDP-адрес внешнего браузера |
| `FINGERPRINT_CHROMIUM` | `false` | Использовать сборку fingerprint-chromium |
| `PROXY_SERVER` | — | Прокси `http://user:pass@host:port` |
| `PROXY_GEO_ALIGN` | `false` | Подгонять таймзону и локаль под гео прокси |
| `STATE_DIR` | `~/.browser-stealth-mcp` | Профили, скриншоты, трейсы, отчёты |
| `STATE_RETENTION_DAYS` | `7` | Возраст артефактов для `--clean-state`; `0` отключает очистку |
| `ALLOWED_DOMAINS` | — | Белый список доменов, остальные блокируются |
| `ALLOW_EVALUATE` | `false` | Разрешить `browser_evaluate` |
| `ACCEPT_DOWNLOADS` | `false` | Разрешить `browser_download` |
| `ALLOW_UPLOADS` | `false` | Разрешить `browser_upload` |
| `FILE_ACCESS_ROOTS` | — | Каталоги, доступные для чтения/записи файлов |
| `MAX_TABS` | `7` | Предел собственных вкладок |
| `IDLE_TIMEOUT_SECONDS` | `300` | Закрыть браузер после простоя (`0` — выключить) |
| `HUMANIZE` | `true` | Человекоподобные движения и ввод |
| `MAX_PARALLEL` | `2` | Параллельные сессии `browser_parallel_run` |
| `LOG_LEVEL` | `INFO` | Уровень логирования |

Полный список полей — `src/browser_stealth_mcp/config/settings.py`.

## Инструменты

| Группа | Инструменты |
| --- | --- |
| Сессия | `browser_launch`, `browser_close`, `browser_status`, `browser_page_kind` |
| Навигация и наблюдение | `browser_navigate`, `browser_back`, `browser_forward`, `browser_reload`, `browser_snapshot`, `browser_find`, `browser_text`, `browser_links`, `browser_search` |
| Действия | `browser_click`, `browser_type`, `browser_press`, `browser_select`, `browser_scroll`, `browser_hover`, `browser_drag`, `browser_drag_offset`, `browser_assert` |
| Ожидание | `browser_wait` |
| Вкладки | `browser_tab_new`, `browser_tabs`, `browser_tab_select`, `browser_tab_close`, `browser_frame_select` |
| Данные | `browser_cookies_get`, `browser_cookies_set`, `browser_storage_get`, `browser_storage_set`, `browser_extract`, `browser_evaluate` |
| Профили | `browser_profile_save`, `browser_profile_load` |
| Файлы | `browser_upload`, `browser_download`, `browser_screenshot`, `browser_canvas_frames` |
| Диалоги | `browser_dialog_handle` |
| Vision и OCR | `browser_vision_locate`, `browser_locator_resolve` |
| CAPTCHA | `browser_captcha_detect`, `browser_captcha_solve_turnstile` |
| Задачи | `browser_task_submit`, `browser_task_get`, `browser_task_result`, `browser_task_cancel`, `browser_task_list`, `browser_queue_status` |
| Сценарии | `browser_scenario_validate`, `browser_scenario_run`, `browser_scenario_get`, `browser_scenario_replay` |
| Параллельно | `browser_parallel_run`, `browser_parallel_get` |
| Наблюдаемость | `browser_traces`, `browser_trace_get`, `browser_metrics` |

## Типичный сценарий

1. `browser_launch` — поднять браузер с нужными настройками.
2. `browser_navigate` → `browser_snapshot` — перейти и получить пронумерованное дерево интерфейса.
3. `browser_click` / `browser_type` по идентификаторам из снимка.
4. `browser_extract` — вытащить данные по схеме, без написания JS.
5. `browser_profile_save` — сохранить куки и storage, если сессия нужна позже.

## Обслуживание каталога состояния

Каталог `STATE_DIR` растёт за счёт скриншотов, трассировок, скачанных файлов, отчётов и профилей параллельных запусков. Очистка удаляет их по возрасту, не трогая профиль браузера и очередь задач:

```bash
stealth-mcp --clean-state --older-than 7 --dry-run   # посмотреть
stealth-mcp --clean-state --older-than 7             # удалить
stealth-mcp --clean-profile-cache --dry-run          # кэш Chromium в профиле
```

- `--clean-state` — скриншоты, трейсы, загрузки, отчёты, каталоги параллельных прогонов старше `--older-than` дней (по умолчанию `STATE_RETENTION_DAYS`, `0` выключает)
- `--clean-profile-cache` — `Cache`, `Code Cache`, `GPUCache`, `ShaderCache`, `Service Worker/CacheStorage` внутри профиля; куки и логины остаются
- `--dry-run` — показать объём и число файлов без удаления
- профили полностью и `tasks.sqlite3` не удаляются никогда

## Безопасность

Сервер работает на локальной машине и по умолчанию ограничен: `browser_evaluate`, загрузка и скачивание файлов выключены, доступ к файлам вне `FILE_ACCESS_ROOTS` запрещён, посторонние домены и приватные сети блокируются при заданных `ALLOWED_DOMAINS` / `BLOCK_PRIVATE_NETWORKS`. Секреты и содержимое куки не попадают в события, метрики и трассировки. Подключение к внешнему Chromium (`CONNECTION_MODE=attach`) не закрывает пользовательские вкладки, открытые до подключения.

## Разработка

```bash
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest -q
```

Тесты покрывают statement и branch не ниже 80% (сейчас 87%).

## Лицензия

MIT — см. [LICENSE](LICENSE).
