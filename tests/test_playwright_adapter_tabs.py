"""Тесты Playwright-адаптера: вкладки, attach, курсор, cookies и storage."""

from __future__ import annotations

from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError
from playwright_support import (  # noqa: F401
    _adapter_fixture,
    _FakeContext,
    _FakePage,
    _settings_fixture,
    _use_vision,
)
from pydantic import SecretStr

from browser_stealth_mcp.browser import playwright_adapter as adapter_module
from browser_stealth_mcp.browser import playwright_tabs as tabs_module
from browser_stealth_mcp.browser.page_kind import PageState, markup_probe_script
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import CookieSpec, LocatorSpec
from browser_stealth_mcp.core.errors import (
    BrowserBlockedError,
    BrowserMcpError,
    BrowserNotFoundError,
    BrowserTimeoutError,
)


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
