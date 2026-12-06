from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar, Literal
from unittest.mock import AsyncMock, Mock

import pytest
from browser_stealth import ProxyConfig
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from pydantic import SecretStr

from browser_stealth_mcp.browser import playwright_adapter as adapter_module
from browser_stealth_mcp.browser import playwright_tabs as tabs_module
from browser_stealth_mcp.browser.connection import CDPEndpoint
from browser_stealth_mcp.browser.page_kind import PageState, markup_probe_script
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.browser.vision import VisionMatch
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import CookieSpec, LocatorSpec
from browser_stealth_mcp.core.errors import (
    BrowserBlockedError,
    BrowserMcpError,
    BrowserNotFoundError,
    BrowserTimeoutError,
)


class _FakeLocator:
    def __init__(self) -> None:
        self.first = self
        self.nth = Mock(return_value=self)
        self.count = AsyncMock(return_value=1)
        self.is_visible = AsyncMock(return_value=True)
        self.wait_for = AsyncMock()
        self.click = AsyncMock()
        self.fill = AsyncMock()
        self.press = AsyncMock()
        self.press_sequentially = AsyncMock()
        self.select_option = AsyncMock()
        self.scroll_into_view_if_needed = AsyncMock()
        self.inner_text = AsyncMock(return_value="")


class _FakePage(Page):
    # Override Playwright descriptors so the lightweight fake needs no connection object.
    url = ""
    context: Any = None
    mouse: Any = None
    keyboard: Any = None

    def __init__(
        self, context: _FakeContext | None = None, url: str = "https://example.com/"
    ) -> None:
        self.context = context or _FakeContext()
        self.url = url
        self.listeners: dict[str, list[Any]] = {}
        self.locators: dict[str, _FakeLocator] = {}
        self.missing: set[str] = set()
        self.role = _FakeLocator()
        self.text = _FakeLocator()
        self.get_by_role = Mock(return_value=self.role)
        self.get_by_text = Mock(return_value=self.text)
        self.title = AsyncMock(return_value="Example")
        self.goto = AsyncMock(side_effect=self._goto)
        self.go_back = AsyncMock()
        self.go_forward = AsyncMock()
        self.reload = AsyncMock()
        self.bring_to_front = AsyncMock()
        self.close = AsyncMock(side_effect=lambda: self.emit("close"))
        self.screenshot = AsyncMock(return_value=b"image-data")
        self.evaluate = AsyncMock(return_value=[10, 20])
        self.mouse = SimpleNamespace(click=AsyncMock())
        self.keyboard = SimpleNamespace(press=AsyncMock(), insert_text=AsyncMock())
        if context is None:
            self.context.pages.append(self)

    async def _goto(self, url: str, **_: Any) -> None:
        self.url = url

    def locator(self, selector: str) -> _FakeLocator:
        locator = self.locators.setdefault(selector, _FakeLocator())
        if selector in self.missing:
            locator.wait_for.side_effect = PlaywrightTimeoutError("missing")
        return locator

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def emit(self, event: str, *args: Any) -> None:
        for handler in self.listeners.get(event, []):
            handler(*((self,)) if event == "close" and not args else args)

    async def emit_dialog(self, dialog: Any) -> None:
        for handler in self.listeners.get("dialog", []):
            await handler(dialog)


class _FakeContext:
    def __init__(self, *, browser: Any = None) -> None:
        self.browser = browser
        self.pages: list[_FakePage] = []
        self.listeners: dict[str, list[Any]] = {}
        self.close = AsyncMock()
        self.cookies = AsyncMock(return_value=[])
        self.add_cookies = AsyncMock()

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def emit(self, event: str, *args: Any) -> None:
        for handler in self.listeners.get(event, []):
            handler(*((self,)) if event == "close" and not args else args)

    async def new_page(self) -> _FakePage:
        page = _FakePage(context=self, url="about:blank")
        self.pages.append(page)
        self.emit("page", page)
        return page


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        state_dir=tmp_path / "state",
        allowed_domains=("example.com",),
        humanize=False,
        action_timeout_ms=2001,
    )


@pytest.fixture
def adapter(settings: Settings) -> PlaywrightAdapter:
    instance = PlaywrightAdapter(settings)
    browser = SimpleNamespace(version="123.0", close=AsyncMock())
    context = _FakeContext(browser=browser)
    page = _FakePage(context=context)
    context.pages.append(page)
    connection = instance._connection
    connection._context = context
    connection._browser = browser
    connection._playwright = SimpleNamespace(stop=AsyncMock())
    connection._connection_mode = "launch"
    connection._profile_dir = settings.effective_profile_dir
    connection._owns_browser = True
    connection._on_page(page)
    context.on("page", connection._on_page)
    context.on("close", connection._handle_context_closed)
    return instance


