"""nodriver-бэкенд: драйвер поверх CDP без Playwright.

Драйвер повторяет контракт `BrowserDriver`, но работает с вкладками nodriver.
Запуск, снимки экрана и каскадный поиск берутся из `browser-stealth`, который
поддерживает nodriver нативно. Операции, которых нет в CDP-модели этого
драйвера (вложенные фреймы, скачивание по клику), завершаются понятной
ошибкой `BrowserMcpError`. Локаторы живут в `nodriver_locators`, профиль —
в `nodriver_profile`, обвязка адаптера — в `nodriver_backend`.
"""

from __future__ import annotations

import base64
import inspect
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Literal, cast
from urllib.parse import urlsplit

from browser_stealth import (
    async_click,
    async_scroll_to,
    async_type_text,
    launch_nodriver,
)
from browser_stealth.inspect import find, snapshot
from browser_stealth.inspect import screenshot as capture_screenshot
from chutils import setup_logger
from nodriver import cdp
from nodriver.core.tab import Tab

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.base import BrowserAdapterBase
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.driver import (
    Button,
    DriverState,
    FrameHandle,
    FrameInfo,
    LocatorContext,
    TabHandle,
)
from browser_stealth_mcp.browser.drivers.nodriver_dialogs import NodriverDialogsMixin
from browser_stealth_mcp.browser.drivers.nodriver_locators import (
    _dispatch_key,
    _NodriverContext,
    _NodriverLocator,
)
from browser_stealth_mcp.browser.drivers.nodriver_profile import NodriverProfileMixin
from browser_stealth_mcp.browser.fingerprint_chromium import (
    fingerprint_chromium_args,
    fingerprint_chromium_executable,
)
from browser_stealth_mcp.browser.proxy_config import (
    ProxyConfig,
    antidetect_config,
    parse_proxy_server,
)
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError

logger = setup_logger(__name__)

_FRAME_UNSUPPORTED = "Вложенные фреймы не поддерживаются бэкендом nodriver."
_DOWNLOAD_UNSUPPORTED = (
    "Скачивание файлов по действию в браузере не поддерживается бэкендом nodriver."
)
_INIT_SCRIPT_UNSUPPORTED = "Скрипты для новых документов не поддерживаются бэкендом nodriver."


def _same_site_value(value: Any) -> Any:
    """Приводит SameSite к имени значения enum, если драйвер вернул enum."""
    return getattr(value, "value", value)


def _cookie_item(cookie: Any) -> dict[str, Any]:
    """Переводит cookie CDP в общий вид."""
    return {
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path,
        "expires": cookie.expires,
        "http_only": cookie.http_only,
        "secure": cookie.secure,
        "same_site": _same_site_value(cookie.same_site),
    }


def _cookie_matches_url(cookie: Mapping[str, Any], url: str) -> bool:
    """Проверяет, подходит ли cookie под адрес по домену и пути."""
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold()
    domain = str(cookie.get("domain") or "").lstrip(".").casefold()
    if not host or not domain:
        return False
    if host != domain and not host.endswith(f".{domain}"):
        return False
    return (parts.path or "/").startswith(str(cookie.get("path") or "/"))


async def _stop_browser(browser: Any) -> None:
    """Закрывает браузер nodriver независимо от версии его API.

    В nodriver 0.50.99 `Browser.stop()` синхронный и лишь планирует закрытие,
    поэтому предпочтителен `aclose()`. В более старых версиях `stop()` асинхронный.

    Args:
        browser: экземпляр браузера nodriver.
    """
    aclose = getattr(browser, "aclose", None)
    if callable(aclose):
        result = aclose()
        if inspect.isawaitable(result):
            await result
        return
    stop = getattr(browser, "stop", None)
    if callable(stop):
        result = stop()
        if inspect.isawaitable(result):
            await result


