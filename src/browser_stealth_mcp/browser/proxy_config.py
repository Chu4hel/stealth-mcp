"""Преобразование прокси browser-stealth в параметры Playwright."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from chutils import setup_logger

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:
    from browser_stealth import AntidetectConfig, ProxyConfig

logger = setup_logger(__name__, file_logging=False)


def resolve_proxy_geo_online(
    proxy: ProxyConfig, *, timeout: float, cache_ttl: float = 3600.0
) -> dict[str, str | None]:
    """Шов для тестов: определяет гео прокси без импорта библиотеки на старте.

    Args:
        proxy: Конфигурация прокси.
        timeout: Таймаут онлайн-запроса в секундах.
        cache_ttl: Время жизни кэша гео в секундах.

    Returns:
        Словарь с гео-данными прокси.
    """
    from browser_stealth.proxy import resolve_proxy_geo_online as _impl

    return _impl(proxy, timeout=timeout, cache_ttl=cache_ttl)


def align_proxy_with_antidetect(
    proxy: ProxyConfig, config: AntidetectConfig, *, allow_default_fallback: bool
) -> AntidetectConfig:
    """Шов для тестов: выравнивает конфиг по гео без импорта на старте.

    Args:
        proxy: Конфигурация прокси.
        config: Конфигурация антидетекта.
        allow_default_fallback: Разрешить подстановку значений по умолчанию.

    Returns:
        Выровненная конфигурация антидетекта.
    """
    from browser_stealth.proxy import align_proxy_with_antidetect as _impl

    return _impl(proxy, config, allow_default_fallback=allow_default_fallback)


__all__ = [
    "ProxyConfig",
    "align_proxy_with_antidetect",
    "antidetect_config",
    "masked_proxy",
    "parse_proxy_server",
    "playwright_proxy",
    "resolve_proxy_geo_online",
]


def __getattr__(name: str) -> Any:
    if name == "ProxyConfig":
        from browser_stealth import ProxyConfig

        return ProxyConfig
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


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
    from browser_stealth import parse_proxy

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
    if config is None:
        return None
    from browser_stealth.proxy import get_playwright_proxy

    return get_playwright_proxy(config)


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
    from browser_stealth import AntidetectConfig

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
