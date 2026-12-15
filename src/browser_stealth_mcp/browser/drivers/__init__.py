"""Драйверы конкретных браузерных движков."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from browser_stealth_mcp.browser.drivers.nodriver import NodriverAdapter, NodriverDriver

__all__ = ["NodriverAdapter", "NodriverDriver"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from browser_stealth_mcp.browser.drivers import nodriver

        return getattr(nodriver, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
