"""Примитив снимка экрана вкладки для PlaywrightDriver."""

from __future__ import annotations

from typing import Any, Literal, cast

from playwright.async_api import Page

from browser_stealth_mcp.browser.driver import Clip, TabHandle


class PlaywrightScreenshotMixin:
    """Снимок экрана вкладки с необязательной обрезкой по прямоугольнику."""

    async def screenshot(
        self,
        page: TabHandle,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
        clip: Clip | None = None,
    ) -> bytes:
        """Снимает экран вкладки.

        Args:
            page: вкладка браузера.
            full_page: снимать страницу целиком.
            image_format: формат изображения.
            clip: прямоугольник (x, y, width, height) в координатах документа.

        Returns:
            Байты изображения.
        """
        options: dict[str, Any] = {"full_page": full_page, "type": image_format}
        if clip is not None:
            x, y, width, height = clip
            options["clip"] = {"x": x, "y": y, "width": width, "height": height}
        return await cast(Page, page).screenshot(**options)
