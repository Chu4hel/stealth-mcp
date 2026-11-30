from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from browser_stealth_mcp.browser import locators as locators_module
from browser_stealth_mcp.browser.locators import LocatorResolver
from browser_stealth_mcp.browser.vision import VisionMatch
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import BrowserMcpError


class FakeLocator:
    def __init__(self, *, visible: bool = True, children: list[FakeLocator] | None = None) -> None:
        self.visible = visible
        self.children = children
        self.wait_calls: list[tuple[str, int]] = []
        self.first = self

    async def count(self) -> int:
        return 1 if self.children is None else len(self.children)

    def nth(self, index: int) -> FakeLocator:
        if self.children is None:
            return self
        return self.children[index]

    async def is_visible(self) -> bool:
        return self.visible

    async def wait_for(self, *, state: str, timeout: int) -> None:
        self.wait_calls.append((state, timeout))
        if state == "visible" and not self.visible:
            raise PlaywrightTimeoutError("not visible")
        if state == "hidden" and self.visible:
            raise PlaywrightTimeoutError("not hidden")


class FakeContext:
    def __init__(self) -> None:
        self.selector = FakeLocator()
        self.role = FakeLocator()
        self.text = FakeLocator()
        self.label = FakeLocator()
        self.text_calls = 0
        self.role_calls: list[tuple[str, str | None, bool]] = []

    def locator(self, selector: str) -> FakeLocator:
        if selector == "invalid":
            raise PlaywrightError("invalid selector")
        return self.selector

    def get_by_role(self, role: str, *, name: str | None, exact: bool) -> FakeLocator:
        self.role_calls.append((role, name, exact))
        return self.role

    def get_by_text(self, text: str, *, exact: bool) -> FakeLocator:
        self.text_calls += 1
        return self.text

    def get_by_label(self, name: str, *, exact: bool) -> FakeLocator:
        self.label.name = name
        return self.label


class FakeVision:
    def __init__(self) -> None:
        self.calls: list[tuple[object, str, object, float]] = []

    async def locate_text(
        self,
        page: object,
        text: str,
        region: object,
        min_confidence: float,
    ) -> VisionMatch:
        self.calls.append((page, text, region, min_confidence))
        return VisionMatch(x=10, y=20, width=4, height=6, confidence=0.9, text="Buy")


async def test_selector_has_precedence() -> None:
    context = FakeContext()
    spec = LocatorSpec(selector="#submit", role="button", text="Submit")

    result = await LocatorResolver().resolve(context, spec, 100)

    assert result.locator is context.selector
    assert result.strategy == "selector"
    assert result.healed is False
    assert context.role_calls == []


async def test_selector_failure_falls_back_to_one_visible_semantic_match() -> None:
    context = FakeContext()
    context.selector.visible = False
    visible = FakeLocator()
    context.role.children = [FakeLocator(visible=False), visible]
    spec = LocatorSpec(selector="#missing", role="button", name="Save", exact=True)

    result = await LocatorResolver().resolve(context, spec, 100)

    assert result.locator is visible
    assert result.strategy == "role"
    assert result.healed is True
    assert context.role_calls == [("button", "Save", True)]


async def test_invalid_selector_can_fall_back_to_text() -> None:
    context = FakeContext()
    spec = LocatorSpec(selector="invalid", text="Continue")

    result = await LocatorResolver().resolve(context, spec, 100)

    assert result.locator is context.text
    assert result.strategy == "text"
    assert result.healed is True


async def test_ambiguous_semantic_match_does_not_fall_back() -> None:
    context = FakeContext()
    context.role.children = [FakeLocator(), FakeLocator()]
    spec = LocatorSpec(role="button", text="Save")

    with pytest.raises(BrowserMcpError, match="2 видимых"):
        await LocatorResolver().resolve(context, spec, 100)

    assert context.text_calls == 0


async def test_empty_role_candidate_falls_back_to_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current_time = 0.0

    async def sleep(delay: float) -> None:
        nonlocal current_time
        current_time += delay

    clock = SimpleNamespace(time=lambda: current_time)
    monkeypatch.setattr(
        locators_module,
        "asyncio",
        SimpleNamespace(get_running_loop=lambda: clock, sleep=sleep),
    )
    context = FakeContext()
    context.role.children = []
    spec = LocatorSpec(role="button", text="Save")

    result = await LocatorResolver().resolve(context, spec, 30)

    assert result.locator is context.text
    assert result.strategy == "text"
    assert result.healed is True


async def test_selector_without_semantic_fallback_fails() -> None:
    context = FakeContext()
    context.selector.visible = False

    with pytest.raises(BrowserMcpError, match=r"(?i)не удалось разрешить"):
        await LocatorResolver().resolve(context, LocatorSpec(selector="#missing"), 10)


async def test_name_only_uses_label_strategy() -> None:
    context = FakeContext()
    context.label.name = ""

    result = await LocatorResolver().resolve(context, LocatorSpec(name="Email"), 100)

    assert result.locator is context.label
    assert context.label.name == "Email"
    assert result.strategy == "role"


async def test_count_uses_first_nonempty_dom_strategy() -> None:
    context = FakeContext()
    context.selector.children = []
    context.role.children = [FakeLocator(visible=False), FakeLocator(visible=False)]

    count, strategy, healed = await LocatorResolver().count(
        context,
        LocatorSpec(selector="#missing", role="option"),
    )

    assert count == 2
    assert strategy == "role"
    assert healed is True


async def test_resolve_hidden_waits_for_hidden_state() -> None:
    context = FakeContext()
    context.selector.visible = False

    result = await LocatorResolver().resolve_hidden(
        context,
        LocatorSpec(selector="#gone"),
        100,
    )

    assert result.locator is context.selector
    assert context.selector.wait_calls == [("hidden", 100)]


async def test_vision_returns_point_without_locator() -> None:
    page = Mock(spec=Page)
    vision = FakeVision()

    result = await LocatorResolver(vision).resolve(page, LocatorSpec(vision="Buy"), 100)

    assert result.locator is None
    assert result.point == (12.0, 23.0)
    assert result.strategy == "vision"
    assert result.healed is False
    assert vision.calls == [(page, "Buy", None, 0.6)]


async def test_vision_without_configured_resolver_fails() -> None:
    with pytest.raises(BrowserMcpError, match="нет доступных стратегий"):
        await LocatorResolver().resolve(Mock(spec=Page), LocatorSpec(vision="Buy"), 100)


async def test_resolver_rejects_nonpositive_timeout() -> None:
    with pytest.raises(BrowserMcpError, match="больше нуля"):
        await LocatorResolver().resolve(FakeContext(), LocatorSpec(text="x"), 0)
