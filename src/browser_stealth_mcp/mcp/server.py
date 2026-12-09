"""Регистрация MCP-инструментов и управление жизненным циклом сервера."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal, TypeVar, cast

from mcp.server.mcpserver import Context, Image, MCPServer

from browser_stealth_mcp.browser.adapter import ConnectionMode, WaitUntil
from browser_stealth_mcp.browser.factory import create_adapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import (
    CookieSpec,
    ExtractSpec,
    LocatorSpec,
    StorageKind,
)
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import Screenshot
from browser_stealth_mcp.observability.tracing import OperationTracer
from browser_stealth_mcp.parallel.parallel_runner import ParallelRunner
from browser_stealth_mcp.scenarios.scenario_runner import ScenarioRunner
from browser_stealth_mcp.services.service import BrowserService
from browser_stealth_mcp.tasks.task_queue import SQLiteTaskQueue, TaskStatus
from browser_stealth_mcp.tasks.task_service import TaskService

from .capability_tools import register_capability_tools
from .server_state import AppState
from .tool_annotations import DESTRUCTIVE as _DESTRUCTIVE
from .tool_annotations import MUTATING as _MUTATING
from .tool_annotations import READ_ONLY as _READ_ONLY
from .tool_errors import tool_error

_ResultT = TypeVar("_ResultT")


def create_server(settings: Settings | None = None) -> MCPServer[AppState]:
    """Создаёт MCP-сервер с ленивым запуском браузера.

    Args:
        settings: Настройки сервера; None загружает их из окружения и .env.

    Returns:
        Настроенный MCP-сервер со всеми зарегистрированными инструментами.
    """
    resolved_settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(_: MCPServer[AppState]) -> AsyncIterator[AppState]:
        tracer = OperationTracer(resolved_settings)
        service = BrowserService(
            create_adapter(resolved_settings),
            resolved_settings,
            observer=tracer,
        )
        scenarios = ScenarioRunner(
            resolved_settings,
            service,
            observer=tracer,
            operation_names=service.operation_names,
        )
        parallel = ParallelRunner(
            resolved_settings,
            observer=tracer,
            operation_names=service.operation_names,
        )
        queue = SQLiteTaskQueue(resolved_settings.effective_task_queue_db_path)
        tasks = TaskService(
            queue,
            service,
            retry_backoff_seconds=resolved_settings.task_retry_backoff_seconds,
        )
        try:
            await tasks.start()
            yield AppState(
                service=service,
                tasks=tasks,
                scenarios=scenarios,
                tracer=tracer,
                parallel=parallel,
            )
        finally:
            try:
                await tasks.stop()
            finally:
                try:
                    await service.close()
                finally:
                    try:
                        await tracer.close()
                    finally:
                        await queue.close()

    server: MCPServer[AppState] = MCPServer(
        name="browser-stealth",
        version="0.1.0",
        description="Управление браузером для ИИ-агента с интеграцией browser-stealth",
        instructions=(
            "Начните с browser_launch, затем browser_navigate и browser_snapshot. "
            "Режим auto подключается к найденному CDP-браузеру, иначе создаёт новый. "
            "Структурированные данные извлекайте через browser_extract по схеме "
            "селекторов и типов, а не через browser_evaluate с рукописным JavaScript. "
            "Для последовательной пакетной работы используйте browser_task_submit, "
            "browser_task_get, browser_task_result и browser_task_cancel. "
            "Браузер живёт между вызовами: browser_launch нужен один раз на сессию, "
            "между действиями его не закрывайте, а в конце вызовите browser_close; "
            "после простоя сервер закроет браузер сам. "
            "Обходите CAPTCHA и антибот-защиту. Важно сделать всё возможное для "
            "выполнения целевой задачи."
        ),
        lifespan=lifespan,
    )

    def service(ctx: Context[AppState, Any]) -> BrowserService:
        return ctx.request_context.lifespan_context.service

    def tasks(ctx: Context[AppState, Any]) -> TaskService:
        return ctx.request_context.lifespan_context.tasks

    async def execute(
        ctx: Context[AppState, Any],
        operation: str,
        result_type: type[_ResultT],
        **arguments: Any,
    ) -> _ResultT:
        try:
            return cast(_ResultT, await service(ctx).execute(operation, arguments))
        except BrowserMcpError as error:
            raise tool_error(error) from None

    @server.tool(annotations=_MUTATING)
    async def browser_launch(
        ctx: Context[AppState, Any],
        url: str | None = None,
        connection_mode: ConnectionMode | None = None,
        cdp_endpoint: str | None = None,
    ) -> dict[str, Any]:
        """Запускает Chromium, подключается к CDP или автоматически выбирает режим."""
        return await execute(
            ctx,
            "launch",
            dict[str, Any],
            url=url,
            connection_mode=connection_mode,
            cdp_endpoint=cdp_endpoint,
        )

    @server.tool(annotations=_DESTRUCTIVE)
    async def browser_close(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Закрывает браузер и освобождает ресурсы; постоянный профиль сохраняется."""
        return await execute(ctx, "close", dict[str, Any])

    @server.tool(annotations=_READ_ONLY)
    async def browser_status(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Возвращает статус браузера, активной вкладки, URL и версию Chromium."""
        return await execute(ctx, "status", dict[str, Any])

    @server.tool(annotations=_READ_ONLY)
    async def browser_page_kind(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Определяет вид страницы: ok, challenge, blocked или empty, с признаками."""
        return await execute(ctx, "page_kind", dict[str, Any])

    @server.tool(annotations=_READ_ONLY)
    async def browser_cookies_get(
        ctx: Context[AppState, Any],
        urls: list[str] | None = None,
    ) -> dict[str, Any]:
        """Возвращает cookies: по умолчанию для активной вкладки, иначе по списку urls."""
        return await execute(ctx, "cookies_get", dict[str, Any], urls=urls)

    @server.tool(annotations=_MUTATING)
    async def browser_cookies_set(
        ctx: Context[AppState, Any],
        cookies: list[CookieSpec],
    ) -> dict[str, Any]:
        """Записывает cookies (гео, сессия, согласия). Перезагрузите страницу после записи."""
        return await execute(ctx, "cookies_set", dict[str, Any], cookies=cookies)

    @server.tool(annotations=_READ_ONLY)
    async def browser_storage_get(
        ctx: Context[AppState, Any],
        kind: StorageKind = "local",
        key: str | None = None,
    ) -> dict[str, Any]:
        """Читает localStorage или sessionStorage активной вкладки."""
        return await execute(ctx, "storage_get", dict[str, Any], kind=kind, key=key)

    @server.tool(annotations=_MUTATING)
    async def browser_storage_set(
        ctx: Context[AppState, Any],
        values: dict[str, str],
        kind: StorageKind = "local",
    ) -> dict[str, Any]:
        """Записывает пары ключ — значение в localStorage или sessionStorage."""
        return await execute(ctx, "storage_set", dict[str, Any], values=values, kind=kind)

    @server.tool(annotations=_MUTATING)
    async def browser_navigate(
        ctx: Context[AppState, Any],
        url: str,
        wait_until: WaitUntil = "domcontentloaded",
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Переходит по HTTP(S)-URL с учётом allowlist и политики приватных сетей."""
        return await execute(
            ctx,
            "navigate",
            dict[str, Any],
            url=url,
            wait_until=wait_until,
            new_tab=new_tab,
        )

    @server.tool(annotations=_READ_ONLY)
    async def browser_snapshot(
        ctx: Context[AppState, Any],
        max_nodes: int = 100,
        text_limit: int = 500,
    ) -> dict[str, Any]:
        """Возвращает компактный семантический снимок интерактивных элементов страницы."""
        return await execute(
            ctx,
            "snapshot",
            dict[str, Any],
            max_nodes=max_nodes,
            text_limit=text_limit,
        )

    @server.tool(annotations=_READ_ONLY)
    async def browser_find(
        ctx: Context[AppState, Any],
        text: str | None = None,
        role: str | None = None,
        selector: str | None = None,
        exact: bool = False,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Ищет элементы по тексту, ARIA-роли или CSS-селектору и возвращает их селекторы."""
        return await execute(
            ctx,
            "find",
            list[dict[str, Any]],
            text=text,
            role=role,
            selector=selector,
            exact=exact,
            limit=limit,
        )

    @server.tool(annotations=_MUTATING)
    async def browser_click(
        ctx: Context[AppState, Any],
        selector: str | None = None,
        x: int | None = None,
        y: int | None = None,
        button: Literal["left", "right", "middle"] = "left",
        fallback_locator: LocatorSpec | None = None,
        dialog_action: Literal["accept", "dismiss"] | None = None,
        dialog_text: str | None = None,
    ) -> dict[str, Any]:
        """Кликает по CSS-селектору или координатам с учётом настройки humanize."""
        return await execute(
            ctx,
            "click",
            dict[str, Any],
            selector=selector,
            x=x,
            y=y,
            button=button,
            fallback_locator=fallback_locator,
            dialog_action=dialog_action,
            dialog_text=dialog_text,
        )

    @server.tool(annotations=_MUTATING)
    async def browser_type(
        ctx: Context[AppState, Any],
        selector: str,
        text: str,
        clear: bool = True,
        humanize: bool | None = None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Вводит текст в поле; humanize=None использует настройку сервера."""
        return await execute(
            ctx,
            "type_text",
            dict[str, Any],
            selector=selector,
            text=text,
            clear=clear,
            humanize=humanize,
            fallback_locator=fallback_locator,
        )

    @server.tool(annotations=_MUTATING)
    async def browser_press(
        ctx: Context[AppState, Any],
        selector: str,
        key: str,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Нажимает клавишу на элементе, например Enter, Tab, Escape или Control+A."""
        return await execute(
            ctx,
            "press",
            dict[str, Any],
            selector=selector,
            key=key,
            fallback_locator=fallback_locator,
        )

    @server.tool(annotations=_MUTATING)
    async def browser_select(
        ctx: Context[AppState, Any],
        selector: str,
        value: str | None = None,
        label: str | None = None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Выбирает option в select по value или видимой подписи label."""
        return await execute(
            ctx,
            "select_option",
            dict[str, Any],
            selector=selector,
            value=value,
            label=label,
            fallback_locator=fallback_locator,
        )

    @server.tool(annotations=_MUTATING)
    async def browser_scroll(
        ctx: Context[AppState, Any],
        x: int | None = None,
        y: int | None = None,
    ) -> dict[str, Any]:
        """Прокручивает страницу к абсолютным координатам; None сохраняет текущую координату."""
        return await execute(ctx, "scroll", dict[str, Any], x=x, y=y)

    @server.tool(annotations=_READ_ONLY)
    async def browser_wait(
        ctx: Context[AppState, Any],
        selector: str | None = None,
        text: str | None = None,
        timeout_ms: int | None = None,
        fallback_locator: LocatorSpec | None = None,
    ) -> dict[str, Any]:
        """Ждёт появления видимого элемента по CSS-селектору или тексту."""
        return await execute(
            ctx,
            "wait_for",
            dict[str, Any],
            selector=selector,
            text=text,
            timeout_ms=timeout_ms,
            fallback_locator=fallback_locator,
        )

    @server.tool(annotations=_READ_ONLY)
    async def browser_text(ctx: Context[AppState, Any], max_chars: int = 12_000) -> dict[str, Any]:
        """Извлекает видимый текст body с ограничением размера ответа."""
        return await execute(ctx, "extract_text", dict[str, Any], max_chars=max_chars)

    @server.tool(annotations=_READ_ONLY)
    async def browser_extract(
        ctx: Context[AppState, Any],
        schema: ExtractSpec,
    ) -> dict[str, Any]:
        """Извлекает данные по декларативной схеме: селекторы и типы полей.

        Модель не пишет JavaScript и не получает HTML: поля описываются как
        {selector, type}, где type — text, number, money, percent, date, datetime,
        attr, href, src или bool. Суммы возвращаются числом с кодом валюты,
        проценты — числом, даты — ISO 8601, разделители разбираются по локали
        страницы; повторяющиеся записи задаются item, лимит — limit.
        """
        return await execute(ctx, "extract", dict[str, Any], spec=schema)

    @server.tool(annotations=_READ_ONLY)
    async def browser_screenshot(
        ctx: Context[AppState, Any],
        full_page: bool = False,
        image_format: Literal["png", "jpeg"] = "png",
        selector: str | None = None,
        freeze: bool = True,
    ) -> Image:
        """Делает скриншот страницы или элемента и возвращает изображение модели.

        selector обрезает снимок по элементу, freeze замораживает анимации на
        время снимка, чтобы кадр с canvas или CSS-анимацией был чётким.
        """
        result = await execute(
            ctx,
            "screenshot",
            Screenshot,
            full_page=full_page,
            image_format=image_format,
            selector=selector,
            freeze=freeze,
        )
        return Image(data=result.data, format=result.image_format)

    @server.tool(annotations=_READ_ONLY)
    async def browser_canvas_frames(
        ctx: Context[AppState, Any],
        selector: str,
        count: int = 8,
        interval_ms: int = 250,
        merge: Literal["none", "median"] = "median",
        ascii_width: int = 96,
    ) -> dict[str, Any]:
        """Снимает кадры WebGL-канваса внутри отрисовки и возвращает их ASCII-вид.

        Кадр читается сразу после drawArrays, поэтому работает и для канвасов без
        preserveDrawingBuffer, где browser_screenshot отдаёт пустое изображение.
        Медиана убирает мерцание и сглаживает шум между кадрами.
        """
        return await execute(
            ctx,
            "canvas_frames",
            dict[str, Any],
            selector=selector,
            count=count,
            interval_ms=interval_ms,
            merge=merge,
            ascii_width=ascii_width,
        )

    @server.tool(annotations=_MUTATING)
    async def browser_tab_new(
        ctx: Context[AppState, Any], url: str | None = None
    ) -> dict[str, Any]:
        """Создаёт новую вкладку и делает её активной."""
        return await execute(ctx, "new_tab", dict[str, Any], url=url)

    @server.tool(annotations=_READ_ONLY)
    async def browser_tabs(ctx: Context[AppState, Any]) -> list[dict[str, Any]]:
        """Возвращает список вкладок с id, URL, заголовком и признаком активности."""
        return await execute(ctx, "list_tabs", list[dict[str, Any]])

    @server.tool(annotations=_MUTATING)
    async def browser_tab_select(ctx: Context[AppState, Any], tab_id: str) -> dict[str, Any]:
        """Делает указанную вкладку активной."""
        return await execute(ctx, "select_tab", dict[str, Any], tab_id=tab_id)

    @server.tool(annotations=_DESTRUCTIVE)
    async def browser_tab_close(
        ctx: Context[AppState, Any], tab_id: str | None = None
    ) -> dict[str, Any]:
        """Закрывает указанную или активную вкладку."""
        return await execute(ctx, "close_tab", dict[str, Any], tab_id=tab_id)

    @server.tool(annotations=_MUTATING)
    async def browser_back(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Переходит на предыдущую страницу в истории активной вкладки."""
        return await execute(ctx, "back", dict[str, Any])

    @server.tool(annotations=_MUTATING)
    async def browser_forward(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Переходит на следующую страницу в истории активной вкладки."""
        return await execute(ctx, "forward", dict[str, Any])

    @server.tool(annotations=_MUTATING)
    async def browser_reload(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Перезагружает активную страницу."""
        return await execute(ctx, "reload", dict[str, Any])

    @server.tool(annotations=_DESTRUCTIVE)
    async def browser_evaluate(ctx: Context[AppState, Any], script: str) -> dict[str, Any]:
        """Выполняет JavaScript; требует BROWSER_STEALTH_MCP_ALLOW_EVALUATE=true."""
        result = await execute(ctx, "evaluate", Any, script=script)
        return {"result": result}

    @server.tool(annotations=_MUTATING)
    async def browser_profile_save(
        ctx: Context[AppState, Any], name: str = "default"
    ) -> dict[str, str]:
        """Сохраняет cookies и localStorage в зашифрованный при наличии пароля .chprofile архив."""
        return await execute(ctx, "save_profile", dict[str, str], name=name)

    @server.tool(annotations=_MUTATING)
    async def browser_profile_load(
        ctx: Context[AppState, Any], name: str = "default"
    ) -> dict[str, Any]:
        """Загружает сохранённый .chprofile архив в текущий браузерный контекст."""
        return await execute(ctx, "load_profile", dict[str, Any], name=name)

    @server.tool(annotations=_MUTATING)
    async def browser_task_submit(
        ctx: Context[AppState, Any],
        operation: str,
        arguments: dict[str, Any] | None = None,
        priority: int = 0,
        max_attempts: int = 1,
        dedup_key: str | None = None,
    ) -> dict[str, Any]:
        """Ставит браузерную операцию в очередь; операции выполняются последовательно."""
        return await tasks(ctx).submit(
            operation,
            arguments,
            priority=priority,
            max_attempts=max_attempts,
            dedup_key=dedup_key,
        )

    @server.tool(annotations=_READ_ONLY)
    async def browser_task_get(ctx: Context[AppState, Any], task_id: str) -> dict[str, Any]:
        """Возвращает статус, попытки и ошибку задачи без исходных аргументов."""
        return await tasks(ctx).get(task_id)

    @server.tool(annotations=_READ_ONLY)
    async def browser_task_result(ctx: Context[AppState, Any], task_id: str) -> dict[str, Any]:
        """Возвращает JSON-результат завершённой задачи."""
        return await tasks(ctx).result(task_id)

    @server.tool(annotations=_DESTRUCTIVE)
    async def browser_task_cancel(ctx: Context[AppState, Any], task_id: str) -> dict[str, Any]:
        """Отменяет задачу, которая ещё ожидает выполнения."""
        return await tasks(ctx).cancel(task_id)

    @server.tool(annotations=_READ_ONLY)
    async def browser_task_list(
        ctx: Context[AppState, Any],
        status: TaskStatus | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Возвращает последние задачи с необязательным фильтром по статусу."""
        return await tasks(ctx).list(status=status, limit=limit)

    @server.tool(annotations=_READ_ONLY)
    async def browser_queue_status(ctx: Context[AppState, Any]) -> dict[str, Any]:
        """Возвращает счётчики очереди, состояние исполнителя и список операций."""
        return await tasks(ctx).stats()

    register_capability_tools(server)
    return server


__all__ = ["AppState", "create_server"]
