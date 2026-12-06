"""Безопасное преобразование прокси browser-stealth в параметры Playwright."""

from __future__ import annotations

import asyncio

from browser_stealth import AntidetectConfig, ProxyConfig, parse_proxy
from browser_stealth.proxy import (
    align_proxy_with_antidetect,
    get_playwright_proxy,
    resolve_proxy_geo_online,
)
from chutils import setup_logger

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

logger = setup_logger(__name__, file_logging=False)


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


async def antidetect_config(settings: Settings, proxy: ProxyConfig | None) -> AntidetectConfig:
    """Собирает конфигурацию антидетекта и выравнивает её по гео прокси.

    Явно заданные локаль и часовой пояс в настройках имеют приоритет: библиотека
    подставляет гео прокси только в незаполненные поля.

    Args:
        settings: настройки сервера.
        proxy: разобранный прокси или None, если прокси не используется.

    Returns:
        Готовая конфигурация антидетекта.
    """
    config = AntidetectConfig(
        locale=settings.locale,
        timezone=settings.timezone_id,
        user_agent=settings.user_agent,
        session_seed=settings.session_seed,
        stealth_minimal=True,
    )
    if proxy is None or not settings.proxy_geo_align:
        return config
    resolved = proxy
    if settings.proxy_geo_online and not (proxy.country or proxy.metadata.get("country")):
        geo = await asyncio.to_thread(
            resolve_proxy_geo_online,
            proxy,
            timeout=settings.proxy_geo_timeout,
        )
        country = geo.get("country")
        if country:
            resolved = proxy.model_copy(update={"country": country})
            logger.debug("Страна прокси определена онлайн: %s", country)
        else:
            logger.debug("Онлайн-гео прокси не определилось, остаются настройки сервера.")
    return align_proxy_with_antidetect(resolved, config, allow_default_fallback=False)


__all__ = [
    "ProxyConfig",
    "antidetect_config",
    "masked_proxy",
    "parse_proxy_server",
    "playwright_proxy",
]
