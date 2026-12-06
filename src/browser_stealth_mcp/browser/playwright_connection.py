"""Жизненный цикл подключения Playwright к собственному или внешнему Chromium."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from browser_stealth import (
    ProxyConfig,
    apply_antidetect_playwright,
    discover_active_cdp_endpoint,
    ensure_local_no_proxy,
    get_browser_launch_args,
    resolve_profile_dir,
    sanitize_browser_args,
)
from chutils import setup_logger
from chutils.fs import ensure_dir
from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Route,
    async_playwright,
)
from playwright.async_api import (
    Error as PlaywrightError,
)

from browser_stealth_mcp.browser.connection import (
    CDPEndpoint,
    ConnectionMode,
    discover_cdp_endpoint,
)
from browser_stealth_mcp.browser.fingerprint_chromium import (
    fingerprint_chromium_args,
    fingerprint_chromium_executable,
)
from browser_stealth_mcp.browser.proxy_config import (
    antidetect_config,
    parse_proxy_server,
    playwright_proxy,
)
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

logger = setup_logger(__name__, file_logging=False)

PageCallback = Callable[..., None]
ContextClosedCallback = Callable[[BrowserContext], None]
NavigationCallback = Callable[[Route], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ConnectionState:
    """Снимок текущего состояния подключения к браузеру."""

    context: BrowserContext | None
    connection_mode: ConnectionMode | None
    cdp_endpoint: CDPEndpoint | None
    profile_dir: Path | None
    owns_browser: bool
    proxy: ProxyConfig | None


class PlaywrightConnection:
    """Запускает и закрывает браузер, не управляя его вкладками."""

    def __init__(
        self,
        settings: Settings,
        *,
        on_page: PageCallback,
        has_pages: Callable[[], bool],
        on_context_closed: ContextClosedCallback,
        guard_navigation: NavigationCallback,
    ) -> None:
        self.settings = settings
        self._on_page = on_page
        self._has_pages = has_pages
        self._on_context_closed = on_context_closed
        self._guard_navigation = guard_navigation
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._connection_mode: ConnectionMode | None = None
        self._cdp_endpoint: CDPEndpoint | None = None
        self._profile_dir: Path | None = None
        self._owns_browser = False
        self._proxy: ProxyConfig | None = None

    @property
    def state(self) -> ConnectionState:
        """Возвращает снимок состояния подключения.

        Returns:
            Контекст браузера, режим подключения и связанные с ним параметры.
        """
        return ConnectionState(
            context=self._context,
            connection_mode=self._connection_mode,
            cdp_endpoint=self._cdp_endpoint,
            profile_dir=self._profile_dir,
            owns_browser=self._owns_browser,
            proxy=self._proxy,
        )

    async def launch(
        self,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> None:
        """Подключается к существующему браузеру или запускает собственный.

        Args:
            connection_mode: Режим launch, attach или auto; None использует настройку сервера.
            cdp_endpoint: Явный CDP-адрес для подключения к существующему браузеру.
        """
        if self._context is not None:
            return
        if self._playwright is not None:
            await self._playwright.stop()
            self._playwright = None
        mode = connection_mode or self.settings.connection_mode
        endpoint: CDPEndpoint | None = None
        if mode in {"attach", "auto"}:
            endpoint = await discover_cdp_endpoint(self.settings, cdp_endpoint)
            if endpoint is None and mode == "attach":
                raise BrowserMcpError(
                    "Активный CDP-эндпоинт не найден. Укажите BROWSER_STEALTH_MCP_CDP_ENDPOINT "
                    "или каталог профиля в BROWSER_STEALTH_MCP_ATTACH_PROFILE_DIRS."
                )
        if endpoint is not None:
            await self._attach_unlocked(endpoint)
            self._connection_mode = "attach"
        else:
            await self._launch_owned_unlocked()
            self._connection_mode = "launch"

    async def close(self) -> None:
        """Закрывает подключение, не завершая внешний Chromium."""
        await self._close_unlocked()

    def require_context(self) -> BrowserContext:
        """Возвращает активный контекст браузера.

        Returns:
            Контекст, к которому применяются браузерные операции.

        Raises:
            BrowserMcpError: Если браузер ещё не запущен.
        """
        if self._context is None:
            raise BrowserMcpError("Браузер не запущен. Сначала вызовите browser_launch.")
        return self._context

    async def _launch_owned_unlocked(self) -> None:
        ensure_local_no_proxy()
        profile_dir = resolve_profile_dir(self.settings.effective_profile_dir)
        ensure_dir(profile_dir)
        proxy = parse_proxy_server(
            self.settings.proxy_server.get_secret_value()
            if self.settings.proxy_server is not None
            else None
        )
        args = sanitize_browser_args(
            [
                *(
                    f"--lang={self.settings.locale}" if arg.startswith("--lang=") else arg
                    for arg in get_browser_launch_args()
                ),
                *self.settings.extra_browser_args,
                *(["--remote-debugging-port=0"] if self.settings.expose_cdp else []),
                *(["--remote-debugging-address=127.0.0.1"] if self.settings.expose_cdp else []),
            ]
        )
        executable = self.settings.browser_executable
        if self.settings.fingerprint_chromium:
            executable = fingerprint_chromium_executable(self.settings)
            args = [*args, *fingerprint_chromium_args(self.settings)]
        launch_options: dict[str, Any] = {
            "user_data_dir": str(profile_dir),
            "headless": self.settings.headless,
            "viewport": {
                "width": self.settings.viewport_width,
                "height": self.settings.viewport_height,
            },
            "locale": self.settings.locale,
            "timezone_id": self.settings.timezone_id,
            "user_agent": self.settings.user_agent,
            "accept_downloads": self.settings.accept_downloads,
            "args": args,
            "ignore_default_args": ["--enable-automation"],
        }
        proxy_options = playwright_proxy(proxy)
        if proxy_options is not None:
            launch_options["proxy"] = proxy_options
        if executable is not None:
            launch_options["executable_path"] = str(executable)
        elif self.settings.browser_channel is not None:
            launch_options["channel"] = self.settings.browser_channel
        self._playwright = await async_playwright().start()
        try:
            context = await self._playwright.chromium.launch_persistent_context(**launch_options)
        except Exception:
            await self._playwright.stop()
            self._playwright = None
            raise
        self._browser = context.browser
        self._context = context
        self._profile_dir = profile_dir
        self._owns_browser = True
        self._proxy = proxy
        try:
            await self._configure_context_unlocked(context)
            if self.settings.expose_cdp:
                found = await asyncio.to_thread(discover_active_cdp_endpoint, profile_dir)
                if found is not None:
                    host, port = found
                    self._cdp_endpoint = CDPEndpoint(host=host, port=port, profile_dir=profile_dir)
        except Exception:
            await self._close_unlocked()
            raise

    async def _attach_unlocked(self, endpoint: CDPEndpoint) -> None:
        ensure_local_no_proxy()
        self._playwright = await async_playwright().start()
        try:
            browser = await self._playwright.chromium.connect_over_cdp(
                endpoint.url,
                no_defaults=True,
            )
            if not browser.contexts:
                raise BrowserMcpError("CDP-браузер не предоставил контекст вкладок.")
            context = browser.contexts[0]
            self._browser = browser
            self._context = context
            self._cdp_endpoint = endpoint
            self._profile_dir = endpoint.profile_dir
            self._owns_browser = False
            await self._configure_context_unlocked(context)
        except Exception:
            await self._close_unlocked()
            raise

    async def _configure_context_unlocked(self, context: BrowserContext) -> None:
        context.set_default_timeout(self.settings.action_timeout_ms)
        context.set_default_navigation_timeout(self.settings.navigation_timeout_ms)
        antidetect = await antidetect_config(self.settings, self._proxy)
        await apply_antidetect_playwright(context, config=antidetect)
        await context.route("**/*", self._guard_navigation)
        context.on("page", self._register_connection_page)
        context.on("close", self._handle_context_closed)
        for page in context.pages:
            self._register_connection_page(page)
        if not self._has_pages():
            self._register_connection_page(await context.new_page())

    def _register_connection_page(self, page: Page) -> None:
        self._on_page(page, owned=self._owns_browser)

    def _handle_context_closed(self, context: BrowserContext) -> None:
        if context is self._context:
            self._clear_connection_state()
            self._on_context_closed(context)

    def _clear_connection_state(self) -> None:
        self._browser = None
        self._context = None
        self._connection_mode = None
        self._cdp_endpoint = None
        self._profile_dir = None
        self._owns_browser = False
        self._proxy = None

    async def _close_unlocked(self) -> None:
        context = self._context
        browser = self._browser
        playwright = self._playwright
        owns_browser = self._owns_browser
        self._clear_connection_state()
        try:
            if context is not None and owns_browser:
                await context.close()
            elif browser is not None:
                await browser.close()
        except PlaywrightError:
            logger.debug("Браузер уже был отключён.", exc_info=True)
        finally:
            self._playwright = None
            if playwright is not None:
                await playwright.stop()


__all__ = ["ConnectionState", "PlaywrightConnection"]
