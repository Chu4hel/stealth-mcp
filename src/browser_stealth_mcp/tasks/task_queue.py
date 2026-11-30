"""SQLite-очередь браузерных задач с хранением статусов и результатов."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Literal, cast

from chutils.fs import ensure_dir

from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import DownloadArtifact, Screenshot

TaskStatus = Literal["pending", "running", "completed", "failed", "cancelled"]
_TASK_STATUSES = frozenset({"pending", "running", "completed", "failed", "cancelled"})


@dataclass(frozen=True, slots=True)
class TaskRecord:
    """Полная внутренняя запись задачи."""

    task_id: str
    operation: str
    arguments: dict[str, Any]
    status: TaskStatus
    priority: int
    attempts: int
    max_attempts: int
    dedup_key: str | None
    created_at: float
    updated_at: float
    started_at: float | None
    finished_at: float | None
    result: Any
    error: str | None

    def public_dict(self) -> dict[str, Any]:
        """Возвращает статус без исходных аргументов, которые могут содержать секреты.

        Returns:
            Публичные поля задачи без исходных аргументов.
        """
        return {
            "task_id": self.task_id,
            "operation": self.operation,
            "status": self.status,
            "priority": self.priority,
            "attempts": self.attempts,
            "max_attempts": self.max_attempts,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "result": self.result,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class TaskSubmission:
    """Результат добавления задачи, включая срабатывание дедупликации."""

    task: TaskRecord
    duplicate: bool


class SQLiteTaskQueue:
    """Последовательная очередь с одним исполнителем и устойчивым хранением."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._lock = asyncio.Lock()
        self._process_lock: BinaryIO | None = None
        self._conn: sqlite3.Connection | None = None
        if self.db_path != ":memory:":
            ensure_dir(Path(self.db_path).parent)
            self._process_lock = _acquire_process_lock(f"{self.db_path}.lock")
        try:
            self._conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                timeout=30.0,
            )
            self._conn.row_factory = sqlite3.Row
            self._init_db()
        except Exception:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
            _release_process_lock(self._process_lock)
            self._process_lock = None
            raise

    def _init_db(self) -> None:
        assert self._conn is not None
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS browser_tasks (
                    task_id TEXT PRIMARY KEY,
                    operation TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (
                        status IN ('pending', 'running', 'completed', 'failed', 'cancelled')
                    ),
                    priority INTEGER NOT NULL,
                    attempts INTEGER NOT NULL,
                    max_attempts INTEGER NOT NULL,
                    dedup_key TEXT UNIQUE,
                    result_json TEXT,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS browser_tasks_order "
                "ON browser_tasks(status, priority DESC, created_at ASC)"
            )

    async def submit(
        self,
        operation: str,
        arguments: dict[str, Any],
        *,
        priority: int = 0,
        max_attempts: int = 1,
        dedup_key: str | None = None,
    ) -> TaskSubmission:
        """Добавляет задачу в очередь и возвращает результат с признаком дедупликации.

        Args:
            operation: Имя операции для последовательного выполнения.
            arguments: JSON-сериализуемые аргументы операции.
            priority: Приоритет задачи в диапазоне от -100 до 100.
            max_attempts: Максимальное количество попыток выполнения.
            dedup_key: Ключ дедупликации для повторного использования существующей задачи.

        Returns:
            Сохранённая или ранее созданная задача с признаком дедупликации.
        """
        if not operation.strip():
            raise BrowserMcpError("operation не может быть пустым.")
        if not -100 <= priority <= 100:
            raise BrowserMcpError("priority должен быть в диапазоне от -100 до 100.")
        if not 1 <= max_attempts <= 5:
            raise BrowserMcpError("max_attempts должен быть в диапазоне от 1 до 5.")
        if dedup_key is not None:
            dedup_key = dedup_key.strip() or None
            if dedup_key is not None and len(dedup_key) > 128:
                raise BrowserMcpError("dedup_key не может превышать 128 символов.")
        try:
            arguments_json = json.dumps(
                arguments,
                ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise BrowserMcpError("Аргументы задачи должны быть JSON-сериализуемыми.") from exc

        now = time.time()
        task_id = uuid.uuid4().hex
        async with self._lock:
            assert self._conn is not None
            try:
                with self._conn:
                    self._conn.execute(
                        """
                        INSERT INTO browser_tasks (
                            task_id, operation, arguments_json, status, priority,
                            attempts, max_attempts, dedup_key, created_at, updated_at
                        ) VALUES (?, ?, ?, 'pending', ?, 0, ?, ?, ?, ?)
                        """,
                        (
                            task_id,
                            operation,
                            arguments_json,
                            priority,
                            max_attempts,
                            dedup_key,
                            now,
                            now,
                        ),
                    )
            except sqlite3.IntegrityError:
                if dedup_key is None:
                    raise BrowserMcpError("Не удалось сохранить задачу в SQLite.") from None
                existing = await self._get_unlocked(dedup_key=dedup_key)
                if existing is None:
                    raise BrowserMcpError("Не удалось сохранить задачу в SQLite.") from None
                return TaskSubmission(task=existing, duplicate=True)
            task = await self._get_unlocked(task_id=task_id)
            if task is None:
                raise BrowserMcpError("Сохранённая задача не найдена в SQLite.")
            return TaskSubmission(task=task, duplicate=False)

    async def claim(self) -> TaskRecord | None:
        """Атомарно берёт следующую pending-задачу и увеличивает счётчик попыток.

        Returns:
            Задача со статусом running или None, если очередь пуста.
        """
        async with self._lock:
            assert self._conn is not None
            row = self._conn.execute(
                """
                SELECT task_id FROM browser_tasks
                WHERE status = 'pending'
                ORDER BY priority DESC, rowid ASC
                LIMIT 1
                """
            ).fetchone()
            if row is None:
                return None
            now = time.time()
            with self._conn:
                self._conn.execute(
                    """
                    UPDATE browser_tasks
                    SET status = 'running', attempts = attempts + 1,
                        started_at = ?, updated_at = ?
                    WHERE task_id = ?
                    """,
                    (now, now, row["task_id"]),
                )
            return await self._get_unlocked(task_id=str(row["task_id"]))

    async def complete(self, task_id: str, result: Any) -> None:
        """Сохраняет результат успешно выполненной задачи.

        Args:
            task_id: Идентификатор выполняющейся задачи.
            result: JSON-сериализуемый результат; снимок экрана сохраняется как метаданные.
        """
        try:
            result_json = json.dumps(
                _normalize_result(result),
                ensure_ascii=False,
                allow_nan=False,
            )
        except (TypeError, ValueError) as exc:
            raise BrowserMcpError("Результат задачи не может быть сериализован в JSON.") from exc
        now = time.time()
        async with self._lock:
            assert self._conn is not None
            with self._conn:
                self._conn.execute(
                    """
                    UPDATE browser_tasks
                    SET status = 'completed', result_json = ?, error = NULL,
                        finished_at = ?, updated_at = ?
                    WHERE task_id = ? AND status = 'running'
                    """,
                    (result_json, now, now, task_id),
                )

    async def fail(self, task_id: str, error: str) -> TaskRecord:
        """Планирует повторную попытку или окончательно помечает задачу failed.

        Args:
            task_id: Идентификатор выполняющейся задачи.
            error: Текст ошибки для сохранения в записи задачи.

        Returns:
            Обновлённая задача со статусом pending или failed.
        """
        safe_error = error[:4000] or "Неизвестная ошибка выполнения задачи."
        now = time.time()
        async with self._lock:
            assert self._conn is not None
            row = self._conn.execute(
                "SELECT attempts, max_attempts FROM browser_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                raise BrowserMcpError(f"Задача {task_id!r} не найдена.")
            retry = int(row["attempts"]) < int(row["max_attempts"])
            status: TaskStatus = "pending" if retry else "failed"
            with self._conn:
                self._conn.execute(
                    """
                    UPDATE browser_tasks
                    SET status = ?, error = ?, finished_at = ?, updated_at = ?
                    WHERE task_id = ? AND status = 'running'
                    """,
                    (status, safe_error, None if retry else now, now, task_id),
                )
            task = await self._get_unlocked(task_id=task_id)
            if task is None:
                raise BrowserMcpError(f"Задача {task_id!r} не найдена.")
            return task

    async def cancel(self, task_id: str) -> bool:
        """Отменяет ожидающую задачу; выполняющуюся операцию безопасно не прерывать.

        Args:
            task_id: Идентификатор ожидающей задачи.

        Returns:
            True, если задача отменена, иначе False.
        """
        now = time.time()
        async with self._lock:
            assert self._conn is not None
            with self._conn:
                cursor = self._conn.execute(
                    """
                    UPDATE browser_tasks
                    SET status = 'cancelled', finished_at = ?, updated_at = ?
                    WHERE task_id = ? AND status = 'pending'
                    """,
                    (now, now, task_id),
                )
            return cursor.rowcount == 1

    async def get(self, task_id: str) -> TaskRecord | None:
        """Возвращает задачу по идентификатору или None, если она не найдена.

        Args:
            task_id: Идентификатор задачи.

        Returns:
            Запись задачи или None, если она не найдена.
        """
        async with self._lock:
            return await self._get_unlocked(task_id=task_id)

    async def list(
        self,
        *,
        status: TaskStatus | None = None,
        limit: int = 50,
    ) -> list[TaskRecord]:
        """Возвращает задачи с указанным статусом в обратном хронологическом порядке.

        Args:
            status: Необязательный фильтр по статусу задачи.
            limit: Максимальное количество задач в диапазоне от 1 до 200.

        Returns:
            Задачи в порядке убывания времени создания.
        """
        if status is not None and status not in _TASK_STATUSES:
            raise BrowserMcpError(f"Неизвестный статус задачи: {status!r}.")
        if not 1 <= limit <= 200:
            raise BrowserMcpError("limit должен быть в диапазоне от 1 до 200.")
        async with self._lock:
            assert self._conn is not None
            if status is None:
                rows = self._conn.execute(
                    "SELECT * FROM browser_tasks ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT * FROM browser_tasks
                    WHERE status = ? ORDER BY created_at DESC LIMIT ?
                    """,
                    (status, limit),
                ).fetchall()
            return [self._from_row(row) for row in rows]

    async def stats(self) -> dict[str, int]:
        """Возвращает количество задач по каждому статусу и общее количество.

        Returns:
            Количество задач по статусам и общее число под ключом total.
        """
        async with self._lock:
            assert self._conn is not None
            rows = self._conn.execute(
                "SELECT status, COUNT(*) AS count FROM browser_tasks GROUP BY status"
            ).fetchall()
            counts = {status: 0 for status in _TASK_STATUSES}
            for row in rows:
                counts[str(row["status"])] = int(row["count"])
            counts["total"] = sum(counts.values())
            return counts

    async def recover(self) -> int:
        """Завершает running-задачи, оставшиеся после аварийной остановки сервера.

        Returns:
            Количество задач, переведённых из running в failed.
        """
        now = time.time()
        async with self._lock:
            assert self._conn is not None
            with self._conn:
                cursor = self._conn.execute(
                    """
                    UPDATE browser_tasks
                    SET status = 'failed', error = ?,
                        finished_at = ?, updated_at = ?
                    WHERE status = 'running'
                    """,
                    ("Выполнение прервано остановкой сервера.", now, now),
                )
            return cursor.rowcount

    async def close(self) -> None:
        """Закрывает соединение с SQLite и освобождает файловую блокировку."""
        async with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
            _release_process_lock(self._process_lock)
            self._process_lock = None

    async def _get_unlocked(
        self,
        *,
        task_id: str | None = None,
        dedup_key: str | None = None,
    ) -> TaskRecord | None:
        assert self._conn is not None
        if task_id is not None:
            row = self._conn.execute(
                "SELECT * FROM browser_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        elif dedup_key is not None:
            row = self._conn.execute(
                "SELECT * FROM browser_tasks WHERE dedup_key = ?",
                (dedup_key,),
            ).fetchone()
        else:
            return None
        return self._from_row(row) if row is not None else None

    @staticmethod
    def _from_row(row: sqlite3.Row) -> TaskRecord:
        result_json = row["result_json"]
        return TaskRecord(
            task_id=str(row["task_id"]),
            operation=str(row["operation"]),
            arguments=json.loads(str(row["arguments_json"])),
            status=cast(TaskStatus, str(row["status"])),
            priority=int(row["priority"]),
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            dedup_key=str(row["dedup_key"]) if row["dedup_key"] is not None else None,
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
            started_at=float(row["started_at"]) if row["started_at"] is not None else None,
            finished_at=float(row["finished_at"]) if row["finished_at"] is not None else None,
            result=json.loads(str(result_json)) if result_json is not None else None,
            error=str(row["error"]) if row["error"] is not None else None,
        )


def _acquire_process_lock(path: str) -> BinaryIO:
    handle = Path(path).open("a+b")  # noqa: SIM115
    try:
        if os.name == "nt":
            import msvcrt

            if Path(path).stat().st_size == 0:
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl_api = cast(Any, fcntl)
            fcntl_api.flock(handle.fileno(), fcntl_api.LOCK_EX | fcntl_api.LOCK_NB)
    except OSError:
        handle.close()
        raise BrowserMcpError(
            "Файл очереди уже используется другим MCP-сервером. "
            "Выберите другой BROWSER_STEALTH_MCP_TASK_QUEUE_DB_PATH."
        ) from None
    return handle


def _release_process_lock(handle: BinaryIO | None) -> None:
    if handle is None:
        return
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl_api = cast(Any, fcntl)
            fcntl_api.flock(handle.fileno(), fcntl_api.LOCK_UN)
    finally:
        handle.close()


def _normalize_result(value: Any) -> Any:
    if isinstance(value, Screenshot):
        return {
            "path": str(value.path),
            "image_format": value.image_format,
            "size_bytes": len(value.data),
        }
    if isinstance(value, DownloadArtifact):
        return {
            "path": str(value.path),
            "suggested_name": value.suggested_name,
            "size_bytes": value.size_bytes,
        }
    return value


__all__ = ["SQLiteTaskQueue", "TaskRecord", "TaskStatus", "TaskSubmission"]
