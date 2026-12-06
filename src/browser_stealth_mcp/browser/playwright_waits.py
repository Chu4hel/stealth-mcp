"""Ожидание элементов и текста на активной странице."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from browser_stealth_mcp.browser.driver import (
    BrowserDriver,
    LocatorContext,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.locators import LocatorResolution, LocatorResolver
from browser_stealth_mcp.browser.page_kind import PageState
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import (
    BrowserBlockedError,
    BrowserMcpError,
    BrowserNotFoundError,
    BrowserTimeoutError,
)

if TYPE_CHECKING:

    class _WaitHost(Protocol):
        settings: Settings
        _lock: asyncio.Lock
        _driver: BrowserDriver
        _resolver: LocatorResolver

        async def _require_page(self) -> TabHandle: ...

        async def _locator_context(self) -> LocatorContext: ...

        async def _status_unlocked(self) -> dict[str, Any]: ...

        async def _page_state(
            self,
            page: TabHandle,
            *,
            status: dict[str, Any] | None = None,
        ) -> PageState: ...

        async def _target_present(
            self,
            page: TabHandle,
            *,
            selector: str | None,
            text: str | None,
        ) -> bool: ...

        async def _resolve_action(
            self,
            context: LocatorContext,
            selector: str,
            fallback_locator: LocatorSpec | None,
            timeout_ms: int,
        ) -> LocatorResolution: ...

else:

    class _WaitHost:
        pass


class BrowserWaitsMixin(_WaitHost):
    """Дожидается видимого элемента и объясняет, почему не дождался."""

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

        Raises:
            BrowserBlockedError: страница показала проверку или блокировку.
            BrowserNotFoundError: элемента или текста нет на странице.
            BrowserTimeoutError: элемент есть, но не стал видимым за отведённое время.
        """
        async with self._lock, translate_errors("ожидание элемента"):
            if (selector is None) == (text is None):
                raise BrowserMcpError("Укажите ровно одно из полей: selector или text.")
            page = await self._require_page()
            timeout = timeout_ms or self.settings.action_timeout_ms
            try:
                await self._await_target(
                    page,
                    selector=selector,
                    text=text,
                    timeout=timeout,
                    fallback_locator=fallback_locator,
                )
            except Exception as exc:
                raise await self._wait_failure(
                    page,
                    selector=selector,
                    text=text,
                    timeout=timeout,
                ) from exc
            return await self._status_unlocked()

    async def _await_target(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        text: str | None,
        timeout: int,
        fallback_locator: LocatorSpec | None,
    ) -> None:
        context = await self._locator_context()
        if selector is None:
            primary = context.get_by_text(text or "", exact=False).first
            if fallback_locator is None:
                await primary.wait_for(state="visible", timeout=timeout)
                return
            primary_timeout = max(1, timeout // 2)
            try:
                await primary.wait_for(state="visible", timeout=primary_timeout)
                return
            except Exception:
                resolution = await self._resolver.resolve(
                    context,
                    fallback_locator,
                    max(1, timeout - primary_timeout),
                )
                if resolution.locator is None and resolution.point is None:
                    raise BrowserNotFoundError(
                        "Не удалось определить элемент для ожидания."
                    ) from None
                return
        resolution = await self._resolve_action(
            context,
            selector,
            fallback_locator,
            timeout,
        )
        if resolution.locator is None and resolution.point is None:
            raise BrowserNotFoundError("Не удалось определить элемент для ожидания.")

    async def _wait_failure(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        text: str | None,
        timeout: int,
    ) -> BrowserMcpError:
        target = f"селектор {selector}" if selector is not None else f"текст {text!r}"
        state = await self._page_state(page)
        if state.kind in ("challenge", "blocked"):
            return BrowserBlockedError(
                f"Вместо страницы показана проверка или блокировка: {state.summary} "
                f"Не дождались элемента ({target})."
            )
        if not await self._target_present(page, selector=selector, text=text):
            return BrowserNotFoundError(
                f"Элемент не найден на странице ({target}): {state.summary}"
            )
        return BrowserTimeoutError(
            f"Элемент есть в разметке, но не стал видимым за {timeout} мс ({target})."
        )


__all__ = ["BrowserWaitsMixin"]
