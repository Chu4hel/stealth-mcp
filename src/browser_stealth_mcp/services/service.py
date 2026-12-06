"""Сервис инструментов, доступных нейросети через MCP."""

from __future__ import annotations

import inspect
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Literal, cast, get_type_hints

from chutils import setup_logger
from pydantic import TypeAdapter, ValidationError

from browser_stealth_mcp.browser.adapter import BrowserAdapter, ConnectionMode, WaitUntil
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import (
    CookieSpec,
    ExecutionMetadata,
    LocatorSpec,
    OperationEvent,
    OperationObserver,
    StorageKind,
)
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import Screenshot
from browser_stealth_mcp.core.redaction import safe_url

from .capability_service import BrowserCapabilities

logger = setup_logger(__name__, file_logging=False)

OperationHandler = Callable[..., Awaitable[Any]]

_OPERATION_METHODS = {
    "launch": "launch",
    "close": "close",
    "status": "status",
    "navigate": "navigate",
    "snapshot": "snapshot",
    "find": "find",
    "click": "click",
    "type_text": "type_text",
    "press": "press",
    "select_option": "select_option",
    "scroll": "scroll",
    "wait_for": "wait_for",
    "page_kind": "page_kind",
    "cookies_get": "cookies_get",
    "cookies_set": "cookies_set",
    "storage_get": "storage_get",
    "storage_set": "storage_set",
    "extract_text": "extract_text",
    "screenshot": "screenshot",
    "evaluate": "evaluate",
    "new_tab": "new_tab",
    "list_tabs": "list_tabs",
    "select_tab": "select_tab",
    "close_tab": "close_tab",
    "go_back": "go_back",
    "go_forward": "go_forward",
    "reload": "reload",
    "save_profile": "save_profile",
    "load_profile": "load_profile",
    "hover": "capabilities.hover",
    "drag": "capabilities.drag",
    "upload": "capabilities.upload",
    "download": "capabilities.download",
    "handle_dialog": "capabilities.handle_dialog",
    "select_frame": "capabilities.select_frame",
    "locator_resolve": "capabilities.locator_resolve",
    "vision_locate": "capabilities.vision_locate",
    "web_search": "capabilities.web_search",
    "discover_links": "capabilities.discover_links",
    "assert_expectation": "capabilities.assert_expectation",
}


