"""Внутрипроцессные метрики безопасных событий браузерных операций."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

from browser_stealth_mcp.core.contracts import OperationEvent


class MetricsCollector:
    """Собирает события и рассчитывает метрики за скользящее временное окно."""

    def __init__(self, clock: Callable[[], float] | None = None) -> None:
        """Создаёт пустой сборщик метрик.

        Args:
            clock: Функция времени в секундах для проверки окна; None использует
                `time.time`.

        Returns:
            Инициализированный сборщик без накопленных событий.
        """
        self._clock = clock or time.time
        self._events: list[OperationEvent] = []

    def record(self, event: OperationEvent) -> None:
        """Добавляет завершённую операцию в набор метрик.

        Args:
            event: Безопасное событие операции с временем в секундах и
                длительностью в миллисекундах.

        Returns:
            None.

        Raises:
            ValueError: Если время или длительность не являются конечными
                числами либо длительность отрицательна.
        """
        if not math.isfinite(event.started_at):
            raise ValueError("Время начала операции должно быть конечным числом.")
        if not math.isfinite(event.duration_ms) or event.duration_ms < 0:
            raise ValueError("Длительность операции должна быть неотрицательным числом.")
        self._events.append(event)

    def snapshot(
        self,
        operation: str | None = None,
        window_minutes: float = 60,
    ) -> dict[str, Any]:
        """Рассчитывает общие и пооперационные метрики за временное окно.

        В окно включаются события с `cutoff <= started_at <= now`, где cutoff
        отсчитывается от `clock()` назад. Процентный p95 используется
        nearest-rank: `ceil(0.95 * count) - 1` после сортировки длительностей.

        Args:
            operation: Необязательное имя операции для фильтрации общих метрик
                и разбиения по операциям.
            window_minutes: Положительный размер окна в минутах.

        Returns:
            Словарь с total, success, errors, success_rate (доля от 0 до 1),
            avg/min/max/p95_duration_ms, window_minutes и by_operation. Пустой
            набор имеет нулевые счётчики и нулевые длительности.

        Raises:
            ValueError: Если размер окна не положителен и не конечен либо часы
                вернули неконечное значение.
        """
        if not math.isfinite(window_minutes) or window_minutes <= 0:
            raise ValueError("Окно метрик должно быть положительным конечным числом.")
        resolved_window = float(window_minutes)
        now = float(self._clock())
        if not math.isfinite(now):
            raise ValueError("Текущее время должно быть конечным числом.")
        cutoff = now - resolved_window * 60
        selected = [
            event
            for event in self._events
            if cutoff <= event.started_at <= now
            and (operation is None or event.operation == operation)
        ]
        grouped: dict[str, list[OperationEvent]] = {}
        for event in selected:
            grouped.setdefault(event.operation, []).append(event)
        result = _summarize(selected)
        result["window_minutes"] = resolved_window
        result["by_operation"] = {name: _summarize(grouped[name]) for name in sorted(grouped)}
        return result


def _summarize(events: list[OperationEvent]) -> dict[str, Any]:
    """Считает сводку по уже отфильтрованным событиям."""
    total = len(events)
    success = sum(event.status == "success" for event in events)
    durations = sorted(float(event.duration_ms) for event in events)
    if durations:
        average = sum(durations) / total
        minimum = durations[0]
        maximum = durations[-1]
        p95 = durations[math.ceil(0.95 * total) - 1]
    else:
        average = minimum = maximum = p95 = 0.0
    return {
        "total": total,
        "success": success,
        "errors": total - success,
        "success_rate": success / total if total else 0.0,
        "avg_duration_ms": average,
        "min_duration_ms": minimum,
        "max_duration_ms": maximum,
        "p95_duration_ms": p95,
    }


__all__ = ["MetricsCollector"]
