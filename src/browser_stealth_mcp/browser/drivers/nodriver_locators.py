"""Локаторы и контекст поиска nodriver.

Здесь живут совместимые с Playwright обёртки поиска: CSS-селектор или XPath
поверх вкладки nodriver, а также источник снимка для локального OCR.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, cast

from nodriver import cdp
from nodriver.core.tab import Tab

from browser_stealth_mcp.browser.driver import Button, LocatorHandle
from browser_stealth_mcp.core.errors import BrowserMcpError


def _xpath_literal(value: str) -> str:
    """Кодирует строку в XPath-литерал с учётом кавычек.

    Args:
        value: исходная строка.

    Returns:
        Литерал XPath.
    """
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    parts = ', "\'", '.join(f"'{part}'" for part in value.split("'"))
    return f"concat({parts})"


def _js_collection(selector: str | None, xpath: str | None) -> str:
    """Строит JS-выражение, возвращающее массив найденных элементов.

    Args:
        selector: CSS-селектор.
        xpath: XPath-выражение.

    Returns:
        Исходный текст JavaScript-выражения.
    """
    if xpath is not None:
        literal = json.dumps(xpath, ensure_ascii=False)
        return (
            "(function(){const snap=document.evaluate("
            + literal
            + ",document,null,XPathResult.ORDERED_NODE_SNAPSHOT_TYPE,null);"
            "const out=[];for(let i=0;i<snap.snapshotLength;i++)"
            "out.push(snap.snapshotItem(i));return out;})()"
        )
    return f"[...document.querySelectorAll({json.dumps(selector or 'html')})]"


async def _dispatch_key(tab: Tab, key: str) -> None:
    """Отправляет нажатие и отпускание клавиши через CDP.

    Args:
        tab: вкладка nodriver.
        key: имя клавиши.
    """
    await tab.send(cdp.input_.dispatch_key_event(type_="keyDown", key=key))
    await tab.send(cdp.input_.dispatch_key_event(type_="keyUp", key=key))


class _NodriverLocator:
    """Локатор nodriver: CSS-селектор или XPath с индексом совпадения."""

    def __init__(
        self,
        tab: Tab,
        *,
        selector: str | None = None,
        xpath: str | None = None,
        index: int = 0,
        timeout_ms: int = 30000,
    ) -> None:
        self._tab = tab
        self._selector = selector
        self._xpath = xpath
        self._index = index
        self._timeout_ms = timeout_ms

    @property
    def first(self) -> _NodriverLocator:
        """Первый элемент группы.

        Returns:
            Локатор первого совпадения.
        """
        return self.nth(0)

    def nth(self, index: int) -> _NodriverLocator:
        """Элемент с указанным индексом.

        Args:
            index: позиция в группе совпадений.

        Returns:
            Локатор выбранного элемента.
        """
        return _NodriverLocator(
            self._tab,
            selector=self._selector,
            xpath=self._xpath,
            index=index,
            timeout_ms=self._timeout_ms,
        )

    def locator(self, selector: str) -> _NodriverLocator:
        """Сужает поиск дочерними элементами по селектору.

        Args:
            selector: CSS-селектор потомка.

        Returns:
            Локатор потомков.

        Raises:
            BrowserMcpError: поиск идёт по XPath после текста или роли.
        """
        if self._xpath is not None:
            raise BrowserMcpError("Вложенный локатор недоступен после поиска по тексту или роли.")
        base = self._selector or "html"
        return _NodriverLocator(
            self._tab,
            selector=f"{base} {selector}",
            index=self._index,
            timeout_ms=self._timeout_ms,
        )

    def _describe(self) -> str:
        return self._xpath if self._xpath is not None else str(self._selector)

    async def _elements(self) -> list[Any]:
        if self._xpath is not None:
            found = await self._tab.xpath(self._xpath)
        else:
            found = await self._tab.query_selector_all(self._selector or "html")
        return [item for item in found if item is not None]

    async def _element(self, timeout: int | None = None) -> Any:
        limit = self._timeout_ms if timeout is None else timeout
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit / 1000
        while True:
            items = await self._elements()
            if self._index < len(items):
                return items[self._index]
            if loop.time() >= deadline:
                raise BrowserMcpError(f"Элемент не найден: {self._describe()}.")
            await asyncio.sleep(0.1)

    async def _run(self, body: str) -> Any:
        script = (
            "(() => { const els = "
            + _js_collection(self._selector, self._xpath)
            + f"; const el = els[{self._index}]; if (!el) return null; {body} }})()"
        )
        return await self._tab.evaluate(script)

    async def count(self) -> int:
        """Возвращает число совпадений.

        Returns:
            Количество элементов в группе.
        """
        return len(await self._elements())

    async def is_visible(self) -> bool:
        """Сообщает, виден ли элемент.

        Returns:
            `True`, если элемент виден.
        """
        visible = await self._run(
            "const style=getComputedStyle(el);"
            "return !el.hidden && style.visibility!=='hidden'"
            " && style.display!=='none' && el.getClientRects().length>0;"
        )
        return bool(visible)

    async def wait_for(self, *, state: str, timeout: int) -> None:
        """Ждёт перехода элемента в состояние state.

        Args:
            state: ожидаемое состояние (`hidden` или видимость).
            timeout: таймаут ожидания в миллисекундах.

        Raises:
            BrowserMcpError: состояние не наступило за отведённое время.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout / 1000
        while True:
            ready = (await self.count()) == 0 if state == "hidden" else await self.is_visible()
            if ready:
                return
            if loop.time() >= deadline:
                raise BrowserMcpError(f"Элемент {self._describe()} не дождался состояния {state}.")
            await asyncio.sleep(0.1)

    async def bounding_box(self) -> dict[str, float] | None:
        """Возвращает прямоугольник элемента или None.

        Returns:
            Словарь с `x`, `y`, `width`, `height` или `None`.
        """
        box = await self._run(
            "const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};"
        )
        if not isinstance(box, dict):
            return None
        return {key: float(value) for key, value in box.items()}

    async def click(self, *, button: Button = "left", timeout: int | None = None) -> None:
        """Кликает по элементу.

        Args:
            button: кнопка мыши.
            timeout: таймаут в миллисекундах или `None`.
        """
        element = await self._element(timeout)
        await element.scroll_into_view()
        await element.mouse_click(button=button)

    async def fill(self, value: str) -> None:
        """Заменяет содержимое поля значением.

        Args:
            value: новое значение поля.
        """
        element = await self._element()
        await element.clear_input()
        await element.send_keys(value)

    async def press(self, key: str) -> None:
        """Нажимает клавишу на элементе.

        Args:
            key: имя клавиши.
        """
        await self._element()
        await _dispatch_key(self._tab, key)

    async def press_sequentially(self, text: str) -> None:
        """Вводит текст посимвольно.

        Args:
            text: вводимый текст.
        """
        element = await self._element()
        await element.send_keys(text)

    async def select_option(self, *, value: str | None, label: str | None) -> None:
        """Выбирает вариант в select.

        Args:
            value: значение варианта.
            label: подпись варианта.

        Raises:
            BrowserMcpError: не указано ни значение, ни подпись.
        """
        if value is not None:
            matcher = f"o => o.value === {json.dumps(value)}"
        elif label is not None:
            matcher = f"o => (o.label || o.text || '').trim() === {json.dumps(label)}"
        else:
            raise BrowserMcpError("Для выбора опции укажите value или label.")
        await self._run(
            f"const opt=[...el.options].find({matcher});"
            "if (!opt) return false;"
            "el.value = opt.value;"
            "el.dispatchEvent(new Event('input',{bubbles:true}));"
            "el.dispatchEvent(new Event('change',{bubbles:true}));"
            "return true;"
        )

    async def scroll_into_view_if_needed(self) -> None:
        """Прокручивает страницу к элементу."""
        element = await self._element()
        await element.scroll_into_view()

    async def set_input_files(self, files: str | list[str], *, timeout: int | None = None) -> None:
        """Прикрепляет файлы к полю загрузки.

        Args:
            files: путь или список путей к файлам.
            timeout: таймаут в миллисекундах или `None`.
        """
        element = await self._element(timeout)
        paths = [files] if isinstance(files, str) else files
        await element.send_file(*paths)

    async def hover(self, *, timeout: int | None = None) -> None:
        """Наводит указатель на элемент.

        Args:
            timeout: таймаут в миллисекундах или `None`.
        """
        element = await self._element(timeout)
        await element.scroll_into_view()
        await element.mouse_move()

    async def drag_to(self, target: LocatorHandle, *, timeout: int | None = None) -> None:
        """Перетаскивает элемент на другой элемент.

        Args:
            target: локатор цели перетаскивания.
            timeout: таймаут в миллисекундах или `None`.
        """
        source = await self._element(timeout)
        destination = await cast(_NodriverLocator, target)._element(timeout)
        await source.mouse_drag(destination)

    async def inner_text(self, *, timeout: int | None = None) -> str:
        """Возвращает видимый текст элемента.

        Args:
            timeout: таймаут в миллисекундах или `None`.

        Returns:
            Текст элемента.
        """
        text = await self._run("return (el.innerText || el.textContent || '').trim();")
        return "" if text is None else str(text)

    async def input_value(self, *, timeout: int | None = None) -> str:
        """Возвращает значение поля ввода.

        Args:
            timeout: таймаут в миллисекундах или `None`.

        Returns:
            Текущее значение поля.
        """
        value = await self._run("return 'value' in el ? el.value : '';")
        return "" if value is None else str(value)

    async def get_attribute(self, name: str, *, timeout: int | None = None) -> str | None:
        """Возвращает атрибут элемента.

        Args:
            name: имя атрибута.
            timeout: таймаут в миллисекундах или `None`.

        Returns:
            Значение атрибута или `None`.
        """
        value = await self._run(f"return el.getAttribute({json.dumps(name)});")
        return None if value is None else str(value)

    async def evaluate_all(self, expression: str) -> Any:
        """Вызывает JS-функцию для каждого совпадения.

        Args:
            expression: функция, применяемая к элементам.

        Returns:
            Результат вычисления.
        """
        script = (
            "(() => { const els = "
            + _js_collection(self._selector, self._xpath)
            + f"; return els.map({expression}); }})()"
        )
        return await self._tab.evaluate(script)


