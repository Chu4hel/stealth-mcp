"""Безопасное преобразование прокси browser-stealth в параметры Playwright."""

from __future__ import annotations

from browser_stealth import ProxyConfig, parse_proxy
from browser_stealth.proxy import get_playwright_proxy

from browser_stealth_mcp.core.errors import BrowserMcpError


def parse_proxy_server(value: str | None) -> ProxyConfig | None:
    """Разбирает секретную строку прокси, не раскрывая её в сообщениях об ошибках.

    Args:
        value: Строка прокси; None или пустая строка отключает прокси.

    Returns:
        Разобранная конфигурация прокси или None, если прокси не задан.
    """
    if value is None or not value.strip():
        return None
    try:
        return parse_proxy(value)
    except (TypeError, ValueError):
        raise BrowserMcpError("Некорректная конфигурация прокси.") from None


def playwright_proxy(config: ProxyConfig | None) -> dict[str, str] | None:
    """Возвращает параметры launch с отдельными учётными данными прокси.

    Args:
        config: Разобранная конфигурация прокси или None.

    Returns:
        Параметры прокси для Playwright или None, если прокси не задан.
    """
    return get_playwright_proxy(config) if config is not None else None


def masked_proxy(config: ProxyConfig | None) -> str | None:
    """Возвращает адрес прокси без пароля для статуса и логов.

    Args:
        config: Разобранная конфигурация прокси или None.

    Returns:
        Адрес прокси с замаскированным паролем или None, если прокси не задан.
    """
    return config.masked_url if config is not None else None


__all__ = ["ProxyConfig", "masked_proxy", "parse_proxy_server", "playwright_proxy"]
