"""Протоколы скачиваний и JavaScript-диалогов драйвера."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from browser_stealth_mcp.browser.driver_types import DialogAction


class DriverDownload(Protocol):
    """Скачивание, инициированное действием в браузере."""

    @property
    def suggested_name(self) -> str:
        """Имя файла, предложенное браузером.

        Returns:
            Предлагаемое имя файла.
        """

    async def failure(self) -> str | None:
        """Возвращает причину сбоя скачивания или None.

        Returns:
            Текст ошибки или `None`, если скачивание удалось.
        """

    async def save_as(self, path: Path) -> None:
        """Сохраняет файл по указанному пути.

        Args:
            path: путь для сохранения.
        """


class DialogChoice(Protocol):
    """Текущее решение по JavaScript-диалогам."""

    @property
    def action(self) -> DialogAction | None:
        """Действие или None, если диалоги не перехватываются.

        Returns:
            `accept`, `dismiss` или `None`.
        """

    @property
    def prompt_text(self) -> str | None:
        """Текст ответа для accept.

        Returns:
            Текст ответа или `None`.
        """


__all__ = ["DialogAction", "DialogChoice", "DriverDownload"]
