"""Общие контракты расширенных браузерных операций."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from .locator_models import AssertionSpec, LocatorSpec


class VisionRegion(BaseModel):
    """Прямоугольная область экрана для локального распознавания текста."""

    model_config = ConfigDict(extra="forbid")

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


@dataclass(frozen=True, slots=True)
class ExecutionMetadata:
    """Идентификаторы для связи операции с задачей, сценарием или трассой."""

    trace_id: str | None = None
    task_id: str | None = None
    scenario_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None


@dataclass(frozen=True, slots=True)
class OperationEvent:
    """Безопасное событие операции без исходных аргументов и результатов."""

    operation: str
    status: Literal["success", "error"]
    started_at: float
    duration_ms: float
    error_type: str | None
    safe_url: str | None
    metadata: ExecutionMetadata


class OperationObserver(Protocol):
    """Приёмник событий выполнения браузерных операций."""

    async def observe(self, event: OperationEvent) -> None:
        """Сохраняет или агрегирует завершённую операцию.

        Args:
            event: Безопасное событие без аргументов, результатов и секретов.
        """
        ...


__all__ = [
    "AssertionSpec",
    "ExecutionMetadata",
    "LocatorSpec",
    "OperationEvent",
    "OperationObserver",
    "VisionRegion",
]
