from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from browser_stealth_mcp.browser.adapter import BrowserAdapter
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import Screenshot
from browser_stealth_mcp.services.service import BrowserService
from browser_stealth_mcp.tasks.task_queue import SQLiteTaskQueue
from browser_stealth_mcp.tasks.task_service import TaskService


async def _wait_for_status(
    tasks: TaskService,
    task_id: str,
    status: str,
) -> dict[str, object]:
    for _ in range(200):
        record = await tasks.get(task_id)
        if record["status"] == status:
            return record
        await asyncio.sleep(0.01)
    raise AssertionError(f"Задача {task_id} не перешла в статус {status}.")


async def test_queue_orders_by_priority_and_deduplicates(tmp_path: Path) -> None:
    queue = SQLiteTaskQueue(tmp_path / "tasks.sqlite3")
    try:
        low = await queue.submit("status", {}, priority=0)
        high = await queue.submit("status", {}, priority=10, dedup_key="high")
        duplicate = await queue.submit(
            "status",
            {},
            priority=10,
            dedup_key="high",
        )

        assert duplicate.duplicate is True
        assert duplicate.task.task_id == high.task.task_id
        first = await queue.claim()
        second = await queue.claim()
        assert first is not None and first.task_id == high.task.task_id
        assert second is not None and second.task_id == low.task.task_id
        assert await queue.claim() is None
    finally:
        await queue.close()


async def test_queue_stores_screenshot_metadata_without_binary_data(tmp_path: Path) -> None:
    queue = SQLiteTaskQueue(":memory:")
    try:
        submission = await queue.submit("screenshot", {})
        task = await queue.claim()
        assert task is not None
        await queue.complete(
            task.task_id,
            Screenshot(data=b"png", image_format="png", path=tmp_path / "screen.png"),
        )

        completed = await queue.get(submission.task.task_id)
        assert completed is not None
        assert completed.result == {
            "path": str(tmp_path / "screen.png"),
            "image_format": "png",
            "size_bytes": 3,
        }
    finally:
        await queue.close()


async def test_queue_rejects_a_second_process_owner(tmp_path: Path) -> None:
    queue = SQLiteTaskQueue(tmp_path / "tasks.sqlite3")
    try:
        with pytest.raises(BrowserMcpError, match="уже используется"):
            SQLiteTaskQueue(tmp_path / "tasks.sqlite3")
    finally:
        await queue.close()


async def test_queue_retries_then_fails(tmp_path: Path) -> None:
    queue = SQLiteTaskQueue(":memory:")
    try:
        await queue.submit("status", {}, max_attempts=2)
        task = await queue.claim()
        assert task is not None and task.attempts == 1

        retry = await queue.fail(task.task_id, "temporary")
        assert retry.status == "pending"
        assert retry.attempts == 1

        task = await queue.claim()
        assert task is not None and task.attempts == 2
        failed = await queue.fail(task.task_id, "permanent")
        assert failed.status == "failed"
        assert failed.error == "permanent"
        assert await queue.claim() is None
    finally:
        await queue.close()


async def test_queue_cancels_pending_and_recovers_running(tmp_path: Path) -> None:
    queue = SQLiteTaskQueue(tmp_path / "tasks.sqlite3")
    try:
        running = await queue.submit("status", {})
        task = await queue.claim()
        assert task is not None and task.task_id == running.task.task_id
        pending = await queue.submit("status", {})

        assert await queue.cancel(pending.task.task_id) is True
        assert await queue.cancel(running.task.task_id) is False
        assert await queue.recover() == 1

        recovered = await queue.get(running.task.task_id)
        assert recovered is not None
        assert recovered.status == "failed"
        assert "прервано" in (recovered.error or "")
    finally:
        await queue.close()


async def test_worker_executes_validated_service_and_stores_result(tmp_path: Path) -> None:
    adapter = AsyncMock(spec=BrowserAdapter)
    adapter.status.return_value = {"launched": True}
    tasks = TaskService(
        SQLiteTaskQueue(tmp_path / "tasks.sqlite3"),
        BrowserService(adapter),
        retry_backoff_seconds=0,
    )
    await tasks.start()
    try:
        submission = await tasks.submit("status")
        completed = await _wait_for_status(tasks, submission["task_id"], "completed")
        result = await tasks.result(submission["task_id"])

        assert completed["result"] == {"launched": True}
        assert result["result"] == {"launched": True}
        adapter.status.assert_awaited_once_with()
        stats = await tasks.stats()
        assert stats["completed"] == 1
        assert stats["worker_running"] is True
    finally:
        await tasks.stop()
        await tasks.queue.close()


async def test_worker_continues_after_failed_task(tmp_path: Path) -> None:
    adapter = AsyncMock(spec=BrowserAdapter)
    calls: list[str] = []

    async def navigate(url: str, **kwargs: object) -> dict[str, object]:
        del kwargs
        calls.append(url)
        if url.endswith("/fail"):
            raise BrowserMcpError("Ожидаемый сбой.")
        return {"url": url}

    adapter.navigate.side_effect = navigate
    tasks = TaskService(
        SQLiteTaskQueue(":memory:"),
        BrowserService(adapter),
        retry_backoff_seconds=0,
    )
    await tasks.start()
    try:
        failed = await tasks.submit("navigate", {"url": "https://example.test/fail"})
        succeeded = await tasks.submit("navigate", {"url": "https://example.test/ok"})

        await _wait_for_status(tasks, failed["task_id"], "failed")
        await _wait_for_status(tasks, succeeded["task_id"], "completed")

        assert calls == ["https://example.test/fail", "https://example.test/ok"]
    finally:
        await tasks.stop()
        await tasks.queue.close()


async def test_pending_task_can_be_cancelled_while_worker_is_busy(tmp_path: Path) -> None:
    adapter = AsyncMock(spec=BrowserAdapter)
    started = asyncio.Event()
    release = asyncio.Event()

    async def blocked_status() -> dict[str, bool]:
        started.set()
        await release.wait()
        return {"launched": True}

    adapter.status.side_effect = blocked_status
    tasks = TaskService(
        SQLiteTaskQueue(":memory:"),
        BrowserService(adapter),
        retry_backoff_seconds=0,
    )
    await tasks.start()
    try:
        first = await tasks.submit("status")
        await asyncio.wait_for(started.wait(), timeout=1)
        second = await tasks.submit("status")

        cancelled = await tasks.cancel(second["task_id"])
        release.set()
        await _wait_for_status(tasks, first["task_id"], "completed")
        await _wait_for_status(tasks, second["task_id"], "cancelled")

        assert cancelled["status"] == "cancelled"
        assert adapter.status.await_count == 1
    finally:
        release.set()
        await tasks.stop()
        await tasks.queue.close()
