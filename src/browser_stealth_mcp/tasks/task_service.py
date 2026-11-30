"""Управление постановкой, статусом, результатами и отменой браузерных задач."""

from __future__ import annotations

from typing import Any

from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.services.service import BrowserService

from .task_queue import SQLiteTaskQueue, TaskRecord, TaskStatus
from .task_worker import TaskWorker


class TaskService:
    """Фасад очереди для MCP-инструментов и фонового исполнителя."""

    def __init__(
        self,
        queue: SQLiteTaskQueue,
        browser_service: BrowserService,
        *,
        retry_backoff_seconds: float = 0.5,
    ) -> None:
        self.queue = queue
        self.browser_service = browser_service
        self.worker = TaskWorker(
            queue,
            browser_service,
            retry_backoff_seconds=retry_backoff_seconds,
        )

    async def start(self) -> None:
        """Восстанавливает очередь после остановки и запускает исполнитель задач."""
        await self.queue.recover()
        await self.worker.start()

    async def stop(self) -> None:
        """Останавливает фонового исполнителя задач."""
        await self.worker.stop()

    async def submit(
        self,
        operation: str,
        arguments: dict[str, Any] | None = None,
        *,
        priority: int = 0,
        max_attempts: int = 1,
        dedup_key: str | None = None,
    ) -> dict[str, Any]:
        """Добавляет браузерную задачу и возвращает её публичные данные.

        Args:
            operation: Имя поддерживаемой браузерной операции.
            arguments: JSON-объект с аргументами операции или None для пустого набора.
            priority: Приоритет задачи в диапазоне от -100 до 100.
            max_attempts: Максимальное количество попыток выполнения.
            dedup_key: Ключ дедупликации для повторного использования существующей задачи.

        Returns:
            Публичные данные задачи с признаком срабатывания дедупликации.
        """
        if arguments is not None and not isinstance(arguments, dict):
            raise BrowserMcpError("arguments должен быть JSON-объектом.")
        payload = arguments or {}
        self.browser_service.prepare_operation(operation, payload)
        submission = await self.queue.submit(
            operation,
            payload,
            priority=priority,
            max_attempts=max_attempts,
            dedup_key=dedup_key,
        )
        return {**submission.task.public_dict(), "duplicate": submission.duplicate}

    async def get(self, task_id: str) -> dict[str, Any]:
        """Возвращает публичные данные задачи по идентификатору.

        Args:
            task_id: Идентификатор задачи.

        Returns:
            Публичные поля задачи без исходных аргументов.
        """
        task = await self._require(task_id)
        return task.public_dict()

    async def result(self, task_id: str) -> dict[str, Any]:
        """Возвращает результат завершённой задачи.

        Args:
            task_id: Идентификатор завершённой задачи.

        Returns:
            Идентификатор, статус completed и результат задачи.
        """
        task = await self._require(task_id)
        if task.status != "completed":
            raise BrowserMcpError(
                f"Результат задачи {task_id!r} недоступен: текущий статус {task.status}."
            )
        return {"task_id": task.task_id, "status": task.status, "result": task.result}

    async def cancel(self, task_id: str) -> dict[str, Any]:
        """Отменяет ожидающую задачу и возвращает её публичные данные.

        Args:
            task_id: Идентификатор отменяемой задачи.

        Returns:
            Публичные данные задачи со статусом cancelled.
        """
        task = await self._require(task_id)
        if task.status == "cancelled":
            return task.public_dict()
        if task.status != "pending":
            raise BrowserMcpError(
                f"Задачу {task_id!r} нельзя отменить: текущий статус {task.status}."
            )
        cancelled = await self.queue.cancel(task_id)
        if not cancelled:
            task = await self._require(task_id)
            if task.status == "cancelled":
                return task.public_dict()
            raise BrowserMcpError(f"Задача {task_id!r} уже выполняется.")
        return (await self._require(task_id)).public_dict()

    async def list(
        self,
        *,
        status: TaskStatus | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Возвращает публичные данные задач с указанным статусом.

        Args:
            status: Необязательный фильтр по статусу задачи.
            limit: Максимальное количество задач в диапазоне от 1 до 200.

        Returns:
            Публичные данные задач в порядке убывания времени создания.
        """
        tasks = await self.queue.list(status=status, limit=limit)
        return [task.public_dict() for task in tasks]

    async def stats(self) -> dict[str, Any]:
        """Возвращает статистику очереди, исполнителя и поддерживаемых операций.

        Returns:
            Счётчики очереди, состояние исполнителя и список поддерживаемых операций.
        """
        return {
            **(await self.queue.stats()),
            "worker_running": self.worker.running,
            "supported_operations": list(self.browser_service.operation_names),
        }

    async def _require(self, task_id: str) -> TaskRecord:
        task = await self.queue.get(task_id)
        if task is None:
            raise BrowserMcpError(f"Задача {task_id!r} не найдена.")
        return task


__all__ = ["TaskService"]
