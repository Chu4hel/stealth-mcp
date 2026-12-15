"""Общая оркестрация браузерных операций поверх протокола драйвера."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from chutils import setup_logger
from chutils.fs import ensure_dir

from browser_stealth_mcp.browser.adapter import WaitUntil
from browser_stealth_mcp.browser.canvas_frames import BrowserCanvasFramesMixin
from browser_stealth_mcp.browser.connection import ConnectionMode
from browser_stealth_mcp.browser.driver import (
    BrowserDriver,
    DialogAction,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.extract_mixin import BrowserExtractMixin
from browser_stealth_mcp.browser.idle_watchdog import ActivityLock, IdleWatchdog
from browser_stealth_mcp.browser.page_kind import (
    PageState,
    classify_page,
    markup_probe_script,
)
from browser_stealth_mcp.browser.playwright_actions import BrowserActionsMixin
from browser_stealth_mcp.browser.playwright_assertions import (
    BrowserAssertionsMixin,
)
from browser_stealth_mcp.browser.playwright_capabilities import (
    BrowserCapabilitiesMixin,
)
from browser_stealth_mcp.browser.playwright_tabs import BrowserTabsMixin
from browser_stealth_mcp.browser.playwright_waits import BrowserWaitsMixin
from browser_stealth_mcp.browser.proxy_config import masked_proxy
from browser_stealth_mcp.browser.screenshot import BrowserScreenshotMixin
from browser_stealth_mcp.browser.session_state import BrowserSessionStateMixin
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:
    from browser_stealth.humanize.virtual_cursor import VirtualCursor

logger = setup_logger(__name__, file_logging=False)


class BrowserAdapterBase(
    BrowserTabsMixin,
    BrowserSessionStateMixin,
    BrowserCapabilitiesMixin,
    BrowserActionsMixin,
    BrowserWaitsMixin,
    BrowserAssertionsMixin,
    BrowserScreenshotMixin,
    BrowserCanvasFramesMixin,
    BrowserExtractMixin,
):
    """Реализует публичный контракт поверх примитивов одного драйвера."""

    def __init__(
        self,
        settings: Settings,
        policy: URLPolicy | None = None,
        *,
        driver_factory: Callable[[Settings, URLPolicy], BrowserDriver],
    ) -> None:
        self.settings = settings
        self.policy = policy or URLPolicy(
            allowed_domains=settings.allowed_domains,
            block_private_networks=settings.block_private_networks,
        )
        self._idle = IdleWatchdog(settings.idle_timeout_seconds, self._close_after_idle)
        self._lock = ActivityLock(self._idle)
        self._pages: dict[str, TabHandle] = {}
        self._page_ids: dict[int, str] = {}
        self._owned_tabs: set[str] = set()
        self._foreign_tabs: set[str] = set()
        self._cursors: dict[str, VirtualCursor] = {}
        self._active_tab_id: str | None = None
        self._driver = driver_factory(settings, self.policy)
        self._init_capabilities(settings)

    @property
    def action(self) -> DialogAction | None:
        """Действие для следующего JavaScript-диалога."""
        return self._dialog_action

    @property
    def prompt_text(self) -> str | None:
        """Текст ответа для accept."""
        return self._dialog_text

    async def launch(
        self,
        url: str | None = None,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> dict[str, Any]:
        """Запускает браузер и при необходимости открывает адрес.
        Args: url: адрес; connection_mode: режим; cdp_endpoint: CDP. Returns: состояние."""
        async with self._lock, translate_errors("запуск браузера"):
            await self._launch_connection(
                connection_mode=connection_mode,
                cdp_endpoint=cdp_endpoint,
            )
            if url is not None:
                await self._navigate_unlocked(url)
            self._idle.start()
            return await self._status_unlocked()

    async def _close_after_idle(self) -> bool:
        """Закрывает браузер, если сессия действительно простаивает.

        Returns:
            True, если браузер закрыт и сторожу больше нечего делать.
        """
        if self._lock.locked():
            return False
        logger.info("Закрываю браузер после %s с простоя.", self.settings.idle_timeout_seconds)
        await self.close()
        return True

    async def close(self) -> dict[str, Any]:
        """Закрывает браузер и освобождает ресурсы. Returns: подтверждение закрытия."""
        async with self._lock, translate_errors("закрытие браузера"):
            try:
                await self._remove_cursors()
                await self._close_owned_tabs()
                await self._driver.close()
            finally:
                self._clear_page_state()
                await self._idle.stop()
            return {"launched": False, "closed": True}

    async def status(self) -> dict[str, Any]:
        """Возвращает состояние браузера и активной вкладки. Returns: состояние."""
        async with self._lock, translate_errors("получение статуса"):
            return await self._status_unlocked()

    async def navigate(
        self,
        url: str,
        *,
        wait_until: WaitUntil = "domcontentloaded",
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Переходит по адресу в текущей или новой вкладке.
        Args: url: адрес; wait_until: событие; new_tab: новая вкладка. Returns: состояние."""
        async with self._lock, translate_errors("навигация"):
            self.policy.validate(url)
            self._driver.ensure_ready()
            closed_tabs: list[dict[str, Any]] = []
            if new_tab:
                page = await self._driver.new_page()
                self._register_page(page, owned=True)
                closed_tabs = await self._enforce_tab_limit()
            else:
                page = await self._require_page()
            await self._driver.goto(page, url, wait_until=wait_until)
            self._validate_landed_url(page, url)
            self._active_frame = None
            status = await self._status_unlocked()
            status.update(self._page_state_fields(await self._page_state(page, status=status)))
            if closed_tabs:
                status["closed_tabs"] = closed_tabs
            return status

    async def page_kind(self) -> dict[str, Any]:
        """Определяет вид активной страницы.

        Returns:
            Вид страницы (``ok``/``challenge``/``blocked``/``empty``), адрес,
            заголовок и найденные признаки.
        """
        async with self._lock, translate_errors("определение вида страницы"):
            page = await self._require_page()
            return (await self._page_state(page)).as_dict()

    async def snapshot(self, *, max_nodes: int = 100, text_limit: int = 500) -> dict[str, Any]:
        """Возвращает снимок страницы. Args: max_nodes: узлы; text_limit: текст. Returns: снимок."""
        async with self._lock, translate_errors("чтение снимка страницы"):
            page = await self._require_page()
            return await self._driver.snapshot(page, max_nodes=max_nodes, text_limit=text_limit)

    async def find(
        self,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Ищет элементы по тексту, роли или селектору.
        Args: text: текст; role: роль; selector: CSS; exact: точно; limit: лимит.
        Returns: список."""
        async with self._lock, translate_errors("поиск элементов"):
            page = await self._require_page()
            return await self._driver.find(
                page,
                text=text,
                role=role,
                selector=selector,
                exact=exact,
                limit=limit,
            )

    async def new_tab(self, url: str | None = None) -> dict[str, Any]:
        """Создаёт вкладку и открывает адрес. Args: url: адрес или None. Returns: состояние."""
        async with self._lock, translate_errors("создание вкладки"):
            self._driver.ensure_ready()
            page = await self._driver.new_page()
            self._register_page(page, owned=True)
            closed_tabs = await self._enforce_tab_limit()
            if url is not None:
                await self._navigate_unlocked(url)
            status = await self._status_unlocked()
            if closed_tabs:
                status["closed_tabs"] = closed_tabs
            return status

    async def list_tabs(self) -> list[dict[str, Any]]:
        """Возвращает открытые вкладки. Returns: список вкладок."""
        async with self._lock, translate_errors("получение списка вкладок"):
            self._driver.ensure_ready()
            tabs: list[dict[str, Any]] = []
            for tab_id, page in self._pages.items():
                tabs.append(
                    {
                        "id": tab_id,
                        "url": self._driver.url(page),
                        "title": await self._page_title(page),
                        "active": tab_id == self._active_tab_id,
                        "owned": tab_id not in self._foreign_tabs,
                    }
                )
            return tabs

    async def select_tab(self, tab_id: str) -> dict[str, Any]:
        """Активирует вкладку. Args: tab_id: идентификатор. Returns: состояние."""
        async with self._lock, translate_errors("выбор вкладки"):
            if tab_id not in self._pages:
                raise BrowserMcpError(f"Вкладка {tab_id!r} не найдена.")
            page = self._pages[tab_id]
            self._active_tab_id = tab_id
            self._active_frame = None
            if tab_id not in self._foreign_tabs:
                await self._driver.bring_to_front(page)
            return await self._status_unlocked()

    async def close_tab(self, tab_id: str | None = None) -> dict[str, Any]:
        """Закрывает вкладку. Args: tab_id: идентификатор или None. Returns: состояние."""
        async with self._lock, translate_errors("закрытие вкладки"):
            self._driver.ensure_ready()
            target_id = tab_id or self._active_tab_id
            if target_id is None:
                return await self._status_unlocked()
            page = self._pages.get(target_id)
            if page is None:
                raise BrowserMcpError(f"Вкладка {target_id!r} не найдена.")
            if target_id in self._foreign_tabs:
                raise BrowserMcpError(
                    "Вкладка принадлежит пользователю, её нельзя закрыть через MCP."
                )
            await self._driver.close_page(page)
            self._forget_page(page)
            if not self._pages:
                self._register_page(await self._driver.new_page(), owned=True)
            return await self._status_unlocked()

    async def go_back(self) -> dict[str, Any]:
        """Переходит назад в истории. Returns: состояние."""
        async with self._lock, translate_errors("переход назад"):
            page = await self._require_page()
            await self._driver.go_back(page)
            self.policy.validate(self._driver.url(page))
            self._active_frame = None
            return await self._status_unlocked()

    async def go_forward(self) -> dict[str, Any]:
        """Переходит вперёд в истории. Returns: состояние."""
        async with self._lock, translate_errors("переход вперёд"):
            page = await self._require_page()
            await self._driver.go_forward(page)
            self.policy.validate(self._driver.url(page))
            self._active_frame = None
            return await self._status_unlocked()

    async def reload(self) -> dict[str, Any]:
        """Перезагружает страницу. Returns: состояние."""
        async with self._lock, translate_errors("перезагрузка"):
            page = await self._require_page()
            await self._driver.reload(page)
            self.policy.validate(self._driver.url(page))
            self._active_frame = None
            return await self._status_unlocked()

    async def save_profile(self, name: str) -> Path:
        """Сохраняет профиль. Args: name: имя. Returns: путь к архиву."""
        async with self._lock, translate_errors("сохранение профиля"):
            self._driver.ensure_ready()
            path = self._profile_archive_path(name)
            ensure_dir(path.parent)
            profile = await self._driver.export_profile()
            self._driver.write_profile(profile, path, self.settings.effective_profile_password)
            return path

    async def load_profile(self, name: str) -> dict[str, Any]:
        """Загружает профиль. Args: name: имя. Returns: состояние."""
        async with self._lock, translate_errors("загрузка профиля"):
            await self._launch_connection()
            path = self._profile_archive_path(name)
            if not path.is_file():
                raise BrowserMcpError(f"Архив профиля не найден: {path}.")
            profile = self._driver.read_profile(path, self.settings.effective_profile_password)
            await self._driver.import_profile(profile)
            await self._require_page()
            return await self._status_unlocked()

    async def _launch_connection(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        try:
            await self._driver.launch(
                connection_mode=connection_mode,
                cdp_endpoint=cdp_endpoint,
            )
        except Exception:
            self._clear_page_state()
            raise

    def _handle_context_closed(self, _: object) -> None:
        self._clear_page_state()

    def _clear_page_state(self) -> None:
        self._pages.clear()
        self._page_ids.clear()
        self._owned_tabs.clear()
        self._foreign_tabs.clear()
        self._cursors.clear()
        self._active_tab_id = None
        self._active_frame = None

    async def _navigate_unlocked(self, url: str) -> None:
        self.policy.validate(url)
        page = await self._require_page()
        await self._driver.goto(page, url)
        self._validate_landed_url(page, url)
        self._active_frame = None

    def _validate_landed_url(self, page: TabHandle, requested: str) -> None:
        """Проверяет адрес, на который реально приземлилась вкладка.

        Драйвер может не успеть обновить адрес: nodriver сразу после ``goto``
        отдаёт пустую строку. Пустое значение трактуем как запрошенный адрес —
        он уже прошёл проверку политики.

        Args:
            page: вкладка браузера.
            requested: адрес, который запрашивали.
        """
        self.policy.validate(self._driver.url(page) or requested)

    def _require_context(self) -> None:
        self._driver.ensure_ready()

    async def _require_page(self) -> TabHandle:
        self._require_context()
        page = self._pages.get(self._active_tab_id or "")
        if page is not None and (self._active_tab_id or "") not in self._foreign_tabs:
            return page
        for tab_id, candidate in self._pages.items():
            if tab_id not in self._foreign_tabs:
                self._active_tab_id = tab_id
                self._active_frame = None
                return candidate
        visible = await self._visible_page()
        if visible is not None:
            return visible
        page = await self._driver.new_page()
        self._register_page(page, owned=True)
        return page

    async def _visible_page(self) -> TabHandle | None:
        for tab_id, candidate in self._pages.items():
            try:
                state = await self._driver.evaluate(candidate, "document.visibilityState")
            except Exception:
                continue
            if state == "visible":
                self._active_tab_id = tab_id
                self._active_frame = None
                return candidate
        return None

    async def _page_state(
        self,
        page: TabHandle,
        *,
        status: dict[str, Any] | None = None,
    ) -> PageState:
        """Собирает вид страницы из заголовка, адреса, текста и разметки."""
        if status:
            url = str(status.get("url") or "")
            title = str(status.get("title") or "")
        else:
            url = str(self._driver.url(page) or "")
            title = await self._page_title(page) or ""
        return classify_page(
            url=url,
            title=title,
            text=await self._page_text(page),
            markup=await self._markup_markers(page),
            http_status=await self._http_status(page),
            captcha=await self._captcha_state(page),
        )

    async def _http_status(self, page: TabHandle) -> int | None:
        """Возвращает код ответа основного документа или None."""
        try:
            raw = await self._driver.evaluate(
                page,
                "() => { const entry = performance.getEntriesByType('navigation')[0]; "
                "return entry ? (entry.responseStatus || null) : null; }",
            )
        except Exception:
            return None
        if isinstance(raw, (int, float)) and 100 <= raw <= 599:
            return int(raw)
        return None

    async def _captcha_state(self, page: TabHandle) -> Any:
        """Возвращает результат детекта капчи browser-stealth или None."""
        try:
            from browser_stealth import detect_captcha

            return await detect_captcha(page)
        except Exception:
            return None

    @staticmethod
    def _page_state_fields(page_state: PageState) -> dict[str, Any]:
        return {
            "page_kind": page_state.kind,
            "page_markers": list(page_state.markers),
            "page_summary": page_state.summary,
        }

    async def _page_text(self, page: TabHandle) -> str:
        try:
            info = await self._driver.extract_text(page, max_chars=4000)
        except Exception:
            return ""
        if not isinstance(info, dict):
            return ""
        return str(info.get("text") or "")

    async def _markup_markers(self, page: TabHandle) -> tuple[str, ...]:
        try:
            found = await self._driver.evaluate(page, markup_probe_script())
        except Exception:
            return ()
        if not isinstance(found, list):
            return ()
        return tuple(name for name in found if isinstance(name, str))

    async def _target_present(
        self,
        page: TabHandle,
        *,
        selector: str | None,
        text: str | None,
    ) -> bool:
        if selector is not None:
            script, arg = "sel => document.querySelector(sel) !== null", selector
        else:
            script = "text => (document.body ? document.body.innerText : '').includes(text)"
            arg = text or ""
        try:
            return bool(await self._driver.evaluate(page, script, arg))
        except Exception:
            return False

    async def _status_unlocked(self) -> dict[str, Any]:
        state = self._driver.state()
        if not state.launched:
            return {
                "launched": False,
                "connection_mode": self.settings.connection_mode,
                "owns_browser": False,
                "headless": self.settings.headless,
                "profile_dir": str(self.settings.effective_profile_dir),
                "proxy": None,
                "cdp_endpoint": None,
                "tab_count": 0,
                "owned_tab_count": 0,
                "foreign_tab_count": 0,
                "active_tab_id": None,
                "url": None,
                "title": None,
            }
        page = self._pages.get(self._active_tab_id or "")
        return {
            "launched": True,
            "connection_mode": state.connection_mode,
            "owns_browser": state.owns_browser,
            "headless": self.settings.headless if state.owns_browser else None,
            "profile_dir": str(state.profile_dir) if state.profile_dir is not None else None,
            "proxy": masked_proxy(state.proxy) if state.owns_browser else "inherited",
            "cdp_endpoint": state.cdp_endpoint,
            "browser_version": state.browser_version,
            "tab_count": len(self._pages),
            "owned_tab_count": len(self._owned_tabs),
            "foreign_tab_count": len(self._foreign_tabs),
            "active_tab_id": self._active_tab_id,
            "url": self._driver.url(page) if page is not None else None,
            "title": await self._page_title(page) if page is not None else None,
        }

    async def _page_title(self, page: TabHandle) -> str | None:
        return await self._driver.title(page)

    def _profile_archive_path(self, name: str) -> Path:
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name) is None:
            raise BrowserMcpError(
                "Имя профиля может содержать только буквы, цифры, _ и - (до 64 символов)."
            )
        return self.settings.state_dir / "profiles" / f"{name}.chprofile"


__all__ = ["BrowserAdapterBase"]