class BrowserService:
    """Валидирует параметры инструментов и делегирует работу браузерному адаптеру."""

    def __init__(
        self,
        adapter: BrowserAdapter,
        settings: Settings | None = None,
        *,
        observer: OperationObserver | None = None,
    ) -> None:
        self.adapter = adapter
        self.settings = settings or Settings()
        self.observer = observer
        self.capabilities = BrowserCapabilities(adapter, self.settings)

    @property
    def operation_names(self) -> tuple[str, ...]:
        return tuple(_OPERATION_METHODS)

    def prepare_operation(
        self,
        operation: str,
        arguments: dict[str, Any],
    ) -> tuple[OperationHandler, dict[str, Any]]:
        """Проверяет имя операции и её аргументы, не выполняя браузерное действие.

        Args:
            operation: Имя операции из allowlist сервиса.
            arguments: Аргументы операции для привязки к сигнатуре и проверки типов.

        Returns:
            Кортеж из метода операции и проверенных аргументов с применёнными значениями
            по умолчанию.
        """
        method_name = _OPERATION_METHODS.get(operation)
        if method_name is None:
            raise BrowserMcpError(
                f"Неизвестная операция {operation!r}. Доступные операции: "
                f"{', '.join(self.operation_names)}."
            )
        target: Any = self
        for part in method_name.split("."):
            target = getattr(target, part)
        method = cast(OperationHandler, target)
        signature = inspect.signature(method)
        unknown = sorted(set(arguments) - set(signature.parameters))
        if unknown:
            raise BrowserMcpError(
                f"Неизвестные аргументы операции {operation}: {', '.join(unknown)}."
            )
        try:
            bound = signature.bind(**arguments)
        except TypeError as exc:
            raise BrowserMcpError(f"Некорректные аргументы операции {operation}: {exc}") from exc
        bound.apply_defaults()
        hints = get_type_hints(method)
        prepared: dict[str, Any] = {}
        for name, value in bound.arguments.items():
            annotation = hints.get(name)
            if annotation is None:
                prepared[name] = value
                continue
            try:
                prepared[name] = TypeAdapter(annotation).validate_python(value)
            except ValidationError as exc:
                details = "; ".join(
                    f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
                    for error in exc.errors(
                        include_url=False,
                        include_context=False,
                        include_input=False,
                    )
                )
                raise BrowserMcpError(
                    f"Некорректный тип аргумента {name} операции {operation}: {details}"
                ) from None
        return method, prepared

    async def execute(
        self,
        operation: str,
        arguments: dict[str, Any],
        *,
        metadata: ExecutionMetadata | None = None,
    ) -> Any:
        """Проверяет, выполняет и наблюдаемым образом фиксирует операцию.

        Args:
            operation: Имя операции из allowlist сервиса.
            arguments: Аргументы операции, проходящие проверку сигнатуры и типов.
            metadata: Идентификаторы задачи, сценария или трассы.

        Returns:
            Результат, возвращённый выбранным методом браузерного адаптера.
        """
        started_at = time.time()
        started = time.perf_counter()
        resolved_metadata = metadata or ExecutionMetadata()
        if resolved_metadata.trace_id is None:
            resolved_metadata = ExecutionMetadata(
                trace_id=uuid.uuid4().hex,
                task_id=resolved_metadata.task_id,
                scenario_id=resolved_metadata.scenario_id,
                run_id=resolved_metadata.run_id,
                step_id=resolved_metadata.step_id,
            )
        try:
            method, prepared = self.prepare_operation(operation, arguments)
            result = await method(**prepared)
        except BaseException as exc:
            await self._observe(
                OperationEvent(
                    operation=operation,
                    status="error",
                    started_at=started_at,
                    duration_ms=(time.perf_counter() - started) * 1000,
                    error_type=type(exc).__name__,
                    safe_url=safe_url(str(arguments.get("url"))) if arguments.get("url") else None,
                    metadata=resolved_metadata,
                )
            )
            raise
        await self._observe(
            OperationEvent(
                operation=operation,
                status="success",
                started_at=started_at,
                duration_ms=(time.perf_counter() - started) * 1000,
                error_type=None,
                safe_url=safe_url(str(arguments.get("url"))) if arguments.get("url") else None,
                metadata=resolved_metadata,
            )
        )
        return result

    async def _observe(self, event: OperationEvent) -> None:
        if self.observer is None:
            return
        try:
            await self.observer.observe(event)
        except Exception:
            logger.warning("Не удалось сохранить событие трассировки.", exc_info=True)

    async def launch(
        self,
        url: str | None = None,
        *,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> dict[str, Any]:
        """Запускает браузер и при необходимости открывает указанный URL.

        Args:
            url: URL для начальной навигации; None оставляет стартовую страницу без изменений.
            connection_mode: Режим launch, attach или auto; None использует настройку сервера.
            cdp_endpoint: Явный CDP-адрес для подключения к существующему браузеру.

        Returns:
            Статус запуска и параметры активного браузерного подключения.
        """
        return await self.adapter.launch(
            url,
            connection_mode=connection_mode,
            cdp_endpoint=cdp_endpoint,
        )

    async def close(self) -> dict[str, Any]:
        """Закрывает браузер.

        Returns:
            Статус завершения работы браузера.
        """
        return await self.adapter.close()

    async def status(self) -> dict[str, Any]:
        """Возвращает текущее состояние браузера.

        Returns:
            Состояние подключения, активной вкладки и браузера.
        """
        return await self.adapter.status()

    async def navigate(
        self,
        url: str,
        *,
        wait_until: WaitUntil = "domcontentloaded",
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Переходит на указанный URL, при необходимости в новой вкладке.

        Args:
            url: HTTP(S)-URL назначения.
            wait_until: Событие загрузки, после которого завершается навигация.
            new_tab: Открыть URL в новой вкладке вместо активной.

        Returns:
            Состояние навигации и сведения об активной вкладке.
        """
        return await self.adapter.navigate(url, wait_until=wait_until, new_tab=new_tab)

    async def snapshot(self, *, max_nodes: int, text_limit: int) -> dict[str, Any]:
        """Возвращает снимок структуры страницы с ограничением размера.

        Args:
            max_nodes: Максимальное количество включаемых узлов.
            text_limit: Максимальное количество символов текста в узлах.

        Returns:
            Структурированный снимок интерактивных элементов страницы.
        """
        if not 1 <= max_nodes <= 500:
            raise BrowserMcpError("max_nodes должен быть в диапазоне от 1 до 500.")
        if not 10 <= text_limit <= 5000:
            raise BrowserMcpError("text_limit должен быть в диапазоне от 10 до 5000.")
        return await self.adapter.snapshot(max_nodes=max_nodes, text_limit=text_limit)

    async def find(
        self,
        *,
        text: str | None,
        role: str | None,
        selector: str | None,
        exact: bool,
        limit: int,
    ) -> list[dict[str, Any]]:
        """Находит элементы страницы по заданным критериям.

        Args:
            text: Текст или подстрока для поиска.
            role: ARIA-роль элемента.
            selector: CSS-селектор элемента.
            exact: Требовать точного совпадения текста.
            limit: Максимальное количество возвращаемых элементов.

        Returns:
            Найденные элементы с описанием и селекторами.
        """
        if text is None and role is None and selector is None:
            raise BrowserMcpError("Укажите хотя бы один критерий: text, role или selector.")
        if not 1 <= limit <= 100:
            raise BrowserMcpError("limit должен быть в диапазоне от 1 до 100.")
        return await self.adapter.find(
            text=text,
            role=role,
            selector=selector,
            exact=exact,
            limit=limit,
        )

    async def click(
        self,
        *,
        selector: str | None,
        x: int | None,
        y: int | None,
        button: Literal["left", "right", "middle"],
        fallback_locator: LocatorSpec | None = None,
        dialog_action: Literal["accept", "dismiss"] | None = None,
        dialog_text: str | None = None,
    ) -> dict[str, Any]:
        """Нажимает элемент по селектору или указанным координатам.

        Args:
            selector: CSS-селектор нажимаемого элемента.
            x: Абсцисса точки нажатия относительно страницы.
            y: Ордината точки нажатия относительно страницы.
            button: Кнопка мыши для нажатия.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.
            dialog_action: Действие с диалогом, который может появиться во время клика.
            dialog_text: Текст ответа для prompt-диалога.

        Returns:
            Статус выполненного нажатия.
        """
        if selector is None and (x is None or y is None):
            raise BrowserMcpError("Укажите selector или обе координаты x и y.")
        if (x is None) != (y is None):
            raise BrowserMcpError("Координаты x и y должны быть указаны вместе.")
        if x is not None and (x < 0 or y is None or y < 0):
            raise BrowserMcpError("Координаты не могут быть отрицательными.")
        return await self.adapter.click(
            selector=selector,
            x=x,
            y=y,
            button=button,
            fallback_locator=fallback_locator,
            dialog_action=dialog_action,
            dialog_text=dialog_text,
        )

    async def type_text(
        self,
        *,
        selector: str,
        text: str,
        clear: bool,
        humanize: bool | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Вводит текст в элемент, при необходимости очищая его.

        Args:
            selector: CSS-селектор поля ввода.
            text: Вводимый текст.
            clear: Очистить поле перед вводом.
            humanize: Имитировать человеческий ввод; None использует настройку сервера.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус выполненного ввода текста.
        """
        if not selector.strip():
            raise BrowserMcpError("selector не может быть пустым.")
        if len(text) > 100_000:
            raise BrowserMcpError("Текст не может превышать 100000 символов.")
        return await self.adapter.type_text(
            selector=selector,
            text=text,
            clear=clear,
            humanize=humanize,
            fallback_locator=fallback_locator,
        )

    async def press(
        self,
        *,
        selector: str,
        key: str,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Нажимает указанную клавишу на элементе.

        Args:
            selector: CSS-селектор элемента.
            key: Название клавиши или сочетание в формате Playwright.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус выполненного нажатия клавиши.
        """
        if not selector.strip() or not key.strip():
            raise BrowserMcpError("selector и key не могут быть пустыми.")
        if len(key) > 50:
            raise BrowserMcpError("Название клавиши не может превышать 50 символов.")
        return await self.adapter.press(
            selector=selector,
            key=key,
            fallback_locator=fallback_locator,
        )

    async def select_option(
        self,
        *,
        selector: str,
        value: str | None,
        label: str | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Выбирает значение элемента по значению или подписи.

        Args:
            selector: CSS-селектор элемента select.
            value: Значение атрибута value выбранного option.
            label: Видимая подпись выбранного option.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус выбора option.
        """
        if (value is None) == (label is None):
            raise BrowserMcpError("Укажите ровно одно из полей: value или label.")
        return await self.adapter.select_option(
            selector=selector,
            value=value,
            label=label,
            fallback_locator=fallback_locator,
        )

    async def scroll(self, *, x: int | None, y: int | None) -> dict[str, Any]:
        """Прокручивает страницу на указанные смещения.

        Args:
            x: Горизонтальное смещение; None сохраняет текущую координату.
            y: Вертикальное смещение; None сохраняет текущую координату.

        Returns:
            Статус выполненной прокрутки.
        """
        return await self.adapter.scroll(x=x, y=y)

    async def wait_for(
        self,
        *,
        selector: str | None,
        text: str | None,
        timeout_ms: int | None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Ожидает появления селектора или текста на странице.

        Args:
            selector: CSS-селектор ожидаемого элемента.
            text: Текст ожидаемого элемента.
            timeout_ms: Тайм-аут ожидания в миллисекундах; None использует настройку адаптера.
            fallback_locator: Семантический локатор на случай изменения CSS-селектора.

        Returns:
            Статус успешного ожидания.
        """
        if (selector is None) == (text is None):
            raise BrowserMcpError("Укажите ровно одно из полей: selector или text.")
        if timeout_ms is not None and not 100 <= timeout_ms <= 120_000:
            raise BrowserMcpError("timeout_ms должен быть в диапазоне от 100 до 120000.")
        return await self.adapter.wait_for(
            selector=selector,
            text=text,
            timeout_ms=timeout_ms,
            fallback_locator=fallback_locator,
        )

    async def page_kind(self) -> dict[str, Any]:
        """Определяет вид активной страницы.

        Returns:
            Вид страницы (ok/challenge/blocked/empty), адрес, заголовок и признаки.
        """
        return await self.adapter.page_kind()

    async def cookies_get(self, *, urls: list[str] | None = None) -> dict[str, Any]:
        """Возвращает cookies контекста.

        Args:
            urls: Адреса для фильтра. Без них — cookies активной вкладки.

        Returns:
            Количество и список cookies.
        """
        return await self.adapter.cookies_get(urls=urls)

    async def cookies_set(self, *, cookies: list[CookieSpec]) -> dict[str, Any]:
        """Записывает cookies в контекст.

        Args:
            cookies: Cookies с обязательным domain или url.

        Returns:
            Сколько cookies записано.
        """
        return await self.adapter.cookies_set(cookies=cookies)

    async def storage_get(
        self,
        *,
        kind: StorageKind = "local",
        key: str | None = None,
    ) -> dict[str, Any]:
        """Читает localStorage или sessionStorage активной вкладки.

        Args:
            kind: Вид хранилища.
            key: Конкретный ключ или все записи.

        Returns:
            Вид хранилища и найденные записи.
        """
        return await self.adapter.storage_get(kind=kind, key=key)

    async def storage_set(
        self,
        *,
        values: dict[str, str],
        kind: StorageKind = "local",
    ) -> dict[str, Any]:
        """Записывает значения в localStorage или sessionStorage.

        Args:
            values: Пары «ключ — значение».
            kind: Вид хранилища.

        Returns:
            Вид хранилища и количество записанных записей.
        """
        return await self.adapter.storage_set(values=values, kind=kind)

    async def extract_text(self, *, max_chars: int) -> dict[str, Any]:
        """Извлекает текст страницы с ограничением количества символов.

        Args:
            max_chars: Максимальное количество символов извлекаемого текста.

        Returns:
            Видимый текст страницы и признак ограничения результата.
        """
        if max_chars < 100:
            raise BrowserMcpError("max_chars должен быть не меньше 100.")
        return await self.adapter.extract_text(max_chars=max_chars)

    async def screenshot(
        self,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
        selector: str | None = None,
        freeze: bool = False,
    ) -> Screenshot:
        """Создаёт снимок экрана страницы или элемента в указанном формате.

        Args:
            full_page: Захватить всю высоту страницы вместо видимой области.
            image_format: Формат изображения PNG или JPEG.
            selector: CSS-селектор элемента, по которому обрезать снимок.
            freeze: Приостановить анимации на время снимка.

        Returns:
            Данные снимка экрана и выбранный формат изображения.
        """
        return await self.adapter.screenshot(
            full_page=full_page,
            image_format=image_format,
            selector=selector,
            freeze=freeze,
        )

    async def canvas_frames(
        self,
        *,
        selector: str,
        count: int = 8,
        interval_ms: int = 250,
        merge: Literal["none", "median"] = "median",
        ascii_width: int = 96,
    ) -> dict[str, Any]:
        """Снимает кадры WebGL-канваса внутри кадра отрисовки.

        Args:
            selector: CSS-селектор канваса.
            count: Сколько кадров снять.
            interval_ms: Минимальный интервал между кадрами.
            merge: Объединение кадров медианой или без него.
            ascii_width: Ширина ASCII-представления кадра.

        Returns:
            Число кадров, размер, пути к файлам и ASCII-вид объединённого кадра.
        """
        return await self.adapter.canvas_frames(
            selector=selector,
            count=count,
            interval_ms=interval_ms,
            merge=merge,
            ascii_width=ascii_width,
        )

    async def evaluate(self, script: str) -> Any:
        """Выполняет JavaScript-код в контексте страницы.

        Args:
            script: JavaScript-выражение или код для выполнения на странице.

        Returns:
            Результат выполнения JavaScript, приведённый к поддерживаемому Python-типу.
        """
        if not script.strip():
            raise BrowserMcpError("script не может быть пустым.")
        if len(script) > 50_000:
            raise BrowserMcpError("script не может превышать 50000 символов.")
        return await self.adapter.evaluate(script)

    async def new_tab(self, url: str | None = None) -> dict[str, Any]:
        """Открывает новую вкладку с указанным URL.

        Args:
            url: URL новой вкладки; None оставляет её на стартовой странице.

        Returns:
            Сведения о созданной и активной вкладке.
        """
        return await self.adapter.new_tab(url)

    async def list_tabs(self) -> list[dict[str, Any]]:
        """Возвращает список открытых вкладок.

        Returns:
            Вкладки с идентификаторами, URL, заголовками и признаком активности.
        """
        return await self.adapter.list_tabs()

    async def select_tab(self, tab_id: str) -> dict[str, Any]:
        """Делает указанную вкладку активной.

        Args:
            tab_id: Идентификатор выбираемой вкладки.

        Returns:
            Сведения о выбранной активной вкладке.
        """
        return await self.adapter.select_tab(tab_id)

    async def close_tab(self, tab_id: str | None = None) -> dict[str, Any]:
        """Закрывает указанную или текущую вкладку.

        Args:
            tab_id: Идентификатор закрываемой вкладки; None выбирает активную.

        Returns:
            Статус закрытия вкладки и сведения о новой активной вкладке.
        """
        return await self.adapter.close_tab(tab_id)

    async def go_back(self) -> dict[str, Any]:
        """Переходит на предыдущую страницу в истории браузера.

        Returns:
            Состояние перехода к предыдущей странице.
        """
        return await self.adapter.go_back()

    async def go_forward(self) -> dict[str, Any]:
        """Переходит на следующую страницу в истории браузера.

        Returns:
            Состояние перехода к следующей странице.
        """
        return await self.adapter.go_forward()

    async def reload(self) -> dict[str, Any]:
        """Перезагружает текущую страницу.

        Returns:
            Состояние перезагрузки активной страницы.
        """
        return await self.adapter.reload()

    async def save_profile(self, name: str) -> dict[str, str]:
        """Сохраняет профиль браузера под указанным именем.

        Args:
            name: Имя сохраняемого профиля.

        Returns:
            Имя профиля и путь к созданному архиву.
        """
        path = await self.adapter.save_profile(name)
        return {"path": str(path), "name": name}

    async def load_profile(self, name: str) -> dict[str, Any]:
        """Загружает профиль браузера по указанному имени.

        Args:
            name: Имя загружаемого профиля.

        Returns:
            Статус загрузки профиля в текущий браузерный контекст.
        """
        return await self.adapter.load_profile(name)


__all__ = ["BrowserService"]
