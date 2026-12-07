"""Примитивы ввода nodriver: гуманизированные действия и CDP-события."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, cast

from browser_stealth import async_click, async_scroll_to, async_type_text, human_drag_offset
from nodriver import cdp
from nodriver.core.tab import Tab

from browser_stealth_mcp.browser.driver import Button, TabHandle
from browser_stealth_mcp.browser.drivers.nodriver_locators import _dispatch_key

if TYPE_CHECKING:

    class _InputHost(Protocol):
        _mouse_positions: dict[int, tuple[float, float]]

else:

    class _InputHost:
        pass


class NodriverInputMixin(_InputHost):
    """Управляет указателем и клавиатурой через CDP nodriver."""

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
        await async_click(cast(Tab, page), selector=selector, x=x, y=y, button=button)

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
            cast(Tab, page),
            selector,
            text,
            error_rate=error_rate,
            speed_wpm=float(speed_wpm),
            paste_threshold=paste_threshold,
        )

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        """Прокручивает страницу плавными шагами.

        Args:
            page: вкладка браузера.
            x: горизонтальное смещение.
            y: вертикальное смещение.
        """
        await async_scroll_to(cast(Tab, page), x, y)

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        """Перемещает указатель в координаты.

        Args:
            page: вкладка браузера.
            x: координата X.
            y: координата Y.
            steps: число промежуточных шагов.
        """
        self._mouse_positions[id(page)] = (x, y)
        await cast(Tab, page).mouse_move(x, y, steps=steps)

    async def drag_offset(self, page: TabHandle, x: float, y: float, dx: float, dy: float) -> None:
        """Перетаскивает ползунок на смещение с траекторией WindMouse.

        Args:
            page: вкладка браузера.
            x: координата X точки нажатия.
            y: координата Y точки нажатия.
            dx: смещение по X.
            dy: смещение по Y.
        """
        await human_drag_offset(cast(Tab, page), int(x), int(y), int(dx), int(dy))
        self._mouse_positions[id(page)] = (x + dx, y + dy)

    async def mouse_down(self, page: TabHandle) -> None:
        """Зажимает кнопку мыши в последней известной точке.

        Args:
            page: вкладка браузера.
        """
        x, y = self._mouse_positions.get(id(page), (0.0, 0.0))
        await cast(Tab, page).send(
            cdp.input_.dispatch_mouse_event(
                type_="mousePressed",
                x=x,
                y=y,
                button=cdp.input_.MouseButton("left"),
                buttons=1,
                click_count=1,
            )
        )

    async def mouse_up(self, page: TabHandle) -> None:
        """Отпускает кнопку мыши в последней известной точке.

        Args:
            page: вкладка браузера.
        """
        x, y = self._mouse_positions.get(id(page), (0.0, 0.0))
        await cast(Tab, page).send(
            cdp.input_.dispatch_mouse_event(
                type_="mouseReleased",
                x=x,
                y=y,
                button=cdp.input_.MouseButton("left"),
                buttons=0,
                click_count=1,
            )
        )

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
        self._mouse_positions[id(page)] = (x, y)
        await cast(Tab, page).mouse_click(x, y, button=button)

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        """Нажимает клавишу на странице.

        Args:
            page: вкладка браузера.
            key: имя клавиши.
        """
        await _dispatch_key(cast(Tab, page), key)

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        """Вставляет текст без эмуляции нажатий.

        Args:
            page: вкладка браузера.
            text: вставляемый текст.
        """
        await cast(Tab, page).send(cdp.input_.insert_text(text=text))


__all__ = ["NodriverInputMixin"]
