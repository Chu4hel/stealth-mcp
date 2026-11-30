"""Расширенные возможности PlaywrightAdapter для семантической автоматизации."""

from __future__ import annotations

import asyncio
import weakref
from typing import TYPE_CHECKING, Any, Literal, Protocol
from urllib.parse import urlsplit

from chutils.fs import ensure_dir
from playwright.async_api import BrowserContext, Dialog, Frame, FrameLocator, Page

from browser_stealth_mcp.browser.locators import LocatorContext, LocatorResolution, LocatorResolver
from browser_stealth_mcp.browser.path_policy import PathPolicy
from browser_stealth_mcp.browser.playwright_assertions import PlaywrightAssertionsMixin
from browser_stealth_mcp.browser.playwright_errors import translate_errors
from browser_stealth_mcp.browser.search import build_search_url, parse_bing, parse_duckduckgo
from browser_stealth_mcp.browser.vision import VisionLocator
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import DownloadArtifact

if TYPE_CHECKING:

    class _CapabilityHost(Protocol):
        settings: Settings
        policy: URLPolicy
        _lock: asyncio.Lock
        _pages: dict[str, Page]
        _active_tab_id: str | None

        async def _require_page(self) -> Page: ...

        async def _status_unlocked(self) -> dict[str, Any]: ...

        async def _navigate_unlocked(self, url: str) -> None: ...

        def _register_page(self, page: Page) -> None: ...

else:

    class _CapabilityHost:
        pass


_LINK_SCRIPT = """anchors => anchors.map(anchor => ({
    text: (anchor.innerText || anchor.textContent || '').trim(),
    url: anchor.href,
    title: anchor.getAttribute('title') || ''
}))"""


class PlaywrightCapabilitiesMixin(PlaywrightAssertionsMixin, _CapabilityHost):
    """Реализует операции, интегрируемые в существующий PlaywrightAdapter."""

    def _init_capabilities(self, settings: Settings) -> None:
        self._active_frame: Frame | FrameLocator | None = None
        self._dialog_action: Literal["accept", "dismiss"] = "dismiss"
        self._dialog_text: str | None = None
        self._path_policy = PathPolicy(settings.file_access_roots, settings.max_file_bytes)
        self._vision = VisionLocator(settings)
        self._resolver = LocatorResolver(self._vision)
        self._dialog_pages: weakref.WeakSet[Page] = weakref.WeakSet()
        self._dialog_contexts: weakref.WeakSet[BrowserContext] = weakref.WeakSet()
        for page in self._pages.values():
            self._attach_dialog_listener(page)

    async def _locator_context(self) -> LocatorContext:
        page = await self._require_page()
        self._attach_dialog_listener(page)
        if self._active_frame is None:
            return page
        if isinstance(self._active_frame, Frame):
            if self._active_frame.page is not page:
                raise BrowserMcpError("Выбранный фрейм принадлежит другой вкладке.")
            if self._active_frame.is_detached():
                raise BrowserMcpError("Выбранный фрейм отсоединён от страницы.")
        return self._active_frame

    def _attach_dialog_listener(self, page: Page) -> None:
        if page not in self._dialog_pages:
            self._dialog_pages.add(page)
            page.on("dialog", self._handle_dialog)
        context = page.context
        if context not in self._dialog_contexts:
            self._dialog_contexts.add(context)
            context.on("page", self._on_capability_page)

    def _on_capability_page(self, page: Page) -> None:
        self._attach_dialog_listener(page)

    async def _handle_dialog(self, dialog: Dialog) -> None:
        action = self._dialog_action
        prompt_text = self._dialog_text
        async with translate_errors("обработка диалога браузера"):
            if action == "accept":
                if prompt_text is None:
                    await dialog.accept()
                else:
                    await dialog.accept(prompt_text)
            else:
                await dialog.dismiss()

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
                await resolution.locator.hover(timeout=self.settings.action_timeout_ms)
            else:
                page = await self._require_page()
                point = self._require_point(resolution)
                await page.mouse.move(*point)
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
            if source_resolution.locator is not None and target_resolution.locator is not None:
                await source_resolution.locator.drag_to(
                    target_resolution.locator,
                    timeout=self.settings.action_timeout_ms,
                )
            else:
                page = await self._require_page()
                source_point = await self._resolution_point(page, source_resolution)
                target_point = await self._resolution_point(page, target_resolution)
                await page.mouse.move(*source_point)
                await page.mouse.down()
                try:
                    await page.mouse.move(*target_point, steps=10)
                finally:
                    await page.mouse.up()
            return await self._status_unlocked()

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
            self._attach_dialog_listener(page)
            context = await self._locator_context()
            resolution = await self._resolver.resolve(
                context,
                locator,
                self.settings.action_timeout_ms,
            )
            directory = ensure_dir(self.settings.effective_download_dir)
            async with page.expect_download(timeout=timeout_ms) as download_info:
                if resolution.locator is not None:
                    await resolution.locator.click(timeout=self.settings.action_timeout_ms)
                else:
                    point = self._require_point(resolution)
                    await page.mouse.click(*point)
            artifact = await download_info.value
            failure = await artifact.failure()
            if failure is not None:
                raise BrowserMcpError("Браузер не смог завершить скачивание файла.")
            suggested_name = artifact.suggested_filename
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
            self._attach_dialog_listener(page)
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
            self._attach_dialog_listener(page)
            frame: Frame | None = None
            if selector is not None:
                if not selector.strip():
                    raise BrowserMcpError("Селектор фрейма не может быть пустым.")
                elements = page.locator(selector)
                if await elements.count() != 1:
                    raise BrowserMcpError("Селектор фрейма должен соответствовать одному элементу.")
                element = await elements.element_handle(timeout=self.settings.action_timeout_ms)
                frame = await element.content_frame() if element is not None else None
            elif name is not None:
                matches = [item for item in page.frames if item.name == name]
                if len(matches) == 1:
                    frame = matches[0]
            elif url is not None:
                if not url:
                    raise BrowserMcpError("Критерий URL фрейма не может быть пустым.")
                matches = [item for item in page.frames if url in item.url]
                if len(matches) == 1:
                    frame = matches[0]
            if frame is None or frame.is_detached():
                raise BrowserMcpError(
                    "Фрейм не найден или критерий соответствует нескольким фреймам."
                )
            self._active_frame = frame
            status = await self._status_unlocked()
            status["frame"] = {"name": frame.name, "url": frame.url}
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
            self._attach_dialog_listener(page)
            match = await self._vision.locate_text(page, text, region, min_confidence)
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
        new_tab: bool = True,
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
            self._attach_dialog_listener(page)
            if new_tab:
                page = await page.context.new_page()
                self._register_page(page)
                self._attach_dialog_listener(page)
            await self._navigate_unlocked(url)
            html = await page.content()
            results = parse_duckduckgo(html) if engine == "duckduckgo" else parse_bing(html)
            return {
                "engine": engine,
                "query": query.strip(),
                "url": page.url,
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
            current_host = self._hostname(page.url)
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
        page: Page,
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


__all__ = ["PlaywrightCapabilitiesMixin"]
