"""Общие подделки и фикстуры для тестов возможностей адаптера."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, cast
from unittest.mock import AsyncMock

import pytest
from capabilities_fakes import _FakeElement, _FakeFrame, _FakeLocator
from capabilities_pages import _FakeContext, _FakeDownload, _FakePage

from browser_stealth_mcp.browser.locators import LocatorResolution
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightDriver
from browser_stealth_mcp.browser.playwright_capabilities import PlaywrightCapabilitiesMixin
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings


class _FakeAdapterBase:
    def __init__(self, settings: Settings, policy: URLPolicy) -> None:
        self.settings = settings
        self.policy = policy
        self._lock = asyncio.Lock()
        self._pages: dict[str, Any] = {}
        self._active_tab_id: str | None = None
        self.page = _FakePage()
        self._driver = PlaywrightDriver(
            settings,
            policy=URLPolicy(
                allowed_domains=settings.allowed_domains,
                block_private_networks=settings.block_private_networks,
            ),
            on_page=None,
            has_pages=lambda: False,
            on_context_closed=None,
            connection=cast(Any, SimpleNamespace(require_context=lambda: self.page.context)),
        )
        self.navigated: list[str] = []
        self._register_page(self.page)

    def _register_page(self, page: _FakePage) -> None:
        tab_id = f"tab-{len(self._pages) + 1}"
        self._pages[tab_id] = page
        self._active_tab_id = tab_id

    async def _require_page(self) -> _FakePage:
        assert self._active_tab_id is not None
        return self._pages[self._active_tab_id]

    async def _move_cursor(self, page: Any, x: float, y: float) -> None:
        return None

    async def _move_cursor_to_locator(self, page: Any, locator: Any | None) -> None:
        return None

    async def _status_unlocked(self) -> dict[str, Any]:
        page = await self._require_page()
        return {"url": page.url, "active_tab_id": self._active_tab_id}

    async def _navigate_unlocked(self, url: str) -> None:
        page = await self._require_page()
        page.url = url
        self.navigated.append(url)


class _FakeAdapter(PlaywrightCapabilitiesMixin, _FakeAdapterBase):
    @property
    def action(self) -> Literal["accept", "dismiss"] | None:
        return self._dialog_action

    @property
    def prompt_text(self) -> str | None:
        return self._dialog_text


@pytest.fixture(name="adapter")
def _adapter_fixture(tmp_path: Path) -> _FakeAdapter:
    files = tmp_path / "files"
    files.mkdir()
    settings = Settings(
        _env_file=None,
        state_dir=tmp_path / "state",
        file_access_roots=(files,),
        allow_uploads=True,
        accept_downloads=True,
        max_file_bytes=1024,
        action_timeout_ms=200,
    )
    policy = URLPolicy(
        allowed_domains=("example.com", "example.org", "duckduckgo.com", "www.bing.com")
    )
    instance = _FakeAdapter(settings, policy)
    instance._init_capabilities(settings)
    return instance


def _resolution(
    locator: _FakeLocator | None = None,
    *,
    point: tuple[float, float] | None = None,
    strategy: Literal["selector", "role", "text", "vision"] = "selector",
    healed: bool = False,
) -> LocatorResolution:
    return LocatorResolution(
        locator=locator,
        point=point,
        strategy=strategy,
        healed=healed,
    )


def _use_dom_resolution(adapter: _FakeAdapter, locator: _FakeLocator) -> LocatorResolution:
    resolution = _resolution(locator)
    adapter._resolver.resolve = AsyncMock(return_value=resolution)
    return resolution


__all__ = [
    "_FakeAdapter",
    "_FakeAdapterBase",
    "_FakeContext",
    "_FakeDownload",
    "_FakeElement",
    "_FakeFrame",
    "_FakeLocator",
    "_FakePage",
    "_adapter_fixture",
    "_resolution",
    "_use_dom_resolution",
]
