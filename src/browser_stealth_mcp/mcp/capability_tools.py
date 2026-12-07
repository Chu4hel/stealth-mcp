"""MCP-инструменты расширенных браузерных и тестовых возможностей."""

from __future__ import annotations

from typing import Any, Literal, TypeVar, cast

from mcp.server.mcpserver import Context, MCPServer

from browser_stealth_mcp.core.contracts import AssertionSpec, LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError

from .server_state import AppState
from .tool_annotations import DESTRUCTIVE, MUTATING, READ_ONLY
from .tool_errors import tool_error

_ResultT = TypeVar("_ResultT")


def register_capability_tools(server: MCPServer[AppState]) -> None:
    """Регистрирует инструменты действий, тестирования и наблюдаемости.

    Args:
        server: MCP-сервер, в который добавляются новые инструменты.
    """

    def state(ctx: Context[AppState, Any]) -> AppState:
        return ctx.request_context.lifespan_context

    async def execute(
        ctx: Context[AppState, Any],
        operation: str,
        result_type: type[_ResultT],
        arguments: dict[str, Any],
    ) -> _ResultT:
        try:
            return cast(_ResultT, await state(ctx).service.execute(operation, arguments))
        except BrowserMcpError as error:
            raise tool_error(error) from None

    @server.tool(annotations=READ_ONLY)
    async def browser_assert(
        ctx: Context[AppState, Any],
        assertion: AssertionSpec,
    ) -> dict[str, Any]:
        """Проверяет ожидание о состоянии страницы."""
        return await execute(
            ctx,
            "assert_expectation",
            dict[str, Any],
            {"assertion": assertion},
        )

    @server.tool(annotations=MUTATING)
    async def browser_upload(
        ctx: Context[AppState, Any],
        locator: LocatorSpec,
        file_paths: list[str],
    ) -> dict[str, Any]:
        """Загружает файлы в input[type=file]."""
        return await execute(
            ctx,
            "upload",
            dict[str, Any],
            {"locator": locator, "file_paths": file_paths},
        )

    @server.tool(annotations=MUTATING)
    async def browser_download(
        ctx: Context[AppState, Any],
        locator: LocatorSpec,
        file_name: str | None = None,
        timeout_ms: int = 30_000,
    ) -> dict[str, Any]:
        """Скачивает файл, запущенный нажатием элемента."""
        return await execute(
            ctx,
            "download",
            dict[str, Any],
            {
                "locator": locator,
                "file_name": file_name,
                "timeout_ms": timeout_ms,
            },
        )

    @server.tool(annotations=MUTATING)
    async def browser_dialog_handle(
        ctx: Context[AppState, Any],
        action: Literal["accept", "dismiss"],
        prompt_text: str | None = None,
    ) -> dict[str, Any]:
        """Задаёт обработку следующего диалога браузера."""
        return await execute(
            ctx,
            "handle_dialog",
            dict[str, Any],
            {"action": action, "prompt_text": prompt_text},
        )

    @server.tool(annotations=MUTATING)
    async def browser_frame_select(
        ctx: Context[AppState, Any],
        selector: str | None = None,
        name: str | None = None,
        url: str | None = None,
    ) -> dict[str, Any]:
        """Выбирает iframe для последующих действий с элементами."""
        return await execute(
            ctx,
            "select_frame",
            dict[str, Any],
            {"selector": selector, "name": name, "url": url},
        )

    @server.tool(annotations=MUTATING)
    async def browser_hover(
        ctx: Context[AppState, Any],
        locator: LocatorSpec,
    ) -> dict[str, Any]:
        """Наводит указатель на элемент."""
        return await execute(ctx, "hover", dict[str, Any], {"locator": locator})

    @server.tool(annotations=MUTATING)
    async def browser_drag(
        ctx: Context[AppState, Any],
        source: LocatorSpec,
        target: LocatorSpec,
    ) -> dict[str, Any]:
        """Перетаскивает элемент в указанную цель."""
        return await execute(
            ctx,
            "drag",
            dict[str, Any],
            {"source": source, "target": target},
        )

    @server.tool(annotations=MUTATING)
    async def browser_drag_offset(
        ctx: Context[AppState, Any],
        x: int,
        y: int,
        dx: int,
        dy: int = 0,
    ) -> dict[str, Any]:
        """Перетаскивает ползунок из точки на смещение человеко-подобной траекторией."""
        return await execute(
            ctx,
            "drag_offset",
            dict[str, Any],
            {"x": x, "y": y, "dx": dx, "dy": dy},
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_captcha_detect(
        ctx: Context[AppState, Any],
    ) -> dict[str, Any]:
        """Определяет вендора и состояние капчи на активной странице."""
        return await execute(ctx, "captcha_detect", dict[str, Any], {})

    @server.tool(annotations=MUTATING)
    async def browser_captcha_solve_turnstile(
        ctx: Context[AppState, Any],
        timeout_ms: int = 15_000,
    ) -> dict[str, Any]:
        """Пытается пройти Cloudflare Turnstile человеко-подобным кликом."""
        return await execute(
            ctx,
            "captcha_solve_turnstile",
            dict[str, Any],
            {"timeout_ms": timeout_ms},
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_locator_resolve(
        ctx: Context[AppState, Any],
        locator: LocatorSpec,
        timeout_ms: int = 5000,
    ) -> dict[str, Any]:
        """Разрешает локатор и сообщает использованную стратегию."""
        return await execute(
            ctx,
            "locator_resolve",
            dict[str, Any],
            {"locator": locator, "timeout_ms": timeout_ms},
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_vision_locate(
        ctx: Context[AppState, Any],
        text: str,
        region: VisionRegion | None = None,
        min_confidence: float = 0.6,
    ) -> dict[str, Any]:
        """Ищет видимый текст на скриншоте локальным OCR."""
        return await execute(
            ctx,
            "vision_locate",
            dict[str, Any],
            {
                "text": text,
                "region": region,
                "min_confidence": min_confidence,
            },
        )

    @server.tool(annotations=MUTATING)
    async def browser_search(
        ctx: Context[AppState, Any],
        query: str,
        engine: Literal["duckduckgo", "bing"] = "duckduckgo",
        limit: int = 5,
        new_tab: bool = False,
    ) -> dict[str, Any]:
        """Ищет сайты через браузер и возвращает результаты."""
        return await execute(
            ctx,
            "web_search",
            dict[str, Any],
            {
                "query": query,
                "engine": engine,
                "limit": limit,
                "new_tab": new_tab,
            },
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_links(
        ctx: Context[AppState, Any],
        selector: str = "body",
        limit: int = 50,
        same_domain_only: bool = True,
    ) -> list[dict[str, Any]]:
        """Возвращает ссылки из области текущей страницы."""
        return await execute(
            ctx,
            "discover_links",
            list[dict[str, Any]],
            {
                "selector": selector,
                "limit": limit,
                "same_domain_only": same_domain_only,
            },
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_scenario_validate(
        ctx: Context[AppState, Any],
        scenario: dict[str, Any],
        variables: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Проверяет документ сценария без его выполнения."""
        return state(ctx).scenarios.validate(scenario, variables=variables)

    @server.tool(annotations=MUTATING)
    async def browser_scenario_run(
        ctx: Context[AppState, Any],
        scenario: dict[str, Any],
        variables: dict[str, str] | None = None,
        report_format: Literal["json", "html", "both"] = "both",
    ) -> dict[str, Any]:
        """Выполняет сценарий и сохраняет JSON/HTML-отчёт."""
        return await state(ctx).scenarios.run(
            scenario,
            variables=variables,
            report_format=report_format,
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_scenario_get(
        ctx: Context[AppState, Any],
        run_id: str,
    ) -> dict[str, Any]:
        """Возвращает сохранённый отчёт о выполнении сценария."""
        return state(ctx).scenarios.get(run_id)

    @server.tool(annotations=DESTRUCTIVE)
    async def browser_scenario_replay(
        ctx: Context[AppState, Any],
        run_id: str,
        variables: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Повторяет сохранённый сценарий по идентификатору запуска."""
        return await state(ctx).scenarios.replay(
            run_id,
            variables=variables,
            dry_run=dry_run,
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_traces(
        ctx: Context[AppState, Any],
        operation: str | None = None,
        status: Literal["success", "error"] | None = None,
        task_id: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Возвращает последние безопасные события операций."""
        return await state(ctx).tracer.list_events(
            operation=operation,
            status=status,
            task_id=task_id,
            limit=limit,
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_trace_get(
        ctx: Context[AppState, Any],
        trace_id: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Возвращает события одной трассы."""
        return await state(ctx).tracer.get_trace(trace_id, limit=limit)

    @server.tool(annotations=READ_ONLY)
    async def browser_metrics(
        ctx: Context[AppState, Any],
        operation: str | None = None,
        window_minutes: int = 60,
    ) -> dict[str, Any]:
        """Возвращает агрегированные метрики браузерных операций."""
        return await state(ctx).tracer.metrics(
            operation=operation,
            window_minutes=window_minutes,
        )

    @server.tool(annotations=DESTRUCTIVE)
    async def browser_parallel_run(
        ctx: Context[AppState, Any],
        scenario: dict[str, Any],
        count: int = 2,
        max_concurrency: int = 2,
        variables: dict[str, str] | None = None,
        report_format: Literal["json", "html", "both"] = "both",
    ) -> dict[str, Any]:
        """Запускает сценарий в изолированных браузерных контекстах."""
        return await state(ctx).parallel.run(
            scenario,
            count=count,
            max_concurrency=max_concurrency,
            variables=variables,
            report_format=report_format,
        )

    @server.tool(annotations=READ_ONLY)
    async def browser_parallel_get(
        ctx: Context[AppState, Any],
        run_id: str,
    ) -> dict[str, Any]:
        """Возвращает агрегированный отчёт параллельного запуска."""
        return state(ctx).parallel.get(run_id)


__all__ = ["register_capability_tools"]
