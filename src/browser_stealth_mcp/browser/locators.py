"""Каскадное разрешение DOM- и визуальных локаторов."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal, Protocol, cast

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Frame, FrameLocator, Locator, Page

from browser_stealth_mcp.browser.vision import VisionLocator
from browser_stealth_mcp.core.contracts import LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError

LocatorContext = Page | Frame | FrameLocator
LocatorStrategy = Literal["selector", "role", "text", "vision"]


class _RoleContext(Protocol):
    def get_by_role(
        self,
        role: str,
        *,
        name: str | None = None,
        exact: bool | None = None,
    ) -> Locator:
        """Возвращает локатор элемента по ARIA-роли и доступному имени.

        Args:
            role: Имя ARIA-роли.
            name: Необязательное доступное имя элемента.
            exact: Требовать точное совпадение имени.

        Returns:
            Локатор элементов с указанной ролью и именем.
        """
        ...


@dataclass(frozen=True, slots=True)
class LocatorResolution:
    """Результат разрешения локатора."""

    locator: Locator | None
    point: tuple[float, float] | None
    strategy: LocatorStrategy
    healed: bool


class _AmbiguousLocatorError(BrowserMcpError):
    """Семантический локатор совпал более чем с одним видимым элементом."""


class LocatorResolver:
    """Последовательно пробует селектор, семантику и локальное распознавание текста."""

    def __init__(self, vision: VisionLocator | None = None) -> None:
        """Создаёт resolver с необязательным визуальным fallback.

        Args:
            vision: Распознаватель текста на снимке страницы или None.
        """
        self._vision = vision

    async def resolve(
        self,
        context: LocatorContext,
        spec: LocatorSpec,
        timeout_ms: int,
    ) -> LocatorResolution:
        """Разрешает локатор по первой успешной стратегии.

        Args:
            context: Страница, фрейм или локатор фрейма.
            spec: Описание selector, role/name, text и vision.
            timeout_ms: Общий бюджет ожидания в миллисекундах.

        Returns:
            Найденный Locator либо центр визуального совпадения.

        Raises:
            BrowserMcpError: Если ни одна стратегия не дала однозначного результата.
        """
        self._validate_timeout(timeout_ms)
        strategies = list(self._strategies(spec))
        has_vision = bool(spec.vision and spec.vision.strip() and self._vision is not None)
        total_steps = len(strategies) + int(has_vision)
        if total_steps == 0:
            raise BrowserMcpError("Для локатора нет доступных стратегий разрешения.")
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
        healed = False
        last_error: BrowserMcpError | None = None
        for index, strategy in enumerate(strategies):
            if self._remaining_ms(deadline) <= 0:
                break
            remaining_steps = total_steps - index
            budget = max(1, self._remaining_ms(deadline, remaining_steps))
            try:
                candidate = self._candidate(context, spec, strategy)
                if strategy == "selector":
                    locator = candidate.first
                    await locator.wait_for(state="visible", timeout=budget)
                else:
                    locator = await self._unique_visible(candidate, strategy, budget)
            except _AmbiguousLocatorError:
                raise
            except (BrowserMcpError, PlaywrightError) as exc:
                last_error = exc if isinstance(exc, BrowserMcpError) else BrowserMcpError(str(exc))
                healed = True
                continue
            return LocatorResolution(
                locator=locator,
                point=None,
                strategy=strategy,
                healed=healed,
            )
        if has_vision and spec.vision is not None and self._vision is not None:
            page, region = await self._vision_target(context)
            match = await self._vision.locate_text(
                page,
                spec.vision,
                region,
                min_confidence=0.6,
            )
            return LocatorResolution(
                locator=None,
                point=(match.x + match.width / 2, match.y + match.height / 2),
                strategy="vision",
                healed=healed,
            )
        message = "Не удалось разрешить локатор ни одной из доступных стратегий."
        if last_error is not None:
            raise BrowserMcpError(message) from last_error
        raise BrowserMcpError(message)

    async def resolve_hidden(
        self,
        context: LocatorContext,
        spec: LocatorSpec,
        timeout_ms: int,
    ) -> LocatorResolution:
        """Ожидает скрытие элемента по первой DOM-стратегии.

        Args:
            context: Страница или фрейм.
            spec: DOM-описание локатора.
            timeout_ms: Бюджет ожидания в миллисекундах.

        Returns:
            Разрешённый скрытый Locator.

        Raises:
            BrowserMcpError: Если стратегия только визуальная или элемент не скрылся.
        """
        self._validate_timeout(timeout_ms)
        strategies = list(self._strategies(spec))
        if not strategies:
            raise BrowserMcpError("Для проверки hidden требуется DOM-локатор.")
        strategy = strategies[0]
        try:
            candidate = self._candidate(context, spec, strategy)
            locator = candidate.first
            await locator.wait_for(state="hidden", timeout=timeout_ms)
        except PlaywrightError as exc:
            raise BrowserMcpError("Элемент не стал скрытым за отведённое время.") from exc
        return LocatorResolution(locator=locator, point=None, strategy=strategy, healed=False)

    async def count(
        self,
        context: LocatorContext,
        spec: LocatorSpec,
    ) -> tuple[int, LocatorStrategy, bool]:
        """Считает совпадения первой непустой DOM-стратегии.

        Args:
            context: Страница или фрейм.
            spec: Описание локатора.

        Returns:
            Количество совпадений, выбранная стратегия и признак fallback.

        Raises:
            BrowserMcpError: Если доступна только визуальная стратегия.
        """
        strategies = list(self._strategies(spec))
        if not strategies:
            raise BrowserMcpError("Для проверки count требуется DOM-локатор.")
        last_error: PlaywrightError | None = None
        for index, strategy in enumerate(strategies):
            try:
                candidate = self._candidate(context, spec, strategy)
                count = await candidate.count()
            except PlaywrightError as exc:
                last_error = exc
                if index == len(strategies) - 1:
                    raise BrowserMcpError("Не удалось посчитать элементы локатора.") from exc
                continue
            if count > 0 or index == len(strategies) - 1:
                return count, strategy, index > 0
        if last_error is not None:
            raise BrowserMcpError("Не удалось посчитать элементы локатора.") from last_error
        return 0, strategies[-1], len(strategies) > 1

    @staticmethod
    def _strategies(spec: LocatorSpec) -> Iterator[LocatorStrategy]:
        if spec.selector and spec.selector.strip():
            yield "selector"
        if (spec.role and spec.role.strip()) or (spec.name and spec.name.strip()):
            yield "role"
        if spec.text and spec.text.strip():
            yield "text"

    @staticmethod
    def _candidate(
        context: LocatorContext, spec: LocatorSpec, strategy: LocatorStrategy
    ) -> Locator:
        if strategy == "selector":
            if spec.selector is None:
                raise BrowserMcpError("Для стратегии selector отсутствует селектор.")
            return context.locator(spec.selector)
        if strategy == "role":
            if spec.role and spec.role.strip():
                get_by_role = cast(_RoleContext, context).get_by_role
                return get_by_role(spec.role, name=spec.name, exact=spec.exact)
            if spec.name is not None:
                return context.get_by_label(spec.name, exact=spec.exact)
            raise BrowserMcpError("Для стратегии role отсутствуют role или name.")
        if strategy == "text":
            if spec.text is None:
                raise BrowserMcpError("Для стратегии text отсутствует текст.")
            return context.get_by_text(spec.text, exact=spec.exact)
        raise BrowserMcpError("Визуальная стратегия не создаёт DOM-локатор.")

    async def _unique_visible(
        self,
        candidate: Locator,
        strategy: LocatorStrategy,
        timeout_ms: int,
    ) -> Locator:
        deadline = asyncio.get_running_loop().time() + timeout_ms / 1000
        while True:
            try:
                count = await candidate.count()
                visible: list[Locator] = []
                for index in range(count):
                    item = candidate.nth(index)
                    if await item.is_visible():
                        visible.append(item)
            except PlaywrightError as exc:
                raise BrowserMcpError("Не удалось проверить семантические совпадения.") from exc
            if len(visible) == 1:
                locator = visible[0]
                remaining = self._remaining_ms(deadline)
                try:
                    await locator.wait_for(state="visible", timeout=max(1, remaining))
                except PlaywrightError as exc:
                    raise BrowserMcpError("Найденный элемент перестал быть видимым.") from exc
                return locator
            if len(visible) > 1:
                raise _AmbiguousLocatorError(
                    f"Стратегия {strategy} дала {len(visible)} видимых совпадений; "
                    "требуется ровно одно."
                )
            remaining = self._remaining_ms(deadline)
            if remaining <= 0:
                raise BrowserMcpError(f"Стратегия {strategy} не нашла видимых совпадений.")
            await asyncio.sleep(min(0.05, remaining / 1000))

    async def _vision_target(
        self,
        context: LocatorContext,
    ) -> tuple[Page, VisionRegion | None]:
        if isinstance(context, Page):
            return context, None
        if isinstance(context, Frame):
            handle = await context.frame_element()
            box = await handle.bounding_box()
            return context.page, self._region_from_box(box)
        body = context.locator("body").first
        handle = await body.element_handle()
        if handle is None:
            raise BrowserMcpError("Не удалось определить область выбранного фрейма.")
        box = await handle.evaluate(
            """element => {
                const view = element.ownerDocument.defaultView;
                const frame = view && view.frameElement;
                if (!frame) return null;
                const rect = frame.getBoundingClientRect();
                return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
            }"""
        )
        return await self._frame_locator_page(context), self._region_from_box(box)

    @staticmethod
    async def _frame_locator_page(context: FrameLocator) -> Page:
        return context.locator("body").first.page

    @staticmethod
    def _region_from_box(box: object) -> VisionRegion:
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

    @staticmethod
    def _validate_timeout(timeout_ms: int) -> None:
        if timeout_ms < 1:
            raise BrowserMcpError("Таймаут разрешения локатора должен быть больше нуля.")

    @staticmethod
    def _remaining_ms(deadline: float, steps: int = 1) -> int:
        remaining = (deadline - asyncio.get_running_loop().time()) * 1000
        if remaining <= 0:
            return 0
        return max(1, math.ceil(remaining / steps))


__all__ = ["LocatorContext", "LocatorResolution", "LocatorResolver"]
