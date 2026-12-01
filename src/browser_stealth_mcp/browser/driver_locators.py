"""Протоколы поиска элементов драйвера: локаторы и контекст поиска."""

from __future__ import annotations

from typing import Any, Protocol

from browser_stealth_mcp.browser.driver_types import Button, FrameHandle, TabHandle


class LocatorHandle(Protocol):
    """Найденный DOM-элемент или группа совпадений."""

    @property
    def first(self) -> LocatorHandle:
        """Первый элемент группы.

        Returns:
            Локатор первого совпадения.
        """

    def nth(self, index: int) -> LocatorHandle:
        """Элемент с указанным индексом.

        Args:
            index: позиция в группе совпадений.

        Returns:
            Локатор выбранного элемента.
        """

    def locator(self, selector: str) -> LocatorHandle:
        """Сужает поиск дочерними элементами по селектору.

        Args:
            selector: CSS-селектор потомка.

        Returns:
            Локатор потомков.
        """

    async def count(self) -> int:
        """Возвращает число совпадений.

        Returns:
            Количество элементов в группе.
        """

    async def is_visible(self) -> bool:
        """Сообщает, виден ли элемент.

        Returns:
            `True`, если элемент виден.
        """

    async def wait_for(self, *, state: str, timeout: int) -> None:
        """Ждёт перехода элемента в состояние state.

        Args:
            state: ожидаемое состояние (`attached`, `visible` и т. п.).
            timeout: таймаут ожидания в миллисекундах.
        """

    async def bounding_box(self) -> dict[str, float] | None:
        """Возвращает прямоугольник элемента или None.

        Returns:
            Словарь с `x`, `y`, `width`, `height` или `None`.
        """

    async def click(self, *, button: Button = "left", timeout: int | None = None) -> None:
        """Кликает по элементу.

        Args:
            button: кнопка мыши.
            timeout: таймаут в миллисекундах или `None`.
        """

    async def fill(self, value: str) -> None:
        """Заменяет содержимое поля значением.

        Args:
            value: новое значение поля.
        """

    async def press(self, key: str) -> None:
        """Нажимает клавишу на элементе.

        Args:
            key: имя клавиши.
        """

    async def press_sequentially(self, text: str) -> None:
        """Вводит текст посимвольно.

        Args:
            text: вводимый текст.
        """

    async def select_option(self, *, value: str | None, label: str | None) -> None:
        """Выбирает вариант в select.

        Args:
            value: значение варианта.
            label: подпись варианта.
        """

    async def scroll_into_view_if_needed(self) -> None:
        """Прокручивает страницу к элементу."""

    async def set_input_files(self, files: str | list[str], *, timeout: int | None = None) -> None:
        """Прикрепляет файлы к полю загрузки.

        Args:
            files: путь или список путей к файлам.
            timeout: таймаут в миллисекундах или `None`.
        """

    async def hover(self, *, timeout: int | None = None) -> None:
        """Наводит указатель на элемент.

        Args:
            timeout: таймаут в миллисекундах или `None`.
        """

    async def drag_to(self, target: LocatorHandle, *, timeout: int | None = None) -> None:
        """Перетаскивает элемент на другой элемент.

        Args:
            target: локатор цели перетаскивания.
            timeout: таймаут в миллисекундах или `None`.
        """

    async def inner_text(self, *, timeout: int | None = None) -> str:
        """Возвращает видимый текст элемента.

        Args:
            timeout: таймаут в миллисекундах или `None`.

        Returns:
            Текст элемента.
        """

    async def input_value(self, *, timeout: int | None = None) -> str:
        """Возвращает значение поля ввода.

        Args:
            timeout: таймаут в миллисекундах или `None`.

        Returns:
            Текущее значение поля.
        """

    async def get_attribute(self, name: str, *, timeout: int | None = None) -> str | None:
        """Возвращает атрибут элемента.

        Args:
            name: имя атрибута.
            timeout: таймаут в миллисекундах или `None`.

        Returns:
            Значение атрибута или `None`.
        """

    async def evaluate_all(self, expression: str) -> Any:
        """Вызывает JS-функцию для каждого совпадения.

        Args:
            expression: функция, применяемая к элементам.

        Returns:
            Результат вычисления.
        """


class LocatorContext(Protocol):
    """Контекст поиска: страница, фрейм или локатор фрейма."""

    def locator(self, selector: str) -> LocatorHandle:
        """Создаёт локатор по CSS-селектору.

        Args:
            selector: CSS-селектор.

        Returns:
            Локатор совпадений.
        """

    def get_by_role(
        self, role: str, *, name: str | None = None, exact: bool | None = None
    ) -> LocatorHandle:
        """Создаёт локатор по ARIA-роли.

        Args:
            role: ARIA-роль элемента.
            name: доступное имя элемента.
            exact: требовать точного совпадения имени.

        Returns:
            Локатор совпадений.
        """

    def get_by_text(self, text: str, *, exact: bool | None = None) -> LocatorHandle:
        """Создаёт локатор по тексту.

        Args:
            text: искомый текст.
            exact: требовать точного совпадения.

        Returns:
            Локатор совпадений.
        """

    def get_by_label(self, name: str, *, exact: bool | None = None) -> LocatorHandle:
        """Создаёт локатор по подписи поля.

        Args:
            name: подпись поля.
            exact: требовать точного совпадения.

        Returns:
            Локатор совпадений.
        """


__all__ = ["FrameHandle", "LocatorContext", "LocatorHandle", "TabHandle"]
