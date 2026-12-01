"""Вспомогательные объекты драйвера Playwright.

Здесь живут вещи, которые нужны драйверу, но не относятся к контракту:
обёртка скачивания и преобразование прямоугольника фрейма в область OCR.
"""

from __future__ import annotations

from pathlib import Path

from playwright.async_api import Download

from browser_stealth_mcp.core.contracts import VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError


class PlaywrightDownload:
    """Обёртка скачивания Playwright под протокол DriverDownload."""

    def __init__(self, download: Download) -> None:
        self._download = download

    @property
    def suggested_name(self) -> str:
        """Имя файла, предложенное браузером.

        Returns:
            Предлагаемое имя файла.
        """
        return self._download.suggested_filename

    async def failure(self) -> str | None:
        """Возвращает причину сбоя скачивания или None.

        Returns:
            Текст ошибки или `None`, если скачивание удалось.
        """
        return await self._download.failure()

    async def save_as(self, path: Path) -> None:
        """Сохраняет файл по указанному пути.

        Args:
            path: путь для сохранения.
        """
        await self._download.save_as(path)


def region_from_box(box: object) -> VisionRegion:
    """Преобразует прямоугольник Playwright в область OCR.

    Args:
        box: словарь с `x`, `y`, `width`, `height`.

    Returns:
        Область для локального OCR.

    Raises:
        BrowserMcpError: прямоугольник отсутствует, некорректен или вне экрана.
    """
    if not isinstance(box, dict):
        raise BrowserMcpError("Не удалось определить прямоугольник выбранного фрейма.")
    try:
        x = int(box["x"])
        y = int(box["y"])
        width = int(box["width"])
        height = int(box["height"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise BrowserMcpError("Некорректный прямоугольник выбранного фрейма.") from exc
    if x < 0 or y < 0 or width < 1 or height < 1:
        raise BrowserMcpError("Прямоугольник выбранного фрейма находится вне экрана.")
    return VisionRegion(x=x, y=y, width=width, height=height)


__all__ = ["PlaywrightDownload", "region_from_box"]
