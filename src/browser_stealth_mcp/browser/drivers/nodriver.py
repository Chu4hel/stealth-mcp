"""nodriver-бэкенд: драйвер поверх CDP без Playwright.

Драйвер повторяет контракт `BrowserDriver`, но работает с вкладками nodriver.
Запуск, снимки экрана и каскадный поиск берутся из `browser-stealth`, который
поддерживает nodriver нативно. Операции, которых нет в CDP-модели этого
драйвера (вложенные фреймы, скачивание по клику), завершаются понятной
ошибкой `BrowserMcpError` вместо тихой подмены поведения.
"""

from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, cast

from browser_stealth import (
    BrowserProfile,
    ProfileManager,
    async_click,
    async_scroll_to,
    async_type_text,
    launch_nodriver,
)
from browser_stealth.inspect import find, snapshot
from browser_stealth.inspect import screenshot as capture_screenshot
from chutils import setup_logger
from nodriver import cdp
from nodriver.core.tab import Tab

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.base import BrowserAdapterBase
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.driver import (
    Button,
    DriverState,
    FrameHandle,
    FrameInfo,
    LocatorContext,
    LocatorHandle,
    TabHandle,
)
from browser_stealth_mcp.browser.proxy_config import ProxyConfig, parse_proxy_server
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError

logger = setup_logger(__name__)

_FRAME_UNSUPPORTED = "Вложенные фреймы не поддерживаются бэкендом nodriver."
_DOWNLOAD_UNSUPPORTED = (
    "Скачивание файлов по действию в браузере не поддерживается бэкендом nodriver."
)


def _xpath_literal(value: str) -> str:
    """Кодирует строку в XPath-литерал с учётом кавычек."""
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    parts = ', "\'", '.join(f"'{part}'" for part in value.split("'"))
    return f"concat({parts})"


def _js_collection(selector: str | None, xpath: str | None) -> str:
    """Строит JS-выражение, возвращающее массив найденных элементов."""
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


class _ScreenshotSource:
    """Источник снимка вкладки nodriver для локального OCR."""

    def __init__(self, tab: Tab) -> None:
        self._tab = tab

    async def screenshot(self, **kwargs: Any) -> bytes:
        data = await capture_screenshot(self._tab, as_base64=True)
        return base64.b64decode(data)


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
        return self.nth(0)

    def nth(self, index: int) -> _NodriverLocator:
        return _NodriverLocator(
            self._tab,
            selector=self._selector,
            xpath=self._xpath,
            index=index,
            timeout_ms=self._timeout_ms,
        )

    def locator(self, selector: str) -> _NodriverLocator:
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
        return len(await self._elements())

    async def is_visible(self) -> bool:
        visible = await self._run(
            "const style=getComputedStyle(el);"
            "return !el.hidden && style.visibility!=='hidden'"
            " && style.display!=='none' && el.getClientRects().length>0;"
        )
        return bool(visible)

    async def wait_for(self, *, state: str, timeout: int) -> None:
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
        box = await self._run(
            "const r=el.getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height};"
        )
        if not isinstance(box, dict):
            return None
        return {key: float(value) for key, value in box.items()}

    async def click(self, *, button: Button = "left", timeout: int | None = None) -> None:
        element = await self._element(timeout)
        await element.scroll_into_view()
        await element.mouse_click(button=button)

    async def fill(self, value: str) -> None:
        element = await self._element()
        await element.clear_input()
        await element.send_keys(value)

    async def press(self, key: str) -> None:
        await self._element()
        await _dispatch_key(self._tab, key)

    async def press_sequentially(self, text: str) -> None:
        element = await self._element()
        await element.send_keys(text)

    async def select_option(self, *, value: str | None, label: str | None) -> None:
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
        element = await self._element()
        await element.scroll_into_view()

    async def set_input_files(self, files: str | list[str], *, timeout: int | None = None) -> None:
        element = await self._element(timeout)
        paths = [files] if isinstance(files, str) else files
        await element.send_file(*paths)

    async def hover(self, *, timeout: int | None = None) -> None:
        element = await self._element(timeout)
        await element.scroll_into_view()
        await element.mouse_move()

    async def drag_to(self, target: LocatorHandle, *, timeout: int | None = None) -> None:
        source = await self._element(timeout)
        destination = await cast(_NodriverLocator, target)._element(timeout)
        await source.mouse_drag(destination)

    async def inner_text(self, *, timeout: int | None = None) -> str:
        text = await self._run("return (el.innerText || el.textContent || '').trim();")
        return "" if text is None else str(text)

    async def input_value(self, *, timeout: int | None = None) -> str:
        value = await self._run("return 'value' in el ? el.value : '';")
        return "" if value is None else str(value)

    async def get_attribute(self, name: str, *, timeout: int | None = None) -> str | None:
        value = await self._run(f"return el.getAttribute({json.dumps(name)});")
        return None if value is None else str(value)

    async def evaluate_all(self, expression: str) -> Any:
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
        return _NodriverLocator(self._tab, selector=selector, timeout_ms=self._timeout_ms)

    def _wrap(self, xpath: str) -> LocatorHandle:
        return _NodriverLocator(self._tab, xpath=xpath, timeout_ms=self._timeout_ms)

    def get_by_role(
        self, role: str, *, name: str | None = None, exact: bool | None = None
    ) -> LocatorHandle:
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
        normalized = _xpath_literal(" ".join(text.split()))
        if exact:
            match = f"normalize-space(.)={normalized}"
        else:
            match = f"contains(normalize-space(.),{normalized})"
        return self._wrap(f"//*[{match}][not(.//*[{match}])]")

    def get_by_label(self, name: str, *, exact: bool | None = None) -> LocatorHandle:
        normalized = _xpath_literal(" ".join(name.split()))
        if exact:
            match = f"//label[normalize-space(.)={normalized}]"
        else:
            match = f"//label[contains(normalize-space(.),{normalized})]"
        fields = ("input", "textarea", "select")
        branches = [f"{match}//{tag}" for tag in fields]
        branches.extend(f"{match}/following::{tag}[1]" for tag in fields)
        return self._wrap(" | ".join(branches))