def _use_vision(adapter: PlaywrightAdapter) -> None:
    adapter._vision.locate_text = AsyncMock(return_value=VisionMatch(7, 29, 10, 10, 0.9, "target"))


async def test_initial_status_launch_guard_and_idempotent_close(settings: Settings) -> None:
    browser = PlaywrightAdapter(settings)

    status = await browser.status()

    assert status["launched"] is False
    assert status["tab_count"] == 0
    assert status["active_tab_id"] is None
    with pytest.raises(BrowserMcpError, match="Браузер не запущен"):
        await browser.list_tabs()
    assert await browser.close() == {"launched": False, "closed": True}
    launch = AsyncMock()
    browser._connection.launch = launch
    await browser.launch()
    launch.assert_awaited_once_with(connection_mode=None, cdp_endpoint=None)


@pytest.mark.parametrize("fails", [False, True])
async def test_launch_forwards_options_and_clears_state_on_failure(
    adapter: PlaywrightAdapter, fails: bool
) -> None:
    launch = AsyncMock(side_effect=PlaywrightError("launch failed") if fails else None)
    adapter._connection.launch = launch
    adapter._active_frame = object()
    kwargs = {"connection_mode": "attach", "cdp_endpoint": "127.0.0.1:9333"}

    if fails:
        with pytest.raises(BrowserMcpError, match="запуск браузера"):
            await adapter.launch(**kwargs)
        assert await adapter.list_tabs() == []
    else:
        result = await adapter.launch("https://example.com/start", **kwargs)
        page = adapter._pages[result["active_tab_id"]]
        page.goto.assert_awaited_once_with(
            "https://example.com/start", wait_until="domcontentloaded"
        )
        assert result["launched"] is True
        assert result["url"] == "https://example.com/start"
        assert adapter._active_frame is None
    launch.assert_awaited_once_with(**kwargs)


@pytest.mark.parametrize("owns_browser", [True, False])
async def test_status_and_close_respect_browser_ownership(
    adapter: PlaywrightAdapter, owns_browser: bool
) -> None:
    connection = adapter._connection
    context = connection._context
    browser = connection._browser
    playwright = connection._playwright
    assert context is not None and browser is not None and playwright is not None
    connection._owns_browser = owns_browser
    connection._connection_mode = "launch" if owns_browser else "attach"
    connection._cdp_endpoint = CDPEndpoint("127.0.0.1", 9222)
    connection._proxy = ProxyConfig(host="proxy.example.com", port=8080, password="secret")

    status = await adapter.status()

    assert status["owns_browser"] is owns_browser
    assert status["headless"] is (True if owns_browser else None)
    assert status["proxy"] == ("http://proxy.example.com:8080" if owns_browser else "inherited")
    assert status["cdp_endpoint"] == "http://127.0.0.1:9222"
    assert status["browser_version"] == "123.0"
    assert status["tab_count"] == 1
    assert await adapter.close() == {"launched": False, "closed": True}
    assert context.close.await_count == int(owns_browser)
    assert browser.close.await_count == int(not owns_browser)
    playwright.stop.assert_awaited_once_with()
    assert (await adapter.status())["launched"] is False


async def test_external_context_close_clears_connection_and_tabs(
    adapter: PlaywrightAdapter,
) -> None:
    context = adapter._connection._context
    context.browser = None
    adapter._pages[adapter._active_tab_id or ""].title.side_effect = PlaywrightError("closed")
    status = await adapter.status()
    assert status["browser_version"] is None
    assert status["title"] is None

    context.emit("close")

    assert (await adapter.status())["launched"] is False
    with pytest.raises(BrowserMcpError, match="Браузер не запущен"):
        await adapter.list_tabs()


@pytest.mark.parametrize("new_tab", [False, True])
async def test_navigate_current_or_new_tab(adapter: PlaywrightAdapter, new_tab: bool) -> None:
    adapter._active_frame = object()
    context = adapter._connection._context

    result = await adapter.navigate(
        "https://example.com/next", wait_until="networkidle", new_tab=new_tab
    )

    page = adapter._pages[result["active_tab_id"]]
    page.goto.assert_awaited_once_with("https://example.com/next", wait_until="networkidle")
    assert result["url"] == "https://example.com/next"
    assert result["tab_count"] == (2 if new_tab else 1)
    assert len(context.pages) == (2 if new_tab else 1)
    assert result["page_kind"] == "empty"
    assert "page_summary" in result
    assert adapter._active_frame is None


