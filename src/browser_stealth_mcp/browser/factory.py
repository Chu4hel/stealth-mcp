"""Выбор браузерного бэкенда и матрица его возможностей.

Фабрика — единственное место, где код выбирает конкретную реализацию адаптера
по настройке `browser_backend`. Матрица `CAPABILITIES` описывает, какие
возможности бэкенд выполняет нативно; остальные операции драйвер завершает
понятной ошибкой `BrowserMcpError`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings

if TYPE_CHECKING:
    from browser_stealth_mcp.browser.base import BrowserAdapterBase

BrowserBackend = Literal["playwright", "nodriver"]

_PLAYWRIGHT_CAPABILITIES = frozenset(
    {
        "attach",
        "canvas_frames",
        "captcha_detect",
        "captcha_solve_turnstile",
        "cookies",
        "dialogs",
        "drag_offset",
        "downloads",
        "frames",
        "navigation",
        "pages",
        "profiles",
        "screenshots",
        "snapshot",
        "storage",
        "uploads",
        "vision",
    }
)

_NODRIVER_CAPABILITIES = frozenset(
    {
        "captcha_detect",
        "captcha_solve_turnstile",
        "cookies",
        "dialogs",
        "drag_offset",
        "navigation",
        "pages",
        "profiles",
        "screenshots",
        "snapshot",
        "storage",
        "uploads",
        "vision",
    }
)

CAPABILITIES: dict[str, frozenset[str]] = {
    "playwright": _PLAYWRIGHT_CAPABILITIES,
    "nodriver": _NODRIVER_CAPABILITIES,
}


def create_adapter(settings: Settings, policy: URLPolicy | None = None) -> BrowserAdapterBase:
    """Создаёт адаптер выбранного в настройках бэкенда.

    Args:
        settings: настройки сервера.
        policy: политика URL или `None` для политики из настроек.

    Returns:
        Готовый к работе адаптер браузера.
    """
    if settings.browser_backend == "nodriver":
        from browser_stealth_mcp.browser.drivers.nodriver import NodriverAdapter

        return NodriverAdapter(settings, policy)
    from browser_stealth_mcp.browser.playwright_backend import PlaywrightAdapter

    return PlaywrightAdapter(settings, policy)


def supports(backend: str, capability: str) -> bool:
    """Проверяет, поддерживает ли бэкенд возможность нативно.

    Args:
        backend: имя бэкенда (`playwright` или `nodriver`).
        capability: имя возможности.

    Returns:
        `True`, если возможность поддержана.
    """
    return capability in CAPABILITIES.get(backend, frozenset())


def describe_capabilities(backend: str) -> dict[str, bool]:
    """Возвращает словарь поддержки возможностей для отчётов и статуса.

    Args:
        backend: имя бэкенда.

    Returns:
        Словарь «возможность → поддержана».
    """
    available = CAPABILITIES.get(backend, frozenset())
    return {name: name in available for name in sorted(_ALL_CAPABILITIES)}


_ALL_CAPABILITIES = _PLAYWRIGHT_CAPABILITIES | _NODRIVER_CAPABILITIES

__all__ = [
    "CAPABILITIES",
    "BrowserBackend",
    "create_adapter",
    "describe_capabilities",
    "supports",
]
