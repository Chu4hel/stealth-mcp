"""Действия пользователя на активной странице для адаптера."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Literal, Protocol

from browser_stealth_mcp.browser.driver import (
    BrowserDriver,
    DialogAction,
    LocatorContext,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.locators import LocatorResolution, LocatorResolver
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:

    class _ActionHost(Protocol):
        settings: Settings
        _lock: asyncio.Lock
        _active_frame: Any | None
        _dialog_action: DialogAction
        _dialog_text: str | None
        _driver: BrowserDriver
        _resolver: LocatorResolver

        async def _require_page(self) -> TabHandle: ...

        async def _locator_context(self) -> LocatorContext: ...

        async def _status_unlocked(self) -> dict[str, Any]: ...

        async def _move_cursor(self, page: TabHandle, x: float | None, y: float | None) -> None: ...

        async def _move_cursor_to_locator(self, page: TabHandle, locator: Any | None) -> None: ...

else:

    class _ActionHost:
        pass


class BrowserActionsMixin(_ActionHost):
    """Кликает, печатает и прокручивает страницу через драйвер."""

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
                    await self._move_cursor(page, *resolution.point)
                    await self._driver.mouse_click(page, *resolution.point, button=button)
                elif (
                    self.settings.humanize
                    and self._active_frame is None
                    and resolution.strategy == "selector"
                    and not resolution.healed
                ):
                    await self._move_cursor_to_locator(page, resolution.locator)
                    await self._driver.humanized_click(
                        page, selector=selector, x=None, y=None, button=button
                    )
                elif resolution.locator is not None:
                    await self._move_cursor_to_locator(page, resolution.locator)
                    await resolution.locator.click(button=button)
                else:
                    raise BrowserMcpError("Не удалось определить элемент для клика.")
            elif self.settings.humanize:
                await self._move_cursor(page, x, y)
                await self._driver.humanized_click(page, selector=None, x=x, y=y, button=button)
            elif x is not None and y is not None:
                await self._move_cursor(page, x, y)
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
                await self._move_cursor(page, *resolution.point)
                await self._driver.mouse_click(page, *resolution.point, button="left")
                if clear:
                    await self._driver.keyboard_press(page, "Control+A")
                await self._driver.keyboard_insert_text(page, text)
                return await self._status_unlocked()
            locator = resolution.locator
            await self._move_cursor_to_locator(page, locator)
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


__all__ = ["BrowserActionsMixin"]
