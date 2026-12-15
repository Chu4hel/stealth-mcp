"""Учёт вкладок сессии и отрисовка виртуального курсора."""

from __future__ import annotations

import json
import uuid
from typing import Any, cast

from chutils import setup_logger

from browser_stealth_mcp.browser.driver import BrowserDriver, TabHandle
from browser_stealth_mcp.browser.driver_dialogs import DialogChoice
from browser_stealth_mcp.config.settings import Settings


def VirtualCursor(page: Any) -> Any:
    """Шов для тестов: создаёт курсор без импорта библиотеки на старте модуля.

    Args:
        page: Вкладка, на которой рисуется курсор.

    Returns:
        Экземпляр библиотечного VirtualCursor.
    """
    from browser_stealth.humanize.virtual_cursor import VirtualCursor as impl

    return impl(page)


logger = setup_logger(__name__, file_logging=False)

_CURSOR_CSS = (
    'svg[data-bs-overlay="virtual-cursor"]{filter:drop-shadow(0 1px 1.5px rgba(15,23,42,.4))}'
    'svg[data-bs-overlay="virtual-cursor"] path{transform:scale(0.55);'
    "transform-box:view-box;transform-origin:0 0}"
    'svg[data-bs-overlay="virtual-cursor"] polyline{display:none}'
)
_CURSOR_POS_STORAGE_SLOT = "bsmcp-cursor-pos"
_CURSOR_SHAPE = (
    "M220.49,207.8,207.8,220.49a12,12,0,0,1-17,0l-56.57-56.57L115,214.08l-.13.33"
    "A15.84,15.84,0,0,1,100.26,224l-.78,0a15.82,15.82,0,0,1-14.41-11L32.8,52.92"
    "A15.95,15.95,0,0,1,52.92,32.8L213,85.07a16,16,0,0,1,1.41,29.8l-.33.13"
    "-50.16,19.27,56.57,56.56A12,12,0,0,1,220.49,207.8Z"
)
_CURSOR_BODY = (
    "(function () {\n"
    f"  var key = {json.dumps(_CURSOR_POS_STORAGE_SLOT)};\n"
    f"  var shape = {json.dumps(_CURSOR_SHAPE)};\n"
    "  function controller() { return window.__browserStealthVirtualCursor; }\n"
    "  function ensureStyle() {\n"
    "    if (!document.documentElement) return false;\n"
    "    if (!document.querySelector('style[data-bs-cursor-style]')) {\n"
    "      var style = document.createElement('style');\n"
    "      style.setAttribute('data-bs-cursor-style', '');\n"
    f"      style.textContent = {json.dumps(_CURSOR_CSS, ensure_ascii=False)};\n"
    "      document.documentElement.appendChild(style);\n"
    "    }\n"
    "    return true;\n"
    "  }\n"
    "  function paint() {\n"
    "    var root = document.querySelector('svg[data-bs-overlay=virtual-cursor]');\n"
    "    var path = root ? root.querySelector('path') : null;\n"
    "    if (!path || path.getAttribute('data-bs-shape') === 'pretty') return false;\n"
    "    path.setAttribute('data-bs-shape', 'pretty');\n"
    "    path.setAttribute('d', shape);\n"
    "    path.setAttribute('fill', '#ffffff');\n"
    "    path.setAttribute('stroke', '#111827');\n"
    "    path.setAttribute('stroke-width', '14');\n"
    "    path.setAttribute('stroke-linejoin', 'round');\n"
    "    var box = path.getBBox();\n"
    "    var k = 18 / box.height;\n"
    "    path.style.transformBox = 'view-box';\n"
    "    path.style.transformOrigin = '0 0';\n"
    "    path.style.transform = 'scale(' + k + ') translate(' + (-box.x) + 'px,'\n"
    "      + (-box.y) + 'px)';\n"
    "    return true;\n"
    "  }\n"
    "  function save() {\n"
    "    var c = controller();\n"
    "    if (!c) return;\n"
    "    try { sessionStorage.setItem(key, c.x + ',' + c.y); } catch (e) {}\n"
    "  }\n"
    "  function restore() {\n"
    "    var c = controller();\n"
    "    var root = document.querySelector('svg[data-bs-overlay=virtual-cursor]');\n"
    "    if (!c || !root) return;\n"
    "    var raw = null;\n"
    "    try { raw = sessionStorage.getItem(key); } catch (e) {}\n"
    "    if (!raw) return;\n"
    "    var parts = raw.split(',');\n"
    "    var x = Number(parts[0]); var y = Number(parts[1]);\n"
    "    if (!isFinite(x) || !isFinite(y)) return;\n"
    "    c.x = x; c.y = y; c.points = [{ x: x, y: y }];\n"
    "    root.style.transform = 'translate3d(' + x + 'px,' + y + 'px,0)';\n"
    "    root.style.visibility = c.visible === false ? 'hidden' : 'visible';\n"
    "  }\n"
    "  function boot() {\n"
    "    if (!ensureStyle()) return false;\n"
    "    paint();\n"
    "    restore();\n"
    "    return true;\n"
    "  }\n"
    "  __TAIL__\n"
    "})()"
)
_CURSOR_STYLE_JS = _CURSOR_BODY.replace(
    "__TAIL__",
    "if (ensureStyle()) { paint(); save(); }",
)
_CURSOR_INIT_JS = _CURSOR_BODY.replace(
    "__TAIL__",
    "boot();\n"
    "  document.addEventListener('DOMContentLoaded', boot, { once: true });\n"
    "  setTimeout(boot, 0); setTimeout(boot, 100); setTimeout(boot, 500);",
)
_CURSOR_RESET_JS = (
    "(function () {\n"
    "  try { delete window.__browserStealthVirtualCursor; } catch (e) {}\n"
    "  var roots = document.querySelectorAll('svg[data-bs-overlay=virtual-cursor]');\n"
    "  for (var i = 0; i < roots.length; i++) {\n"
    "    if (roots[i].parentNode) roots[i].parentNode.removeChild(roots[i]);\n"
    "  }\n"
    "  return true;\n"
    "})()"
)


