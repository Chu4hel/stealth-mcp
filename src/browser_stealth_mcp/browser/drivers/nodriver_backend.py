"""Сборка nodriver-адаптера и работа с профилем браузера.

Драйвер и локаторы живут в соседних модулях; здесь только обвязка
`BrowserAdapterBase` и вызовы `ProfileManager` для nodriver.
"""

from __future__ import annotations

from browser_stealth import BrowserProfile, ProfileManager
from nodriver.core.tab import Tab

from browser_stealth_mcp.browser.base import BrowserAdapterBase
from browser_stealth_mcp.browser.drivers.nodriver import NodriverDriver
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings


async def export_profile(tab: Tab) -> object:
    """Выгружает профиль nodriver.

    Args:
        tab: вкладка браузера.

    Returns:
        Непрозрачный объект профиля.
    """
    return await ProfileManager.export_from_nodriver(tab)


async def import_profile(tab: Tab, profile: BrowserProfile) -> None:
    """Загружает профиль в браузер nodriver.

    Args:
        tab: вкладка браузера.
        profile: объект профиля.
    """
    await ProfileManager.import_to_nodriver(tab, profile)


class NodriverAdapter(BrowserAdapterBase):
    """Адаптер nodriver с той же оркестрацией, что и Playwright."""

    def __init__(self, settings: Settings, policy: URLPolicy | None = None) -> None:
        """Создаёт адаптер и фабрику драйвера.

        Args:
            settings: настройки сервера.
            policy: политика URL или `None` для политики из настроек.
        """
        super().__init__(settings, policy, driver_factory=self._create_driver)

    def _create_driver(self, settings: Settings, policy: URLPolicy) -> NodriverDriver:
        return NodriverDriver(
            settings,
            policy=policy,
            on_page=self._register_page,
            has_pages=lambda: bool(self._pages),
            on_context_closed=lambda: self._handle_context_closed(None),
        )


__all__ = ["NodriverAdapter"]