async def _dispatch_key(tab: Tab, key: str) -> None:
    """Отправляет нажатие и отпускание клавиши через CDP."""
    await tab.send(cdp.input_.dispatch_key_event(type_="keyDown", key=key))
    await tab.send(cdp.input_.dispatch_key_event(type_="keyUp", key=key))


class NodriverDriver:
    """Драйвер вкладок nodriver под протокол `BrowserDriver`."""

    def __init__(
        self,
        settings: Settings,
        policy: URLPolicy | None = None,
        *,
        on_page: Callable[[TabHandle], None] | None = None,
        has_pages: Callable[[], bool] | None = None,
        on_context_closed: Callable[[], None] | None = None,
    ) -> None:
        self._settings = settings
        self._policy = policy
        self._on_page = on_page
        self._on_context_closed = on_context_closed
        self._has_pages = has_pages
        self._browser: Any = None
        self._tab: Tab | None = None
        self._connection_mode: ConnectionMode | None = None
        self._close_callbacks: dict[int, list[Callable[[TabHandle], None]]] = {}
        self._dialog_choices: dict[int, Any] = {}
        self._dialog_pages: set[int] = set()
        self._mouse_positions: dict[int, tuple[float, float]] = {}
        self._profile_dir = settings.effective_profile_dir

    async def launch(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        endpoint = cdp_endpoint or self._settings.cdp_endpoint
        mode = connection_mode or self._settings.connection_mode
        if endpoint is not None or mode in {"attach", "auto"}:
            raise BrowserMcpError(
                "Бэкенд nodriver поддерживает только собственный запуск браузера: "
                "подключение к уже запущенному Chromium по CDP не реализовано."
            )
        proxy: ProxyConfig | None = parse_proxy_server(
            self._settings.proxy_server.get_secret_value()
            if self._settings.proxy_server is not None
            else None
        )
        self._browser = await launch_nodriver(
            None,
            user_data_dir=self._profile_dir,
            browser_executable_path=self._settings.browser_executable,
            proxy=proxy,
            headless=self._settings.headless,
        )
        self._connection_mode = "launch"
        tab = await self._browser.get("about:blank")
        self._tab = tab
        if self._on_page is not None:
            self._on_page(tab)

    async def close(self) -> None:
        if self._browser is not None:
            await self._browser.stop()
        self._browser = None
        self._tab = None
        self._connection_mode = None
        self._close_callbacks.clear()
        self._dialog_choices.clear()
        self._dialog_pages.clear()
        self._mouse_positions.clear()
        if self._on_context_closed is not None:
            self._on_context_closed()

    def state(self) -> DriverState:
        proxy: ProxyConfig | None = parse_proxy_server(
            self._settings.proxy_server.get_secret_value()
            if self._settings.proxy_server is not None
            else None
        )
        return DriverState(
            launched=self._browser is not None,
            connection_mode=self._connection_mode,
            owns_browser=True,
            profile_dir=self._profile_dir,
            proxy=proxy,
            cdp_endpoint=None,
            browser_version=None,
        )

    def ensure_ready(self) -> None:
        if self._browser is None:
            raise BrowserMcpError("Браузер nodriver не запущен.")

    async def new_page(self) -> TabHandle:
        self.ensure_ready()
        tab: Tab = await self._browser.get("about:blank", new_tab=True)
        self._tab = tab
        return cast(TabHandle, tab)

    def on_close(self, page: TabHandle, callback: Callable[[TabHandle], None]) -> None:
        self._close_callbacks.setdefault(id(page), []).append(callback)

    async def bring_to_front(self, page: TabHandle) -> None:
        await cast(Tab, page).bring_to_front()

    async def close_page(self, page: TabHandle) -> None:
        for callback in self._close_callbacks.pop(id(page), []):
            callback(page)
        await cast(Tab, page).close()

    def url(self, page: TabHandle) -> str:
        target = getattr(page, "target", None)
        return str(getattr(target, "url", "") or "")

    async def title(self, page: TabHandle) -> str | None:
        value = await cast(Tab, page).evaluate("document.title")
        return None if value is None else str(value)

    async def goto(
        self, page: TabHandle, url: str, *, wait_until: WaitUntil = "domcontentloaded"
    ) -> None:
        await cast(Tab, page).get(url)

    async def go_back(self, page: TabHandle) -> None:
        await cast(Tab, page).back()

    async def go_forward(self, page: TabHandle) -> None:
        await cast(Tab, page).forward()

    async def reload(self, page: TabHandle) -> None:
        await cast(Tab, page).reload()

    def locator_context(self, page: TabHandle, frame: FrameHandle | None = None) -> LocatorContext:
        if frame is not None:
            raise BrowserMcpError(_FRAME_UNSUPPORTED)
        return _NodriverContext(cast(Tab, page), timeout_ms=self._settings.action_timeout_ms)

    def validate_frame(self, page: TabHandle, frame: FrameHandle) -> None:
        raise BrowserMcpError(_FRAME_UNSUPPORTED)

    async def snapshot(self, page: TabHandle, *, max_nodes: int, text_limit: int) -> dict[str, Any]:
        return await snapshot(cast(Tab, page), max_nodes=max_nodes, text_limit=text_limit)

    async def find(
        self,
        page: TabHandle,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> Any:
        return await find(
            cast(Tab, page),
            text=text,
            role=role,
            selector=selector,
            exact=exact,
            limit=limit,
        )

    async def extract_text(self, page: TabHandle, *, max_chars: int) -> dict[str, Any]:
        raw = await cast(Tab, page).evaluate("document.body ? document.body.innerText : ''")
        text = "" if raw is None else str(raw)
        truncated = len(text) > max_chars
        return {
            "text": text[:max_chars],
            "truncated": truncated,
            "total_chars": len(text),
        }

    async def content(self, page: TabHandle) -> str:
        return str(await cast(Tab, page).get_content())

    async def evaluate(self, page: TabHandle, script: str, arg: Any = None) -> Any:
        tab = cast(Tab, page)
        if arg is None:
            return await tab.evaluate(script)
        return await tab.evaluate(f"({script})({json.dumps(arg, ensure_ascii=False)})")

    async def screenshot(
        self,
        page: TabHandle,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
    ) -> bytes:
        data = await capture_screenshot(
            cast(Tab, page),
            full_page=full_page,
            image_format=image_format,
            as_base64=True,
        )
        return base64.b64decode(data)

    async def humanized_click(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Button,
    ) -> None:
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
        await async_type_text(
            cast(Tab, page),
            selector,
            text,
            error_rate=error_rate,
            speed_wpm=float(speed_wpm),
            paste_threshold=paste_threshold,
        )

    async def humanized_scroll(self, page: TabHandle, x: int, y: int) -> None:
        await async_scroll_to(cast(Tab, page), x, y)

    async def mouse_move(self, page: TabHandle, x: float, y: float, *, steps: int = 1) -> None:
        self._mouse_positions[id(page)] = (x, y)
        await cast(Tab, page).mouse_move(x, y, steps=steps)

    async def mouse_down(self, page: TabHandle) -> None:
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
        self._mouse_positions[id(page)] = (x, y)
        await cast(Tab, page).mouse_click(x, y, button=button)

    async def keyboard_press(self, page: TabHandle, key: str) -> None:
        await _dispatch_key(cast(Tab, page), key)

    async def keyboard_insert_text(self, page: TabHandle, text: str) -> None:
        await cast(Tab, page).send(cdp.input_.insert_text(text=text))

    def attach_dialogs(self, page: TabHandle, choice: Any) -> None:
        tab = cast(Tab, page)
        self._dialog_choices[id(tab)] = choice
        if id(tab) in self._dialog_pages:
            return
        self._dialog_pages.add(id(tab))

        def on_opened(event: Any) -> None:
            asyncio.get_running_loop().create_task(self._handle_dialog(tab, event))

        tab.add_handler(cdp.page.JavascriptDialogOpening, on_opened)

    async def _handle_dialog(self, tab: Tab, event: Any) -> None:
        choice = self._dialog_choices.get(id(tab))
        if choice is None:
            return
        action = choice.action or "dismiss"
        prompt = choice.prompt_text if action == "accept" else None
        await tab.send(
            cdp.page.handle_java_script_dialog(accept=action == "accept", prompt_text=prompt)
        )

    async def expect_download(
        self, page: TabHandle, action: Callable[[], Awaitable[None]], timeout_ms: int
    ) -> Any:
        raise BrowserMcpError(_DOWNLOAD_UNSUPPORTED)

    async def select_frame(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        name: str | None,
        url: str | None,
    ) -> FrameInfo | None:
        raise BrowserMcpError(_FRAME_UNSUPPORTED)

    async def vision_target(
        self, page: TabHandle, frame: FrameHandle | None
    ) -> tuple[Any, VisionRegion | None]:
        if frame is not None:
            raise BrowserMcpError(_FRAME_UNSUPPORTED)
        return _ScreenshotSource(cast(Tab, page)), None

    async def export_profile(self) -> object:
        tab = self._tab
        if tab is None:
            raise BrowserMcpError("Браузер nodriver не запущен.")
        return await _export_profile(tab)

    def write_profile(self, profile: object, path: Path, password: str | None) -> None:
        ProfileManager.save(cast(BrowserProfile, profile), path, password=password)

    def read_profile(self, path: Path, password: str | None) -> object:
        return ProfileManager.load(path, password=password)

    async def import_profile(self, profile: object) -> None:
        tab = self._tab
        if tab is None:
            raise BrowserMcpError("Браузер nodriver не запущен.")
        await _import_profile(tab, cast(BrowserProfile, profile))


async def _export_profile(tab: Tab) -> object:
    return await ProfileManager.export_from_nodriver(tab)


async def _import_profile(tab: Tab, profile: BrowserProfile) -> None:
    await ProfileManager.import_to_nodriver(tab, profile)


class NodriverAdapter(BrowserAdapterBase):
    """Адаптер nodriver с той же оркестрацией, что и Playwright."""

    def __init__(self, settings: Settings, policy: URLPolicy | None = None) -> None:
        super().__init__(settings, policy, driver_factory=self._create_driver)

    def _create_driver(self, settings: Settings, policy: URLPolicy) -> NodriverDriver:
        return NodriverDriver(
            settings,
            policy=policy,
            on_page=self._register_page,
            has_pages=lambda: bool(self._pages),
            on_context_closed=lambda: self._handle_context_closed(None),
        )


__all__ = ["NodriverAdapter", "NodriverDriver"]
