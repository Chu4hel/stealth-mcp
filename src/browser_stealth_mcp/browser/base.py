"""Общая оркестрация браузерных операций поверх протокола драйвера."""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from chutils import setup_logger
from chutils.fs import atomic_write, ensure_dir
from chutils.time import utc_now

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.driver import (
    BrowserDriver,
    DialogAction,
    LocatorContext,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.locators import LocatorResolution
from browser_stealth_mcp.browser.playwright_assertions import (
    BrowserAssertionsMixin,
)
from browser_stealth_mcp.browser.playwright_capabilities import (
    BrowserCapabilitiesMixin,
)
from browser_stealth_mcp.browser.proxy_config import masked_proxy
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import Screenshot

logger = setup_logger(__name__, file_logging=False)


class BrowserAdapterBase(BrowserCapabilitiesMixin, BrowserAssertionsMixin):
    """Реализует публичный контракт поверх примитивов одного драйвера."""

    def __init__(
        self,
        settings: Settings,
        policy: URLPolicy | None = None,
        *,
        driver_factory: Callable[[Settings, URLPolicy], BrowserDriver],
    ) -> None:
        self.settings = settings
        self.policy = policy or URLPolicy(
            allowed_domains=settings.allowed_domains,
            block_private_networks=settings.block_private_networks,
        )
        self._lock = asyncio.Lock()
        self._pages: dict[str, TabHandle] = {}
        self._page_ids: dict[object, str] = {}
        self._owned_tabs: set[str] = set()
        self._foreign_tabs: set[str] = set()
        self._active_tab_id: str | None = None
        self._driver = driver_factory(settings, self.policy)
        self._init_capabilities(settings)

    @property
    def action(self) -> DialogAction | None:
        """Действие для следующего JavaScript-диалога."""
        return self._dialog_action

    @property
    def prompt_text(self) -> str | None:
        """Текст ответа для accept."""
        return self._dialog_text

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
                await self._close_owned_tabs()
                await self._driver.close()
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
            self._driver.ensure_ready()
            closed_tabs: list[dict[str, Any]] = []
            if new_tab:
                page = await self._driver.new_page()
                self._register_page(page, owned=True)
                closed_tabs = await self._enforce_tab_limit()
            else:
                page = await self._require_page()
            await self._driver.goto(page, url, wait_until=wait_until)
            self.policy.validate(self._driver.url(page))
            self._active_frame = None
            status = await self._status_unlocked()
            if closed_tabs:
                status["closed_tabs"] = closed_tabs
            return status

    async def snapshot(self, *, max_nodes: int = 100, text_limit: int = 500) -> dict[str, Any]:
        """Возвращает снимок страницы. Args: max_nodes: узлы; text_limit: текст. Returns: снимок."""
        async with self._lock, translate_errors("чтение снимка страницы"):
            page = await self._require_page()
            return await self._driver.snapshot(page, max_nodes=max_nodes, text_limit=text_limit)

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
            return await self._driver.find(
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
                    await self._driver.mouse_click(page, *resolution.point, button=button)
                elif (
                    self.settings.humanize
                    and self._active_frame is None
                    and resolution.strategy == "selector"
                    and not resolution.healed
                ):
                    await self._driver.humanized_click(
                        page, selector=selector, x=None, y=None, button=button
                    )
                elif resolution.locator is not None:
                    await resolution.locator.click(button=button)
                else:
                    raise BrowserMcpError("Не удалось определить элемент для клика.")
            elif self.settings.humanize:
                await self._driver.humanized_click(page, selector=None, x=x, y=y, button=button)
            elif x is not None and y is not None:
                await self._driver.mouse_click(page, x, y, button=button)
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
                await self._driver.mouse_click(page, *resolution.point, button="left")
                if clear:
                    await self._driver.keyboard_press(page, "Control+A")
                await self._driver.keyboard_insert_text(page, text)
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
                await self._driver.humanized_type(
                    page,
                    selector,
                    text,
                    error_rate=self.settings.typing_error_rate,
                    speed_wpm=round(self.settings.typing_speed_wpm),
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
            position = await self._driver.evaluate(
                page, "[window.scrollX || 0, window.scrollY || 0]"
            )
            if not isinstance(position, list) or len(position) != 2:
                raise BrowserMcpError("Не удалось определить текущую позицию прокрутки.")
            target_x = int(position[0]) if x is None else x
            target_y = int(position[1]) if y is None else y
            if self.settings.humanize:
                await self._driver.humanized_scroll(page, target_x, target_y)
            else:
                await self._driver.evaluate(
                    page, "([x, y]) => window.scrollTo(x, y)", [target_x, target_y]
                )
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
            data = await self._driver.screenshot(
                page, full_page=full_page, image_format=image_format
            )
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
            text = await self._driver.locator_context(page).locator("body").inner_text()
            truncated = len(text) > max_chars
            return {
                "url": self._driver.url(page),
                "title": await self._driver.title(page),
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
            return await self._driver.evaluate(page, script)

    async def new_tab(self, url: str | None = None) -> dict[str, Any]:
        """Создаёт вкладку и открывает адрес. Args: url: адрес или None. Returns: состояние."""
        async with self._lock, translate_errors("создание вкладки"):
            self._driver.ensure_ready()
            page = await self._driver.new_page()
            self._register_page(page, owned=True)
            closed_tabs = await self._enforce_tab_limit()
            if url is not None:
                await self._navigate_unlocked(url)
            status = await self._status_unlocked()
            if closed_tabs:
                status["closed_tabs"] = closed_tabs
            return status

    async def list_tabs(self) -> list[dict[str, Any]]:
        """Возвращает открытые вкладки. Returns: список вкладок."""
        async with self._lock, translate_errors("получение списка вкладок"):
            self._driver.ensure_ready()
            tabs: list[dict[str, Any]] = []
            for tab_id, page in self._pages.items():
                tabs.append(
                    {
                        "id": tab_id,
                        "url": self._driver.url(page),
                        "title": await self._page_title(page),
                        "active": tab_id == self._active_tab_id,
                        "owned": tab_id not in self._foreign_tabs,
                    }
                )
            return tabs

    async def select_tab(self, tab_id: str) -> dict[str, Any]:
        """Активирует вкладку. Args: tab_id: идентификатор. Returns: состояние."""
        async with self._lock, translate_errors("выбор вкладки"):
            if tab_id not in self._pages:
                raise BrowserMcpError(f"Вкладка {tab_id!r} не найдена.")
            page = self._pages[tab_id]
            self._active_tab_id = tab_id
            self._active_frame = None
            if tab_id not in self._foreign_tabs:
                await self._driver.bring_to_front(page)
            return await self._status_unlocked()

    async def close_tab(self, tab_id: str | None = None) -> dict[str, Any]:
        """Закрывает вкладку. Args: tab_id: идентификатор или None. Returns: состояние."""
        async with self._lock, translate_errors("закрытие вкладки"):
            self._driver.ensure_ready()
            target_id = tab_id or self._active_tab_id
            if target_id is None:
                return await self._status_unlocked()
            page = self._pages.get(target_id)
            if page is None:
                raise BrowserMcpError(f"Вкладка {target_id!r} не найдена.")
            if target_id in self._foreign_tabs:
                raise BrowserMcpError(
                    "Вкладка принадлежит пользователю, её нельзя закрыть через MCP."
                )
            await self._driver.close_page(page)
            self._forget_page(page)
            if not self._pages:
                self._register_page(await self._driver.new_page(), owned=True)
            return await self._status_unlocked()

    async def go_back(self) -> dict[str, Any]:
        """Переходит назад в истории. Returns: состояние."""
        async with self._lock, translate_errors("переход назад"):
            page = await self._require_page()
            await self._driver.go_back(page)
            self.policy.validate(self._driver.url(page))
            self._active_frame = None
            return await self._status_unlocked()

    async def go_forward(self) -> dict[str, Any]:
        """Переходит вперёд в истории. Returns: состояние."""
        async with self._lock, translate_errors("переход вперёд"):
            page = await self._require_page()
            await self._driver.go_forward(page)
            self.policy.validate(self._driver.url(page))
            self._active_frame = None
            return await self._status_unlocked()

    async def reload(self) -> dict[str, Any]:
        """Перезагружает страницу. Returns: состояние."""
        async with self._lock, translate_errors("перезагрузка"):
            page = await self._require_page()
            await self._driver.reload(page)
            self.policy.validate(self._driver.url(page))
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
                except Exception:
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
            self._driver.ensure_ready()
            path = self._profile_archive_path(name)
            ensure_dir(path.parent)
            profile = await self._driver.export_profile()
            self._driver.write_profile(profile, path, self.settings.effective_profile_password)
            return path

    async def load_profile(self, name: str) -> dict[str, Any]:
        """Загружает профиль. Args: name: имя. Returns: состояние."""
        async with self._lock, translate_errors("загрузка профиля"):
            await self._launch_connection()
            path = self._profile_archive_path(name)
            if not path.is_file():
                raise BrowserMcpError(f"Архив профиля не найден: {path}.")
            profile = self._driver.read_profile(path, self.settings.effective_profile_password)
            await self._driver.import_profile(profile)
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
            await self._driver.launch(
                connection_mode=connection_mode,
                cdp_endpoint=cdp_endpoint,
            )
        except Exception:
            self._clear_page_state()
            raise

    def _handle_context_closed(self, _: object) -> None:
        self._clear_page_state()

    def _clear_page_state(self) -> None:
        self._pages.clear()
        self._page_ids.clear()
        self._owned_tabs.clear()
        self._foreign_tabs.clear()
        self._active_tab_id = None
        self._active_frame = None

    async def _navigate_unlocked(self, url: str) -> None:
        self.policy.validate(url)
        page = await self._require_page()
        await self._driver.goto(page, url)
        self.policy.validate(self._driver.url(page))
        self._active_frame = None

    def _require_context(self) -> None:
        self._driver.ensure_ready()

    async def _require_page(self) -> TabHandle:
        self._require_context()
        page = self._pages.get(self._active_tab_id or "")
        if page is None or (self._active_tab_id or "") in self._foreign_tabs:
            for tab_id, candidate in self._pages.items():
                if tab_id not in self._foreign_tabs:
                    self._active_tab_id = tab_id
                    self._active_frame = None
                    page = candidate
                    break
            else:
                page = await self._driver.new_page()
                self._register_page(page, owned=True)
        return page

    def _register_page(self, page: TabHandle, *, owned: bool | None = None) -> None:
        if owned is None:
            owned = True
        if page in self._page_ids:
            tab_id = self._page_ids[page]
            if owned and tab_id in self._foreign_tabs:
                self._foreign_tabs.discard(tab_id)
                self._owned_tabs.add(tab_id)
        else:
            tab_id = uuid.uuid4().hex[:12]
            self._page_ids[page] = tab_id
            self._pages[tab_id] = page
            if owned:
                self._owned_tabs.add(tab_id)
            else:
                self._foreign_tabs.add(tab_id)
            self._driver.on_close(page, self._forget_page)
        self._active_tab_id = tab_id
        self._active_frame = None
        self._driver.attach_dialogs(page, self)

    def _forget_page(self, page: TabHandle) -> None:
        tab_id = self._page_ids.pop(page, None)
        if tab_id is None:
            return
        self._pages.pop(tab_id, None)
        self._owned_tabs.discard(tab_id)
        self._foreign_tabs.discard(tab_id)
        if self._active_tab_id == tab_id:
            self._active_tab_id = next(iter(self._pages), None)

    async def _enforce_tab_limit(self) -> list[dict[str, Any]]:
        closed: list[dict[str, Any]] = []
        while len(self._owned_tabs) > self.settings.max_tabs:
            older = [
                tab_id
                for tab_id in self._pages
                if tab_id in self._owned_tabs and tab_id != self._active_tab_id
            ]
            if not older:
                break
            tab_id = older[0]
            page = self._pages[tab_id]
            closed.append({"id": tab_id, "url": self._driver.url(page)})
            await self._driver.close_page(page)
            self._forget_page(page)
        return closed

    async def _close_owned_tabs(self) -> None:
        for tab_id in list(self._owned_tabs):
            page = self._pages.get(tab_id)
            if page is None:
                continue
            try:
                await self._driver.close_page(page)
            except Exception:
                logger.debug("Не удалось закрыть вкладку сессии.", exc_info=True)
            finally:
                self._forget_page(page)

    async def _status_unlocked(self) -> dict[str, Any]:
        state = self._driver.state()
        if not state.launched:
            return {
                "launched": False,
                "connection_mode": self.settings.connection_mode,
                "owns_browser": False,
                "headless": self.settings.headless,
                "profile_dir": str(self.settings.effective_profile_dir),
                "proxy": None,
                "cdp_endpoint": None,
                "tab_count": 0,
                "owned_tab_count": 0,
                "foreign_tab_count": 0,
                "active_tab_id": None,
                "url": None,
                "title": None,
            }
        page = self._pages.get(self._active_tab_id or "")
        return {
            "launched": True,
            "connection_mode": state.connection_mode,
            "owns_browser": state.owns_browser,
            "headless": self.settings.headless if state.owns_browser else None,
            "profile_dir": str(state.profile_dir) if state.profile_dir is not None else None,
            "proxy": masked_proxy(state.proxy) if state.owns_browser else "inherited",
            "cdp_endpoint": state.cdp_endpoint,
            "browser_version": state.browser_version,
            "tab_count": len(self._pages),
            "owned_tab_count": len(self._owned_tabs),
            "foreign_tab_count": len(self._foreign_tabs),
            "active_tab_id": self._active_tab_id,
            "url": self._driver.url(page) if page is not None else None,
            "title": await self._page_title(page) if page is not None else None,
        }

    async def _page_title(self, page: TabHandle) -> str | None:
        return await self._driver.title(page)

    def _profile_archive_path(self, name: str) -> Path:
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) is None:
            raise BrowserMcpError(
                "Имя профиля может содержать только буквы, цифры, _ и - (до 64 символов)."
            )
        return self.settings.state_dir / "profiles" / f"{name}.chprofile"


__all__ = ["BrowserAdapterBase"]