class _NodriverContext:
    """Контекст поиска вкладки: CSS, роль, текст и подпись поля."""

    def __init__(self, tab: Tab, *, timeout_ms: int) -> None:
        self._tab = tab
        self._timeout_ms = timeout_ms

    def locator(self, selector: str) -> LocatorHandle:
        """Создаёт локатор по CSS-селектору.

        Args:
            selector: CSS-селектор.

        Returns:
            Локатор совпадений.
        """
        return _NodriverLocator(self._tab, selector=selector, timeout_ms=self._timeout_ms)

    def _wrap(self, xpath: str) -> LocatorHandle:
        return _NodriverLocator(self._tab, xpath=xpath, timeout_ms=self._timeout_ms)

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
        literal = _xpath_literal(role)
        xpath = f"//*[@role={literal} or name()={literal}]"
        if name is not None:
            normalized = _xpath_literal(" ".join(name.split()))
            if exact:
                xpath += (
                    f"[normalize-space(@aria-label)={normalized}"
                    f" or normalize-space(.)={normalized}]"
                )
            else:
                xpath += (
                    f"[contains(normalize-space(@aria-label),{normalized})"
                    f" or contains(normalize-space(.),{normalized})]"
                )
        return self._wrap(xpath)

    def get_by_text(self, text: str, *, exact: bool | None = None) -> LocatorHandle:
        """Создаёт локатор по тексту.

        Args:
            text: искомый текст.
            exact: требовать точного совпадения.

        Returns:
            Локатор совпадений.
        """
        normalized = _xpath_literal(" ".join(text.split()))
        if exact:
            match = f"normalize-space(.)={normalized}"
        else:
            match = f"contains(normalize-space(.),{normalized})"
        return self._wrap(f"//*[{match}][not(.//*[{match}])]")

    def get_by_label(self, name: str, *, exact: bool | None = None) -> LocatorHandle:
        """Создаёт локатор по подписи поля.

        Args:
            name: подпись поля.
            exact: требовать точного совпадения.

        Returns:
            Локатор совпадений.
        """
        normalized = _xpath_literal(" ".join(name.split()))
        if exact:
            match = f"//label[normalize-space(.)={normalized}]"
        else:
            match = f"//label[contains(normalize-space(.),{normalized})]"
        fields = ("input", "textarea", "select")
        branches = [f"{match}//{tag}" for tag in fields]
        branches.extend(f"{match}/following::{tag}[1]" for tag in fields)
        return self._wrap(" | ".join(branches))


__all__ = [
    "_NodriverContext",
    "_NodriverLocator",
    "_dispatch_key",
]
