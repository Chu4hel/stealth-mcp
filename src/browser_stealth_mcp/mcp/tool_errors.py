"""Преобразование ошибок предметной области в ожидаемые ошибки инструментов."""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ToolError

from browser_stealth_mcp.core.errors import BrowserMcpError


def tool_error(error: BrowserMcpError) -> ToolError:
    """Собирает ошибку инструмента с машинным кодом сбоя в начале текста.

    Args:
        error: Ошибка предметной области с кодом сбоя.

    Returns:
        Ошибка MCP-инструмента, которую клиент получает без трейсбека.
    """
    return ToolError(f"{error.code}: {error}")


__all__ = ["tool_error"]
