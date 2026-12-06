from __future__ import annotations

import pytest

from browser_stealth_mcp.browser import proxy_config as module
from browser_stealth_mcp.browser.proxy_config import (
    antidetect_config,
    masked_proxy,
    parse_proxy_server,
    playwright_proxy,
)
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


def test_proxy_credentials_are_separate_and_masked() -> None:
    config = parse_proxy_server("http://user:p%40ss@proxy.local:8080")

    assert config is not None
    assert playwright_proxy(config) == {
        "server": "http://proxy.local:8080",
        "username": "user",
        "password": "p@ss",
    }
    assert masked_proxy(config) == "http://user:***@proxy.local:8080"


def test_invalid_proxy_does_not_expose_input() -> None:
    secret = "http://user:super-secret@proxy.local:bad"

    with pytest.raises(BrowserMcpError) as error:
        parse_proxy_server(secret)

    assert "super-secret" not in str(error.value)
    assert secret not in str(error.value)


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_geo_alignment_fills_timezone_and_locale_from_proxy_country() -> None:
    settings = _settings(proxy_geo_align=True, locale="en-US", timezone_id=None)
    proxy = parse_proxy_server("http://proxy.local:8080")
    assert proxy is not None
    proxy = proxy.model_copy(update={"country": "DE"})

    config = await antidetect_config(settings, proxy)

    assert config.timezone == "Europe/Berlin"
    assert config.locale == "de-DE"


@pytest.mark.asyncio
async def test_explicit_timezone_wins_over_proxy_geo() -> None:
    settings = _settings(proxy_geo_align=True, locale="en-US", timezone_id="Asia/Tokyo")
    proxy = parse_proxy_server("http://proxy.local:8080")
    assert proxy is not None
    proxy = proxy.model_copy(update={"country": "DE"})

    config = await antidetect_config(settings, proxy)

    assert config.timezone == "Asia/Tokyo"


@pytest.mark.asyncio
async def test_alignment_disabled_keeps_server_settings() -> None:
    settings = _settings(proxy_geo_align=False, locale="ru-RU", timezone_id="Europe/Moscow")
    proxy = parse_proxy_server("http://proxy.local:8080")
    assert proxy is not None
    proxy = proxy.model_copy(update={"country": "DE"})

    config = await antidetect_config(settings, proxy)

    assert config.timezone == "Europe/Moscow"
    assert config.locale == "ru-RU"


@pytest.mark.asyncio
async def test_online_geo_is_queried_when_country_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[float] = []

    def fake_resolve(proxy: object, *, timeout: float, cache_ttl: float = 3600.0) -> dict[str, str]:
        calls.append(timeout)
        return {"country": "JP", "timezone": "Asia/Tokyo", "locale": "ja-JP"}

    monkeypatch.setattr(module, "resolve_proxy_geo_online", fake_resolve)
    settings = _settings(
        proxy_geo_align=True,
        proxy_geo_online=True,
        proxy_geo_timeout=1.5,
        locale="en-US",
        timezone_id=None,
    )

    config = await antidetect_config(settings, parse_proxy_server("http://proxy.local:8080"))

    assert calls == [1.5]
    assert config.timezone == "Asia/Tokyo"
    assert config.locale == "ja-JP"


@pytest.mark.asyncio
async def test_online_geo_without_country_falls_back_to_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        module,
        "resolve_proxy_geo_online",
        lambda proxy, *, timeout, cache_ttl=3600.0: {"country": None, "timezone": None},
    )
    settings = _settings(
        proxy_geo_align=True,
        proxy_geo_online=True,
        locale="en-US",
        timezone_id="Europe/Moscow",
    )

    config = await antidetect_config(settings, parse_proxy_server("http://proxy.local:8080"))

    assert config.timezone == "Europe/Moscow"


@pytest.mark.asyncio
async def test_without_proxy_settings_are_used_as_is() -> None:
    settings = _settings(locale="ru-RU", timezone_id="Europe/Moscow", proxy_geo_align=True)

    config = await antidetect_config(settings, None)

    assert config.timezone == "Europe/Moscow"
    assert config.locale == "ru-RU"
