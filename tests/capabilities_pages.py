"""Поддельные страницы, контекст и скачивания для тестов возможностей."""

from __future__ import annotations

from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

from capabilities_fakes import _FakeFrame, _FakeLocator


class _FakeDownload:
    def __init__(self, data: bytes, suggested_filename: str) -> None:
        self.data = data
        self.suggested_filename = suggested_filename
        self.failure_value: str | None = None
        self.saved_paths: list[Path] = []

    async def failure(self) -> str | None:
        return self.failure_value

    async def save_as(self, path: str | Path) -> None:
        destination = Path(path)
        destination.write_bytes(self.data)
        self.saved_paths.append(destination)

    def __await__(self) -> Generator[Any, None, _FakeDownload]:
        async def resolve() -> _FakeDownload:
            return self

        return resolve().__await__()


class _FakeDownloadInfo:
    def __init__(self, value: _FakeDownload | None = None) -> None:
        self.value = value

    def __await__(self) -> Generator[Any, None, _FakeDownload]:
        async def resolve() -> _FakeDownload:
            assert self.value is not None
            return self.value

        return resolve().__await__()


class _FakeContext:
    def __init__(self, page: _FakePage) -> None:
        self.pages = [page]
        self.listeners: dict[str, list[Any]] = {}
        self.next_html = ""
        self.next_url = "about:blank"

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    async def new_page(self) -> _FakePage:
        page = _FakePage(url=self.next_url, html=self.next_html)
        self.pages.append(page)
        for handler in self.listeners.get("page", []):
            handler(page)
        return page


class _FakePage:
    def __init__(self, url: str = "https://example.com/", html: str = "") -> None:
        self.url = url
        self.html = html
        self.title_value = "Example"
        self.context = _FakeContext(self)
        self.listeners: dict[str, list[Any]] = {}
        self.locators: dict[str, _FakeLocator] = {}
        self.frames: list[_FakeFrame] = []
        self.mouse = SimpleNamespace(
            move=AsyncMock(),
            down=AsyncMock(),
            up=AsyncMock(),
            click=AsyncMock(),
        )
        self.download_info = _FakeDownloadInfo()
        self.download_timeout: int | None = None

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def locator(self, selector: str) -> _FakeLocator:
        if selector not in self.locators:
            self.locators[selector] = _FakeLocator()
        return self.locators[selector]

    async def title(self) -> str:
        return self.title_value

    async def content(self) -> str:
        return self.html

    @asynccontextmanager
    async def expect_download(self, *, timeout: int) -> AsyncIterator[Any]:
        self.download_timeout = timeout
        yield self.download_info


__all__ = [
    "_FakeContext",
    "_FakeDownload",
    "_FakeDownloadInfo",
    "_FakePage",
]
