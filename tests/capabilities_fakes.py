"""Поддельные локаторы, элементы и фреймы для тестов возможностей."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock


class _FakeLocator:
    def __init__(self) -> None:
        self.first = self
        self.hover = AsyncMock()
        self.drag_to = AsyncMock()
        self.set_input_files = AsyncMock()
        self.click = AsyncMock()
        self.wait_for = AsyncMock()
        self.count = AsyncMock(return_value=1)
        self.element_handle = AsyncMock(return_value=_FakeElement(None))
        self.evaluate_all = AsyncMock(return_value=[])
        self.bounding_box = AsyncMock(return_value={"x": 10, "y": 20, "width": 20, "height": 10})
        self.inner_text = AsyncMock(return_value="")
        self.input_value = AsyncMock(return_value="")
        self.get_attribute = AsyncMock(return_value=None)

    def locator(self, selector: str) -> _FakeLocator:
        return self


class _FakeElement:
    def __init__(self, frame: _FakeFrame | None) -> None:
        self.frame = frame

    async def content_frame(self) -> _FakeFrame | None:
        return self.frame


class _FakeFrame:
    def __init__(self, page: Any, name: str, url: str) -> None:
        self.page = page
        self.name = name
        self.url = url
        self.detached = False
        self.container = _FakeLocator()

    def is_detached(self) -> bool:
        return self.detached

    def locator(self, selector: str) -> _FakeLocator:
        return self.container


__all__ = [
    "_FakeElement",
    "_FakeFrame",
    "_FakeLocator",
]
