from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import SecretStr

from browser_stealth_mcp.browser.base import BrowserAdapterBase
from browser_stealth_mcp.browser.drivers import nodriver as nodriver_module
from browser_stealth_mcp.browser.drivers import nodriver_cookies as cookies_module
from browser_stealth_mcp.browser.drivers.nodriver import (
    NodriverAdapter,
    NodriverDriver,
    _NodriverContext,
    _NodriverLocator,
)
from browser_stealth_mcp.browser.factory import (
    CAPABILITIES,
    create_adapter,
    describe_capabilities,
    supports,
)
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


class _FakeElement:
    def __init__(self) -> None:
        self.scroll_into_view = AsyncMock()
        self.mouse_click = AsyncMock()
        self.clear_input = AsyncMock()
        self.send_keys = AsyncMock()
        self.mouse_move = AsyncMock()
        self.send_file = AsyncMock()
        self.mouse_drag = AsyncMock()


class _FakeTab:
    def __init__(self) -> None:
        self.elements: list[_FakeElement] = []
        self.responses: dict[str, Any] = {}
        self.handlers: dict[type, Any] = {}
        self.sent: list[Any] = []
        self.mouse_move = AsyncMock()
        self.mouse_click = AsyncMock()
        self.bring_to_front = AsyncMock()
        self.close = AsyncMock()
        self.get = AsyncMock()
        self.back = AsyncMock()
        self.forward = AsyncMock()
        self.reload = AsyncMock()
        self.target = SimpleNamespace(url="https://example.com/")

    async def evaluate(self, script: str) -> Any:
        for marker, value in self.responses.items():
            if marker in script:
                return value
        return None

    async def query_selector_all(self, selector: str) -> list[_FakeElement]:
        return list(self.elements)

    async def xpath(self, expression: str) -> list[_FakeElement]:
        return list(self.elements)

    def add_handler(self, event_type: type, callback: Any) -> None:
        self.handlers[event_type] = callback

    async def send(self, cdp_obj: Any, **kwargs: Any) -> None:
        self.sent.append(cdp_obj)

    async def get_content(self) -> str:
        return "<html></html>"


class _FakeBrowser:
    def __init__(self) -> None:
        self.tabs: list[_FakeTab] = []
        self.stop = AsyncMock()

    async def get(self, url: str, *, new_tab: bool = False) -> _FakeTab:
        tab = _FakeTab()
        self.tabs.append(tab)
        return tab


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        profile_dir=tmp_path / "profile",
        action_timeout_ms=500,
    )


def _driver(settings: Settings) -> NodriverDriver:
    return NodriverDriver(
        settings,
        URLPolicy(allowed_domains=("example.com",), block_private_networks=True),
        on_page=Mock(),
    )


def _context(tab: _FakeTab, *, timeout_ms: int = 500) -> _NodriverContext:
    return _NodriverContext(tab, timeout_ms=timeout_ms)  # type: ignore[arg-type]


class _UnhashableTab:
    """Вкладка nodriver: определяет __eq__ без __hash__, как настоящий Tab."""

    __hash__ = None  # type: ignore[assignment]

    def __init__(self) -> None:
        self.handlers: list[tuple[object, object]] = []

    def __eq__(self, other: object) -> bool:
        return self is other

    def add_handler(self, event: object, handler: object) -> None:
        self.handlers.append((event, handler))


def test_register_page_supports_unhashable_tabs(settings: Settings) -> None:
    adapter = create_adapter(settings.model_copy(update={"browser_backend": "nodriver"}))
    tab = _UnhashableTab()

    adapter._register_page(tab, owned=True)  # type: ignore[arg-type]
    first_id = adapter._page_ids[id(tab)]
    adapter._register_page(tab, owned=True)  # type: ignore[arg-type]

    assert adapter._page_ids[id(tab)] == first_id
    assert adapter._pages[first_id] is tab
    assert tab.handlers


@pytest.mark.asyncio
async def test_close_supports_sync_stop(settings: Settings) -> None:
    driver = _driver(settings)
    browser = _FakeBrowser()
    calls: list[int] = []
    browser.stop = Mock(side_effect=lambda: calls.append(1))  # type: ignore[method-assign]
    driver._browser = browser

    await driver.close()

    assert calls == [1]
    assert driver.state().launched is False


