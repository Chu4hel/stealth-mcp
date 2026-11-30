"""Один последовательный исполнитель очереди браузерных задач."""

from __future__ import annotations

import asyncio

from chutils import setup_logger

from browser_stealth_mcp.core.contracts import ExecutionMetadata
from browser_stealth_mcp.services.service import BrowserService

from .task_queue import SQLiteTaskQueue

logger = setup_logger(__name__, file_logging=False)


class TaskWorker:
    """Выполняет задачи по одной, чтобы не конкурировать за общий браузерный контекст."""

    def __init__(
        self,
        queue: SQLiteTaskQueue,
        service: BrowserService,
        *,
        retry_backoff_seconds: float = 0.5,
    ) -> None:
        self.queue = queue
        self.service = service
        self.retry_backoff_seconds = retry_backoff_seconds
        self._task: asyncio.Task[None] | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        """Запускает фоновый цикл выполнения задач."""
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="browser-task-worker")

    async def stop(self) -> None:
        """Останавливает фоновый цикл выполнения задач."""
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            task = await self.queue.claim()
            if task is None:
                await asyncio.sleep(0.05)
                continue
            try:
                result = await self.service.execute(
                    task.operation,
                    task.arguments,
                    metadata=ExecutionMetadata(task_id=task.task_id),
                )
                await self.queue.complete(task.task_id, result)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Ошибка задачи %s (%s), попытка %d/%d: %s",
                    task.task_id,
                    task.operation,
                    task.attempts,
                    task.max_attempts,
                    exc,
                )
                updated = await self.queue.fail(task.task_id, str(exc))
                if updated.status == "pending":
                    await asyncio.sleep(self.retry_backoff_seconds * updated.attempts)


__all__ = ["TaskWorker"]
