"""Валидация расширенных браузерных операций."""

from __future__ import annotations

from typing import Any, Literal

from browser_stealth_mcp.browser.adapter import BrowserAdapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import AssertionSpec, LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError


class BrowserCapabilities:
    """Проверяет параметры новых возможностей и делегирует их адаптеру."""

    def __init__(self, adapter: BrowserAdapter, settings: Settings) -> None:
        self.adapter = adapter
        self.settings = settings

    async def hover(self, *, locator: LocatorSpec) -> dict[str, Any]:
        """Наводит указатель на элемент.

        Args:
            locator: DOM- или семантическое описание элемента.

        Returns:
            Состояние браузера и активной вкладки.
        """
        return await self.adapter.hover(locator=locator)

    async def drag(
        self,
        *,
        source: LocatorSpec,
        target: LocatorSpec,
    ) -> dict[str, Any]:
        """Перетаскивает элемент из источника в цель.

        Args:
            source: Локатор перетаскиваемого элемента.
            target: Локатор области назначения.

        Returns:
            Состояние браузера и активной вкладки.
        """
        return await self.adapter.drag(source=source, target=target)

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
            Состояние браузера и активной вкладки.
        """
        return await self.adapter.drag_offset(x=x, y=y, dx=dx, dy=dy)

    async def captcha_detect(self) -> dict[str, Any]:
        """Определяет вендора и состояние капчи на активной странице.

        Returns:
            Сведения о найденной капче или ``None``.
        """
        return await self.adapter.captcha_detect()

    async def captcha_solve_turnstile(self, *, timeout_ms: int = 15_000) -> dict[str, Any]:
        """Пытается пройти Cloudflare Turnstile человеко-подобным кликом.

        Args:
            timeout_ms: Максимальное время ожидания решения в миллисекундах.

        Returns:
            Состояние браузера и флаг успешного решения.
        """
        return await self.adapter.captcha_solve_turnstile(timeout_ms=timeout_ms)

    async def upload(
        self,
        *,
        locator: LocatorSpec,
        file_paths: list[str],
    ) -> dict[str, Any]:
        """Загружает разрешённые файлы в input[type=file].

        Args:
            locator: Локатор поля загрузки файла.
            file_paths: Пути к файлам из настроенных разрешённых каталогов.

        Returns:
            Сведения о загруженных файлах без их содержимого.
        """
        if not self.settings.allow_uploads:
            raise BrowserMcpError("Загрузка файлов отключена настройкой allow_uploads.")
        if not self.settings.file_access_roots:
            raise BrowserMcpError("Для загрузки файлов задайте file_access_roots.")
        if not 1 <= len(file_paths) <= 20 or any(not path.strip() for path in file_paths):
            raise BrowserMcpError("file_paths должен содержать от 1 до 20 непустых путей.")
        return await self.adapter.upload(locator=locator, file_paths=file_paths)

    async def download(
        self,
        *,
        locator: LocatorSpec,
        file_name: str | None = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        """Нажимает элемент и сохраняет появившуюся загрузку.

        Args:
            locator: Локатор элемента, запускающего загрузку.
            file_name: Необязательное безопасное имя сохраняемого файла.
            timeout_ms: Тайм-аут ожидания загрузки в миллисекундах.

        Returns:
            Метаданные сохранённого файла.
        """
        if not self.settings.accept_downloads:
            raise BrowserMcpError("Скачивание файлов отключено настройкой accept_downloads.")
        if not 100 <= timeout_ms <= 120_000:
            raise BrowserMcpError("timeout_ms должен быть в диапазоне от 100 до 120000.")
        return await self.adapter.download(
            locator=locator,
            file_name=file_name,
            timeout_ms=timeout_ms,
        )

    async def handle_dialog(
        self,
        *,
        action: Literal["accept", "dismiss"],
        prompt_text: str | None = None,
    ) -> dict[str, Any]:
        """Задаёт действие для следующего диалога браузера.

        Args:
            action: Принять или отклонить диалог.
            prompt_text: Текст ответа для prompt-диалога.

        Returns:
            Подтверждение настройки обработчика диалога.
        """
        return await self.adapter.handle_dialog(action=action, prompt_text=prompt_text)

    async def select_frame(
        self,
        *,
        selector: str | None = None,
        name: str | None = None,
        url: str | None = None,
    ) -> dict[str, Any]:
        """Выбирает frame для последующих действий с элементами.

        Args:
            selector: CSS-селектор iframe.
            name: Атрибут name iframe.
            url: URL или подстрока URL frame.

        Returns:
            Сведения о выбранном frame или основном контексте страницы.
        """
        provided = [value for value in (selector, name, url) if value is not None]
        if len(provided) > 1:
            raise BrowserMcpError("Укажите ровно одно из полей: selector, name или url.")
        if any(not value.strip() for value in provided):
            raise BrowserMcpError("Параметры выбора frame не могут быть пустыми.")
        return await self.adapter.select_frame(selector=selector, name=name, url=url)

    async def locator_resolve(
        self,
        *,
        locator: LocatorSpec,
        timeout_ms: int = 5000,
    ) -> dict[str, Any]:
        """Разрешает локатор и возвращает использованную стратегию.

        Args:
            locator: DOM- или семантическое описание элемента.
            timeout_ms: Тайм-аут поиска элемента в миллисекундах.

        Returns:
            Стратегия поиска, координаты и признак исцеления локатора.
        """
        if not 100 <= timeout_ms <= 120_000:
            raise BrowserMcpError("timeout_ms должен быть в диапазоне от 100 до 120000.")
        return await self.adapter.locator_resolve(locator=locator, timeout_ms=timeout_ms)

    async def vision_locate(
        self,
        *,
        text: str,
        region: VisionRegion | None = None,
        min_confidence: float = 0.6,
    ) -> dict[str, Any]:
        """Ищет текст на скриншоте с помощью локального OCR.

        Args:
            text: Искомый видимый текст.
            region: Необязательная область экрана для поиска.
            min_confidence: Минимальная уверенность распознавания от 0 до 1.

        Returns:
            Координаты, границы и уверенность найденного текста.
        """
        if not text.strip() or len(text) > 200:
            raise BrowserMcpError("text должен содержать от 1 до 200 символов.")
        if not 0.0 <= min_confidence <= 1.0:
            raise BrowserMcpError("min_confidence должен быть в диапазоне от 0 до 1.")
        return await self.adapter.vision_locate(
            text=text,
            region=region,
            min_confidence=min_confidence,
        )

    async def web_search(
        self,
        *,
        query: str,
        engine: Literal["duckduckgo", "bing"] = "duckduckgo",
        limit: int = 5,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Ищет сайты через браузер и возвращает структурированные результаты.

        Args:
            query: Поисковый запрос.
            engine: Поисковая система duckduckgo или bing.
            limit: Максимальное количество результатов.
            new_tab: Открыть результаты в новой вкладке.

        Returns:
            Запрос, поисковая система и список найденных сайтов.
        """
        if not query.strip() or len(query) > 500:
            raise BrowserMcpError("query должен содержать от 1 до 500 символов.")
        if not 1 <= limit <= 20:
            raise BrowserMcpError("limit должен быть в диапазоне от 1 до 20.")
        return await self.adapter.web_search(
            query=query,
            engine=engine,
            limit=limit,
            new_tab=new_tab,
        )

    async def discover_links(
        self,
        *,
        selector: str = "body",
        limit: int = 50,
        same_domain_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Извлекает ссылки из области страницы.

        Args:
            selector: CSS-селектор области, в которой собираются ссылки.
            limit: Максимальное количество ссылок.
            same_domain_only: Оставлять только ссылки текущего домена.

        Returns:
            Ссылки с адресом, текстом и признаком внешнего домена.
        """
        if not selector.strip():
            raise BrowserMcpError("selector не может быть пустым.")
        if not 1 <= limit <= 200:
            raise BrowserMcpError("limit должен быть в диапазоне от 1 до 200.")
        return await self.adapter.discover_links(
            selector=selector,
            limit=limit,
            same_domain_only=same_domain_only,
        )

    async def assert_expectation(self, *, assertion: AssertionSpec) -> dict[str, Any]:
        """Проверяет явное ожидание о состоянии страницы.

        Args:
            assertion: Вид проверки, локатор и ожидаемое значение.

        Returns:
            Подтверждение выполненной проверки.
        """
        return await self.adapter.assert_expectation(assertion=assertion)


__all__ = ["BrowserCapabilities"]
