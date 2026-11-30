"""Проверки состояния страницы для адаптера."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from browser_stealth_mcp.browser.driver import (
    BrowserDriver,
    DialogChoice,
    LocatorContext,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.locators import LocatorResolver
from browser_stealth_mcp.core.contracts import AssertionSpec
from browser_stealth_mcp.core.errors import AssertionFailure, BrowserMcpError

if TYPE_CHECKING:

    class _AssertionHost(DialogChoice, Protocol):
        _lock: asyncio.Lock
        _resolver: LocatorResolver
        _driver: BrowserDriver

        async def _require_page(self) -> TabHandle: ...

        async def _locator_context(self) -> LocatorContext: ...

else:

    class _AssertionHost:
        pass


_T = TypeVar("_T")


class PlaywrightAssertionsMixin(_AssertionHost):
    """Реализует явные проверки без произвольного JavaScript."""

    async def assert_expectation(self, *, assertion: AssertionSpec) -> dict[str, Any]:
        """Проверяет состояние страницы и возвращает безопасный результат.

        Args:
            assertion: Вид проверки, ожидаемое значение, locator и таймаут.

        Returns:
            Словарь с passed=True, kind и фактическими метаданными проверки.

        Raises:
            AssertionFailure: Если ожидаемое состояние не наступило за таймаут.
            BrowserMcpError: Если операция не может быть выполнена.
        """
        async with self._lock, translate_errors("проверка ожидаемого состояния"):
            page = await self._require_page()
            self._driver.attach_dialogs(page, self)
            kind = assertion.kind
            if kind in {"visible", "hidden"}:
                return await self._assert_visibility(assertion)
            if kind in {"url", "title"}:
                expected = str(assertion.expected)

                async def read_page_value(_: int) -> str:
                    if kind == "url":
                        return self._driver.url(page)
                    return (await self._driver.title(page)) or ""

                page_actual = await self._poll_assertion(
                    kind,
                    assertion.timeout_ms,
                    read_page_value,
                    lambda value: value == expected if assertion.exact else expected in value,
                    "Ожидаемое значение страницы не наступило.",
                )
                return {
                    "passed": True,
                    "kind": kind,
                    "actual": page_actual,
                    "expected": expected,
                }
            locator = assertion.locator
            if locator is None:
                raise AssertionFailure(kind, "Для этой проверки требуется locator.")
            context = await self._locator_context()
            if kind == "count":
                expected_count = assertion.expected
                if isinstance(expected_count, bool) or not isinstance(expected_count, int):
                    raise AssertionFailure(kind, "Ожидаемое количество должно быть целым числом.")

                async def read_count(_remaining: int) -> int:
                    result = await self._resolver.count(context, locator)
                    return result[0]

                actual_count = await self._poll_assertion(
                    kind,
                    assertion.timeout_ms,
                    read_count,
                    lambda value: value == expected_count,
                    "Количество элементов не совпало с ожидаемым.",
                )
                return {
                    "passed": True,
                    "kind": kind,
                    "actual": actual_count,
                    "expected": expected_count,
                }
            try:
                resolution = await self._resolver.resolve(
                    context,
                    locator,
                    assertion.timeout_ms,
                )
            except Exception as exc:
                raise AssertionFailure(kind, "Элемент проверки не был разрешён.") from exc
            if resolution.locator is None:
                raise AssertionFailure(kind, "Для этой проверки требуется DOM-локатор.")
            resolved = resolution.locator
            expected = str(assertion.expected)
            observed: str | None
            if kind == "text":

                async def read_text(remaining: int) -> str:
                    return await resolved.inner_text(timeout=remaining)

                text_actual = await self._poll_assertion(
                    kind,
                    assertion.timeout_ms,
                    read_text,
                    lambda value: value == expected if assertion.exact else expected in value,
                    "Текст элемента не совпал с ожидаемым.",
                )
                observed = text_actual
            elif kind == "value":

                async def read_value(remaining: int) -> str:
                    return await resolved.input_value(timeout=remaining)

                value_actual = await self._poll_assertion(
                    kind,
                    assertion.timeout_ms,
                    read_value,
                    lambda value: value == expected if assertion.exact else expected in value,
                    "Значение элемента не совпало с ожидаемым.",
                )
                observed = value_actual
            else:
                attribute = assertion.attribute
                if not attribute:
                    raise AssertionFailure(kind, "Не указано имя проверяемого атрибута.")

                async def read_attribute(remaining: int) -> str | None:
                    return await resolved.get_attribute(attribute, timeout=remaining)

                attribute_actual = await self._poll_assertion(
                    kind,
                    assertion.timeout_ms,
                    read_attribute,
                    lambda value: (
                        value == expected
                        if assertion.exact
                        else value is not None and expected in value
                    ),
                    "Атрибут элемента не совпал с ожидаемым.",
                )
                observed = attribute_actual
            return {"passed": True, "kind": kind, "actual": observed, "expected": expected}

    async def _assert_visibility(self, assertion: AssertionSpec) -> dict[str, Any]:
        if assertion.locator is None:
            raise AssertionFailure(assertion.kind, "Для проверки видимости требуется locator.")
        context = await self._locator_context()
        try:
            if assertion.kind == "hidden":
                resolution = await self._resolver.resolve_hidden(
                    context,
                    assertion.locator,
                    assertion.timeout_ms,
                )
            else:
                resolution = await self._resolver.resolve(
                    context,
                    assertion.locator,
                    assertion.timeout_ms,
                )
                if resolution.locator is not None:
                    await resolution.locator.wait_for(
                        state="visible",
                        timeout=assertion.timeout_ms,
                    )
        except Exception as exc:
            raise AssertionFailure(
                assertion.kind,
                "Ожидаемое состояние видимости не наступило.",
            ) from exc
        return {
            "passed": True,
            "kind": assertion.kind,
            "strategy": resolution.strategy,
            "healed": resolution.healed,
        }

    async def _poll_assertion(
        self,
        kind: str,
        timeout_ms: int,
        read: Callable[[int], Awaitable[_T]],
        matches: Callable[[_T], bool],
        message: str,
    ) -> _T:
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
        last_error: BrowserMcpError | Exception | None = None
        while True:
            remaining = max(1, int((deadline - asyncio.get_running_loop().time()) * 1000))
            try:
                value = await read(remaining)
            except Exception as exc:
                last_error = exc
            else:
                if matches(value):
                    return value
            remaining = int((deadline - asyncio.get_running_loop().time()) * 1000)
            if remaining <= 0:
                raise AssertionFailure(kind, message) from last_error
            await asyncio.sleep(min(0.05, remaining / 1000))


__all__ = ["BrowserAssertionsMixin", "PlaywrightAssertionsMixin"]

BrowserAssertionsMixin = PlaywrightAssertionsMixin
