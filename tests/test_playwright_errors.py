from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import BrowserContext, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.browser.playwright_errors import translate_errors
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


@pytest.fixture
def guarded_adapter(tmp_path: Path) -> tuple[PlaywrightAdapter, Mock]:
    settings = Settings(
        _env_file=None, state_dir=tmp_path / "state", allowed_domains=("example.com",)
    )
    browser = PlaywrightAdapter(settings)
    context = Mock(spec=BrowserContext)
    context.browser = None
    page = Mock(spec=Page)
    page.context = context
    page.url = "https://example.com/"
    page.title = AsyncMock(return_value="Example")
    page.goto = AsyncMock()
    page.go_back = AsyncMock()
    page.go_forward = AsyncMock()
    page.reload = AsyncMock()
    browser._connection._context = context
    browser._connection._on_page(page)
    return browser, page


async def test_domain_error_is_preserved_without_rewrapping() -> None:
    error = BrowserMcpError("Исходная безопасная ошибка.")

    with pytest.raises(BrowserMcpError, match="Исходная безопасная ошибка") as raised:
        async with translate_errors("навигация"):
            raise error

    assert raised.value is error
    assert raised.value.__cause__ is None


async def test_playwright_timeout_has_safe_action_message_and_cause() -> None:
    timeout = PlaywrightTimeoutError("internal selector and timeout details")

    with pytest.raises(
        BrowserMcpError, match=r"^Таймаут во время операции: ожидание элемента\.$"
    ) as raised:
        async with translate_errors("ожидание элемента"):
            raise timeout

    assert raised.value.__cause__ is timeout
    assert "internal selector" not in str(raised.value)


async def test_playwright_error_includes_only_browser_message_and_preserves_cause() -> None:
    error = PlaywrightError("Target page, context or browser has been closed")

    with pytest.raises(BrowserMcpError, match="Ошибка браузера во время операции: клик") as raised:
        async with translate_errors("клик"):
            raise error

    assert str(raised.value) == (
        "Ошибка браузера во время операции: клик. Target page, context or browser has been closed"
    )
    assert raised.value.__cause__ is error


async def test_unexpected_exception_is_not_disguised_as_browser_error() -> None:
    error = ValueError("unexpected local failure")

    with pytest.raises(ValueError, match="unexpected local failure") as raised:
        async with translate_errors("снимок экрана"):
            raise error

    assert raised.value is error


@pytest.mark.parametrize(
    ("method", "kwargs", "message"),
    [
        ("click", {"selector": None, "x": None, "y": None, "button": "left"}, "selector"),
        ("click", {"selector": None, "x": 1, "y": None, "button": "left"}, "координаты"),
        ("click", {"selector": None, "x": None, "y": 2, "button": "left"}, "координаты"),
        ("click", {"selector": "#go", "x": 1, "y": None, "button": "left"}, "вместе"),
        ("select_option", {"selector": "#x", "value": None, "label": None}, "ровно одно"),
        ("select_option", {"selector": "#x", "value": "a", "label": "A"}, "ровно одно"),
        ("wait_for", {"selector": None, "text": None, "timeout_ms": None}, "ровно одно"),
        ("wait_for", {"selector": "#x", "text": "X", "timeout_ms": None}, "ровно одно"),
    ],
)
async def test_action_guards_run_before_browser_calls(
    method: str, kwargs: dict[str, Any], message: str
) -> None:
    browser = PlaywrightAdapter(Settings(_env_file=None))

    with pytest.raises(BrowserMcpError, match=message):
        await getattr(browser, method)(**kwargs)


@pytest.mark.parametrize("mode", ["initial", "redirect", "go_back", "go_forward", "reload"])
async def test_navigation_policy_errors_are_safe(
    guarded_adapter: tuple[PlaywrightAdapter, Mock], mode: str
) -> None:
    browser, page = guarded_adapter
    if mode == "redirect":
        page.goto.side_effect = lambda *_args, **_kwargs: setattr(
            page, "url", "https://blocked.example/"
        )
    elif mode not in {"initial", "redirect"}:
        page.url = "https://blocked.example/"

    with pytest.raises(BrowserMcpError, match=r"allowlist|схемами"):
        if mode in {"initial", "redirect"}:
            url = "javascript:alert(1)" if mode == "initial" else "https://example.com/start"
            await browser.navigate(url)
        else:
            await getattr(browser, mode)()

    assert page.goto.await_count == int(mode == "redirect")


@pytest.mark.parametrize(
    ("navigation", "url", "blocked"),
    [
        (True, "https://example.com/ok", False),
        (True, "https://blocked.example/", True),
        (False, "https://blocked.example/resource", False),
    ],
)
async def test_navigation_route_guard(navigation: bool, url: str, blocked: bool) -> None:
    browser = PlaywrightAdapter(Settings(_env_file=None, allowed_domains=("example.com",)))
    request = SimpleNamespace(is_navigation_request=Mock(return_value=navigation), url=url)
    route = SimpleNamespace(request=request, abort=AsyncMock(), continue_=AsyncMock())

    await browser._connection._guard_navigation(route)

    assert route.abort.await_count == int(blocked)
    assert route.continue_.await_count == int(not blocked)


async def test_close_clears_pages_even_when_connection_close_fails(
    guarded_adapter: tuple[PlaywrightAdapter, Mock],
) -> None:
    browser, _ = guarded_adapter
    browser._connection.close = AsyncMock(side_effect=BrowserMcpError("close failed"))

    with pytest.raises(BrowserMcpError, match="close failed"):
        await browser.close()

    assert await browser.list_tabs() == []


async def test_load_profile_reports_missing_archive(
    guarded_adapter: tuple[PlaywrightAdapter, Mock],
) -> None:
    browser, _ = guarded_adapter

    with pytest.raises(BrowserMcpError, match="Архив профиля не найден"):
        await browser.load_profile("missing")
