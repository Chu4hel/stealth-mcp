"""Примитивы ввода: указатель, клавиатура и гуманизированные действия."""

from __future__ import annotations

from typing import cast

from browser_stealth import async_click, async_scroll_to, async_type_text, human_drag_offset
from playwright.async_api import Page

from browser_stealth_mcp.browser.driver import Button, TabHandle


class PlaywrightInputMixin:
    """Обёртки мыши, клавиатуры и гуманизированных действий Playwright."""

    async def humanized_click(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Button,
    ) -> None:
        """Кликает с траекторией движения указателя.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор цели.
            x: координата X клика.
            y: координата Y клика.
            button: кнопка мыши.
        """
        await async_click(cast(Page, page), selector=selector, x=x, y=y, button=button)

    async def humanized_type(
        self,
        page: TabHandle,
        selector: str,
        text: str,
        *,
        error_rate: float,
        speed_wpm: int,
        paste_threshold: int,
    ) -> None:
        """Вводит текст с человеческой скоростью и опечатками.

        Args:
            page: вкладка браузера.
            selector: CSS-селектор поля.
            text: вводимый текст.
            error_rate: доля опечаток.
            speed_wpm: скорость ввода в словах в минуту.
            paste_threshold: длина текста для перехода на вставку.
        """
        await async_type_text(
            cast(Page, page),
            selector,
            text,
            error_rate=error_rate,
            speed_wpm=speed_wpm,
            paste_threshold=paste_threshold,
        )

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        """Прокручивает страницу плавными шагами.

        Args:
            page: вкладка браузера.
            x: горизонтальное смещение.
            y: вертикальное смещение.
        """
        await async_scroll_to(cast(Page, page), x, y)

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        """Перемещает указатель в координаты.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            steps: число промежуточных шагов.
        """
        mouse = cast(Page, page).mouse
        if steps == 1:
            await mouse.move(x, y)
        else:
            await mouse.move(x, y, steps=steps)

    async def mouse_down(self, page: TabHandle) -> None:
        """Зажимает кнопку мыши.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).mouse.down()

    async def mouse_up(self, page: TabHandle) -> None:
        """Отпускает кнопку мыши.

        Args:
            page: вкладка браузера.
        """
        await cast(Page, page).mouse.up()

    async def drag_offset(self, page: TabHandle, x: float, y: float, dx: float, dy: float) -> None:
        """Перетаскивает ползунок на смещение с траекторией WindMouse.

        Args:
            page: вкладка браузера.
            x: координата X точки нажатия.
            y: координата Y точки нажатия.
            dx: смещение по X.
            dy: смещение по Y.
        """
        await human_drag_offset(cast(Page, page), int(x), int(y), int(dx), int(dy))

    async def mouse_click(
        self, page: TabHandle, x: float, y: float, *, button: Button = "left"
    ) -> None:
        """Кликает по координатам.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            button: кнопка мыши.
        """
        mouse = cast(Page, page).mouse
        if button == "left":
            await mouse.click(x, y)
        else:
            await mouse.click(x, y, button=button)

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        """Нажимает клавишу на странице.

        Args:
            page: вкладка браузера.
            key: имя клавиши.
        """
        await cast(Page, page).keyboard.press(key)

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        """Вставляет текст без эмуляции нажатий.

        Args:
            page: вкладка браузера.
            text: вставляемый текст.
        """
        await cast(Page, page).keyboard.insert_text(text)


__all__ = ["PlaywrightInputMixin"]
