# Дневник `browser-stealth`

Наблюдения по работе над `browser-stealth-mcp`, которые касаются самой библиотеки:
чего в ней не хватает, что MCP приходится дублировать, что логичнее перенести внутрь.
Это нужно не только этому MCP: в те же места упрётся любая автоматизация на
`browser-stealth` — canvas-интерфейсы, attach к живому браузеру, стабильные снимки.

Сверялось с установленной `browser-stealth 0.6.0` (`pyproject.toml:7` — `>=0.6.0`).
Формат записи: что выяснилось → как обошлись в MCP → что предложить библиотеке.
Новые записи добавляются сверху, по датам.

## 2026-12-06. Переход на 0.6.0: диалоги и аддитивный API

- Публичный API, который использует MCP (`launch_nodriver`, `async_click`, `async_type_text`,
  `async_scroll_to`, `apply_antidetect_playwright`, `get_browser_launch_args`,
  `sanitize_browser_args`, `resolve_profile_dir`, `discover_active_cdp_endpoint`,
  `ensure_local_no_proxy`, `ProxyConfig`, `parse_proxy`, `get_playwright_proxy`,
  `BrowserProfile`, `ProfileManager`, `AntidetectConfig`, `inspect.find/snapshot/screenshot`,
  `VirtualCursor`), в 0.6.0 не менялся — диф сигнатур пустой, все 376 тестов и mypy проходят.
- Единственное ломающее поведение: `launch_nodriver` получил `auto_accept_dialogs=True`
  по умолчанию (`launchers/nodriver.py:102`) и вешает `enable_auto_dialog_handler` на
  стартовую вкладку и на каждую новую (`launchers/_nodriver_tabs.py:222`). Обработчик
  всегда принимает диалог (`humanize/page/dialogs.py:201`), а MCP держит собственную
  политику: `handle_dialog` в `playwright_capabilities.py:317` вызывает
  `attach_dialogs`, и `NodriverDialogsMixin` решает по `DialogChoice`. Два обработчика на
  одно событие `JavascriptDialogOpening`: библиотечный срабатывает раньше, решение агента
  (`dismiss`, `prompt_text`) теряется, а второй вызов `handle_java_script_dialog` падает
  на уже закрытом диалоге.
  MCP: `launch_nodriver(..., auto_accept_dialogs=False)` в `drivers/nodriver.py:134`,
  тест `test_driver_lifecycle_and_navigation` это фиксирует.
- Что забрано из 0.6.0:
  - `align_proxy_with_antidetect` (+ `resolve_proxy_geo_online` по требованию) —
    `browser/proxy_config.py:antidetect_config`. Явные `timezone_id`/`locale` из настроек
    имеют приоритет: библиотека заполняет только пустые поля. Онлайн-гео включается
    отдельно (`proxy_geo_online`), потому что это сетевой запрос на старте.
  - `discover_fingerprint_chromium_executable` / `build_fingerprint_chromium_args` /
    `install_fingerprint_chromium` — `browser/fingerprint_chromium.py`, флаг
    `--install-fingerprint-chromium` в CLI, настройки `fingerprint_chromium` и
    `fingerprint_chromium_path`. Обычный `browser_executable` как fingerprint-сборка
    намеренно не принимается: он не подменяет отпечаток на уровне движка.
  - `enable_auto_dialog_handler` не используется: решение по диалогу в библиотеке
    фиксировано при установке, а установка идемпотентна, поэтому политику агента
    (`accept`/`dismiss` + `prompt_text`) через него не переключить. Вместо этого у MCP
    уже есть `_dialog_action` на каждую вкладку, и его значение по умолчанию вынесено
    в настройку `dialog_default_action` (`dismiss`), чтобы диалог не блокировал страницу.
  - Переопределение User-Agent через CDP теперь передаёт `userAgentMetadata`, поэтому
    `Sec-Ch-Ua*` согласованы с `navigator.userAgentData`. Для нас это исправление:
    `playwright_connection.py` задаёт `user_agent` в launch-опциях.
