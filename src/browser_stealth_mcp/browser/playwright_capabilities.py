"""Возможности адаптера: семантика, файлы, диалоги, фреймы, vision и поиск."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import urlsplit

from chutils.fs import ensure_dir

from browser_stealth_mcp.browser.driver import (
    BrowserDriver,
    DialogAction,
    LocatorContext,
    ScreenshotSource,
    TabHandle,
)
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.locators import LocatorResolution, LocatorResolver
from browser_stealth_mcp.browser.path_policy import PathPolicy
from browser_stealth_mcp.browser.playwright_assertions import PlaywrightAssertionsMixin
from browser_stealth_mcp.browser.search import build_search_url, parse_bing, parse_duckduckgo
from browser_stealth_mcp.browser.vision import VisionLocator
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import DownloadArtifact


def human_drag(*args: Any, **kwargs: Any) -> Any:
    """Шов для тестов: делегирует библиотеке без импорта на старте модуля.

    Args:
        *args: Позиционные аргументы библиотечной функции.
        **kwargs: Именованные аргументы библиотечной функции.

    Returns:
        Результат библиотечного human_drag.
    """
    from browser_stealth import human_drag as impl

    return impl(*args, **kwargs)


def human_drag_offset(*args: Any, **kwargs: Any) -> Any:
    """Шов для тестов: делегирует библиотеке без импорта на старте модуля.

    Args:
        *args: Позиционные аргументы библиотечной функции.
        **kwargs: Именованные аргументы библиотечной функции.

    Returns:
        Результат библиотечного human_drag_offset.
    """
    from browser_stealth import human_drag_offset as impl

    return impl(*args, **kwargs)


async def detect_captcha(page: Any) -> Any:
    """Шов для тестов: делегирует библиотеке без импорта на старте модуля.

    Args:
        page: Вкладка, на которой проверяется капча.

    Returns:
        Результат библиотечного detect_captcha.
    """
    from browser_stealth import detect_captcha as impl

    return await impl(page)


def solve_cf_turnstile(page: Any, *, timeout: float) -> Any:
    """Шов для тестов: делегирует библиотеке без импорта на старте модуля.

    Args:
        page: Вкладка с вызовом Turnstile.
        timeout: Таймаут решения в секундах.

    Returns:
        Результат библиотечного solve_cf_turnstile.
    """
    from browser_stealth import solve_cf_turnstile as impl

    return impl(page, timeout=timeout)


if TYPE_CHECKING:

    class _CapabilityHost(Protocol):
        settings: Settings
        policy: URLPolicy
        _lock: asyncio.Lock
        _pages: dict[str, TabHandle]
        _active_tab_id: str | None
        _active_frame: Any | None
        _dialog_action: DialogAction
        _dialog_text: str | None
        _driver: BrowserDriver

        async def _require_page(self) -> TabHandle: ...

        async def _status_unlocked(self) -> dict[str, Any]: ...

        async def _navigate_unlocked(self, url: str) -> None: ...

        async def _move_cursor_to_locator(self, page: TabHandle, locator: Any | None) -> None: ...

        async def _move_cursor(self, page: TabHandle, x: float | None, y: float | None) -> None: ...

        def _register_page(self, page: TabHandle, *, owned: bool | None = None) -> None: ...

        @property
        def action(self) -> DialogAction | None: ...

        @property
        def prompt_text(self) -> str | None: ...

else:

    class _CapabilityHost:
        pass


_LINK_SCRIPT = """anchors => anchors.map(anchor => ({
    text: (anchor.innerText || anchor.textContent || '').trim(),
    url: anchor.href,
    title: anchor.getAttribute('title') || ''
}))"""


class BrowserCapabilitiesMixin(PlaywrightAssertionsMixin, _CapabilityHost):
    """Реализует операции, интегрируемые в адаптер поверх драйвера."""

    def _init_capabilities(self, settings: Settings) -> None:
        self._active_frame: Any | None = None
        self._dialog_action: DialogAction = settings.dialog_default_action
        self._dialog_text: str | None = None
        self._path_policy = PathPolicy(settings.file_access_roots, settings.max_file_bytes)
        self._vision = VisionLocator(settings)
        self._resolver = LocatorResolver(self._vision, vision_target=self._vision_source)
        for page in self._pages.values():
            self._driver.attach_dialogs(page, self)

    async def _locator_context(self) -> LocatorContext:
        page = await self._require_page()
        self._driver.attach_dialogs(page, self)
        if self._active_frame is None:
            return self._driver.locator_context(page)
        self._driver.validate_frame(page, self._active_frame)
        return self._driver.locator_context(page, self._active_frame)

    async def _vision_source(
        self, context: LocatorContext
    ) -> tuple[ScreenshotSource, VisionRegion | None]:
        page = await self._require_page()
        return await self._driver.vision_target(page, self._active_frame)

    async def hover(self, *, locator: LocatorSpec) -> dict[str, Any]:
        """Наводит указатель мыши на элемент.

        Args:
            locator: DOM- или визуальное описание элемента.

        Returns:
            Состояние браузера после наведения.

        Raises:
            BrowserMcpError: Если элемент не найден или действие недоступно.
        """
        async with self._lock, translate_errors("наведение на элемент"):
            context = await self._locator_context()
            resolution = await self._resolver.resolve(
                context,
                locator,
                self.settings.action_timeout_ms,
            )
            if resolution.locator is not None:
                page = await self._require_page()
                await self._move_cursor_to_locator(page, resolution.locator)
                await resolution.locator.hover(timeout=self.settings.action_timeout_ms)
            else:
                page = await self._require_page()
                point = self._require_point(resolution)
                await self._move_cursor(page, *point)
                await self._driver.mouse_move(page, *point)
            return await self._status_unlocked()

    async def drag(
        self,
        *,
        source: LocatorSpec,
        target: LocatorSpec,
    ) -> dict[str, Any]:
        """Перетаскивает элемент из источника в цель.

        Args:
            source: Описание исходного элемента.
            target: Описание элемента-приёмника.

        Returns:
            Состояние браузера после перетаскивания.

        Raises:
            BrowserMcpError: Если один из элементов не найден или исчез.
        """
        async with self._lock, translate_errors("перетаскивание элемента"):
            context = await self._locator_context()
            source_resolution = await self._resolver.resolve(
                context,
                source,
                self.settings.action_timeout_ms,
            )
            target_resolution = await self._resolver.resolve(
                context,
                target,
                self.settings.action_timeout_ms,
            )
            page = await self._require_page()
            timeout = self.settings.action_timeout_ms / 1000.0
            if source_resolution.locator is not None and target_resolution.locator is not None:
                await human_drag(
                    page,
                    source_resolution.locator,
                    target_resolution.locator,
                    timeout=timeout,
                )
                await self._move_cursor_to_locator(page, target_resolution.locator)
            else:
                source_point = await self._resolution_point(page, source_resolution)
                target_point = await self._resolution_point(page, target_resolution)
                dx = int(target_point[0] - source_point[0])
                dy = int(target_point[1] - source_point[1])
                await human_drag_offset(
                    page,
                    int(source_point[0]),
                    int(source_point[1]),
                    dx,
                    dy,
                )
                await self._move_cursor(page, *target_point)
            return await self._status_unlocked()

    async def drag_offset(
        self,
        *,
        x: int,
        y: int,
        dx: int,
        dy: int = 0,
    ) -> dict[str, Any]:
        """Перетаскивает ползунок из точки на заданное смещение.

        Args:
            x: координата X точки нажатия.
            y: координата Y точки нажатия.
            dx: смещение по X.
            dy: смещение по Y.

        Returns:
            Состояние браузера после перетаскивания.
        """
        async with self._lock, translate_errors("перетаскивание на смещение"):
            page = await self._require_page()
            await self._driver.drag_offset(page, x, y, dx, dy)
            await self._move_cursor(page, x + dx, y + dy)
            return await self._status_unlocked()

    async def captcha_detect(self) -> dict[str, Any]:
        """Определяет вендора и состояние капчи на активной странице.

        Returns:
            Сведения о найденной капче или ``None``.
        """
        async with self._lock, translate_errors("определение капчи"):
            page = await self._require_page()
            info = await detect_captcha(page)
            return {
                "captcha": (
                    None
                    if info is None
                    else {"vendor": info.vendor.value, "state": info.state.value}
                )
            }

    async def captcha_solve_turnstile(
        self,
        *,
        timeout_ms: int = 15_000,
    ) -> dict[str, Any]:
        """Пытается пройти Cloudflare Turnstile человеко-подобным кликом.

        Args:
            timeout_ms: Максимальное время ожидания решения в миллисекундах.

        Returns:
            Состояние браузера и флаг успешного решения.
        """
        async with self._lock, translate_errors("решение Turnstile"):
            page = await self._require_page()
            solved = await solve_cf_turnstile(page, timeout=timeout_ms / 1000.0)
            status = await self._status_unlocked()
            status["solved"] = solved
            return status

    async def upload(
        self,
        *,
        locator: LocatorSpec,
        file_paths: list[str],
    ) -> dict[str, Any]:
        """Загружает разрешённые локальные файлы в элемент выбора файла.

        Args:
            locator: Описание input-элемента типа file.
            file_paths: Непустой список путей внутри разрешённых корней.

        Returns:
            Состояние браузера и список загружаемых файлов.

        Raises:
            BrowserMcpError: Если загрузки запрещены, файл не проходит политику
                или locator не является DOM-элементом.
        """
        async with self._lock, translate_errors("загрузка файлов"):
            if not self.settings.allow_uploads:
                raise BrowserMcpError("Загрузка файлов отключена настройками сервера.")
            if not self.settings.file_access_roots:
                raise BrowserMcpError("Для загрузки файлов требуется настроить file_access_roots.")
            if not file_paths:
                raise BrowserMcpError("Список загружаемых файлов не может быть пустым.")
            context = await self._locator_context()
            resolution = await self._resolver.resolve(
                context,
                locator,
                self.settings.action_timeout_ms,
            )
            if resolution.locator is None:
                raise BrowserMcpError("Для загрузки файлов требуется DOM-локатор.")
            paths = [self._path_policy.resolve_input(value) for value in file_paths]
            await resolution.locator.set_input_files(
                [str(path) for path in paths],
                timeout=self.settings.action_timeout_ms,
            )
            status = await self._status_unlocked()
            status["uploaded_files"] = [str(path) for path in paths]
            return status

    async def download(
        self,
        *,
        locator: LocatorSpec,
        file_name: str | None = None,
        timeout_ms: int = 30000,
    ) -> dict[str, Any]:
        """Сохраняет файл, скачивание которого запускает элемент.

        Args:
            locator: Описание ссылки или кнопки скачивания.
            file_name: Безопасное имя выходного файла или None для suggested_filename.
            timeout_ms: Таймаут ожидания и завершения скачивания.

        Returns:
            Путь, предложенное браузером имя и размер сохранённого файла.

        Raises:
            BrowserMcpError: Если скачивания запрещены, имена небезопасны,
                файл превышает лимит или операция завершилась ошибкой.
        """
        async with self._lock, translate_errors("скачивание файла"):
            if not self.settings.accept_downloads:
                raise BrowserMcpError("Скачивание файлов отключено настройками сервера.")
            if timeout_ms < 1:
                raise BrowserMcpError("Таймаут скачивания должен быть больше нуля.")
            page = await self._require_page()
            self._driver.attach_dialogs(page, self)
            context = await self._locator_context()
            resolution = await self._resolver.resolve(
                context,
                locator,
                self.settings.action_timeout_ms,
            )
            directory = ensure_dir(self.settings.effective_download_dir)

            async def trigger() -> None:
                if resolution.locator is not None:
                    await resolution.locator.click(timeout=self.settings.action_timeout_ms)
                else:
                    point = self._require_point(resolution)
                    await self._driver.mouse_click(page, *point, button="left")

            artifact = await self._driver.expect_download(page, trigger, timeout_ms)
            failure = await artifact.failure()
            if failure is not None:
                raise BrowserMcpError("Браузер не смог завершить скачивание файла.")
            suggested_name = artifact.suggested_name
            path = self._path_policy.resolve_output(
                file_name if file_name is not None else suggested_name,
                directory,
            )
            if path.exists():
                raise BrowserMcpError("Выходной файл уже существует; перезапись запрещена.")
            await artifact.save_as(path)
            try:
                size = path.stat().st_size
            except OSError as exc:
                raise BrowserMcpError("Не удалось проверить сохранённый файл.") from exc
            if size > self.settings.max_file_bytes:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    raise BrowserMcpError(
                        "Скачанный файл превышает лимит, и его не удалось удалить."
                    ) from exc
                raise BrowserMcpError("Скачанный файл превышает разрешённый размер.")
            saved = DownloadArtifact(path=path, suggested_name=suggested_name, size_bytes=size)
            return {
                "path": str(saved.path),
                "suggested_name": saved.suggested_name,
                "size_bytes": saved.size_bytes,
            }

    async def handle_dialog(
        self,
        *,
        action: Literal["accept", "dismiss"],
        prompt_text: str | None = None,
    ) -> dict[str, Any]:
        """Задаёт действие для последующих JavaScript-диалогов.

        Args:
            action: Принять или отклонить диалог.
            prompt_text: Текст ответа для accept; для dismiss игнорируется.

        Returns:
            Состояние браузера и вооружённое действие.

        Raises:
            BrowserMcpError: Если действие не поддерживается.
        """
        async with self._lock, translate_errors("настройка обработки диалогов"):
            if action not in {"accept", "dismiss"}:
                raise BrowserMcpError("Действие с диалогом должно быть accept или dismiss.")
            page = await self._require_page()
            self._driver.attach_dialogs(page, self)
            self._dialog_action = action
            self._dialog_text = prompt_text if action == "accept" else None
            status = await self._status_unlocked()
            status["dialog_action"] = action
            return status

    async def select_frame(
        self,
        *,
        selector: str | None = None,
        name: str | None = None,
        url: str | None = None,
    ) -> dict[str, Any]:
        """Выбирает фрейм для последующих действий или сбрасывает выбор при всех None.

        Args:
            selector: CSS-селектор элемента iframe.
            name: Точное имя фрейма.
            url: Подстрока URL фрейма. Если все критерии None, выбор сбрасывается.

        Returns:
            Состояние браузера и описание выбранного фрейма.

        Raises:
            BrowserMcpError: Если задано несколько критериев, фрейм не найден
                или критериев соответствует несколько фреймов.
        """
        async with self._lock, translate_errors("выбор фрейма"):
            criteria = [selector, name, url]
            if sum(value is not None for value in criteria) > 1:
                raise BrowserMcpError("Для выбора фрейма укажите только один критерий.")
            if all(value is None for value in criteria):
                self._active_frame = None
                status = await self._status_unlocked()
                status["frame"] = None
                return status
            page = await self._require_page()
            self._driver.attach_dialogs(page, self)
            info = await self._driver.select_frame(page, selector=selector, name=name, url=url)
            if info is None:
                raise BrowserMcpError(
                    "Фрейм не найден или критерий соответствует нескольким фреймам."
                )
            self._active_frame = info.handle
            status = await self._status_unlocked()
            status["frame"] = {"name": info.name, "url": info.url}
            return status

    async def locator_resolve(
        self,
        *,
        locator: LocatorSpec,
        timeout_ms: int = 5000,
    ) -> dict[str, Any]:
        """Разрешает локатор и возвращает метаданные выбранной стратегии.

        Args:
            locator: DOM- или визуальное описание элемента.
            timeout_ms: Общий таймаут разрешения.

        Returns:
            Стратегию, признак fallback и центр точки для визуального совпадения.

        Raises:
            BrowserMcpError: Если локатор не удалось однозначно разрешить.
        """
        async with self._lock, translate_errors("разрешение локатора"):
            context = await self._locator_context()
            resolution = await self._resolver.resolve(context, locator, timeout_ms)
            result: dict[str, Any] = {
                "strategy": resolution.strategy,
                "healed": resolution.healed,
                "point": None,
            }
            if resolution.point is not None:
                result["point"] = {"x": resolution.point[0], "y": resolution.point[1]}
            return result

    async def vision_locate(
        self,
        *,
        text: str,
        region: VisionRegion | None = None,
        min_confidence: float = 0.6,
    ) -> dict[str, Any]:
        """Ищет текст на снимке активной страницы с помощью локального OCR.

        Args:
            text: Искомый фрагмент текста.
            region: Область поиска в координатах снимка или None.
            min_confidence: Минимальная уверенность распознавания от 0 до 1.

        Returns:
            Координаты, размер, уверенность и распознанный текст.

        Raises:
            BrowserMcpError: Если OCR отключён, не настроен или текст не найден.
        """
        async with self._lock, translate_errors("визуальный поиск текста"):
            page = await self._require_page()
            self._driver.attach_dialogs(page, self)
            source, frame_region = await self._driver.vision_target(page, self._active_frame)
            match = await self._vision.locate_text(
                source, text, region or frame_region, min_confidence
            )
            return {
                "x": match.x,
                "y": match.y,
                "width": match.width,
                "height": match.height,
                "confidence": match.confidence,
                "text": match.text,
            }

    async def web_search(
        self,
        *,
        query: str,
        engine: Literal["duckduckgo", "bing"] = "duckduckgo",
        limit: int = 5,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Открывает фиксированный поисковый URL и разбирает текущий DOM.

        Args:
            query: Непустой поисковый запрос.
            engine: Поисковая система duckduckgo или bing.
            limit: Максимальное количество возвращаемых результатов.
            new_tab: Выполнить поиск в новой вкладке вместо активной.

        Returns:
            Движок, запрос, текущий URL и список title/url/snippet.

        Raises:
            BrowserMcpError: Если URL запрещён политикой, лимит некорректен
                или страница не содержит ожидаемую выдачу.
        """
        async with self._lock, translate_errors("веб-поиск"):
            if limit < 1:
                raise BrowserMcpError("Лимит результатов поиска должен быть больше нуля.")
            url = self.policy.validate(build_search_url(engine, query))
            page = await self._require_page()
            self._driver.attach_dialogs(page, self)
            if new_tab:
                page = await self._driver.new_page()
                self._register_page(page)
            await self._navigate_unlocked(url)
            html = await self._driver.content(page)
            results = parse_duckduckgo(html) if engine == "duckduckgo" else parse_bing(html)
            return {
                "engine": engine,
                "query": query.strip(),
                "url": self._driver.url(page),
                "results": results[:limit],
            }

    async def discover_links(
        self,
        *,
        selector: str = "body",
        limit: int = 50,
        same_domain_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Извлекает HTTP(S)-ссылки из выбранной области страницы.

        Args:
            selector: CSS-селектор контейнера со ссылками.
            limit: Максимальное количество уникальных ссылок.
            same_domain_only: Оставлять только ссылки на домен активной страницы.

        Returns:
            Список словарей с текстом, абсолютным URL и title ссылки.

        Raises:
            BrowserMcpError: Если лимит некорректен или DOM вернул неожиданные данные.
        """
        async with self._lock, translate_errors("поиск ссылок"):
            if limit < 1:
                raise BrowserMcpError("Лимит ссылок должен быть больше нуля.")
            if not selector.strip():
                raise BrowserMcpError("Селектор контейнера ссылок не может быть пустым.")
            context = await self._locator_context()
            page = await self._require_page()
            anchors = context.locator(selector).locator("a[href]")
            raw_links = await anchors.evaluate_all(_LINK_SCRIPT)
            if not isinstance(raw_links, list):
                raise BrowserMcpError("DOM вернул некорректный список ссылок.")
            current_host = self._hostname(self._driver.url(page))
            results: list[dict[str, Any]] = []
            seen: set[str] = set()
            for item in raw_links:
                if not isinstance(item, dict):
                    raise BrowserMcpError("DOM вернул некорректное описание ссылки.")
                url = item.get("url")
                if not isinstance(url, str):
                    raise BrowserMcpError("DOM вернул ссылку без строкового URL.")
                host = self._hostname(url)
                if host is None:
                    continue
                if same_domain_only and host != current_host:
                    continue
                if url in seen:
                    continue
                seen.add(url)
                results.append(
                    {
                        "text": str(item.get("text") or ""),
                        "url": url,
                        "title": str(item.get("title") or ""),
                    }
                )
                if len(results) >= limit:
                    break
            return results

    async def _resolution_point(
        self,
        page: TabHandle,
        resolution: LocatorResolution,
    ) -> tuple[float, float]:
        if resolution.point is not None:
            return resolution.point
        if resolution.locator is None:
            raise BrowserMcpError("Не удалось определить координаты элемента.")
        box = await resolution.locator.bounding_box()
        if box is None:
            raise BrowserMcpError("Элемент не имеет видимой области для перетаскивания.")
        return (box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)

    @staticmethod
    def _require_point(resolution: LocatorResolution) -> tuple[float, float]:
        if resolution.point is None:
            raise BrowserMcpError("Визуальный локатор не вернул координаты.")
        return resolution.point

    @staticmethod
    def _hostname(url: str) -> str | None:
        try:
            parsed = urlsplit(url)
            hostname = parsed.hostname
        except ValueError:
            return None
        if parsed.scheme not in {"http", "https"} or hostname is None:
            return None
        try:
            return hostname.encode("idna").decode("ascii").casefold().rstrip(".")
        except UnicodeError:
            return None


__all__ = ["BrowserCapabilitiesMixin", "PlaywrightCapabilitiesMixin"]

PlaywrightCapabilitiesMixin = BrowserCapabilitiesMixin
