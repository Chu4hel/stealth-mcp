"""Состояние сервера, общее для запросов одного MCP-соединения."""

from __future__ import annotations

from dataclasses import dataclass

from browser_stealth_mcp.observability.tracing import OperationTracer
from browser_stealth_mcp.parallel.parallel_runner import ParallelRunner
from browser_stealth_mcp.scenarios.scenario_runner import ScenarioRunner
from browser_stealth_mcp.services.service import BrowserService
from browser_stealth_mcp.tasks.task_service import TaskService


@dataclass(slots=True)
class AppState:
    """Сервисы браузера, сценариев, трассировки и параллельного запуска."""

    service: BrowserService
    tasks: TaskService
    scenarios: ScenarioRunner
    tracer: OperationTracer
    parallel: ParallelRunner


__all__ = ["AppState"]