- Живая проверка на 0.6.0 вскрыла два блокера nodriver-бэкенда (не связаны с 0.6.0):
  - `nodriver.Tab` определяет `__eq__` без `__hash__`, поэтому `page in self._page_ids`
    в `playwright_tabs.py:130` падал с `unhashable type: 'Tab'` — бэкенд не запускался
    вовсе. Ключ заменён на `id(page)`, объект живёт в `_pages`.
  - `Browser.stop()` в nodriver 0.50.99 синхронный и лишь планирует закрытие, поэтому
    `await self._browser.stop()` падал с `'NoneType' object can't be awaited`.
    `drivers/nodriver.py:_stop_browser` предпочитает `aclose()` и терпит обе версии API.

## 2026-12-01. Действие с проверкой результата

- Нет примитива «сделал действие → узнал, изменилось ли что-то». Библиотека умеет ждать
  только заранее известное состояние: `humanize/page/ready.py:114` — `wait_for_page_ready`
  (readyState, селекторы, Turnstile), `testing/recorder.py:134` — `poll` и `:391` —
  `wait_for_finish` (лог HUD-рекордера, а не состояние страницы), `captcha.py:314` —
  `wait_for_manual_captcha_resolution` (ждать человека). Ответа «приняли/отклонили» нет.
  Обход в MCP: `browser/playwright_assertions.py:43` — `assert_expectation`, но он требует
  известного ожидания (`visible`/`hidden`/`url`/`title`/`count`/`text`/`value`/`attribute`).
  Когда ожидаемого значения не знаешь, различить сработавшее и несработавшее нажатие нечем.
