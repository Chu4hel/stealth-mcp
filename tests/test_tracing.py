from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any, Literal

import pytest

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import ExecutionMetadata, OperationEvent
from browser_stealth_mcp.observability.tracing import OperationTracer


def _settings(tmp_path: Path, *, enabled: bool = True) -> Settings:
    return Settings(state_dir=tmp_path, trace_enabled=enabled, _env_file=None)


def _event(
    operation: str,
    *,
    status: Literal["success", "error"] = "success",
    trace_id: str | None = "trace-1",
    task_id: str | None = "task-1",
    safe_url: str | None = None,
    error_type: str | None = None,
) -> OperationEvent:
    return OperationEvent(
        operation=operation,
        status=status,
        started_at=time.time(),
        duration_ms=12.5,
        error_type=error_type,
        safe_url=safe_url,
        metadata=ExecutionMetadata(trace_id=trace_id, task_id=task_id),
    )


async def test_observe_persists_sanitized_event_and_metrics(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path))
    event = _event(
        "navigate",
        status="error",
        trace_id=None,
        safe_url="https://user:password@example.test/path?token=secret#fragment",
        error_type="ValueError: password=do-not-store",
    )

    assert await tracer.observe(event) is None
    await tracer.close()

    trace_dir = tmp_path / "traces"
    raw = (trace_dir / "events.jsonl").read_text(encoding="utf-8")
    record = json.loads(raw)
    assert set(record) == {
        "operation",
        "status",
        "started_at",
        "duration_ms",
        "error_type",
        "safe_url",
        "metadata",
    }
    assert record["safe_url"] == "https://example.test/path"
    assert record["error_type"] == "ValueError"
    assert record["metadata"]["trace_id"]
    assert record["metadata"]["task_id"] == "task-1"
    assert "password" not in raw
    assert "secret" not in raw
    assert "do-not-store" not in raw
    persisted_metrics = json.loads((trace_dir / "metrics.json").read_text(encoding="utf-8"))
    assert persisted_metrics["total"] == 1
    assert persisted_metrics["errors"] == 1
    assert not list(trace_dir.glob(".*.tmp"))


async def test_list_events_filters_and_orders_newest_first(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path))
    await tracer.observe(_event("navigate", trace_id="a", task_id="one"))
    await tracer.observe(
        _event("click", status="error", trace_id="a", task_id="two", error_type="TimeoutError")
    )
    await tracer.observe(
        _event("navigate", status="error", trace_id="b", task_id="one", error_type="ValueError")
    )
    await tracer.observe(_event("status", trace_id="b", task_id=None))

    recent = await tracer.list_events(limit=2)
    assert [item["operation"] for item in recent] == ["status", "navigate"]
    assert [item["operation"] for item in await tracer.list_events(task_id="one")] == [
        "navigate",
        "navigate",
    ]
    filtered = await tracer.list_events(operation="navigate", status="error")
    assert len(filtered) == 1
    assert filtered[0]["metadata"]["trace_id"] == "b"
    assert await tracer.list_events(operation="missing") == []


async def test_get_trace_groups_events_and_keeps_chronological_order(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path))
    await tracer.observe(_event("first", trace_id="shared"))
    await tracer.observe(_event("other", trace_id="different"))
    await tracer.observe(_event("second", trace_id="shared"))
    await tracer.observe(_event("third", trace_id="shared"))

    trace = await tracer.get_trace("shared")
    assert [item["operation"] for item in trace] == ["first", "second", "third"]
    assert [item["operation"] for item in await tracer.get_trace("shared", limit=1)] == ["third"]
    assert await tracer.get_trace("missing") == []


async def test_disabled_tracing_still_updates_metrics_without_files(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path, enabled=False))

    await tracer.observe(_event("navigate"))
    await tracer.close()

    metrics = await tracer.metrics()
    assert metrics["total"] == 1
    assert metrics["success"] == 1
    assert await tracer.list_events() == []
    assert await tracer.get_trace("trace-1") == []
    assert not (tmp_path / "traces").exists()


async def test_concurrent_observe_calls_produce_complete_jsonl(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path))
    count = 40

    await asyncio.gather(
        *(
            tracer.observe(_event(f"operation-{index}", trace_id="shared", task_id=f"task-{index}"))
            for index in range(count)
        )
    )
    await tracer.close()

    lines = (tmp_path / "traces" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == count
    assert len({json.loads(line)["operation"] for line in lines}) == count
    assert len(await tracer.list_events(limit=count)) == count
    trace = await tracer.get_trace("shared", limit=count)
    assert len(trace) == count
    assert {item["metadata"]["task_id"] for item in trace} == {
        f"task-{index}" for index in range(count)
    }
    metrics = await tracer.metrics()
    assert metrics["total"] == count
    assert metrics["success"] == count
    assert metrics["errors"] == 0


async def test_reader_skips_corrupt_lines_and_drops_extra_fields(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path))
    await tracer.observe(_event("navigate"))
    path = tmp_path / "traces" / "events.jsonl"
    persisted = json.loads(path.read_text(encoding="utf-8"))
    persisted["arguments"] = {"password": "do-not-store"}
    persisted["result"] = "do-not-store"
    persisted["safe_url"] = "https://user:password@example.test/?token=secret"
    with path.open("a", encoding="utf-8") as stream:
        stream.write("{broken json\n")
        stream.write('{"operation": "broken", "status": []}\n')
        stream.write(json.dumps(persisted) + "\n")

    events = await tracer.list_events()

    assert len(events) == 2
    assert "arguments" not in events[0]
    assert "result" not in events[0]
    assert events[0]["safe_url"] == "https://example.test/"
    raw = path.read_text(encoding="utf-8")
    assert "do-not-store" in raw


async def test_reader_is_tail_bounded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("browser_stealth_mcp.observability.tracing._MAX_TAIL_LINES", 2)
    tracer = OperationTracer(_settings(tmp_path))
    await tracer.observe(_event("first"))
    await tracer.observe(_event("second"))
    await tracer.observe(_event("third"))

    events = await tracer.list_events(limit=3)

    assert [item["operation"] for item in events] == ["third", "second"]


async def test_close_is_idempotent_and_rejects_new_events(tmp_path: Path) -> None:
    tracer = OperationTracer(_settings(tmp_path))

    await tracer.close()
    await tracer.close()

    with pytest.raises(RuntimeError):
        await tracer.observe(_event("navigate"))
    assert (await tracer.metrics())["total"] == 0


@pytest.mark.parametrize("method_name", ["list_events", "get_trace"])
async def test_invalid_limits_are_rejected(tmp_path: Path, method_name: str) -> None:
    tracer = OperationTracer(_settings(tmp_path))
    method: Any = getattr(tracer, method_name)

    with pytest.raises(ValueError):
        if method_name == "get_trace":
            await method("trace-1", limit=0)
        else:
            await method(limit=0)
