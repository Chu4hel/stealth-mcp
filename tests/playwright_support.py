"""Общие подделки и фикстуры для тестов Playwright-адаптера."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.browser.vision import VisionMatch
from browser_stealth_mcp.config.settings import Settings


class _FakeLocator:
    def __init__(self) -> None:
        self.first = self
        self.nth = Mock(return_value=self)
        self.count = AsyncMock(return_value=1)
        self.is_visible = AsyncMock(return_value=True)
        self.wait_for = AsyncMock()
        self.click = AsyncMock()
        self.fill = AsyncMock()
        self.press = AsyncMock()
        self.press_sequentially = AsyncMock()
        self.select_option = AsyncMock()
        self.scroll_into_view_if_needed = AsyncMock()
        self.inner_text = AsyncMock(return_value="")


class _FakePage(Page):
    # Override Playwright descriptors so the lightweight fake needs no connection object.
    url = ""
    context: Any = None
    mouse: Any = None
    keyboard: Any = None

    def __init__(
        self, context: _FakeContext | None = None, url: str = "https://example.com/"
    ) -> None:
        self.context = context or _FakeContext()
        self.url = url
        self.listeners: dict[str, list[Any]] = {}
        self.locators: dict[str, _FakeLocator] = {}
        self.missing: set[str] = set()
        self.role = _FakeLocator()
        self.text = _FakeLocator()
        self.get_by_role = Mock(return_value=self.role)
        self.get_by_text = Mock(return_value=self.text)
        self.title = AsyncMock(return_value="Example")
        self.goto = AsyncMock(side_effect=self._goto)
        self.go_back = AsyncMock()
        self.go_forward = AsyncMock()
        self.reload = AsyncMock()
        self.bring_to_front = AsyncMock()
        self.close = AsyncMock(side_effect=lambda: self.emit("close"))
        self.screenshot = AsyncMock(return_value=b"image-data")
        self.evaluate = AsyncMock(return_value=[10, 20])
        self.mouse = SimpleNamespace(click=AsyncMock())
        self.keyboard = SimpleNamespace(press=AsyncMock(), insert_text=AsyncMock())
        if context is None:
            self.context.pages.append(self)

    async def _goto(self, url: str, **_: Any) -> None:
        self.url = url

    def locator(self, selector: str) -> _FakeLocator:
        locator = self.locators.setdefault(selector, _FakeLocator())
        if selector in self.missing:
            locator.wait_for.side_effect = PlaywrightTimeoutError("missing")
        return locator

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def emit(self, event: str, *args: Any) -> None:
        for handler in self.listeners.get(event, []):
            handler(*((self,)) if event == "close" and not args else args)

    async def emit_dialog(self, dialog: Any) -> None:
        for handler in self.listeners.get("dialog", []):
            await handler(dialog)


class _FakeContext:
    def __init__(self, *, browser: Any = None) -> None:
        self.browser = browser
        self.pages: list[_FakePage] = []
        self.listeners: dict[str, list[Any]] = {}
        self.close = AsyncMock()
        self.cookies = AsyncMock(return_value=[])
        self.add_cookies = AsyncMock()

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def emit(self, event: str, *args: Any) -> None:
        for handler in self.listeners.get(event, []):
            handler(*((self,)) if event == "close" and not args else args)

    async def new_page(self) -> _FakePage:
        page = _FakePage(context=self, url="about:blank")
        self.pages.append(page)
        self.emit("page", page)
        return page


@pytest.fixture(name="settings")
def _settings_fixture(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        state_dir=tmp_path / "state",
        allowed_domains=("example.com",),
        humanize=False,
        action_timeout_ms=2001,
    )


@pytest.fixture(name="adapter")
def _adapter_fixture(settings: Settings) -> PlaywrightAdapter:
    instance = PlaywrightAdapter(settings)
    browser = SimpleNamespace(version="123.0", close=AsyncMock())
    context = _FakeContext(browser=browser)
    page = _FakePage(context=context)
    context.pages.append(page)
    connection = instance._connection
    connection._context = context
    connection._browser = browser
    connection._playwright = SimpleNamespace(stop=AsyncMock())
    connection._connection_mode = "launch"
    connection._profile_dir = settings.effective_profile_dir
    connection._owns_browser = True
    connection._on_page(page)
    context.on("page", connection._on_page)
    context.on("close", connection._handle_context_closed)
    return instance


def _use_vision(adapter: PlaywrightAdapter) -> None:
    adapter._vision.locate_text = AsyncMock(return_value=VisionMatch(7, 29, 10, 10, 0.9, "target"))