class _ScreenshotSource:
    """Источник снимка вкладки nodriver для локального OCR."""

    def __init__(self, tab: Tab) -> None:
        self._tab = tab

    async def screenshot(self, **kwargs: Any) -> bytes:
        """Возвращает PNG со снимком видимой области.

        Args:
            **kwargs: параметры снимка (игнорируются).

        Returns:
            PNG-изображение в байтах.
        """
        data = await capture_screenshot(self._tab, as_base64=True)
        return base64.b64decode(data)


class NodriverDriver(NodriverProfileMixin, NodriverDialogsMixin):
    """Драйвер вкладок nodriver под протокол `BrowserDriver`."""

    def __init__(
        self,
        settings: Settings,
        policy: URLPolicy | None = None,
        *,
        on_page: Callable[[TabHandle], None] | None = None,
        has_pages: Callable[[], bool] | None = None,
        on_context_closed: Callable[[], None] | None = None,
    ) -> None:
        self._settings = settings
        self._policy = policy
        self._on_page = on_page
        self._on_context_closed = on_context_closed
        self._has_pages = has_pages
        self._browser: Any = None
        self._tab: Tab | None = None
        self._connection_mode: ConnectionMode | None = None
        self._close_callbacks: dict[int, list[Callable[[TabHandle], None]]] = {}
        self._mouse_positions: dict[int, tuple[float, float]] = {}
        self._url_cache: dict[int, str] = {}
        self._profile_dir = settings.effective_profile_dir
        self._reset_dialogs()

    async def launch(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        """Запускает собственный браузер nodriver.

        Args:
            connection_mode: режим подключения; поддерживается только запуск.
            cdp_endpoint: адрес CDP; не поддерживается бэкендом.

        Raises:
            BrowserMcpError: запрошено подключение к внешнему Chromium.
        """
        endpoint = cdp_endpoint or self._settings.cdp_endpoint
        mode = connection_mode or self._settings.connection_mode
        if endpoint is not None or mode in {"attach", "auto"}:
            raise BrowserMcpError(
                "Бэкенд nodriver поддерживает только собственный запуск браузера: "
                "подключение к уже запущенному Chromium по CDP не реализовано."
            )
        proxy: ProxyConfig | None = parse_proxy_server(
            self._settings.proxy_server.get_secret_value()
            if self._settings.proxy_server is not None
            else None
        )
        executable = self._settings.browser_executable
        browser_args: list[str] | None = None
        if self._settings.fingerprint_chromium:
            executable = fingerprint_chromium_executable(self._settings)
            browser_args = fingerprint_chromium_args(self._settings)
        config = None
        if proxy is not None and self._settings.proxy_geo_align:
            config = await antidetect_config(self._settings, proxy)
        self._browser = await launch_nodriver(
            config,
            user_data_dir=self._profile_dir,
            browser_executable_path=executable,
            proxy=proxy,
            headless=self._settings.headless,
            browser_args=browser_args,
            # Политику диалогов задаёт MCP через `attach_dialogs`, поэтому
            # автообработчик библиотеки (0.6+) отключён: иначе он принимает
            # диалог раньше и решение агента (`dismiss`/`prompt`) теряется.
            auto_accept_dialogs=False,
        )
        self._connection_mode = "launch"
        tab = await self._browser.get("about:blank")
        self._tab = tab
        if self._on_page is not None:
            self._on_page(tab)

    async def close(self) -> None:
        """Останавливает браузер и очищает состояние драйвера."""
        if self._browser is not None:
            await _stop_browser(self._browser)
        self._browser = None
        self._tab = None
        self._connection_mode = None
        self._close_callbacks.clear()
        self._reset_dialogs()
        self._mouse_positions.clear()
        if self._on_context_closed is not None:
            self._on_context_closed()

    def state(self) -> DriverState:
        """Возвращает состояние подключения nodriver.

        Returns:
            Снимок состояния драйвера.
        """
        proxy: ProxyConfig | None = parse_proxy_server(
            self._settings.proxy_server.get_secret_value()
            if self._settings.proxy_server is not None
            else None
        )
        return DriverState(
            launched=self._browser is not None,
            connection_mode=self._connection_mode,
            owns_browser=True,
            profile_dir=self._profile_dir,
            proxy=proxy,
            cdp_endpoint=None,
            browser_version=None,
        )

    def ensure_ready(self) -> None:
        """Требует, чтобы браузер был запущен.

        Raises:
            BrowserMcpError: браузер nodriver не запущен.
        """
        if self._browser is None:
            raise BrowserMcpError("Браузер nodriver не запущен.")

    async def new_page(self) -> TabHandle:
        """Создаёт вкладку.

        Returns:
            Дескриптор новой вкладки.
        """
        self.ensure_ready()
        tab: Tab = await self._browser.get("about:blank", new_tab=True)
        self._tab = tab
        return cast(TabHandle, tab)

    def on_close(self, page: TabHandle, callback: Callable[[TabHandle], None]) -> None:
        """Подписывается на закрытие вкладки.

        Args:
            page: вкладка браузера.
            callback: обработчик закрытия.
        """
        self._close_callbacks.setdefault(id(page), []).append(callback)

    async def bring_to_front(self, page: TabHandle) -> None:
        """Активирует вкладку.

        Args:
            page: вкладка браузера.
        """
        await cast(Tab, page).bring_to_front()

    async def close_page(self, page: TabHandle) -> None:
        """Закрывает вкладку и вызывает подписчиков закрытия.

        Args:
            page: вкладка браузера.
        """
        for callback in self._close_callbacks.pop(id(page), []):
            callback(page)
        await cast(Tab, page).close()

    def url(self, page: TabHandle) -> str:
        """Возвращает адрес вкладки.

        Args:
            page: вкладка браузера.

        Returns:
            Текущий URL.
        """
        target = getattr(page, "target", None)
        value = str(getattr(target, "url", "") or "")
        if value:
            return value
        # nodriver после `get()` не всегда обновляет TargetInfo: адрес остаётся
        # пустым, хотя вкладка уже на нужной странице. Тогда отдаём адрес,
        # запомненный в `goto()`.
        return self._url_cache.get(id(page), "")

    async def title(self, page: TabHandle) -> str | None:
        """Возвращает заголовок вкладки или None.

        Args:
            page: вкладка браузера.

        Returns:
            Заголовок или `None`.
        """
        value = await cast(Tab, page).evaluate("document.title")
        return None if value is None else str(value)

    async def _remember_url(self, page: TabHandle) -> None:
        """Запоминает фактический адрес вкладки после перехода.

        Args:
            page: вкладка браузера.
        """
        try:
            current = await cast(Tab, page).evaluate("location.href")
        except Exception:
            return
        if current:
            self._url_cache[id(page)] = str(current)

    async def goto(
        self, page: TabHandle, url: str, *, wait_until: WaitUntil = "domcontentloaded"
    ) -> None:
        """Переходит по адресу.

        Args:
            page: вкладка браузера.
            url: адрес перехода.
            wait_until: условие загрузки (nodriver ждёт загрузки документа).
        """
        await cast(Tab, page).get(url)
        await self._remember_url(page)

    async def go_back(self, page: TabHandle) -> None:
        """Переходит назад в истории.

        Args:
            page: вкладка браузера.
        """
        await cast(Tab, page).back()

    async def go_forward(self, page: TabHandle) -> None:
        """Переходит вперёд в истории.

        Args:
            page: вкладка браузера.
        """
        await cast(Tab, page).forward()

    async def reload(self, page: TabHandle) -> None:
        """Перезагружает вкладку.

        Args:
            page: вкладка браузера.
        """
        await cast(Tab, page).reload()

    def locator_context(self, page: TabHandle, frame: FrameHandle | None = None) -> LocatorContext:
        """Возвращает контекст поиска для вкладки.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм; nodriver их не поддерживает.

        Returns:
            Контекст поиска элементов.

        Raises:
            BrowserMcpError: передан фрейм.
        """
        if frame is not None:
            raise BrowserMcpError(_FRAME_UNSUPPORTED)
        return _NodriverContext(cast(Tab, page), timeout_ms=self._settings.action_timeout_ms)

    def validate_frame(self, page: TabHandle, frame: FrameHandle) -> None:
        """Сообщает, что фреймы не поддерживаются.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм.

        Raises:
            BrowserMcpError: всегда, возможность недоступна для бэкенда.
        """
        raise BrowserMcpError(_FRAME_UNSUPPORTED)

    async def snapshot(self, page: TabHandle, *, max_nodes: int, text_limit: int) -> dict[str, Any]:
        """Возвращает семантический снимок страницы.

        Args:
            page: вкладка браузера.
            max_nodes: предел числа узлов.
            text_limit: предел длины текста узла.

        Returns:
            Снимок страницы в виде словаря.
        """
        return await snapshot(cast(Tab, page), max_nodes=max_nodes, text_limit=text_limit)

    async def find(
        self,
        page: TabHandle,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> Any:
        """Ищет элементы по тексту, роли или селектору.

        Args:
            page: вкладка браузера.
            text: искомый текст.
            role: ARIA-роль.
            selector: CSS-селектор.
            exact: требовать точного совпадения.
            limit: предел числа результатов.

        Returns:
            Список найденных элементов.
        """
        return await find(
            cast(Tab, page),
            text=text,
            role=role,
            selector=selector,
            exact=exact,
            limit=limit,
        )

    async def extract_text(self, page: TabHandle, *, max_chars: int) -> dict[str, Any]:
        """Извлекает видимый текст страницы.

        Args:
            page: вкладка браузера.
            max_chars: предел длины текста.

        Returns:
            Текст и признак усечения.
        """
        raw = await cast(Tab, page).evaluate("document.body ? document.body.innerText : ''")
        text = "" if raw is None else str(raw)
        truncated = len(text) > max_chars
        return {
            "text": text[:max_chars],
            "truncated": truncated,
            "total_chars": len(text),
        }

    async def content(self, page: TabHandle) -> str:
        """Возвращает HTML-содержимое страницы.

        Args:
            page: вкладка браузера.

        Returns:
            HTML страницы.
        """
        return str(await cast(Tab, page).get_content())

    async def evaluate(self, page: TabHandle, script: str, arg: Any = None) -> Any:
        """Выполняет JavaScript на странице.

        Args:
            page: вкладка браузера.
            script: исходный текст JavaScript.
            arg: аргумент, передаваемый в скрипт.

        Returns:
            Результат вычисления.
        """
        tab = cast(Tab, page)
        if arg is None:
            return await tab.evaluate(script)
        return await tab.evaluate(f"({script})({json.dumps(arg, ensure_ascii=False)})")

    async def cookies(
        self,
        page: TabHandle,
        *,
        urls: Sequence[str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """Возвращает cookies браузера.

        Args:
            page: вкладка браузера.
            urls: адреса для фильтра по домену и пути.

        Returns:
            Cookies в общем виде.
        """
        self.ensure_ready()
        raw = await self._browser.cookies.get_all()
        items: list[Mapping[str, Any]] = [_cookie_item(cookie) for cookie in raw]
        if not urls:
            return items
        return [item for item in items if any(_cookie_matches_url(item, url) for url in urls)]

    async def set_cookies(
        self,
        page: TabHandle,
        cookies: Sequence[Mapping[str, Any]],
    ) -> int:
        """Записывает cookies через CDP.

        Args:
            page: вкладка браузера.
            cookies: cookie с полями name, value, domain или url, path, expires,
                http_only, secure, same_site.

        Returns:
            Количество записанных cookies.
        """
        self.ensure_ready()
        params = [
            cdp.network.CookieParam(
                name=cookie["name"],
                value=cookie["value"],
                url=cookie.get("url"),
                domain=cookie.get("domain"),
                path=cookie.get("path") or "/",
                expires=cookie.get("expires"),
                http_only=bool(cookie.get("http_only")),
                secure=bool(cookie.get("secure")),
                same_site=(
                    cdp.network.CookieSameSite(cookie["same_site"])
                    if cookie.get("same_site")
                    else None
                ),
            )
            for cookie in cookies
        ]
        await self._browser.cookies.set_all(params)
        return len(params)

    async def add_init_script(self, page: TabHandle, script: str) -> None:
        """Сообщает, что nodriver не умеет регистрировать скрипты новых документов.

        Args:
            page: вкладка браузера.
            script: исходный текст JavaScript.

        Raises:
            BrowserMcpError: всегда, возможность недоступна для бэкенда.
        """
        raise BrowserMcpError(_INIT_SCRIPT_UNSUPPORTED)

    async def screenshot(
        self,
        page: TabHandle,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
        clip: tuple[float, float, float, float] | None = None,
    ) -> bytes:
        """Снимает экран вкладки.

        Args:
            page: вкладка браузера.
            full_page: снимать страницу целиком.
            image_format: формат изображения.
            clip: прямоугольник (x, y, width, height) в координатах документа.

        Returns:
            Байты изображения.
        """
        if clip is not None:
            x, y, width, height = clip
            viewport = cdp.page.Viewport(x=x, y=y, width=width, height=height, scale=1)
            data = await cast(Tab, page).send(
                cdp.page.capture_screenshot(
                    format_=image_format,
                    clip=viewport,
                    capture_beyond_viewport=True,
                )
            )
            if not data:
                raise BrowserMcpError("Не удалось снять экран вкладки.")
            return base64.b64decode(data)
        data = await capture_screenshot(
            cast(Tab, page),
            full_page=full_page,
            image_format=image_format,
            as_base64=True,
        )
        return base64.b64decode(data)

    async def humanized_click(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Button,
    ) -> None:
        """Кликает с траекторией движения указателя.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор цели.
            x: координата X клика.
            y: координата Y клика.
            button: кнопка мыши.
        """
        await async_click(cast(Tab, page), selector=selector, x=x, y=y, button=button)

    async def humanized_type(
        self,
        page: TabHandle,
        selector: str,
        text: str,
        *,
        error_rate: float,
        speed_wpm: int,
        paste_threshold: int,
    ) -> None:
        """Вводит текст с человеческой скоростью и опечатками.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор поля.
            text: вводимый текст.
            error_rate: доля опечаток.
            speed_wpm: скорость ввода в словах в минуту.
            paste_threshold: длина текста для перехода на вставку.
        """
        await async_type_text(
            cast(Tab, page),
            selector,
            text,
            error_rate=error_rate,
            speed_wpm=float(speed_wpm),
            paste_threshold=paste_threshold,
        )

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        """Прокручивает страницу плавными шагами.

        Args:
            page: вкладка браузера.
            x: горизонтальное смещение.
            y: вертикальное смещение.
        """
        await async_scroll_to(cast(Tab, page), x, y)

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        """Перемещает указатель в координаты.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            steps: число промежуточных шагов.
        """
        self._mouse_positions[id(page)] = (x, y)
        await cast(Tab, page).mouse_move(x, y, steps=steps)

    async def mouse_down(self, page: TabHandle) -> None:
        """Зажимает кнопку мыши в последней известной точке.

        Args:
            page: вкладка браузера.
        """
        x, y = self._mouse_positions.get(id(page), (0.0, 0.0))
        await cast(Tab, page).send(
            cdp.input_.dispatch_mouse_event(
                type_="mousePressed",
                x=x,
                y=y,
                button=cdp.input_.MouseButton("left"),
                buttons=1,
                click_count=1,
            )
        )

    async def mouse_up(self, page: TabHandle) -> None:
        """Отпускает кнопку мыши в последней известной точке.

        Args:
            page: вкладка браузера.
        """
        x, y = self._mouse_positions.get(id(page), (0.0, 0.0))
        await cast(Tab, page).send(
            cdp.input_.dispatch_mouse_event(
                type_="mouseReleased",
                x=x,
                y=y,
                button=cdp.input_.MouseButton("left"),
                buttons=0,
                click_count=1,
            )
        )

    async def mouse_click(
        self, page: TabHandle, x: float, y: float, *, button: Button = "left"
    ) -> None:
        """Кликает по координатам.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            button: кнопка мыши.
        """
        self._mouse_positions[id(page)] = (x, y)
        await cast(Tab, page).mouse_click(x, y, button=button)

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        """Нажимает клавишу на странице.

        Args:
            page: вкладка браузера.
            key: имя клавиши.
        """
        await _dispatch_key(cast(Tab, page), key)

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        """Вставляет текст без эмуляции нажатий.

        Args:
            page: вкладка браузера.
            text: вставляемый текст.
        """
        await cast(Tab, page).send(cdp.input_.insert_text(text=text))

    async def expect_download(
        self, page: TabHandle, action: Callable[[], Awaitable[None]], timeout_ms: int
    ) -> Any:
        """Сообщает, что скачивание по действию не поддерживается.

        Args:
            page: вкладка браузера.
            action: действие, запускающее скачивание.
            timeout_ms: таймаут ожидания в миллисекундах.

        Raises:
            BrowserMcpError: всегда, возможность недоступна для бэкенда.

        Returns:
            Ничего: метод всегда завершается ошибкой.
        """
        raise BrowserMcpError(_DOWNLOAD_UNSUPPORTED)

    async def select_frame(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        name: str | None,
        url: str | None,
    ) -> FrameInfo | None:
        """Сообщает, что фреймы не поддерживаются.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор фрейма.
            name: имя фрейма.
            url: адрес фрейма.

        Raises:
            BrowserMcpError: всегда, возможность недоступна для бэкенда.

        Returns:
            Ничего: метод всегда завершается ошибкой.
        """
        raise BrowserMcpError(_FRAME_UNSUPPORTED)

    async def vision_target(
        self, page: TabHandle, frame: FrameHandle | None
    ) -> tuple[Any, VisionRegion | None]:
        """Возвращает источник снимка для OCR текущей вкладки.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм; nodriver их не поддерживает.

        Returns:
            Источник снимка и `None` вместо области фрейма.

        Raises:
            BrowserMcpError: передан фрейм.
        """
        if frame is not None:
            raise BrowserMcpError(_FRAME_UNSUPPORTED)
        return _ScreenshotSource(cast(Tab, page)), None


class NodriverAdapter(BrowserAdapterBase):
    """Адаптер nodriver с той же оркестрацией, что и Playwright."""

    def __init__(self, settings: Settings, policy: URLPolicy | None = None) -> None:
        """Создаёт адаптер и фабрику драйвера.

        Args:
            settings: настройки сервера.
            policy: политика URL или `None` для политики из настроек.
        """
        super().__init__(settings, policy, driver_factory=self._create_driver)

    def _create_driver(self, settings: Settings, policy: URLPolicy) -> NodriverDriver:
        return NodriverDriver(
            settings,
            policy=policy,
            on_page=self._register_page,
            has_pages=lambda: bool(self._pages),
            on_context_closed=lambda: self._handle_context_closed(None),
        )


__all__ = [
    "NodriverAdapter",
    "NodriverDriver",
    "_NodriverContext",
    "_NodriverLocator",
    "_ScreenshotSource",
    "_dispatch_key",
]
