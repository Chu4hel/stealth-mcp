"""Перевод ошибок браузерных движков в ошибки предметной области."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from browser_stealth_mcp.core.errors import BrowserMcpError


@asynccontextmanager
async def translate_errors(action: str) -> AsyncIterator[None]:
    """Переводит ошибки движка в BrowserMcpError, сохраняя тип сбоя.

    Args:
        action: Название операции для сообщения об ошибке.

    Yields:
        Управление телу операции.

    Raises:
        BrowserMcpError: Если движок вернул ошибку или истёк таймаут.
    """
    try:
        yield
    except BrowserMcpError:
        raise
    except Exception as exc:
        if isinstance(exc, TimeoutError) or type(exc).__name__.endswith("TimeoutError"):
            raise BrowserMcpError(f"Таймаут во время операции: {action}.") from exc
        message = getattr(exc, "message", None) or str(exc)
        raise BrowserMcpError(f"Ошибка браузера во время операции: {action}. {message}") from exc


__all__ = ["translate_errors"]
