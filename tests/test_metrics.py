from __future__ import annotations

from typing import Literal

import pytest

from browser_stealth_mcp.core.contracts import ExecutionMetadata, OperationEvent
from browser_stealth_mcp.observability.metrics import MetricsCollector


def _event(
    operation: str,
    started_at: float,
    duration_ms: float,
    status: Literal["success", "error"] = "success",
) -> OperationEvent:
    return OperationEvent(
        operation=operation,
        status=status,
        started_at=started_at,
        duration_ms=duration_ms,
        error_type="ValueError" if status == "error" else None,
        safe_url=None,
        metadata=ExecutionMetadata(),
    )


def test_metrics_math_overall_and_by_operation() -> None:
    now = 10_000.0
    collector = MetricsCollector(clock=lambda: now)
    for event in [
        _event("navigate", now - 5, 10),
        _event("navigate", now - 4, 20, "error"),
        _event("navigate", now - 3, 30),
        _event("click", now - 2, 40),
        _event("click", now - 1, 100),
    ]:
        collector.record(event)

    snapshot = collector.snapshot()

    assert snapshot["total"] == 5
    assert snapshot["success"] == 4
    assert snapshot["errors"] == 1
    assert snapshot["success_rate"] == pytest.approx(0.8)
    assert snapshot["avg_duration_ms"] == pytest.approx(40)
    assert snapshot["min_duration_ms"] == 10
    assert snapshot["max_duration_ms"] == 100
    assert snapshot["p95_duration_ms"] == 100
    assert snapshot["by_operation"]["navigate"] == {
        "total": 3,
        "success": 2,
        "errors": 1,
        "success_rate": pytest.approx(2 / 3),
        "avg_duration_ms": pytest.approx(20),
        "min_duration_ms": 10,
        "max_duration_ms": 30,
        "p95_duration_ms": 30,
    }
    assert snapshot["by_operation"]["click"]["avg_duration_ms"] == 70


def test_metrics_time_window_uses_event_started_at() -> None:
    now = 20_000.0
    collector = MetricsCollector(clock=lambda: now)
    collector.record(_event("old", now - 3_601, 1_000))
    collector.record(_event("boundary", now - 3_600, 20))
    collector.record(_event("recent", now - 1, 30))
    collector.record(_event("future", now + 1, 500))

    snapshot = collector.snapshot(window_minutes=60)

    assert snapshot["total"] == 2
    assert snapshot["avg_duration_ms"] == 25
    assert set(snapshot["by_operation"]) == {"boundary", "recent"}
    assert collector.snapshot(operation="old", window_minutes=120)["total"] == 1
    assert collector.snapshot(operation="future")["total"] == 0


def test_metrics_empty_snapshot_and_nearest_rank_p95() -> None:
    now = 30_000.0
    collector = MetricsCollector(clock=lambda: now)

    empty = collector.snapshot()
    assert empty["total"] == 0
    assert empty["success_rate"] == 0.0
    assert empty["avg_duration_ms"] == 0.0
    assert empty["min_duration_ms"] == 0.0
    assert empty["max_duration_ms"] == 0.0
    assert empty["p95_duration_ms"] == 0.0
    assert empty["by_operation"] == {}

    for duration in range(1, 21):
        collector.record(_event("p95", now, float(duration)))
    assert collector.snapshot(operation="p95")["p95_duration_ms"] == 19


def test_metrics_rejects_invalid_windows_and_events() -> None:
    collector = MetricsCollector(clock=lambda: 1_000.0)

    with pytest.raises(ValueError):
        collector.snapshot(window_minutes=0)
    with pytest.raises(ValueError):
        collector.record(_event("invalid", 1_000.0, -1))