class BrowserTabsMixin:
    """Хранит вкладки, созданные сессией, и рисует виртуальный курсор."""

    settings: Settings
    _driver: BrowserDriver
    _pages: dict[str, TabHandle]
    _page_ids: dict[int, str]
    _owned_tabs: set[str]
    _foreign_tabs: set[str]
    _cursors: dict[str, Any]
    _active_tab_id: str | None
    _active_frame: Any | None

    def _register_page(self, page: TabHandle, *, owned: bool | None = None) -> None:
        if owned is None:
            owned = True
        # Вкладки nodriver нехешируемы (Tab определяет __eq__ без __hash__),
        # поэтому ключом служит id объекта, сам объект живёт в `_pages`.
        page_key = id(page)
        if page_key in self._page_ids:
            tab_id = self._page_ids[page_key]
            if owned and tab_id in self._foreign_tabs:
                self._foreign_tabs.discard(tab_id)
                self._owned_tabs.add(tab_id)
        else:
            tab_id = uuid.uuid4().hex[:12]
            self._page_ids[page_key] = tab_id
            self._pages[tab_id] = page
            if owned:
                self._owned_tabs.add(tab_id)
            else:
                self._foreign_tabs.add(tab_id)
            self._driver.on_close(page, self._forget_page)
        self._active_tab_id = tab_id
        self._active_frame = None
        self._driver.attach_dialogs(page, cast(DialogChoice, self))

    def _forget_page(self, page: TabHandle) -> None:
        tab_id = self._page_ids.pop(id(page), None)
        if tab_id is None:
            return
        self._pages.pop(tab_id, None)
        self._owned_tabs.discard(tab_id)
        self._foreign_tabs.discard(tab_id)
        self._cursors.pop(tab_id, None)
        if self._active_tab_id == tab_id:
            self._active_tab_id = next(iter(self._pages), None)

    def _cursor_enabled(self) -> bool:
        if not self.settings.headless:
            return True
        try:
            state = self._driver.state()
        except Exception:
            return False
        return bool(getattr(state, "launched", False) and not getattr(state, "owns_browser", True))

    async def _cursor_for(self, page: TabHandle) -> Any | None:
        if not self._cursor_enabled():
            return None
        tab_id = self._page_ids.get(id(page))
        if tab_id is None:
            return None
        cursor = self._cursors.get(tab_id)
        if cursor is None:
            cursor = await self._install_cursor(page)
            if cursor is None:
                return None
            self._cursors[tab_id] = cursor
        return cursor

    async def _install_cursor(self, page: TabHandle) -> Any | None:
        try:
            cursor = await VirtualCursor(page).install()
        except Exception:
            try:
                await self._driver.evaluate(page, _CURSOR_RESET_JS)
                cursor = await VirtualCursor(page).install()
            except Exception:
                logger.debug("Не удалось установить виртуальный курсор.", exc_info=True)
                return None
        await self._register_cursor_style(page)
        return cursor

    async def _style_cursor(self, page: TabHandle) -> None:
        try:
            await self._driver.evaluate(page, _CURSOR_STYLE_JS)
        except Exception:
            logger.debug("Не удалось задать размер виртуального курсора.", exc_info=True)

    async def _register_cursor_style(self, page: TabHandle) -> None:
        try:
            await self._driver.add_init_script(page, _CURSOR_INIT_JS)
        except Exception:
            logger.debug("Не удалось зарегистрировать стиль курсора.", exc_info=True)
        await self._style_cursor(page)

    async def _move_cursor(self, page: TabHandle, x: float | None, y: float | None) -> None:
        if x is None or y is None:
            return
        cursor = await self._cursor_for(page)
        if cursor is None:
            return
        try:
            await cursor.move_to(round(x), round(y))
        except Exception:
            logger.debug("Не удалось переместить виртуальный курсор.", exc_info=True)
        await self._style_cursor(page)

    async def _move_cursor_to_locator(self, page: TabHandle, locator: Any | None) -> None:
        if locator is None:
            return
        try:
            box = await locator.bounding_box()
        except Exception:
            return
        if not box:
            return
        await self._move_cursor(
            page,
            box["x"] + box["width"] / 2,
            box["y"] + box["height"] / 2,
        )

    async def _enforce_tab_limit(self) -> list[dict[str, Any]]:
        closed: list[dict[str, Any]] = []
        while len(self._owned_tabs) > self.settings.max_tabs:
            older = [
                tab_id
                for tab_id in self._pages
                if tab_id in self._owned_tabs and tab_id != self._active_tab_id
            ]
            if not older:
                break
            tab_id = older[0]
            page = self._pages[tab_id]
            closed.append({"id": tab_id, "url": self._driver.url(page)})
            await self._driver.close_page(page)
            self._forget_page(page)
        return closed

    async def _close_owned_tabs(self) -> None:
        for tab_id in list(self._owned_tabs):
            page = self._pages.get(tab_id)
            if page is None:
                continue
            try:
                await self._driver.close_page(page)
            except Exception:
                logger.debug("Не удалось закрыть вкладку сессии.", exc_info=True)
            finally:
                self._forget_page(page)

    async def _remove_cursors(self) -> None:
        for cursor in list(self._cursors.values()):
            try:
                await cursor.remove()
            except Exception:
                logger.debug("Не удалось убрать виртуальный курсор.", exc_info=True)
        self._cursors.clear()