@pytest.mark.asyncio
async def test_close_prefers_async_aclose(settings: Settings) -> None:
    driver = _driver(settings)
    browser = _FakeBrowser()
    browser.aclose = AsyncMock()  # type: ignore[attr-defined]
    browser.stop = Mock()  # type: ignore[method-assign]
    driver._browser = browser

    await driver.close()

    browser.aclose.assert_awaited_once()
    browser.stop.assert_not_called()


def test_context_builds_css_and_xpath_locators() -> None:
    tab = _FakeTab()
    context = _context(tab)
    locator = context.locator("#submit")
    assert isinstance(locator, _NodriverLocator)
    assert locator._selector == "#submit"

    by_role = context.get_by_role("button", name="Save", exact=True)
    assert isinstance(by_role, _NodriverLocator)
    assert "@role='button'" in str(by_role._xpath)
    assert "normalize-space(.)='Save'" in str(by_role._xpath)

    by_text = context.get_by_text("  Hello  world ", exact=False)
    assert "contains(normalize-space(.),'Hello world')" in str(by_text._xpath)

    by_label = context.get_by_label("Email", exact=True)
    assert isinstance(by_label, _NodriverLocator)
    assert str(by_label._xpath).count("//input") == 1


@pytest.mark.asyncio
async def test_locator_actions_use_elements_and_js() -> None:
    tab = _FakeTab()
    element = _FakeElement()
    tab.elements = [element]
    tab.responses = {
        "innerText": "Текст",
        "el.value": "значение",
        "getAttribute": "attr",
        "getBoundingClientRect": {"x": 1, "y": 2, "width": 3, "height": 4},
        "getComputedStyle": True,
        "find(": True,
    }
    locator = _NodriverLocator(tab, selector="button", timeout_ms=200)  # type: ignore[arg-type]

    await locator.click(button="right")
    element.scroll_into_view.assert_awaited_once_with()
    element.mouse_click.assert_awaited_once_with(button="right")

    await locator.fill("abc")
    element.clear_input.assert_awaited_once_with()
    element.send_keys.assert_awaited_with("abc")

    await locator.hover()
    element.mouse_move.assert_awaited_once_with()

    await locator.set_input_files(["/tmp/a.txt"])
    element.send_file.assert_awaited_once_with("/tmp/a.txt")

    assert await locator.inner_text() == "Текст"
    assert await locator.input_value() == "значение"
    assert await locator.get_attribute("href") == "attr"
    assert await locator.bounding_box() == {
        "x": 1.0,
        "y": 2.0,
        "width": 3.0,
        "height": 4.0,
    }
    assert await locator.is_visible() is True
    assert await locator.count() == 1


@pytest.mark.asyncio
async def test_locator_wait_and_missing_element() -> None:
    tab = _FakeTab()
    locator = _NodriverLocator(tab, selector="#gone", timeout_ms=50)  # type: ignore[arg-type]
    assert await locator.count() == 0
    with pytest.raises(BrowserMcpError, match="не найден"):
        await locator.click()
    with pytest.raises(BrowserMcpError, match="не дождался"):
        await locator.wait_for(state="visible", timeout=50)


@pytest.mark.asyncio
async def test_locator_hidden_state_and_nested_guard() -> None:
    tab = _FakeTab()
    locator = _NodriverLocator(tab, selector="#gone", timeout_ms=50)  # type: ignore[arg-type]
    await locator.wait_for(state="hidden", timeout=50)
    xpath_locator = _NodriverLocator(tab, xpath="//div", timeout_ms=50)  # type: ignore[arg-type]
    with pytest.raises(BrowserMcpError, match="Вложенный локатор"):
        xpath_locator.locator("span")

    with pytest.raises(BrowserMcpError, match="value или label"):
        await locator.select_option(value=None, label=None)
    assert locator.first is not None
    assert locator.nth(2) is not None