- Инцидент (капча «I'm Not a Robot», уровень 4, кнопка `#captcha-verify-button`): при отказе
  на 250–300 мс на кнопку вешается класс `verify-button-wrong`, после чего всё возвращается
  в точности к прежнему виду. `MutationObserver` за это время видит ровно две записи
  (`class` added, `class` removed); сетка плиток не меняется вообще (0–1 пиксель разницы),
  изменения — только в прямоугольнике кнопки (765,640–848,680 на странице 1249×1277).
  Отсюда два требования: слежение быстрее длительности реакции и охват всего экрана,
  а не одной области.
  Обход в MCP: покадровая съёмка вокруг действия (кадр каждые 40 мс, диф полного экрана
  и текста уровня) и разбор DOM-мутаций. Важная деталь — снимать надо с `freeze=False`:
  `browser/screenshot.py` по умолчанию замораживает `requestAnimationFrame` и CSS-анимации,
  и короткоживущий отклик в такой кадр не попадёт.
- Библиотеке:
  - `expect.change(tab, action, *, timeout=2.0, sample_interval=0.04)` — снимок отпечатка
    (URL, title, digest DOM-поддерева, видимый текст, хэш области экрана) до действия, затем
    быстрое слежение до первого изменения; возвращает
    `{changed, what: [...], transient: bool, duration_ms}`. `transient=True` — изменение
    откатилось, как класс `verify-button-wrong`.
  - `expect.marker(tab, selector=None, class_name=None, text=None, timeout=...)` — дождаться
    маркера «успех/ошибка» и вернуть его как факт, а не как исключение.
  - Мутационный обход (`MutationObserver`) в API библиотеки отсутствует; для коротких
    откликов он надёжнее поллинга и должен быть частью того же примитива.

## 2026-12-01. Снимки: элемент и стабильный кадр

- Единого API снимка нет: `browser_stealth.inspect.screenshot` работает только с
  вкладкой, у которой есть `save_screenshot` (nodriver), параметров `clip`/`selector`
  нет (`inspect/_screenshot.py:13-19`). Для Playwright снимать приходится через
  `page.screenshot` напрямую. Обёртка MCP для локального OCR вообще игнорирует kwargs
  (`drivers/nodriver.py:69-79`) — значит, все варианты снимка живут выше по стеку.
  Обход в MCP: `browser/playwright_screenshot.py:34-38` — `page.screenshot(clip=...)` с
  прямоугольником в координатах документа; `browser/drivers/nodriver.py:439-448` —
  `Page.captureScreenshot(clip=Viewport, captureBeyondViewport=True)` через CDP.
  Библиотеке: `inspect.screenshot(tab, *, selector=..., clip=..., freeze=...)` для обоих
  бэкендов; `clip`/`selector` и в `Tab.save_screenshot`.
- Анимация на `requestAnimationFrame` не видна ни `document.getAnimations()` (там пусто),
  ни `canvas.toDataURL()` (отдаёт пустое изображение) — нужен снимок страницы после
  заморозки.
  Обход в MCP: `browser/screenshot.py` — `_FREEZE_SCRIPT`/`_THAW_SCRIPT` подменяют
  `requestAnimationFrame`, ставят на паузу running-анимации и восстанавливают всё в
  `finally`; `_CLIP_SCRIPT` считает прямоугольник элемента в координатах документа.
  Библиотеке: хелпер «стабильный кадр» (freeze + снимок + thaw) — этого нет ни в
  Playwright-, ни в nodriver-части пакета (поиск по `requestAnimationFrame`/`getAnimations`
  пуст). Полезен любому, кто читает canvas-интерфейсы или проверяет вёрстку.

## 2026-12-01. Вкладки: свои и пользовательские

- Библиотека умеет найти главную вкладку и прибрать пустые
  (`connection.get_browser_main_tab`, `connection.py:98`;
  `launchers/_nodriver_tabs.cleanup_duplicate_empty_tabs`, `:114`), есть DTO `TabInfo`
  (`dto.py:74`), но нет учёта «вкладки сессии против вкладок пользователя» и гарантии,
  что действие идёт в видимой вкладке человека.
  Инцидент: при attach к живому Chrome ИИ открывал новые вкладки, старые не закрывались,
  а закрывать пользовательские нельзя.
  Обход в MCP: `browser/playwright_tabs.py:114-157` — `_owned_tabs`/`_foreign_tabs`,
  `_register_page`/`_forget_page`, закрытие только своих (коммит bd8e9ec); `_require_page`
  берёт видимую вкладку пользователя.
  Библиотеке: реестр вкладок сессии (register/own/close-all) и явный выбор вкладки
  пользователя по видимости, чтобы каждый проект не писал свой.

## 2026-12-01. Виртуальный курсор

- Внешний вид зашит: SVG 32×40 px с `position:fixed`, готовый контур стрелки, цвета и
  толщины (`humanize/pointer/scripts.py:57-59`, `:62-74`). Настраиваются только `x`, `y`,
  `visible`, `trail_length` 2..100 — отключить след нельзя (`humanize/pointer/virtual_cursor.py:59-96`).
  Обход в MCP: `browser/playwright_tabs.py:18-111` — свой `_CURSOR_CSS`/`_CURSOR_STYLE_JS`:
  контур Phosphor `cursor-fill`, высота 18 px, остриё совмещено с точкой клика,
  `polyline{display:none}`, мягкая тень.
  Библиотеке: `shape`, `height`, `fill`, `trail=False` в `VirtualCursor`.
- След смещён: точки полилинии задаются в координатах окна
  (`humanize/pointer/scripts.py:136-141`), а сам `polyline` лежит в `svg`, сдвинутом
  `translate3d(x, y)` (`humanize/pointer/scripts.py:144`), поэтому линия уходит диагональю
  со сдвигом вдвое.
  Обход в MCP: след скрыт (`polyline{display:none}`).
  Библиотеке: вычитать позицию корня при отрисовке следа.
- Позиция теряется при навигации: init-скрипт создаёт стрелку в `(0,0)`, и она висит в углу
  до следующего хода.
  Обход в MCP: координаты пишем в `sessionStorage` и восстанавливаем своим init-скриптом.
  Библиотеке: хранить последнюю позицию и восстанавливать после загрузки документа.
- Зависший контроллер блокирует переустановку: остаётся `window.__browserStealthVirtualCursor`,
  и `install()` падает с «На странице уже активен другой VirtualCursor»
  (`humanize/pointer/virtual_cursor.py:257`).
  Обход в MCP: сбрасываем контроллер и узлы оверлея перед повторной установкой
  (`_CURSOR_RESET_JS`, `playwright_tabs.py:182-193`).
  Библиотеке: `force`/`reset` или автоматическое принятие владения.
- Поправка: `VirtualCursor` поддерживает оба бэкенда — Playwright Page и nodriver Tab
  (`humanize/pointer/virtual_cursor.py:55,80`) — и MCP ставит его на любую вкладку. Прежняя
  запись «в nodriver курсора нет» была неверной.

## 2026-12-01. Паритет бэкендов

- Матрица `browser/factory.py:20-47`: у Playwright есть `attach`, `downloads`, `frames`,
  у nodriver их нет — драйвер завершает такие вызовы `BrowserMcpError`
  (`drivers/nodriver.py:302,315,418`). `dialogs`, `snapshot`, `uploads`, `vision`,
  `profiles` есть у обоих.
  Библиотеке: attach к уже запущенному Chromium через CDP для nodriver, скачивание по
  клику, вложенные фреймы, `add_init_script` (в CDP это
  `Page.addScriptToEvaluateOnNewDocument`). Иначе автоматизация раздваивается, а
  пользователь MCP получает разные возможности от смены `browser_backend`.

## 2026-12-01. Кандидаты на перенос из MCP в библиотеку

- `browser/screenshot.py` целиком: заморозка анимаций, расчёт прямоугольника, снимок с
  обрезкой, сохранение файла — пригодится без MCP.
- `_CURSOR_INIT_JS`, `_CURSOR_STYLE_JS` и `_CURSOR_RESET_JS`: внедрение стиля, компактная
  стрелка, восстановление позиции после навигации, сброс зависшего контроллера — это
  компенсация пробелов курса, в библиотеке им место в одном опциональном режиме.
- Реестр вкладок сессии из `playwright_tabs.py`: сейчас каждый проект на attach пишет
  свой учёт своих и чужих вкладок.

## 2026-12-01. Канвас уровня 3 (игра neal.fun/not-a-robot)

Уровень рисует текст в WebGL-канвасе `#wavy-canvas`: буфер 400×150 при CSS-размере
425×159, фрагментный шейдер сдвигает UV на `sin/cos(...) * 0.04`.

- Снимок элемента отдаёт CSS-пиксели (425×159), хотя буфер канваса 400×150 — деталей
  больше, чем в снимке, не появляется. `Page.captureScreenshot` с `scale: 3` даёт
  1275×478, но это апскейл той же текстуры, читаемость не растёт.
  Библиотеке и MCP: параметр `dpr`/`scale` в `inspect.screenshot` и в
  `browser_screenshot`, иначе мелкий канвас (капча, графики, карты) не прочитать.
- Деформацию приходится обходить покадрово: один кадр часто нечитаем, нужна серия.
  В MCP нет «снять N кадров с интервалом» — только одиночный снимок и `freeze`,
  который останавливает анимацию на одной фазе.
  Библиотеке: `inspect.burst(selector, count, interval)` или `screenshot(..., frames=N)`.
- Нет подтверждения отправки формы: неверный ответ даёт вспышку кнопки на ~1 с и звук,
  без текста, поле не очищается. Агент не может отличить «ответ неверный» от «клик не
  дошёл».
  MCP: полезен `assert` по видимому состоянию, но сайт его не предоставляет.
- `BrowserAdapter.press()` требует `selector`, хотя клавиша часто нужна самой странице.
  Библиотеке: `selector` сделать необязательным (фокус на документе).
- `type_text()` и `click()` в адаптере требуют явных `clear/humanize` и `x/y/button`;
  в MCP-слое дефолты есть, в скриптовом API — нет.
  Библиотеке и MCP: дефолты в сигнатуре адаптера, а не только в MCP.
- `evaluate` по умолчанию выключен (`BROWSER_STEALTH_MCP_ALLOW_EVALUATE`), и без него
  нельзя даже измерить буфер канваса. Для диагностики нужен read-only режим
  (запросы без побочных эффектов), а не полный запрет.
- `snapshot` отдаёт селекторы без корня (`div:nth-child(1) > div:nth-child(1) > ...`),
  они неоднозначны на всей странице.
  Библиотеке: строить селектор от `:scope`/уникального предка или давать `id`-путь.
- Прочитать неизвестный текст в MCP нечем: `VisionLocator.locate_text` ищет **заданный**
  текст (`vision.py:47`), а не извлекает произвольный; вдобавок ему нужен внешний
  `tesseract.exe`, которого на машине нет (`vision.py:103`).
  MCP: нужен режим «прочитать текст в области», а не только «найти известный текст»;
  в `--check` и в документации — явная проверка наличия Tesseract.

## 2026-12-01. Уровень 3 пройден: кадры канваса и медиана

Аналитическая инверсия шейдера плюс медиана по полной фазе волны дают читаемый текст.

- Обратное преобразование шейдера решается точно: `v = b - 0.04*cos(10*a + 1.5t)`,
  `u = a - 0.04*sin(10*v + 1.5t)`, где `a, b` — координаты отрисованного пикселя.
  Средняя ошибка на синтетике — 1.28 по яркости.
- Один кадр даёт «пляшущие» верхушки букв: сдвиг по `v` зависит от `u`, поэтому
  строка деформируется по столбцам. Медиана по 14 кадрам, растянутым на полный период
  волны (2π / 1.5 ≈ 4.19 с), убирает шум и оставляет чёткие глифы.
- Текст капчи — **случайный набор букв** (`YHRPCD`), а не слово из словаря: проверка по
  словарю бесполезна, нужна именно посимвольная расшифровка.
- Расшифровка: сегментация по вертикальной проекции, затем сопоставление с образцами
  букв того же шрифта (Roboto, `400/700`), нарисованными в самой странице. Засечки в
  глифах оказались настоящими: у символов есть выраженные верхние и нижние засечки.
- Ответ вводится как обычный `input` и отправляется кнопкой `Submit`; при верном ответе
  уровень сразу меняется на следующий.

Появился механизм, которого не хватало: `browser_canvas_frames`
(`browser/canvas_frames.py`).

- Кадр читается через `readPixels` сразу после `drawArrays`, поэтому работает там, где
  `browser_screenshot` отдаёт пустое или устаревшее изображение — на канвасе без
  `preserveDrawingBuffer` при отрисовке в `requestAnimationFrame`.
- Параметры: `selector`, `count` (1–32), `interval_ms`, `merge` (`median` или `none`),
  `ascii_width`. Возвращает число кадров, размер, пути к PNG и ASCII-вид объединённого
  кадра: текстовой модели не нужен канал изображений.
- Хук восстанавливает `drawArrays` в `finally`, а ошибки страницы приходят понятными
  `BrowserMcpError`. nodriver помечен в матрице как неподдерживающий эту возможность.
- Живая проверка на настоящем Chrome: 6 кадров по 120 мс с WebGL-канваса 200×80,
  медиана записана в 7 файлов, ASCII получен.

## 2026-12-01. Уровень 4: сетка изображений

Уровень просит «выбрать квадраты с овощами»: сетка картинок, а не текст.

- ASCII-вид кадра для фотографий почти бесполезен: контуры различимы, содержимое — нет.
  Нужен либо настоящий канал изображений, либо встроенный классификатор, которого у MCP нет.
- `pytesseract` объявлен зависимостью, но бинарника `tesseract.exe` на машине нет,
  поэтому весь путь `vision.py` не работает даже для мелкого текста в картинке.
  Библиотеке и MCP: проверять наличие бинарника в `--check` и в документации.
