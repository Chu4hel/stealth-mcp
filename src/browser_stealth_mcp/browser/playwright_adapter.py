"""Playwright-бэкенд: примитивы драйвера и сборка адаптера."""

from __future__ import annotations

import weakref
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from browser_stealth import (
    BrowserProfile,
    ProfileManager,
    async_click,
    async_scroll_to,
    async_type_text,
)
from browser_stealth.inspect import find, snapshot
from chutils import setup_logger
from playwright.async_api import (
    Error as PlaywrightError,
)
from playwright.async_api import (
    Frame,
    FrameLocator,
    Page,
    Request,
    Route,
)

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.driver import (
    Button,
    DialogChoice,
    DriverDownload,
    DriverState,
    FrameHandle,
    FrameInfo,
    LocatorContext,
    ScreenshotSource,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.playwright_connection import PlaywrightConnection
from browser_stealth_mcp.browser.playwright_screenshot import PlaywrightScreenshotMixin
from browser_stealth_mcp.browser.playwright_support import PlaywrightDownload, region_from_box
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError

logger = setup_logger(__name__, file_logging=False)


def _playwright_cookie(cookie: Mapping[str, Any]) -> dict[str, Any]:
    """Переводит cookie из общего вида в формат Playwright."""
    payload: dict[str, Any] = {
        "name": cookie["name"],
        "value": cookie["value"],
        "path": cookie.get("path") or "/",
    }
    if cookie.get("url"):
        payload["url"] = cookie["url"]
    else:
        payload["domain"] = cookie.get("domain")
    if cookie.get("expires") is not None:
        payload["expires"] = float(cookie["expires"])
    payload["httpOnly"] = bool(cookie.get("http_only"))
    payload["secure"] = bool(cookie.get("secure"))
    if cookie.get("same_site"):
        payload["sameSite"] = cookie["same_site"]
    return payload


class PlaywrightDriver(PlaywrightScreenshotMixin):
    """Примитивы Playwright над одним постоянным контекстом Chromium."""

    def __init__(
        self,
        settings: Settings,
        *,
        policy: URLPolicy,
        on_page: Any,
        has_pages: Any,
        on_context_closed: Any,
        connection: PlaywrightConnection | None = None,
    ) -> None:
        self._settings = settings
        self._policy = policy
        self._connection = connection or PlaywrightConnection(
            settings,
            on_page=on_page,
            has_pages=has_pages,
            on_context_closed=on_context_closed,
            guard_navigation=self._guard_navigation,
        )
        self._dialog_pages: weakref.WeakSet[Any] = weakref.WeakSet()
        self._dialog_contexts: weakref.WeakSet[Any] = weakref.WeakSet()
        self._dialog_choice: DialogChoice | None = None

    @property
    def connection(self) -> PlaywrightConnection:
        """Соединение Playwright, которым управляет драйвер."""
        return self._connection

    async def launch(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        """Запускает браузер или подключается к внешнему Chromium.

        Args:
            connection_mode: режим подключения или `None` для режима из настроек.
            cdp_endpoint: адрес CDP для подключения.
        """
        await self._connection.launch(
            connection_mode=connection_mode,
            cdp_endpoint=cdp_endpoint,
        )

    async def close(self) -> None:
        """Закрывает соединение Playwright."""
        await self._connection.close()

    def state(self) -> DriverState:
        """Возвращает состояние соединения и версию браузера.

        Returns:
            Снимок состояния драйвера.
        """
        state = self._connection.state
        context = state.context
        version = None
        if context is not None and context.browser is not None:
            version = context.browser.version
        return DriverState(
            launched=context is not None,
            connection_mode=state.connection_mode,
            owns_browser=state.owns_browser,
            profile_dir=state.profile_dir,
            proxy=state.proxy,
            cdp_endpoint=state.cdp_endpoint.url if state.cdp_endpoint is not None else None,
            browser_version=version,
        )

    def ensure_ready(self) -> None:
        """Требует, чтобы контекст браузера был открыт."""
        self._connection.require_context()

    async def new_page(self) -> TabHandle:
        """Создаёт вкладку в текущем контексте.

        Returns:
            Дескриптор новой вкладки.
        """
        return await self._connection.require_context().new_page()

    def on_close(self, page: TabHandle, callback: Any) -> None:
        """Подписывается на событие закрытия вкладки.

        Args:
            page: вкладка браузера.
            callback: обработчик закрытия.
        """
        cast(Page, page).on("close", callback)

    async def bring_to_front(self, page: TabHandle) -> None:
        """Активирует вкладку.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).bring_to_front()

    async def close_page(self, page: TabHandle) -> None:
        """Закрывает вкладку.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).close()

    def url(self, page: TabHandle) -> str:
        """Возвращает текущий адрес вкладки.

        Args:
            page: вкладка браузера.

        Returns:
            Текущий URL.
        """
        return cast(Page, page).url

    async def title(self, page: TabHandle) -> str | None:
        """Возвращает заголовок вкладки или None при ошибке.

        Args:
            page: вкладка браузера.

        Returns:
            Заголовок или `None`.
        """
        try:
            return await cast(Page, page).title()
        except PlaywrightError:
            return None

    async def goto(
        self, page: TabHandle, url: str, *, wait_until: WaitUntil = "domcontentloaded"
    ) -> None:
        """Переходит по адресу.

        Args:
            page: вкладка браузера.
            url: адрес перехода.
            wait_until: условие завершения ожидания загрузки.
        """
        await cast(Page, page).goto(url, wait_until=wait_until)

    async def go_back(self, page: TabHandle) -> None:
        """Переходит назад в истории.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).go_back(wait_until="domcontentloaded")

    async def go_forward(self, page: TabHandle) -> None:
        """Переходит вперёд в истории.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).go_forward(wait_until="domcontentloaded")

    async def reload(self, page: TabHandle) -> None:
        """Перезагружает вкладку.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).reload(wait_until="domcontentloaded")

    def locator_context(self, page: TabHandle, frame: FrameHandle | None = None) -> LocatorContext:
        """Возвращает контекст поиска для вкладки или фрейма.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм или `None`.

        Returns:
            Контекст поиска элементов.
        """
        if frame is not None:
            return cast(LocatorContext, frame)
        return cast(LocatorContext, page)

    def validate_frame(self, page: TabHandle, frame: FrameHandle) -> None:
        """Проверяет, что фрейм принадлежит вкладке и не отсоединён.

        Args:
            page: вкладка браузера.
            frame: проверяемый фрейм.

        Raises:
            BrowserMcpError: фрейм чужой вкладки или отсоединён.
        """
        if isinstance(frame, Frame) and frame.page is not page:
            raise BrowserMcpError("Выбранный фрейм принадлежит другой вкладке.")
        if isinstance(frame, Frame) and frame.is_detached():
            raise BrowserMcpError("Выбранный фрейм отсоединён от страницы.")

    async def snapshot(self, page: TabHandle, *, max_nodes: int, text_limit: int) -> dict[str, Any]:
        """Возвращает семантический снимок страницы.

        Args:
            page: вкладка браузера.
            max_nodes: предел числа узлов.
            text_limit: предел длины текста узла.

        Returns:
            Снимок страницы в виде словаря.
        """
        return await snapshot(cast(Page, page), max_nodes=max_nodes, text_limit=text_limit)

    async def find(
        self,
        page: TabHandle,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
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
            cast(Page, page),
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
            Текст, заголовок и признаки усечения.
        """
        target = cast(Page, page)
        text = await target.locator("body").inner_text()
        return {
            "url": target.url,
            "title": await self.title(page),
            "text": text[:max_chars],
            "truncated": len(text) > max_chars,
            "total_chars": len(text),
        }

    async def content(self, page: TabHandle) -> str:
        """Возвращает HTML-содержимое страницы.

        Args:
            page: вкладка браузера.

        Returns:
            HTML страницы.
        """
        return await cast(Page, page).content()

    async def evaluate(self, page: TabHandle, script: str, arg: Any = None) -> Any:
        """Выполняет JavaScript на странице.

        Args:
            page: вкладка браузера.
            script: исходный текст JavaScript.
            arg: аргумент, передаваемый в скрипт.

        Returns:
            Результат вычисления.
        """
        target = cast(Page, page)
        if arg is None:
            return await target.evaluate(script)
        return await target.evaluate(script, arg)

    async def cookies(
        self,
        page: TabHandle,
        *,
        urls: Sequence[str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """Возвращает cookies контекста.

        Args:
            page: вкладка браузера.
            urls: адреса для фильтра, иначе все cookies контекста.

        Returns:
            Cookies в формате Playwright.
        """
        return list(await self._connection.require_context().cookies(list(urls) if urls else None))

    async def set_cookies(
        self,
        page: TabHandle,
        cookies: Sequence[Mapping[str, Any]],
    ) -> int:
        """Записывает cookies в контекст.

        Args:
            page: вкладка браузера.
            cookies: cookie с полями name, value, domain или url, path, expires,
                http_only, secure, same_site.

        Returns:
            Количество записанных cookies.
        """
        payload = [_playwright_cookie(cookie) for cookie in cookies]
        await self._connection.require_context().add_cookies(cast(Any, payload))
        return len(payload)

    async def add_init_script(self, page: TabHandle, script: str) -> None:
        """Регистрирует скрипт, выполняемый в каждом новом документе вкладки.

        Args:
            page: вкладка браузера.
            script: исходный текст JavaScript.
        """
        await cast(Page, page).add_init_script(script)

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
        await async_click(cast(Page, page), selector=selector, x=x, y=y, button=button)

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
            cast(Page, page),
            selector,
            text,
            error_rate=error_rate,
            speed_wpm=speed_wpm,
            paste_threshold=paste_threshold,
        )

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        """Прокручивает страницу плавными шагами.

        Args:
            page: вкладка браузера.
            x: горизонтальное смещение.
            y: вертикальное смещение.
        """
        await async_scroll_to(cast(Page, page), x, y)

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        """Перемещает указатель в координаты.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            steps: число промежуточных шагов.
        """
        mouse = cast(Page, page).mouse
        if steps == 1:
            await mouse.move(x, y)
        else:
            await mouse.move(x, y, steps=steps)

    async def mouse_down(self, page: TabHandle) -> None:
        """Зажимает кнопку мыши.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).mouse.down()

    async def mouse_up(self, page: TabHandle) -> None:
        """Отпускает кнопку мыши.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).mouse.up()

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
        mouse = cast(Page, page).mouse
        if button == "left":
            await mouse.click(x, y)
        else:
            await mouse.click(x, y, button=button)

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        """Нажимает клавишу на странице.

        Args:
            page: вкладка браузера.
            key: имя клавиши.
        """
        await cast(Page, page).keyboard.press(key)

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        """Вставляет текст без эмуляции нажатий.

        Args:
            page: вкладка браузера.
            text: вставляемый текст.
        """
        await cast(Page, page).keyboard.insert_text(text)

    def attach_dialogs(self, page: TabHandle, choice: DialogChoice) -> None:
        """Включает обработку JavaScript-диалогов на вкладке и новых страницах.

        Args:
            page: вкладка браузера.
            choice: текущее решение по диалогам.
        """
        target = cast(Page, page)
        self._dialog_choice = choice
        if target in self._dialog_pages:
            return
        self._dialog_pages.add(target)
        target.on("dialog", self._on_dialog)
        context = getattr(target, "context", None)
        if context is not None and context not in self._dialog_contexts:
            self._dialog_contexts.add(context)
            context.on("page", self._on_opened_page)

    async def _on_dialog(self, dialog: Any) -> None:
        if self._dialog_choice is None:
            return
        await self._handle_dialog(dialog, self._dialog_choice)

    def _on_opened_page(self, page: TabHandle) -> None:
        if self._dialog_choice is None:
            return
        self.attach_dialogs(page, self._dialog_choice)

    async def expect_download(
        self,
        page: TabHandle,
        action: Any,
        timeout_ms: int,
    ) -> DriverDownload:
        """Выполняет действие и дожидается скачивания.

        Args:
            page: вкладка браузера.
            action: действие, запускающее скачивание.
            timeout_ms: таймаут ожидания в миллисекундах.

        Returns:
            Обёртка скачивания.
        """
        target = cast(Page, page)
        async with target.expect_download(timeout=timeout_ms) as info:
            await action()
        return PlaywrightDownload(await info.value)

    async def select_frame(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        name: str | None,
        url: str | None,
    ) -> FrameInfo | None:
        """Ищет фрейм по селектору, имени или адресу.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор фрейма.
            name: имя фрейма.
            url: адрес фрейма.

        Returns:
            Найденный фрейм или `None`.
        """
        target = cast(Page, page)
        frame: Frame | None = None
        if selector is not None:
            if not selector.strip():
                raise BrowserMcpError("Селектор фрейма не может быть пустым.")
            elements = target.locator(selector)
            if await elements.count() != 1:
                raise BrowserMcpError("Селектор фрейма должен соответствовать одному элементу.")
            element = await elements.element_handle(timeout=self._settings.action_timeout_ms)
            frame = await element.content_frame() if element is not None else None
        elif name is not None:
            matches = [item for item in target.frames if item.name == name]
            if len(matches) == 1:
                frame = matches[0]
        elif url is not None:
            if not url:
                raise BrowserMcpError("Критерий URL фрейма не может быть пустым.")
            matches = [item for item in target.frames if url in item.url]
            if len(matches) == 1:
                frame = matches[0]
        if frame is None or frame.is_detached():
            return None
        return FrameInfo(handle=frame, name=frame.name or None, url=frame.url or None)

    async def vision_target(
        self, page: TabHandle, frame: FrameHandle | None
    ) -> tuple[ScreenshotSource, VisionRegion | None]:
        """Возвращает источник снимка и область OCR для активного контекста.

        Args:
            page: вкладка браузера.
            frame: выбранный фрейм или `None`.

        Returns:
            Источник снимка и область OCR (или `None`).
        """
        target = cast(Page, page)
        if frame is None:
            return cast(ScreenshotSource, target), None
        if isinstance(frame, Frame):
            handle = await frame.frame_element()
            box = await handle.bounding_box()
            return cast(ScreenshotSource, frame.page), region_from_box(box)
        locator_frame = cast(FrameLocator, frame)
        body = locator_frame.locator("body").first
        handle = await body.element_handle()
        if handle is None:
            raise BrowserMcpError("Не удалось определить область выбранного фрейма.")
        box = await handle.evaluate(
            """element => {
                const view = element.ownerDocument.defaultView;
                const frame = view && view.frameElement;
                if (!frame) return null;
                const rect = frame.getBoundingClientRect();
                return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
            }"""
        )
        return cast(ScreenshotSource, locator_frame.locator("body").first.page), (
            region_from_box(box)
        )

    async def export_profile(self) -> object:
        """Выгружает профиль текущего контекста.

        Returns:
            Непрозрачный объект профиля.
        """
        context = self._connection.require_context()
        return await ProfileManager.export_from_playwright(context)

    def write_profile(self, profile: object, path: Path, password: str | None) -> None:
        """Сохраняет профиль в архив.

        Args:
            profile: объект профиля.
            path: путь архива.
            password: пароль шифрования или `None`.
        """
        ProfileManager.save(cast(BrowserProfile, profile), path, password=password)

    def read_profile(self, path: Path, password: str | None) -> object:
        """Читает профиль из архива.

        Args:
            path: путь архива.
            password: пароль шифрования или `None`.

        Returns:
            Непрозрачный объект профиля.
        """
        return ProfileManager.load(path, password=password)

    async def import_profile(self, profile: object) -> None:
        """Загружает профиль в браузер.

        Args:
            profile: объект профиля.
        """
        context = self._connection.require_context()
        await ProfileManager.import_to_playwright(context, cast(BrowserProfile, profile))

    async def _handle_dialog(self, dialog: Any, choice: DialogChoice) -> None:
        async with translate_errors("обработка диалога браузера"):
            prompt_text = choice.prompt_text
            if choice.action != "accept":
                await dialog.dismiss()
            elif prompt_text is None:
                await dialog.accept()
            else:
                await dialog.accept(prompt_text)

    async def _guard_navigation(self, route: Route) -> None:
        request: Request = route.request
        if request.is_navigation_request():
            try:
                self._policy.validate(request.url)
            except BrowserMcpError as exc:
                logger.warning("Заблокирована навигация: %s", exc)
                await route.abort()
                return
        await route.continue_()


def __getattr__(name: str) -> Any:
    """Лениво отдаёт адаптер из `playwright_backend` без циклического импорта.

    Args:
        name: имя атрибута модуля.

    Returns:
        Запрошенный объект.
    """
    if name == "PlaywrightAdapter":
        from browser_stealth_mcp.browser.playwright_backend import PlaywrightAdapter

        return PlaywrightAdapter
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
