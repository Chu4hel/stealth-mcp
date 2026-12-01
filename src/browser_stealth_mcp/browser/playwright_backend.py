"""Лёгкая обвязка драйвера Playwright под публичный адаптер.

Адаптер связывает фабрику драйвера с базовой оркестрацией `BrowserAdapterBase`
и отдаёт доступ к соединению Playwright.
"""

from __future__ import annotations

from typing import cast

from browser_stealth_mcp.browser.base import BrowserAdapterBase
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightDriver
from browser_stealth_mcp.browser.playwright_connection import PlaywrightConnection
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings


class PlaywrightAdapter(BrowserAdapterBase):
    """Адаптер Playwright с интеграцией browser-stealth."""

    def __init__(self, settings: Settings, policy: URLPolicy | None = None) -> None:
        """Создаёт адаптер и фабрику драйвера.

        Args:
            settings: настройки сервера.
            policy: политика URL или `None` для политики из настроек.
        """
        super().__init__(settings, policy, driver_factory=self._create_driver)

    def _create_driver(self, settings: Settings, policy: URLPolicy) -> PlaywrightDriver:
        """Создаёт драйвер Playwright, связанный с адаптером.

        Args:
            settings: настройки сервера.
            policy: политика URL.

        Returns:
            Настроенный драйвер.
        """
        return PlaywrightDriver(
            settings,
            policy=policy,
            on_page=self._register_page,
            has_pages=lambda: bool(self._pages),
            on_context_closed=self._handle_context_closed,
        )

    @property
    def _connection(self) -> PlaywrightConnection:
        """Возвращает соединение Playwright.

        Returns:
            Соединение драйвера.
        """
        return cast(PlaywrightDriver, self._driver).connection


__all__ = ["PlaywrightAdapter"]
