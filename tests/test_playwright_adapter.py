"""Тесты Playwright-адаптера: запуск, навигация, снимки и действия."""

import asyncio
from types import SimpleNamespace
from typing import Any, Literal
from unittest.mock import AsyncMock

import pytest
from browser_stealth import ProxyConfig
from playwright.async_api import Error as PlaywrightError
from playwright_support import (  # noqa: F401
    _adapter_fixture,
    _settings_fixture,
    _use_vision,
)

from browser_stealth_mcp.browser import playwright_adapter as adapter_module
from browser_stealth_mcp.browser import playwright_input as input_module
from browser_stealth_mcp.browser.connection import CDPEndpoint
from browser_stealth_mcp.browser.idle_watchdog import IdleWatchdog
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec
from browser_stealth_mcp.core.errors import (
    BrowserMcpError,
)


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
    monkeypatch.setattr(input_module, "async_click", humanized_click)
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
    monkeypatch.setattr(input_module, "async_type_text", humanized_type)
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
    monkeypatch.setattr(input_module, "async_scroll_to", scroll)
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


class _IdleCloser:
    """Заглушка закрытия браузера, считающая вызовы."""

    def __init__(self, results: list[bool] | None = None) -> None:
        self.calls = 0
        self._results = results or []

    async def __call__(self) -> bool:
        self.calls += 1
        return self._results.pop(0) if self._results else True


async def test_idle_watchdog_closes_after_timeout() -> None:
    closer = _IdleCloser()
    watchdog = IdleWatchdog(timeout=0.1, on_idle=closer)

    watchdog.start()
    assert watchdog.running
    await asyncio.sleep(0.4)

    assert closer.calls == 1
    assert not watchdog.running


async def test_idle_watchdog_touch_postpones_close() -> None:
    closer = _IdleCloser()
    watchdog = IdleWatchdog(timeout=0.3, on_idle=closer)
    watchdog.start()

    for _ in range(3):
        await asyncio.sleep(0.1)
        watchdog.touch()
    assert closer.calls == 0

    await asyncio.sleep(0.6)
    assert closer.calls == 1


async def test_idle_watchdog_retries_while_browser_is_busy() -> None:
    closer = _IdleCloser(results=[False, True])
    watchdog = IdleWatchdog(timeout=0.05, on_idle=closer)

    watchdog.start()
    await asyncio.sleep(0.4)

    assert closer.calls == 2
    assert not watchdog.running


async def test_idle_watchdog_disabled_and_stoppable() -> None:
    closer = _IdleCloser()
    disabled = IdleWatchdog(timeout=0.0, on_idle=closer)
    disabled.start()
    await asyncio.sleep(0.05)
    assert not disabled.running

    watchdog = IdleWatchdog(timeout=1.0, on_idle=closer)
    watchdog.start()
    await watchdog.stop()
    await asyncio.sleep(0.05)

    assert not watchdog.running
    assert closer.calls == 0


async def test_adapter_closes_browser_after_idle(adapter: PlaywrightAdapter) -> None:
    adapter._idle.timeout = 0.1

    await adapter.launch()
    assert adapter._idle.running
    await asyncio.sleep(0.4)

    assert not adapter._idle.running
    assert (await adapter.status())["launched"] is False


async def test_adapter_activity_resets_idle_timer(adapter: PlaywrightAdapter) -> None:
    adapter._idle.timeout = 0.3

    await adapter.launch()
    for _ in range(3):
        await asyncio.sleep(0.1)
        await adapter.status()

    assert adapter._idle.running
    await asyncio.sleep(0.6)
    assert not adapter._idle.running


async def test_close_stops_idle_watchdog(adapter: PlaywrightAdapter) -> None:
    adapter._idle.timeout = 1.0

    await adapter.launch()
    await adapter.close()

    assert not adapter._idle.running