@pytest.mark.parametrize("method", ["go_back", "go_forward", "reload"])
async def test_history_and_reload_validate_url_and_reset_frame(
    adapter: PlaywrightAdapter, method: str
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.url = "https://example.com/history"
    adapter._active_frame = object()

    result = await getattr(adapter, method)()

    getattr(page, method).assert_awaited_once_with(wait_until="domcontentloaded")
    assert result["url"] == "https://example.com/history"
    assert adapter._active_frame is None


async def test_snapshot_and_find_delegate_with_limits(
    adapter: PlaywrightAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot = AsyncMock(return_value={"nodes": [{"role": "button"}]})
    find = AsyncMock(return_value=[{"text": "Continue"}])
    monkeypatch.setattr(adapter_module, "snapshot", snapshot)
    monkeypatch.setattr(adapter_module, "find", find)
    page = adapter._pages[adapter._active_tab_id or ""]

    assert await adapter.snapshot(max_nodes=7, text_limit=11) == {"nodes": [{"role": "button"}]}
    assert await adapter.find(
        text="Continue", role="button", selector="#go", exact=True, limit=3
    ) == [{"text": "Continue"}]
    snapshot.assert_awaited_once_with(page, max_nodes=7, text_limit=11)
    find.assert_awaited_once_with(
        page, text="Continue", role="button", selector="#go", exact=True, limit=3
    )

    page.emit("close")
    snapshot.reset_mock()
    snapshot.return_value = {"nodes": []}
    assert await adapter.snapshot() == {"nodes": []}
    tabs = await adapter.list_tabs()
    assert len(tabs) == 1 and tabs[0]["url"] == "about:blank"
    snapshot.assert_awaited_once_with(adapter._pages[tabs[0]["id"]], max_nodes=100, text_limit=500)


@pytest.mark.parametrize(("max_chars", "truncated"), [(3, True), (20, False)])
async def test_extract_text_returns_metadata_and_truncates(
    adapter: PlaywrightAdapter, max_chars: int, truncated: bool
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.locator("body").inner_text.return_value = "abcdef"

    result = await adapter.extract_text(max_chars=max_chars)

    assert result == {
        "url": page.url,
        "title": "Example",
        "text": "abcdef"[:max_chars],
        "truncated": truncated,
        "total_chars": 6,
    }


@pytest.mark.parametrize("image_format", ["png", "jpeg"])
async def test_screenshot_saves_image_and_returns_model(
    adapter: PlaywrightAdapter, image_format: Literal["png", "jpeg"]
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]

    result = await adapter.screenshot(full_page=True, image_format=image_format)

    page.screenshot.assert_awaited_once_with(full_page=True, type=image_format)
    assert result.data == b"image-data"
    assert result.image_format == image_format
    assert result.path.parent == adapter.settings.effective_screenshot_dir
    assert result.path.suffix == f".{image_format}"
    assert result.path.read_bytes() == b"image-data"


async def test_screenshot_clips_selector_and_freezes_animations(
    adapter: PlaywrightAdapter,
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    rect = {"x": 10.0, "y": 20.0, "width": 30.0, "height": 40.0}
    page.evaluate.side_effect = [True, rect, True]

    result = await adapter.screenshot(
        full_page=False, image_format="png", selector="#wavy-canvas", freeze=True
    )

    assert page.evaluate.await_count == 3
    page.screenshot.assert_awaited_once_with(
        full_page=True,
        type="png",
        clip={"x": 10.0, "y": 20.0, "width": 30.0, "height": 40.0},
    )
    assert result.data == b"image-data"


async def test_screenshot_rejects_missing_selector_element(
    adapter: PlaywrightAdapter,
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.evaluate.return_value = None

    with pytest.raises(BrowserMcpError, match="не найден"):
        await adapter.screenshot(full_page=False, image_format="png", selector="#nope")

    page.screenshot.assert_not_awaited()


async def test_evaluate_is_guarded_and_returns_page_result(
    adapter: PlaywrightAdapter,
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    with pytest.raises(BrowserMcpError, match="ALLOW_EVALUATE=true"):
        await adapter.evaluate("1 + 1")
    page.evaluate.assert_not_awaited()

    adapter.settings.allow_evaluate = True
    page.evaluate.return_value = {"answer": 42}
    assert await adapter.evaluate("({answer: 42})") == {"answer": 42}
    page.evaluate.assert_awaited_once_with("({answer: 42})")


@pytest.mark.parametrize(
    ("action", "prompt", "accepted"),
    [("accept", "yes", True), ("accept", None, True), ("dismiss", "ignored", False)],
)
async def test_click_arms_dialog_handler(
    adapter: PlaywrightAdapter,
    action: Literal["accept", "dismiss"],
    prompt: str | None,
    accepted: bool,
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    dialog = SimpleNamespace(accept=AsyncMock(), dismiss=AsyncMock())

    result = await adapter.click(
        selector="#go",
        x=None,
        y=None,
        button="right",
        dialog_action=action,
        dialog_text=prompt,
    )
    await page.emit_dialog(dialog)

    page.locator("#go").click.assert_awaited_once_with(button="right")
    assert result["active_tab_id"] == adapter._active_tab_id
    if accepted:
        dialog.accept.assert_awaited_once_with(*([prompt] if prompt is not None else []))
        dialog.dismiss.assert_not_awaited()
    else:
        dialog.dismiss.assert_awaited_once_with()
        dialog.accept.assert_not_awaited()


@pytest.mark.parametrize(
    ("humanize", "selector", "x", "y"),
    [(True, "#go", None, None), (True, None, 4, 5), (False, None, 4, 5)],
)
async def test_click_humanized_and_coordinate_paths(
    adapter: PlaywrightAdapter,
    monkeypatch: pytest.MonkeyPatch,
    humanize: bool,
    selector: str | None,
    x: int | None,
    y: int | None,
) -> None:
    humanized_click = AsyncMock()
    monkeypatch.setattr(adapter_module, "async_click", humanized_click)
    adapter.settings.humanize = humanize
    page = adapter._pages[adapter._active_tab_id or ""]

    await adapter.click(selector=selector, x=x, y=y, button="middle")

    if humanize:
        humanized_click.assert_awaited_once_with(page, selector=selector, x=x, y=y, button="middle")
        page.mouse.click.assert_not_awaited()
    else:
        page.mouse.click.assert_awaited_once_with(x, y, button="middle")
        humanized_click.assert_not_awaited()


async def test_vision_fallback_uses_pointer_and_keyboard(adapter: PlaywrightAdapter) -> None:
    _use_vision(adapter)
    page = adapter._pages[adapter._active_tab_id or ""]
    page.missing.add("#old")

    await adapter.click(
        selector="#old",
        x=None,
        y=None,
        button="left",
        fallback_locator=LocatorSpec(vision="Buy"),
    )
    for clear in (False, True):
        result = await adapter.type_text(
            selector="#old",
            text="Ada",
            clear=clear,
            humanize=False,
            fallback_locator=LocatorSpec(vision="Name"),
        )

    page.mouse.click.assert_awaited_with(12.0, 34.0)
    assert page.mouse.click.await_count == 3
    page.keyboard.press.assert_awaited_once_with("Control+A")
    page.keyboard.insert_text.assert_awaited_with("Ada")
    assert page.keyboard.insert_text.await_count == 2
    assert adapter._vision.locate_text.await_count == 3
    assert result["active_tab_id"] == adapter._active_tab_id


@pytest.mark.parametrize(
    ("fallback", "clear", "humanize"),
    [(False, False, False), (False, True, False), (False, True, None), (True, False, True)],
)
async def test_type_text_dom_clear_humanization_and_fallback(
    adapter: PlaywrightAdapter,
    monkeypatch: pytest.MonkeyPatch,
    fallback: bool,
    clear: bool,
    humanize: bool | None,
) -> None:
    humanized_type = AsyncMock()
    monkeypatch.setattr(adapter_module, "async_type_text", humanized_type)
    adapter.settings.humanize = True
    page = adapter._pages[adapter._active_tab_id or ""]
    selector = "#old" if fallback else "#name"
    if fallback:
        page.missing.add(selector)
    locator = page.role if fallback else page.locator(selector)

    result = await adapter.type_text(
        selector=selector,
        text="Ada",
        clear=clear,
        humanize=humanize,
        fallback_locator=LocatorSpec(role="button", name="Continue") if fallback else None,
    )

    locator.scroll_into_view_if_needed.assert_awaited_once_with()
    if clear:
        locator.fill.assert_any_await("")
    if fallback:
        locator.press_sequentially.assert_awaited_once_with("Ada")
        locator.fill.assert_not_awaited()
    elif humanize is None:
        humanized_type.assert_awaited_once_with(
            page, selector, "Ada", error_rate=0.0, speed_wpm=55.0, paste_threshold=120
        )
    else:
        locator.fill.assert_awaited_with("Ada")
        humanized_type.assert_not_awaited()
    assert result["url"] == page.url


@pytest.mark.parametrize(
    ("method", "kwargs", "message"),
    [
        ("press", {"selector": "#name", "key": "Enter"}, None),
        (
            "press",
            {"selector": "#old", "key": "Tab", "fallback_locator": LocatorSpec(vision="Name")},
            "DOM-локатор",
        ),
        (
            "select_option",
            {
                "selector": "#old",
                "value": "ada",
                "label": None,
                "fallback_locator": LocatorSpec(vision="Choice"),
            },
            "DOM-локатор",
        ),
        ("select_option", {"selector": "#choice", "value": "ada", "label": None}, None),
        ("select_option", {"selector": "#choice", "value": None, "label": "Ada"}, None),
    ],
)
async def test_press_and_select_require_dom_locators(
    adapter: PlaywrightAdapter, method: str, kwargs: dict[str, Any], message: str | None
) -> None:
    _use_vision(adapter)
    page = adapter._pages[adapter._active_tab_id or ""]
    page.missing.add("#old")

    if message is not None:
        with pytest.raises(BrowserMcpError, match=message):
            await getattr(adapter, method)(**kwargs)
    else:
        await getattr(adapter, method)(**kwargs)
        if method == "press":
            page.locator("#name").press.assert_awaited_once_with("Enter")
        else:
            page.locator("#choice").select_option.assert_awaited_once_with(
                value=kwargs["value"], label=kwargs["label"]
            )


@pytest.mark.parametrize(
    ("position", "humanize", "x", "y", "message"),
    [
        ([10, 20], False, None, None, None),
        (["10", "20"], False, 50, None, None),
        ([10, 20], True, None, 60, None),
        (None, False, None, None, "позицию"),
        ([], False, None, None, "позицию"),
        ([1], False, None, None, "позицию"),
        ([1, 2, 3], False, None, None, "позицию"),
        ((1, 2), False, None, None, "позицию"),
    ],
)
async def test_scroll_preserves_coordinates_and_validates_position(
    adapter: PlaywrightAdapter,
    monkeypatch: pytest.MonkeyPatch,
    position: Any,
    humanize: bool,
    x: int | None,
    y: int | None,
    message: str | None,
) -> None:
    scroll = AsyncMock()
    monkeypatch.setattr(adapter_module, "async_scroll_to", scroll)
    adapter.settings.humanize = humanize
    page = adapter._pages[adapter._active_tab_id or ""]
    page.evaluate.return_value = position

    if message is not None:
        with pytest.raises(BrowserMcpError, match=message):
            await adapter.scroll(x=x, y=y)
        return
    result = await adapter.scroll(x=x, y=y)
    target = (10 if x is None else x, 20 if y is None else y)
    if humanize:
        scroll.assert_awaited_once_with(page, *target)
    else:
        page.evaluate.assert_any_await("([x, y]) => window.scrollTo(x, y)", list(target))
    assert result["active_tab_id"] == adapter._active_tab_id


@pytest.mark.parametrize(
    "mode",
    ["selector", "selector_fallback", "text", "text_primary", "text_fallback", "text_vision"],
)
async def test_wait_for_selector_text_and_fallback_paths(
    adapter: PlaywrightAdapter, mode: str
) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    is_selector = mode.startswith("selector")
    selector = ("#old" if mode == "selector_fallback" else "#ready") if is_selector else None
    fallback = None
    if mode in {"selector_fallback", "text_primary", "text_fallback"}:
        fallback = LocatorSpec(role="button", name="Ready")
    elif mode == "text_vision":
        fallback = LocatorSpec(vision="Ready")
        _use_vision(adapter)
    if mode == "selector_fallback":
        page.missing.add("#old")
    if mode in {"text_fallback", "text_vision"}:
        page.text.wait_for.side_effect = PlaywrightTimeoutError("not yet")

    result = await adapter.wait_for(
        selector=selector,
        text=None if is_selector else "Ready",
        timeout_ms=1001,
        fallback_locator=fallback,
    )

    if mode == "text_vision":
        adapter._vision.locate_text.assert_awaited_once()
        page.text.wait_for.assert_awaited_once_with(state="visible", timeout=500)
    else:
        target = page.role if mode in {"selector_fallback", "text_fallback"} else page.text
        if is_selector and mode == "selector":
            target = page.locator(selector)
        timeout = {"selector_fallback": 501, "text_fallback": 501, "text_primary": 500}.get(
            mode, 1001
        )
        target.wait_for.assert_awaited_once_with(state="visible", timeout=timeout)
        if mode == "selector_fallback":
            page.locator("#old").wait_for.assert_awaited_once_with(state="visible", timeout=500)
    assert result["active_tab_id"] == adapter._active_tab_id


@pytest.mark.parametrize("url", [None, "https://example.com/new"])
async def test_new_tab_lists_registers_and_selects_pages(
    adapter: PlaywrightAdapter, url: str | None
) -> None:
    first_id = adapter._active_tab_id

    status = await adapter.new_tab(url)

    tabs = await adapter.list_tabs()
    assert status["tab_count"] == 2
    assert len(tabs) == 2
    assert tabs[0]["id"] == first_id
    assert tabs[0]["active"] is False
    assert tabs[1]["active"] is True
    assert tabs[1]["url"] == (url or "about:blank")
    page = adapter._pages[tabs[1]["id"]]
    assert page.listeners["dialog"]
    assert page.goto.await_count == int(url is not None)
    adapter._active_frame = object()
    selected = await adapter.select_tab(first_id)
    assert selected["active_tab_id"] == first_id
    assert adapter._active_frame is None
    adapter._pages[first_id].bring_to_front.assert_awaited_once_with()
    with pytest.raises(BrowserMcpError, match="не найдена"):
        await adapter.select_tab("missing")


@pytest.mark.parametrize("target", ["active", "other", "last", "none", "missing"])
async def test_close_tab_updates_registration_and_handles_missing_pages(
    adapter: PlaywrightAdapter, target: str
) -> None:
    if target in {"active", "other"}:
        await adapter.new_tab()
    if target == "none":
        adapter._pages[adapter._active_tab_id or ""].emit("close")
        status = await adapter.close_tab()
        assert status["tab_count"] == 0
        assert status["url"] is None
        return
    if target == "missing":
        with pytest.raises(BrowserMcpError, match="не найдена"):
            await adapter.close_tab("missing")
        return
    tabs = await adapter.list_tabs()
    tab_id = tabs[-1]["id"] if target == "active" else tabs[0]["id"]
    page = adapter._pages[tab_id]

    status = await adapter.close_tab(tab_id if target == "other" else None)

    page.close.assert_awaited_once_with()
    remaining = await adapter.list_tabs()
    assert tab_id not in {tab["id"] for tab in remaining}
    assert status["tab_count"] == len(remaining) == 1
    if target == "other":
        assert status["active_tab_id"] == tabs[-1]["id"]
    else:
        assert status["active_tab_id"] != tab_id


async def test_profile_save_and_load_use_archive_and_password(
    adapter: PlaywrightAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    adapter.settings.profile_password = SecretStr("profile-secret")
    path = adapter.settings.state_dir / "profiles" / "work.chprofile"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"archive")
    profile = object()
    manager = Mock()
    manager.export_from_playwright = AsyncMock(return_value=profile)
    manager.save = Mock()
    manager.load = Mock(return_value=profile)
    manager.import_to_playwright = AsyncMock()
    monkeypatch.setattr(adapter_module, "ProfileManager", manager)

    assert await adapter.save_profile("work") == path
    result = await adapter.load_profile("work")

    manager.export_from_playwright.assert_awaited_once_with(adapter._connection._context)
    manager.save.assert_called_once_with(profile, path, password="profile-secret")
    manager.load.assert_called_once_with(path, password="profile-secret")
    manager.import_to_playwright.assert_awaited_once_with(adapter._connection._context, profile)
    assert result["launched"] is True
    assert result["active_tab_id"] is not None


@pytest.mark.parametrize("name", ["", "../escape", "with.dot", "x" * 65])
@pytest.mark.parametrize("method", ["save_profile", "load_profile"])
async def test_profile_name_is_validated(
    adapter: PlaywrightAdapter, name: str, method: str
) -> None:
    with pytest.raises(BrowserMcpError, match="Имя профиля"):
        await getattr(adapter, method)(name)


def _attach_adapter(
    settings: Settings, *pages: _FakePage
) -> tuple[PlaywrightAdapter, _FakeContext]:
    instance = PlaywrightAdapter(settings)
    browser = SimpleNamespace(version="123.0", close=AsyncMock())
    context = _FakeContext(browser=browser)
    connection = instance._connection
    connection._context = context
    connection._browser = browser
    connection._playwright = SimpleNamespace(stop=AsyncMock())
    connection._connection_mode = "attach"
    connection._profile_dir = settings.effective_profile_dir
    connection._owns_browser = False
    for page in pages:
        page.context = context
        context.pages.append(page)
        connection._register_connection_page(page)
    context.on("page", connection._register_connection_page)
    context.on("close", connection._handle_context_closed)
    return instance, context


async def test_attach_marks_existing_tabs_as_user_owned(settings: Settings) -> None:
    user_page = _FakePage(url="https://mail.example/")
    adapter, _ = _attach_adapter(settings, user_page)
    user_id = adapter._page_ids[id(user_page)]

    assert user_id in adapter._foreign_tabs
    assert (await adapter.list_tabs())[0]["owned"] is False

    with pytest.raises(BrowserMcpError, match="пользовател"):
        await adapter.close_tab(user_id)

    await adapter.select_tab(user_id)
    user_page.bring_to_front.assert_not_awaited()


async def test_attach_works_in_own_tab_not_in_user_tab(settings: Settings) -> None:
    user_page = _FakePage(url="https://mail.example/")
    adapter, context = _attach_adapter(settings, user_page)

    await adapter.navigate("https://example.com/")

    active = adapter._pages[adapter._active_tab_id or ""]
    assert active is not user_page
    assert adapter._active_tab_id in adapter._owned_tabs
    assert len(context.pages) == 2


async def test_attach_uses_visible_user_tab_when_it_is_the_only_tab(settings: Settings) -> None:
    user_page = _FakePage(url="https://neal.fun/not-a-robot/")
    adapter, context = _attach_adapter(settings, user_page)
    user_page.evaluate = AsyncMock(return_value="visible")

    page = await adapter._require_page()

    assert page is user_page
    assert adapter._active_tab_id in adapter._foreign_tabs
    assert len(context.pages) == 1


async def test_tab_limit_closes_oldest_owned_tab(settings: Settings) -> None:
    limited = settings.model_copy(update={"max_tabs": 2})
    adapter, _ = _attach_adapter(limited, _FakePage(url="https://mail.example/"))

    await adapter.new_tab()
    await adapter.new_tab()
    status = await adapter.new_tab()

    assert status["owned_tab_count"] == 2
    assert status["foreign_tab_count"] == 1
    assert len(status["closed_tabs"]) == 1


async def test_close_closes_only_owned_tabs_in_attach(settings: Settings) -> None:
    user_page = _FakePage(url="https://mail.example/")
    adapter, _ = _attach_adapter(settings, user_page)
    await adapter.new_tab()
    owned_page = adapter._pages[adapter._active_tab_id or ""]

    await adapter.close()

    owned_page.close.assert_awaited()
    user_page.close.assert_not_awaited()


class _FakeCursor:
    instances: ClassVar[list[_FakeCursor]] = []

    def __init__(self, page: object) -> None:
        self.page = page
        self.moves: list[tuple[int, int]] = []
        self.installed = False
        self.removed = False
        _FakeCursor.instances.append(self)

    async def install(self) -> _FakeCursor:
        self.installed = True
        return self

    async def move_to(self, x: int, y: int) -> None:
        self.moves.append((x, y))

    async def remove(self) -> None:
        self.removed = True


async def test_visual_cursor_follows_clicks_in_visible_browser(
    adapter: PlaywrightAdapter,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.headless = False
    _FakeCursor.instances = []
    monkeypatch.setattr(tabs_module, "VirtualCursor", _FakeCursor)

    await adapter.click(selector=None, x=120, y=80, button="left")

    assert _FakeCursor.instances[0].installed is True
    assert _FakeCursor.instances[0].moves == [(120, 80)]

    await adapter.close()

    assert _FakeCursor.instances[0].removed is True

    assert _FakeCursor.instances[0].removed is True


async def test_visual_cursor_skipped_for_headless_own_browser(
    adapter: PlaywrightAdapter,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings.headless = True
    _FakeCursor.instances = []
    monkeypatch.setattr(tabs_module, "VirtualCursor", _FakeCursor)

    await adapter.click(selector=None, x=10, y=10, button="left")

    assert _FakeCursor.instances == []


async def test_page_kind_reports_real_classification(adapter: PlaywrightAdapter) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]

    result = await adapter.page_kind()

    assert result["page_kind"] == "empty"
    assert result["title"] == "Example"
    assert result["markers"] == []
    assert "page_kind=empty" in result["summary"]
    assert any(call.args == (markup_probe_script(),) for call in page.evaluate.await_args_list)


async def test_wait_on_blocked_page_reports_blocked(adapter: PlaywrightAdapter) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.text.wait_for.side_effect = PlaywrightTimeoutError("not yet")
    adapter._page_state = AsyncMock(
        return_value=PageState(
            "blocked",
            url="https://www.avito.ru/",
            title="Доступ ограничен: проблема с IP",
            markers=("доступ ограничен", "проблема с IP"),
        )
    )

    with pytest.raises(BrowserBlockedError) as raised:
        await adapter.wait_for(selector=None, text="Купить", timeout_ms=1000)

    assert raised.value.code == "blocked"
    assert "page_kind=blocked" in str(raised.value)
    assert "проблема с IP" in str(raised.value)


async def test_wait_for_absent_element_reports_not_found(adapter: PlaywrightAdapter) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.text.wait_for.side_effect = PlaywrightTimeoutError("not yet")
    adapter._page_state = AsyncMock(return_value=PageState("ok"))
    adapter._target_present = AsyncMock(return_value=False)

    with pytest.raises(BrowserNotFoundError) as raised:
        await adapter.wait_for(selector=None, text="Купить", timeout_ms=1000)

    assert raised.value.code == "not_found"
    assert "не найден" in str(raised.value)


async def test_wait_for_hidden_element_reports_timeout(adapter: PlaywrightAdapter) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.text.wait_for.side_effect = PlaywrightTimeoutError("not yet")
    adapter._page_state = AsyncMock(return_value=PageState("ok"))
    adapter._target_present = AsyncMock(return_value=True)

    with pytest.raises(BrowserTimeoutError) as raised:
        await adapter.wait_for(selector=None, text="Купить", timeout_ms=1000)

    assert raised.value.code == "timeout"
    assert "не стал видимым" in str(raised.value)


async def test_cookies_get_returns_active_tab_cookies(adapter: PlaywrightAdapter) -> None:
    context = adapter._connection.require_context()
    context.cookies.return_value = [
        {
            "name": "current_path",
            "value": 'O:8:"stdClass":2:{s:4:"city";s:12:"cheboksary";}',
            "domain": ".example.com",
            "path": "/",
            "expires": 1900000000.0,
            "httpOnly": True,
            "secure": True,
            "sameSite": "Lax",
        }
    ]

    result = await adapter.cookies_get()

    context.cookies.assert_awaited_once_with(["https://example.com/"])
    assert result["count"] == 1
    cookie = result["cookies"][0]
    assert cookie["name"] == "current_path"
    assert cookie["domain"] == ".example.com"
    assert cookie["http_only"] is True
    assert cookie["same_site"] == "Lax"


async def test_cookies_get_uses_explicit_urls(adapter: PlaywrightAdapter) -> None:
    context = adapter._connection.require_context()

    await adapter.cookies_get(urls=["https://example.com/cheboksary"])

    context.cookies.assert_awaited_once_with(["https://example.com/cheboksary"])
    with pytest.raises(BrowserMcpError, match="allowlist"):
        await adapter.cookies_get(urls=["https://evil.test/"])


async def test_cookies_set_maps_common_fields_to_playwright(
    adapter: PlaywrightAdapter,
) -> None:
    context = adapter._connection.require_context()
    spec = CookieSpec(
        name="current_path",
        value="city",
        url="https://example.com/",
        http_only=True,
        same_site="Lax",
    )

    result = await adapter.cookies_set(cookies=[spec])

    assert result["set"] == 1
    context.add_cookies.assert_awaited_once_with(
        [
            {
                "name": "current_path",
                "value": "city",
                "path": "/",
                "url": "https://example.com/",
                "httpOnly": True,
                "secure": False,
                "sameSite": "Lax",
            }
        ]
    )
    assert "Перезагрузите" in result["hint"]


async def test_cookies_set_by_domain_and_policy_guard(adapter: PlaywrightAdapter) -> None:
    context = adapter._connection.require_context()

    result = await adapter.cookies_set(
        cookies=[CookieSpec(name="a", value="b", domain=".example.com", expires=7)]
    )

    assert result["set"] == 1
    assert context.add_cookies.await_args.args[0][0] == {
        "name": "a",
        "value": "b",
        "path": "/",
        "domain": ".example.com",
        "expires": 7.0,
        "httpOnly": False,
        "secure": False,
    }
    with pytest.raises(BrowserMcpError, match="allowlist"):
        await adapter.cookies_set(
            cookies=[CookieSpec(name="a", value="b", url="https://evil.test/")]
        )
    with pytest.raises(BrowserMcpError, match="хотя бы одну"):
        await adapter.cookies_set(cookies=[])


async def test_storage_get_and_set_use_js_and_validate(adapter: PlaywrightAdapter) -> None:
    page = adapter._pages[adapter._active_tab_id or ""]
    page.evaluate = AsyncMock(return_value={"city_path": "O:8:city"})

    read = await adapter.storage_get(kind="local", key="city_path")

    assert read == {"kind": "local", "count": 1, "values": {"city_path": "O:8:city"}}
    script, payload = page.evaluate.await_args.args
    assert "localStorage" in script
    assert payload == {"kind": "local", "key": "city_path"}

    page.evaluate = AsyncMock(return_value=2)
    written = await adapter.storage_set(values={"city": "Чебоксары"}, kind="session")

    assert written == {"kind": "session", "set": 2}
    script, payload = page.evaluate.await_args.args
    assert "sessionStorage" in script
    assert payload == {"kind": "session", "values": {"city": "Чебоксары"}}

    with pytest.raises(BrowserMcpError, match="хотя бы одну пару"):
        await adapter.storage_set(values={})
    with pytest.raises(BrowserMcpError, match="Ключ хранилища"):
        await adapter.storage_set(values={"  ": "value"})
    with pytest.raises(BrowserMcpError, match="Ключ хранилища"):
        await adapter.storage_get(key="   ")
