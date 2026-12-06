"""Преобразование ошибок предметной области в ожидаемые ошибки инструментов."""

from __future__ import annotations

from mcp.server.mcpserver.exceptions import ToolError

from browser_stealth_mcp.core.errors import BrowserMcpError


def tool_error(error: BrowserMcpError) -> ToolError:
    """Собирает ошибку инструмента с машинным кодом сбоя в начале текста."""
    return ToolError(f"{error.code}: {error}")


__all__ = ["tool_error"]