@pytest.mark.asyncio
async def test_driver_lifecycle_and_navigation(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = _FakeBrowser()
    launch_kwargs: dict[str, Any] = {}

    async def fake_launch(*args: Any, **kwargs: Any) -> _FakeBrowser:
        launch_kwargs.update(kwargs)
        return browser

    monkeypatch.setattr(nodriver_module, "launch_nodriver", fake_launch)
    driver = _driver(settings)

    with pytest.raises(BrowserMcpError, match="не запущен"):
        driver.ensure_ready()
    assert driver.state().launched is False

    await driver.launch()
    assert launch_kwargs["auto_accept_dialogs"] is False
    assert driver.state().launched is True
    assert driver.state().connection_mode == "launch"

    tab = await driver.new_page()
    await driver.goto(tab, "https://example.com/")
    await driver.go_back(tab)
    await driver.go_forward(tab)
    await driver.reload(tab)
    await driver.bring_to_front(tab)
    assert driver.url(tab) == "https://example.com/"
    tab.responses = {"document.title": "Заголовок"}
    assert await driver.title(tab) == "Заголовок"
    assert await driver.content(tab) == "<html></html>"

    await driver.close()
    assert driver.state().launched is False


@pytest.mark.asyncio
async def test_launch_passes_fingerprint_chromium_build(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: dict[str, Any] = {}
    executable = tmp_path / "chrome.exe"
    executable.write_text("", encoding="utf-8")

    async def fake_launch(*args: Any, **kwargs: Any) -> _FakeBrowser:
        captured.update(kwargs)
        return _FakeBrowser()

    monkeypatch.setattr(nodriver_module, "launch_nodriver", fake_launch)
    monkeypatch.setattr(nodriver_module, "fingerprint_chromium_executable", lambda _: executable)
    driver = _driver(
        settings.model_copy(update={"fingerprint_chromium": True, "timezone_id": "Europe/Berlin"})
    )

    await driver.launch()

    assert captured["browser_executable_path"] == executable
    assert "--fingerprint=1337" in captured["browser_args"]
    assert "--timezone=Europe/Berlin" in captured["browser_args"]


@pytest.mark.asyncio
async def test_launch_builds_antidetect_config_only_with_geo_align(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    async def fake_launch(*args: Any, **kwargs: Any) -> _FakeBrowser:
        captured["config"] = args[0]
        return _FakeBrowser()

    monkeypatch.setattr(nodriver_module, "launch_nodriver", fake_launch)
    proxy = SecretStr("http://proxy.local:8080")
    aligned = settings.model_copy(
        update={"proxy_server": proxy, "proxy_geo_align": True, "locale": "de-DE"}
    )

    await _driver(aligned).launch()
    config = captured["config"]
    assert config is not None
    assert config.locale == "de-DE"

    await _driver(settings.model_copy(update={"proxy_server": proxy})).launch()
    assert captured["config"] is None


@pytest.mark.asyncio
async def test_driver_rejects_attach_and_frames(settings: Settings) -> None:
    driver = _driver(settings)
    with pytest.raises(BrowserMcpError, match="только собственный запуск"):
        await driver.launch(cdp_endpoint="http://127.0.0.1:9222")

    tab = _FakeTab()
    with pytest.raises(BrowserMcpError, match="фреймы"):
        driver.validate_frame(tab, object())  # type: ignore[arg-type]
    with pytest.raises(BrowserMcpError, match="фреймы"):
        driver.locator_context(tab, frame=object())  # type: ignore[arg-type]
    with pytest.raises(BrowserMcpError, match="фреймы"):
        await driver.select_frame(tab, selector=None, name="main", url=None)
    with pytest.raises(BrowserMcpError, match="Скачивание"):
        await driver.expect_download(tab, AsyncMock(), 1000)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_driver_screenshot_and_dialogs(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_capture(tab: Any, **kwargs: Any) -> str:
        return "aGVsbG8="

    monkeypatch.setattr(nodriver_module, "capture_screenshot", fake_capture)
    driver = _driver(settings)
    tab = _FakeTab()
    assert await driver.screenshot(tab, full_page=False, image_format="png") == b"hello"  # type: ignore[arg-type]
    source, region = await driver.vision_target(tab, None)  # type: ignore[arg-type]
    assert region is None
    assert await source.screenshot() == b"hello"

    choice = SimpleNamespace(action="accept", prompt_text="ok")
    driver.attach_dialogs(tab, choice)  # type: ignore[arg-type]
    assert tab.handlers
    await driver._handle_dialog(tab, object())  # type: ignore[arg-type]
    assert tab.sent


@pytest.mark.asyncio
async def test_driver_screenshot_clip_uses_cdp_snapshot(settings: Settings) -> None:
    driver = _driver(settings)
    tab = _FakeTab()
    tab.send = AsyncMock(return_value="aGVsbG8=")  # type: ignore[method-assign]

    data = await driver.screenshot(
        tab,
        full_page=True,
        image_format="png",
        clip=(1.0, 2.0, 30.0, 40.0),  # type: ignore[arg-type]
    )

    assert data == b"hello"
    payload = next(tab.send.await_args.args[0])["params"]
    assert payload["clip"]["x"] == 1.0
    assert payload["clip"]["width"] == 30.0
    assert payload["captureBeyondViewport"] is True

    tab.send = AsyncMock(return_value=None)  # type: ignore[method-assign]
    with pytest.raises(BrowserMcpError, match="Не удалось снять экран"):
        await driver.screenshot(
            tab,
            full_page=True,
            image_format="png",
            clip=(0.0, 0.0, 1.0, 1.0),  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_driver_evaluate_and_mouse(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    driver = _driver(settings)
    tab = _FakeTab()
    tab.responses = {"document.title": "ok"}
    assert await driver.evaluate(tab, "document.title") == "ok"  # type: ignore[arg-type]

    sent: list[str] = []

    async def fake_evaluate(script: str) -> str:
        sent.append(script)
        return "value"

    tab.evaluate = fake_evaluate  # type: ignore[assignment]
    assert await driver.evaluate(tab, "(x) => x", 5) == "value"  # type: ignore[arg-type]
    assert "(x) => x)(5)" in sent[-1]

    await driver.mouse_move(tab, 10, 20, steps=3)  # type: ignore[arg-type]
    tab.mouse_move.assert_awaited_once_with(10, 20, steps=3)
    await driver.mouse_down(tab)  # type: ignore[arg-type]
    await driver.mouse_up(tab)  # type: ignore[arg-type]
    await driver.mouse_click(tab, 5, 6)  # type: ignore[arg-type]
    tab.mouse_click.assert_awaited_once_with(5, 6, button="left")
    await driver.keyboard_press(tab, "Enter")  # type: ignore[arg-type]
    await driver.keyboard_insert_text(tab, "text")  # type: ignore[arg-type]
    assert tab.sent


def test_factory_selects_backend_and_reports_capabilities(settings: Settings) -> None:
    playwright_adapter = create_adapter(settings)
    assert isinstance(playwright_adapter, PlaywrightAdapter)
    assert isinstance(playwright_adapter, BrowserAdapterBase)
    assert supports("playwright", "frames") is True
    assert supports("nodriver", "frames") is False
    assert supports("unknown", "frames") is False
    assert describe_capabilities("nodriver")["downloads"] is False
    assert CAPABILITIES["nodriver"] >= {"navigation", "pages"}


def test_nodriver_adapter_builds_driver(settings: Settings) -> None:
    adapter = NodriverAdapter(settings)
    assert isinstance(adapter._driver, NodriverDriver)


def test_cookie_matches_url_by_domain_and_path() -> None:
    cookie = {"domain": ".avito.ru", "path": "/cheboksary"}

    assert cookies_module._cookie_matches_url(cookie, "https://www.avito.ru/cheboksary/telefony")
    assert not cookies_module._cookie_matches_url(cookie, "https://www.avito.ru/moskva")
    assert not cookies_module._cookie_matches_url(cookie, "https://example.com/")
    assert not cookies_module._cookie_matches_url({"domain": ""}, "https://avito.ru/")


@pytest.mark.asyncio
async def test_cookies_get_and_set_through_cdp(settings: Settings) -> None:
    driver = _driver(settings)
    keep = SimpleNamespace(
        name="current_path",
        value="city=cheboksary",
        domain=".example.com",
        path="/",
        expires=1.0,
        http_only=True,
        secure=True,
        same_site=SimpleNamespace(value="Lax"),
    )
    drop = SimpleNamespace(
        name="other",
        value="x",
        domain=".other.test",
        path="/",
        expires=None,
        http_only=False,
        secure=False,
        same_site=None,
    )
    set_all = AsyncMock()
    driver._browser = SimpleNamespace(
        cookies=SimpleNamespace(get_all=AsyncMock(return_value=[keep, drop]), set_all=set_all)
    )

    cookies = await driver.cookies(None, urls=["https://www.example.com/cheboksary"])  # type: ignore[arg-type]

    assert [item["name"] for item in cookies] == ["current_path"]
    assert cookies[0]["http_only"] is True
    assert cookies[0]["same_site"] == "Lax"

    written = await driver.set_cookies(  # type: ignore[arg-type]
        None,
        [
            {
                "name": "current_path",
                "value": "city",
                "domain": ".example.com",
                "path": "/",
                "http_only": False,
                "secure": False,
                "same_site": "Lax",
            }
        ],
    )

    assert written == 1
    param = set_all.await_args.args[0][0]
    assert param.name == "current_path"
    assert param.domain == ".example.com"
    assert getattr(param.same_site, "value", param.same_site) == "Lax"
