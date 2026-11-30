"""Ошибки предметной области MCP-сервера."""

from __future__ import annotations


class BrowserMcpError(RuntimeError):
    """Ошибка, которую можно безопасно показать вызывающей нейросети."""


class AssertionFailure(BrowserMcpError):
    """Невыполненная проверка ожидаемого состояния страницы."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        super().__init__(message)


__all__ = ["AssertionFailure", "BrowserMcpError"]
