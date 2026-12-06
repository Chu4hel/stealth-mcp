"""Ошибки предметной области MCP-сервера."""

from __future__ import annotations


class BrowserMcpError(RuntimeError):
    """Ошибка, которую можно безопасно показать вызывающей нейросети."""

    code = "error"


class BrowserTimeoutError(BrowserMcpError):
    """Операция не завершилась за отведённое время."""

    code = "timeout"


class BrowserBlockedError(BrowserMcpError):
    """Сайт показал проверку или блокировку вместо содержимого."""

    code = "blocked"


class BrowserNotFoundError(BrowserMcpError):
    """Элемент, текст или вкладка отсутствуют на странице."""

    code = "not_found"


class AssertionFailure(BrowserMcpError):
    """Невыполненная проверка ожидаемого состояния страницы."""

    def __init__(self, kind: str, message: str) -> None:
        self.kind = kind
        super().__init__(message)


__all__ = [
    "AssertionFailure",
    "BrowserBlockedError",
    "BrowserMcpError",
    "BrowserNotFoundError",
    "BrowserTimeoutError",
]
