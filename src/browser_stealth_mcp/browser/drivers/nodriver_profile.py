"""Работа с профилем браузера для бэкенда nodriver."""

from __future__ import annotations

from pathlib import Path
from typing import cast

from browser_stealth import BrowserProfile, ProfileManager
from nodriver.core.tab import Tab

from browser_stealth_mcp.core.errors import BrowserMcpError


class NodriverProfileMixin:
    """Экспорт и импорт профиля через `ProfileManager` nodriver."""

    _tab: Tab | None

    async def export_profile(self) -> object:
        """Выгружает профиль nodriver.

        Returns:
            Непрозрачный объект профиля.

        Raises:
            BrowserMcpError: браузер не запущен.
        """
        tab = self._tab
        if tab is None:
            raise BrowserMcpError("Браузер nodriver не запущен.")
        return await ProfileManager.export_from_nodriver(tab)

    def write_profile(self, profile: object, path: Path, password: str | None) -> None:
        """Сохраняет профиль в архив.

        Args:
            profile: объект профиля.
            path: путь архива.
            password: пароль шифрования или `None`.
        """
        ProfileManager.save(cast(BrowserProfile, profile), path, password=password)

    def read_profile(self, path: Path, password: str | None) -> object:
        """Читает профиль из архива.

        Args:
            path: путь архива.
            password: пароль шифрования или `None`.

        Returns:
            Непрозрачный объект профиля.
        """
        return ProfileManager.load(path, password=password)

    async def import_profile(self, profile: object) -> None:
        """Загружает профиль в браузер.

        Args:
            profile: объект профиля.

        Raises:
            BrowserMcpError: браузер не запущен.
        """
        tab = self._tab
        if tab is None:
            raise BrowserMcpError("Браузер nodriver не запущен.")
        await ProfileManager.import_to_nodriver(tab, cast(BrowserProfile, profile))


__all__ = ["NodriverProfileMixin"]
