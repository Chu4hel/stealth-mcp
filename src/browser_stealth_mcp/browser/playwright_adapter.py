"""Адаптер Playwright с интеграцией browser-stealth."""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from browser_stealth import ProfileManager, async_click, async_scroll_to, async_type_text
from browser_stealth.inspect import find, snapshot
from chutils import setup_logger
from chutils.fs import atomic_write, ensure_dir
from chutils.time import utc_now
from playwright.async_api import BrowserContext, Page, Request, Route
from playwright.async_api import (
    Error as PlaywrightError,
)

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.locators import LocatorContext, LocatorResolution
from browser_stealth_mcp.browser.playwright_capabilities import PlaywrightCapabilitiesMixin
from browser_stealth_mcp.browser.playwright_connection import PlaywrightConnection
from browser_stealth_mcp.browser.playwright_errors import translate_errors
from browser_stealth_mcp.browser.proxy_config import masked_proxy
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import Screenshot

logger = setup_logger(__name__, file_logging=False)


class PlaywrightAdapter(PlaywrightCapabilitiesMixin):
    """Управляет одним постоянным контекстом Chromium и его вкладками."""

    def __init__(self, settings: Settings, policy: URLPolicy | None = None) -> None:
        self.settings = settings
        self.policy = policy or URLPolicy(
            allowed_domains=settings.allowed_domains,
            block_private_networks=settings.block_private_networks,
        )
        self._lock = asyncio.Lock()
        self._pages: dict[str, Page] = {}
        self._page_ids: dict[Page, str] = {}
        self._active_tab_id: str | None = None
        self._connection = PlaywrightConnection(
            settings,
            on_page=self._register_page,
            has_pages=lambda: bool(self._pages),
            on_context_closed=self._handle_context_closed,
            guard_navigation=self._guard_navigation,
        )
        self._init_capabilities(settings)

    async def launch(
        self,
        url: str | None = None,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> dict[str, Any]:
        """Запускает браузер и при необходимости открывает адрес.
        Args: url: адрес; connection_mode: режим; cdp_endpoint: CDP. Returns: состояние."""
        async with self._lock, translate_errors("запуск браузера"):
            await self._launch_connection(
                connection_mode=connection_mode,
                cdp_endpoint=cdp_endpoint,
            )
            if url is not None:
                await self._navigate_unlocked(url)
            return await self._status_unlocked()

    async def close(self) -> dict[str, Any]:
        """Закрывает браузер и освобождает ресурсы. Returns: подтверждение закрытия."""
        async with self._lock, translate_errors("закрытие браузера"):
            try:
                await self._connection.close()
            finally:
                self._clear_page_state()
            return {"launched": False, "closed": True}

    async def status(self) -> dict[str, Any]:
        """Возвращает состояние браузера и активной вкладки. Returns: состояние."""
        async with self._lock, translate_errors("получение статуса"):
            return await self._status_unlocked()

    async def navigate(
        self,
        url: str,
        *,
        wait_until: WaitUntil = "domcontentloaded",
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Переходит по адресу в текущей или новой вкладке.
        Args: url: адрес; wait_until: событие; new_tab: новая вкладка. Returns: состояние."""
        async with self._lock, translate_errors("навигация"):
            self.policy.validate(url)
            context = self._require_context()
            if new_tab:
                page = await context.new_page()
                self._register_page(page)
            else:
                page = await self._require_page()
            await page.goto(url, wait_until=wait_until)
            self.policy.validate(page.url)
            self._active_frame = None
            return await self._status_unlocked()

    async def snapshot(self, *, max_nodes: int = 100, text_limit: int = 500) -> dict[str, Any]:
        """Возвращает снимок страницы. Args: max_nodes: узлы; text_limit: текст. Returns: снимок."""
        async with self._lock, translate_errors("чтение снимка страницы"):
            page = await self._require_page()
            return await snapshot(page, max_nodes=max_nodes, text_limit=text_limit)

    async def find(
        self,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Ищет элементы по тексту, роли или селектору.
        Args: text: текст; role: роль; selector: CSS; exact: точно; limit: лимит.
        Returns: список."""
        async with self._lock, translate_errors("поиск элементов"):
            page = await self._require_page()
            return await find(
                page,
                text=text,
                role=role,
                selector=selector,
                exact=exact,
                limit=limit,
            )

    async def click(
        self,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Literal["left", "right", "middle"],
        fallback_locator: LocatorSpec | None = None,
        dialog_action: Literal["accept", "dismiss"] | None = None,
        dialog_text: str | None = None,
    ) -> dict[str, Any]:
        """Кликает по элементу или координатам с резервным локатором и диалогом.

        Returns:
            Состояние браузера после выполнения клика.
        """
        async with self._lock, translate_errors("клик"):
            if selector is None and (x is None or y is None):
                raise BrowserMcpError("Укажите selector или обе координаты x и y.")
            if (x is None) != (y is None):
                raise BrowserMcpError("Координаты x и y должны быть указаны вместе.")
            if dialog_action is not None:
                self._dialog_action = dialog_action
                self._dialog_text = dialog_text if dialog_action == "accept" else None
            page = await self._require_page()
            if selector is not None:
                context = await self._locator_context()
                resolution = await self._resolve_action(
                    context,
                    selector,
                    fallback_locator,
                    self.settings.action_timeout_ms,
                )
                if resolution.point is not None:
                    await page.mouse.click(*resolution.point, button=button)
                elif (
                    self.settings.humanize
                    and self._active_frame is None
                    and resolution.strategy == "selector"
                    and not resolution.healed
                ):
                    await async_click(page, selector=selector, x=None, y=None, button=button)
                elif resolution.locator is not None:
                    await resolution.locator.click(button=button)
                else:
                    raise BrowserMcpError("Не удалось определить элемент для клика.")
            elif self.settings.humanize:
                await async_click(page, selector=None, x=x, y=y, button=button)
            elif x is not None and y is not None:
                await page.mouse.click(x, y, button=button)
            return await self._status_unlocked()

    async def type_text(
        self,
        *,
        selector: str,
        text: str,
        clear: bool,
        humanize: bool | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Вводит текст с очисткой, гуманизацией и резервным локатором.

        Returns:
            Состояние браузера после ввода текста.
        """
        async with self._lock, translate_errors("ввод текста"):
            page = await self._require_page()
            context = await self._locator_context()
            resolution = await self._resolve_action(
                context,
                selector,
                fallback_locator,
                self.settings.action_timeout_ms,
            )
            if resolution.locator is None:
                if resolution.point is None:
                    raise BrowserMcpError("Не удалось определить поле для ввода текста.")
                await page.mouse.click(*resolution.point)
                if clear:
                    await page.keyboard.press("Control+A")
                await page.keyboard.insert_text(text)
                return await self._status_unlocked()
            locator = resolution.locator
            await locator.scroll_into_view_if_needed()
            if clear:
                await locator.fill("")
            use_humanize = self.settings.humanize if humanize is None else humanize
            if (
                use_humanize
                and self._active_frame is None
                and resolution.strategy == "selector"
                and not resolution.healed
            ):
                await async_type_text(
                    page,
                    selector,
                    text,
                    error_rate=self.settings.typing_error_rate,
                    speed_wpm=self.settings.typing_speed_wpm,
                    paste_threshold=120,
                )
            elif use_humanize:
                await locator.press_sequentially(text)
            else:
                await locator.fill(text)
            return await self._status_unlocked()

    async def press(
        self,
        *,
        selector: str,
        key: str,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Нажимает клавишу на элементе с резервным локатором.

        Returns:
            Состояние браузера после нажатия клавиши.
        """
        async with self._lock, translate_errors("нажатие клавиши"):
            context = await self._locator_context()
            resolution = await self._resolve_action(
                context,
                selector,
                fallback_locator,
                self.settings.action_timeout_ms,
            )
            if resolution.locator is None:
                raise BrowserMcpError("Для нажатия клавиши требуется DOM-локатор.")
            await resolution.locator.press(key)
            return await self._status_unlocked()

    async def select_option(
        self,
        *,
        selector: str,
        value: str | None,
        label: str | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Выбирает вариант по значению или подписи с резервным локатором.

        Returns:
            Состояние браузера после выбора варианта.
        """
        async with self._lock, translate_errors("выбор варианта"):
            if (value is None) == (label is None):
                raise BrowserMcpError("Укажите ровно одно из полей: value или label.")
            context = await self._locator_context()
            resolution = await self._resolve_action(
                context,
                selector,
                fallback_locator,
                self.settings.action_timeout_ms,
            )
            if resolution.locator is None:
                raise BrowserMcpError("Для выбора option требуется DOM-локатор.")
            await resolution.locator.select_option(value=value, label=label)
            return await self._status_unlocked()

    async def scroll(self, *, x: int | None, y: int | None) -> dict[str, Any]:
        """Прокручивает страницу. Args: x: X; y: Y. Returns: состояние."""
        async with self._lock, translate_errors("прокрутка"):
            page = await self._require_page()
            position = await page.evaluate("[window.scrollX || 0, window.scrollY || 0]")
            if not isinstance(position, list) or len(position) != 2:
                raise BrowserMcpError("Не удалось определить текущую позицию прокрутки.")
            target_x = int(position[0]) if x is None else x
            target_y = int(position[1]) if y is None else y
            if self.settings.humanize:
                await async_scroll_to(page, target_x, target_y)
            else:
                await page.evaluate("([x, y]) => window.scrollTo(x, y)", [target_x, target_y])
            return await self._status_unlocked()

    async def screenshot(
        self,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
    ) -> Screenshot:
        """Снимает экран. Args: full_page: страница; image_format: формат. Returns: снимок."""
        async with self._lock, translate_errors("снимок экрана"):
            page = await self._require_page()
            data = await page.screenshot(full_page=full_page, type=image_format)
            directory = self.settings.effective_screenshot_dir
            ensure_dir(directory)
            timestamp = utc_now().strftime("%Y%m%dT%H%M%S%fZ")
            path = directory / f"{timestamp}-{uuid.uuid4().hex[:8]}.{image_format}"
            atomic_write(path, data, mode="wb")
            return Screenshot(data=data, image_format=image_format, path=path)

    async def extract_text(self, *, max_chars: int) -> dict[str, Any]:
        """Извлекает текст страницы. Args: max_chars: лимит. Returns: текст и метаданные."""
        async with self._lock, translate_errors("извлечение текста"):
            page = await self._require_page()
            text = await page.locator("body").inner_text()
            truncated = len(text) > max_chars
            return {
                "url": page.url,
                "title": await page.title(),
                "text": text[:max_chars],
                "truncated": truncated,
                "total_chars": len(text),
            }

    async def evaluate(self, script: str) -> Any:
        """Выполняет JavaScript. Args: script: код. Returns: результат."""
        async with self._lock, translate_errors("выполнение JavaScript"):
            if not self.settings.allow_evaluate:
                raise BrowserMcpError(
                    "Выполнение JavaScript отключено. "
                    "Включите BROWSER_STEALTH_MCP_ALLOW_EVALUATE=true."
                )
            page = await self._require_page()
            return await page.evaluate(script)

    async def new_tab(self, url: str | None = None) -> dict[str, Any]:
        """Создаёт вкладку и открывает адрес. Args: url: адрес или None. Returns: состояние."""
        async with self._lock, translate_errors("создание вкладки"):
            context = self._require_context()
            page = await context.new_page()
            self._register_page(page)
            if url is not None:
                await self._navigate_unlocked(url)
            return await self._status_unlocked()

    async def list_tabs(self) -> list[dict[str, Any]]:
        """Возвращает открытые вкладки. Returns: список вкладок."""
        async with self._lock, translate_errors("получение списка вкладок"):
            self._require_context()
            tabs: list[dict[str, Any]] = []
            for tab_id, page in self._pages.items():
                tabs.append(
                    {
                        "id": tab_id,
                        "url": page.url,
                        "title": await self._page_title(page),
                        "active": tab_id == self._active_tab_id,
                    }
                )
            return tabs

    async def select_tab(self, tab_id: str) -> dict[str, Any]:
        """Активирует вкладку. Args: tab_id: идентификатор. Returns: состояние."""
        async with self._lock, translate_errors("выбор вкладки"):
            if tab_id not in self._pages:
                raise BrowserMcpError(f"Вкладка {tab_id!r} не найдена.")
            self._active_tab_id = tab_id
            self._active_frame = None
            await self._pages[tab_id].bring_to_front()
            return await self._status_unlocked()

    async def close_tab(self, tab_id: str | None = None) -> dict[str, Any]:
        """Закрывает вкладку. Args: tab_id: идентификатор или None. Returns: состояние."""
        async with self._lock, translate_errors("закрытие вкладки"):
            context = self._require_context()
            target_id = tab_id or self._active_tab_id
            if target_id is None:
                return await self._status_unlocked()
            page = self._pages.get(target_id)
            if page is None:
                raise BrowserMcpError(f"Вкладка {target_id!r} не найдена.")
            await page.close()
            self._forget_page(page)
            if not self._pages:
                self._register_page(await context.new_page())
            return await self._status_unlocked()

    async def go_back(self) -> dict[str, Any]:
        """Переходит назад в истории. Returns: состояние."""
        async with self._lock, translate_errors("переход назад"):
            page = await self._require_page()
            await page.go_back(wait_until="domcontentloaded")
            self.policy.validate(page.url)
            self._active_frame = None
            return await self._status_unlocked()

    async def go_forward(self) -> dict[str, Any]:
        """Переходит вперёд в истории. Returns: состояние."""
        async with self._lock, translate_errors("переход вперёд"):
            page = await self._require_page()
            await page.go_forward(wait_until="domcontentloaded")
            self.policy.validate(page.url)
            self._active_frame = None
            return await self._status_unlocked()

    async def reload(self) -> dict[str, Any]:
        """Перезагружает страницу. Returns: состояние."""
        async with self._lock, translate_errors("перезагрузка"):
            page = await self._require_page()
            await page.reload(wait_until="domcontentloaded")
            self.policy.validate(page.url)
            self._active_frame = None
            return await self._status_unlocked()

    async def wait_for(
        self,
        *,
        selector: str | None,
        text: str | None,
        timeout_ms: int | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Ожидает видимый элемент или текст с резервным локатором.

        Returns:
            Состояние браузера после появления элемента или текста.
        """
        async with self._lock, translate_errors("ожидание элемента"):
            if (selector is None) == (text is None):
                raise BrowserMcpError("Укажите ровно одно из полей: selector или text.")
            context = await self._locator_context()
            timeout = timeout_ms or self.settings.action_timeout_ms
            if selector is None:
                primary = context.get_by_text(text or "", exact=False).first
                if fallback_locator is None:
                    await primary.wait_for(state="visible", timeout=timeout)
                    return await self._status_unlocked()
                primary_timeout = max(1, timeout // 2)
                try:
                    await primary.wait_for(state="visible", timeout=primary_timeout)
                    return await self._status_unlocked()
                except PlaywrightError:
                    resolution = await self._resolver.resolve(
                        context,
                        fallback_locator,
                        max(1, timeout - primary_timeout),
                    )
                    if resolution.locator is None and resolution.point is None:
                        raise BrowserMcpError(
                            "Не удалось определить элемент для ожидания."
                        ) from None
                    return await self._status_unlocked()
            resolution = await self._resolve_action(
                context,
                selector,
                fallback_locator,
                timeout,
            )
            if resolution.locator is None and resolution.point is None:
                raise BrowserMcpError("Не удалось определить элемент для ожидания.")
            return await self._status_unlocked()

    async def save_profile(self, name: str) -> Path:
        """Сохраняет профиль. Args: name: имя. Returns: путь к архиву."""
        async with self._lock, translate_errors("сохранение профиля"):
            context = self._require_context()
            path = self._profile_archive_path(name)
            ensure_dir(path.parent)
            profile = await ProfileManager.export_from_playwright(context)
            ProfileManager.save(profile, path, password=self.settings.effective_profile_password)
            return path

    async def load_profile(self, name: str) -> dict[str, Any]:
        """Загружает профиль. Args: name: имя. Returns: состояние."""
        async with self._lock, translate_errors("загрузка профиля"):
            await self._launch_connection()
            context = self._require_context()
            path = self._profile_archive_path(name)
            if not path.is_file():
                raise BrowserMcpError(f"Архив профиля не найден: {path}.")
            profile = ProfileManager.load(path, password=self.settings.effective_profile_password)
            await ProfileManager.import_to_playwright(context, profile)
            await self._require_page()
            return await self._status_unlocked()

    async def _resolve_action(
        self,
        context: LocatorContext,
        selector: str,
        fallback_locator: LocatorSpec | None,
        timeout_ms: int,
    ) -> LocatorResolution:
        primary = LocatorSpec(selector=selector)
        if fallback_locator is None:
            return await self._resolver.resolve(context, primary, timeout_ms)
        primary_timeout = max(1, timeout_ms // 2)
        try:
            return await self._resolver.resolve(context, primary, primary_timeout)
        except BrowserMcpError:
            fallback = await self._resolver.resolve(
                context,
                fallback_locator,
                max(1, timeout_ms - primary_timeout),
            )
            return replace(fallback, healed=True)

    async def _launch_connection(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        try:
            await self._connection.launch(
                connection_mode=connection_mode,
                cdp_endpoint=cdp_endpoint,
            )
        except Exception:
            self._clear_page_state()
            raise

    def _handle_context_closed(self, _: BrowserContext) -> None:
        self._clear_page_state()

    def _clear_page_state(self) -> None:
        self._pages.clear()
        self._page_ids.clear()
        self._active_tab_id = None
        self._active_frame = None

    async def _navigate_unlocked(self, url: str) -> None:
        self.policy.validate(url)
        page = await self._require_page()
        await page.goto(url, wait_until="domcontentloaded")
        self.policy.validate(page.url)
        self._active_frame = None

    def _require_context(self) -> BrowserContext:
        return self._connection.require_context()

    async def _require_page(self) -> Page:
        self._require_context()
        if self._active_tab_id is None or self._active_tab_id not in self._pages:
            self._active_tab_id = next(iter(self._pages), None)
        page = self._pages.get(self._active_tab_id or "")
        if page is None:
            page = await self._require_context().new_page()
            self._register_page(page)
        return page

    def _register_page(self, page: Page) -> None:
        if page in self._page_ids:
            tab_id = self._page_ids[page]
        else:
            tab_id = uuid.uuid4().hex[:12]
            self._page_ids[page] = tab_id
            self._pages[tab_id] = page
            page.on("close", lambda closed: self._forget_page(closed))
        self._active_tab_id = tab_id
        self._active_frame = None
        self._attach_dialog_listener(page)

    def _forget_page(self, page: Page) -> None:
        tab_id = self._page_ids.pop(page, None)
        if tab_id is None:
            return
        self._pages.pop(tab_id, None)
        if self._active_tab_id == tab_id:
            self._active_tab_id = next(iter(self._pages), None)

    async def _guard_navigation(self, route: Route) -> None:
        request: Request = route.request
        if request.is_navigation_request():
            try:
                self.policy.validate(request.url)
            except BrowserMcpError as exc:
                logger.warning("Заблокирована навигация: %s", exc)
                await route.abort()
                return
        await route.continue_()

    async def _status_unlocked(self) -> dict[str, Any]:
        state = self._connection.state
        context = state.context
        if context is None:
            return {
                "launched": False,
                "connection_mode": self.settings.connection_mode,
                "owns_browser": False,
                "headless": self.settings.headless,
                "profile_dir": str(self.settings.effective_profile_dir),
                "proxy": None,
                "cdp_endpoint": None,
                "tab_count": 0,
                "active_tab_id": None,
                "url": None,
                "title": None,
            }
        page = self._pages.get(self._active_tab_id or "")
        browser_version = context.browser.version if context.browser is not None else None
        return {
            "launched": True,
            "connection_mode": state.connection_mode,
            "owns_browser": state.owns_browser,
            "headless": self.settings.headless if state.owns_browser else None,
            "profile_dir": str(state.profile_dir) if state.profile_dir is not None else None,
            "proxy": masked_proxy(state.proxy) if state.owns_browser else "inherited",
            "cdp_endpoint": state.cdp_endpoint.url if state.cdp_endpoint is not None else None,
            "browser_version": browser_version,
            "tab_count": len(self._pages),
            "active_tab_id": self._active_tab_id,
            "url": page.url if page is not None else None,
            "title": await self._page_title(page) if page is not None else None,
        }

    @staticmethod
    async def _page_title(page: Page) -> str | None:
        try:
            return await page.title()
        except PlaywrightError:
            return None

    def _profile_archive_path(self, name: str) -> Path:
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) is None:
            raise BrowserMcpError(
                "Имя профиля может содержать только буквы, цифры, _ и - (до 64 символов)."
            )
        return self.settings.state_dir / "profiles" / f"{name}.chprofile"


__all__ = ["PlaywrightAdapter"]
