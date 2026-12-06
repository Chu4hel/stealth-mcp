"""Преобразование ошибок Playwright в ошибки предметной области."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from browser_stealth_mcp.core.errors import BrowserMcpError, BrowserTimeoutError


@asynccontextmanager
async def translate_errors(action: str) -> AsyncIterator[None]:
    """Добавляет безопасное описание операции к ошибке браузера.

    Args:
        action: Русскоязычное название выполняемого действия.

    Yields:
        Управление блоку, ошибки которого преобразуются в BrowserMcpError.

    Raises:
        BrowserTimeoutError: Если операция не уложилась в таймаут.
        BrowserMcpError: Если Playwright вернул ошибку.
    """
    try:
        yield
    except BrowserMcpError:
        raise
    except PlaywrightTimeoutError as exc:
        raise BrowserTimeoutError(f"Таймаут во время операции: {action}.") from exc
    except PlaywrightError as exc:
        raise BrowserMcpError(
            f"Ошибка браузера во время операции: {action}. {exc.message}"
        ) from exc


__all__ = ["translate_errors"]
