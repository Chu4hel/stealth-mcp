"""Базовые типы браузерного драйвера: вкладки, фреймы и состояние."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from browser_stealth_mcp.browser.connection import ConnectionMode

if TYPE_CHECKING:
    from browser_stealth_mcp.browser.proxy_config import ProxyConfig

Button = Literal["left", "right", "middle"]
DialogAction = Literal["accept", "dismiss"]


class TabHandle(Protocol):
    """Непрозрачный дескриптор вкладки конкретного бэкенда."""


class FrameHandle(Protocol):
    """Непрозрачный дескриптор фрейма конкретного бэкенда."""


@dataclass(frozen=True, slots=True)
class FrameInfo:
    """Выбранный фрейм вместе с его именем и адресом."""

    handle: FrameHandle
    name: str | None
    url: str | None


@dataclass(frozen=True, slots=True)
class DriverState:
    """Снимок состояния подключения к браузеру."""

    launched: bool
    connection_mode: ConnectionMode | None
    owns_browser: bool
    profile_dir: Path | None
    proxy: ProxyConfig | None
    cdp_endpoint: str | None
    browser_version: str | None


@runtime_checkable
class ScreenshotSource(Protocol):
    """Источник снимка экрана для локального OCR."""

    async def screenshot(self, **kwargs: Any) -> bytes:
        """Возвращает PNG со снимком видимой области.

        Args:
            **kwargs: параметры снимка бэкенда.

        Returns:
            PNG-изображение в байтах.
        """


__all__ = [
    "Button",
    "DialogAction",
    "DriverState",
    "FrameHandle",
    "FrameInfo",
    "ScreenshotSource",
    "TabHandle",
]
