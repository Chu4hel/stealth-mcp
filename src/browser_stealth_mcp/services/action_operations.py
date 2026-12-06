"""Валидирующие обёртки действий: клик, ввод, клавиши и ожидание."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal, Protocol

from browser_stealth_mcp.browser.adapter import BrowserAdapter
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:

    class _ActionHost(Protocol):
        adapter: BrowserAdapter

else:

    class _ActionHost:
        pass


class BrowserActionOperationsMixin(_ActionHost):
    """Проверяет аргументы действий и передаёт их адаптеру."""

    async def click(
        self,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Literal["left", "right", "middle"],
        fallback_locator: LocatorSpec | None = None,
        dialog_action: Literal["accept", "dismiss"] | None = None,
        dialog_text: str | None = None,
    ) -> dict[str, Any]:
        """Нажимает элемент по селектору или указанным координатам.

        Args:
            selector: CSS-селектор нажимаемого элемента.
            x: Абсцисса точки нажатия относительно страницы.
            y: Ордината точки нажатия относительно страницы.
            button: Кнопка мыши для нажатия.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.
            dialog_action: Действие с диалогом, который может появиться во время клика.
            dialog_text: Текст ответа для prompt-диалога.

        Returns:
            Статус выполненного нажатия.
        """
        if selector is None and (x is None or y is None):
            raise BrowserMcpError("Укажите selector или обе координаты x и y.")
        if (x is None) != (y is None):
            raise BrowserMcpError("Координаты x и y должны быть указаны вместе.")
        if x is not None and (x < 0 or y is None or y < 0):
            raise BrowserMcpError("Координаты не могут быть отрицательными.")
        return await self.adapter.click(
            selector=selector,
            x=x,
            y=y,
            button=button,
            fallback_locator=fallback_locator,
            dialog_action=dialog_action,
            dialog_text=dialog_text,
        )

    async def type_text(
        self,
        *,
        selector: str,
        text: str,
        clear: bool,
        humanize: bool | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Вводит текст в элемент, при необходимости очищая его.

        Args:
            selector: CSS-селектор поля ввода.
            text: Вводимый текст.
            clear: Очистить поле перед вводом.
            humanize: Имитировать человеческий ввод; None использует настройку сервера.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус выполненного ввода текста.
        """
        if not selector.strip():
            raise BrowserMcpError("selector не может быть пустым.")
        if len(text) > 100_000:
            raise BrowserMcpError("Текст не может превышать 100000 символов.")
        return await self.adapter.type_text(
            selector=selector,
            text=text,
            clear=clear,
            humanize=humanize,
            fallback_locator=fallback_locator,
        )

    async def press(
        self,
        *,
        selector: str,
        key: str,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Нажимает указанную клавишу на элементе.

        Args:
            selector: CSS-селектор элемента.
            key: Название клавиши или сочетание в формате Playwright.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус выполненного нажатия клавиши.
        """
        if not selector.strip() or not key.strip():
            raise BrowserMcpError("selector и key не могут быть пустыми.")
        if len(key) > 50:
            raise BrowserMcpError("Название клавиши не может превышать 50 символов.")
        return await self.adapter.press(
            selector=selector,
            key=key,
            fallback_locator=fallback_locator,
        )

    async def select_option(
        self,
        *,
        selector: str,
        value: str | None,
        label: str | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Выбирает значение элемента по значению или подписи.

        Args:
            selector: CSS-селектор элемента select.
            value: Значение атрибута value выбранного option.
            label: Видимая подпись выбранного option.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус выбора option.
        """
        if (value is None) == (label is None):
            raise BrowserMcpError("Укажите ровно одно из полей: value или label.")
        return await self.adapter.select_option(
            selector=selector,
            value=value,
            label=label,
            fallback_locator=fallback_locator,
        )

    async def scroll(self, *, x: int | None, y: int | None) -> dict[str, Any]:
        """Прокручивает страницу на указанные смещения.

        Args:
            x: Горизонтальное смещение; None сохраняет текущую координату.
            y: Вертикальное смещение; None сохраняет текущую координату.

        Returns:
            Статус выполненной прокрутки.
        """
        return await self.adapter.scroll(x=x, y=y)

    async def wait_for(
        self,
        *,
        selector: str | None,
        text: str | None,
        timeout_ms: int | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Ожидает появления селектора или текста на странице.

        Args:
            selector: CSS-селектор ожидаемого элемента.
            text: Текст ожидаемого элемента.
            timeout_ms: Тайм-аут ожидания в миллисекундах; None использует настройку адаптера.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус успешного ожидания.
        """
        if (selector is None) == (text is None):
            raise BrowserMcpError("Укажите ровно одно из полей: selector или text.")
        if timeout_ms is not None and not 100 <= timeout_ms <= 120_000:
            raise BrowserMcpError("timeout_ms должен быть в диапазоне от 100 до 120000.")
        return await self.adapter.wait_for(
            selector=selector,
            text=text,
            timeout_ms=timeout_ms,
            fallback_locator=fallback_locator,
        )


__all__ = ["BrowserActionOperationsMixin"]
