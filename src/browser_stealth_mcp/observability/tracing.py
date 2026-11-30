"""JSONL-трассировка операций с санитаризацией и метриками."""

from __future__ import annotations

import asyncio
import json
import math
import re
import uuid
from typing import Any, Literal, TypeGuard, cast

from chutils.fs import atomic_write, ensure_dir

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import ExecutionMetadata, OperationEvent
from browser_stealth_mcp.core.redaction import redact_text, safe_url

from .metrics import MetricsCollector

_OperationStatus = Literal["success", "error"]
_METADATA_FIELDS = ("trace_id", "task_id", "scenario_id", "run_id", "step_id")
_CLASS_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_READ_CHUNK_BYTES = 64 * 1024
_MAX_TAIL_BYTES = 4 * 1024 * 1024
_MAX_TAIL_LINES = 10_000


class OperationTracer:
    """Наблюдает за операциями, безопасно сохраняя события и обновляя метрики.

    При включённой трассировке события дописываются в events.jsonl под одним
    `asyncio.Lock`, а metrics.json атомарно обновляется через chutils. Чтение
    ограничено последними 4 МиБ и 10 000 непустыми строк JSONL.
    """

    def __init__(self, settings: Settings) -> None:
        """Создаёт наблюдатель и определяет файлы трассировки.

        Args:
            settings: Настройки с trace_enabled и effective_trace_dir.

        Returns:
            Инициализированный наблюдатель без открытых файловых дескрипторов.
        """
        self._enabled = settings.trace_enabled
        self._trace_dir = settings.effective_trace_dir
        self._events_path = self._trace_dir / "events.jsonl"
        self._metrics_path = self._trace_dir / "metrics.json"
        self._metrics = MetricsCollector()
        self._lock = asyncio.Lock()
        self._closed = False

    async def observe(self, event: OperationEvent) -> None:
        """Санитаризует событие, обновляет метрики и при необходимости сохраняет его.

        Если metadata.trace_id равен None, создаётся новый UUID. Методика не
        возвращает идентификатор: вызывающий сервис может заранее сгенерировать
        собственный trace_id и передать его в ExecutionMetadata.

        Args:
            event: Завершённая операция без исходных аргументов и результатов.

        Returns:
            None.

        Raises:
            RuntimeError: Если наблюдатель уже закрыт.
            ValueError: Если событие содержит недопустимые время или длительность.
            OSError: Если не удалось сохранить файлы трассировки.
        """
        async with self._lock:
            if self._closed:
                raise RuntimeError("Наблюдатель трассировки уже закрыт.")
            safe_event = _sanitize_event(event)
            self._metrics.record(safe_event)
            if not self._enabled:
                return
            ensure_dir(self._trace_dir)
            payload = _event_payload(safe_event)
            line = json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            )
            with self._events_path.open("a", encoding="utf-8") as stream:
                stream.write(f"{line}\n")
            self._persist_metrics()

    async def list_events(
        self,
        operation: str | None = None,
        status: _OperationStatus | None = None,
        task_id: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Возвращает последние безопасные события из ограниченного хвоста JSONL.

        Args:
            operation: Необязательный фильтр по имени операции.
            status: Необязательный фильтр по success или error.
            task_id: Необязательный фильтр по metadata.task_id.
            limit: Максимальное число событий; должно быть положительным.

        Returns:
            Словари событий, сначала самые новые. При отключённой трассировке
            возвращается пустой список.

        Raises:
            ValueError: Если limit меньше единицы.
            OSError: Если не удалось прочитать файл событий.
        """
        if limit < 1:
            raise ValueError("Лимит событий должен быть положительным.")
        async with self._lock:
            if not self._enabled:
                return []
            matches: list[dict[str, Any]] = []
            for line in self._read_tail_lines():
                event = _event_from_payload(line)
                if event is None or not _matches(event, operation, status, task_id):
                    continue
                matches.append(_event_payload(event))
                if len(matches) >= limit:
                    break
            return matches

    async def get_trace(
        self,
        trace_id: str,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Возвращает события одной трассы в хронологическом порядке.

        Выбираются последние `limit` совпадающих событий из ограниченного хвоста
        JSONL, после чего их порядок меняется на прямой.

        Args:
            trace_id: Идентификатор из metadata.trace_id.
            limit: Максимальное число событий; должно быть положительным.

        Returns:
            Словари событий трассы от старых к новым либо пустой список.

        Raises:
            ValueError: Если limit меньше единицы.
            OSError: Если не удалось прочитать файл событий.
        """
        if limit < 1:
            raise ValueError("Лимит событий трассы должен быть положительным.")
        async with self._lock:
            if not self._enabled:
                return []
            matches: list[OperationEvent] = []
            for line in self._read_tail_lines():
                event = _event_from_payload(line)
                if event is None or event.metadata.trace_id != trace_id:
                    continue
                matches.append(event)
                if len(matches) >= limit:
                    break
            matches.reverse()
            return [_event_payload(event) for event in matches]

    async def metrics(
        self,
        operation: str | None = None,
        window_minutes: float = 60,
    ) -> dict[str, Any]:
        """Возвращает текущие метрики, включая события при отключённой трассировке.

        Args:
            operation: Необязательное имя операции для фильтрации.
            window_minutes: Положительный размер окна в минутах.

        Returns:
            Словарь общих и пооперационных метрик.

        Raises:
            ValueError: Если параметры временного окна недопустимы.
        """
        async with self._lock:
            return self._metrics.snapshot(operation, window_minutes)

    async def close(self) -> None:
        """Записывает финальный снимок метрик и запрещает новые события.

        Повторные вызовы безопасны. Чтение уже сохранённых событий и метрик
        после закрытия остаётся доступным.

        Returns:
            None.

        Raises:
            OSError: Если не удалось сохранить финальный снимок метрик.
        """
        async with self._lock:
            if self._closed:
                return
            if self._enabled:
                self._persist_metrics()
            self._closed = True

    def _persist_metrics(self) -> None:
        """Атомарно записывает метрики стандартного часового окна."""
        atomic_write(
            self._metrics_path,
            self._metrics.snapshot(),
            ensure_ascii=False,
            allow_nan=False,
        )

    def _read_tail_lines(self) -> list[str]:
        """Читает ограниченный хвост JSONL от новых строк к старым."""
        lines: list[str] = []
        bytes_read = 0
        remainder = b""
        try:
            with self._events_path.open("rb") as stream:
                stream.seek(0, 2)
                position = stream.tell()
                while (
                    position > 0 and bytes_read < _MAX_TAIL_BYTES and len(lines) < _MAX_TAIL_LINES
                ):
                    read_size = min(
                        _READ_CHUNK_BYTES,
                        position,
                        _MAX_TAIL_BYTES - bytes_read,
                    )
                    position -= read_size
                    stream.seek(position)
                    chunk = stream.read(read_size)
                    if not chunk:
                        break
                    bytes_read += len(chunk)
                    parts = (chunk + remainder).split(b"\n")
                    remainder = parts[0]
                    for raw_line in reversed(parts[1:]):
                        decoded = _decode_line(raw_line)
                        if decoded is None:
                            continue
                        lines.append(decoded)
                        if len(lines) >= _MAX_TAIL_LINES:
                            return lines
                if position == 0 and len(lines) < _MAX_TAIL_LINES:
                    decoded = _decode_line(remainder)
                    if decoded is not None:
                        lines.append(decoded)
        except FileNotFoundError:
            return []
        return lines


def _sanitize_event(event: OperationEvent) -> OperationEvent:
    """Создаёт событие только из разрешённых полей и безопасных идентификаторов."""
    trace_id = _redact_optional(event.metadata.trace_id)
    if trace_id is None:
        trace_id = uuid.uuid4().hex
    metadata = ExecutionMetadata(
        trace_id=trace_id,
        task_id=_redact_optional(event.metadata.task_id),
        scenario_id=_redact_optional(event.metadata.scenario_id),
        run_id=_redact_optional(event.metadata.run_id),
        step_id=_redact_optional(event.metadata.step_id),
    )
    return OperationEvent(
        operation=redact_text(event.operation),
        status=event.status,
        started_at=event.started_at,
        duration_ms=event.duration_ms,
        error_type=_safe_error_name(event.error_type),
        safe_url=safe_url(event.safe_url),
        metadata=metadata,
    )


def _redact_optional(value: str | None) -> str | None:
    """Маскирует присваивания в необязательном идентификаторе."""
    return None if value is None else redact_text(value)


def _safe_error_name(value: str | None) -> str | None:
    """Оставляет только имя класса, отбрасывая возможный текст ошибки."""
    if value is None:
        return None
    candidate = value.split(":", 1)[0].strip()
    return candidate if _CLASS_NAME_RE.fullmatch(candidate) else "Exception"


def _event_payload(event: OperationEvent) -> dict[str, Any]:
    """Сериализует разрешённые поля события и вложенные метаданные."""
    return {
        "operation": event.operation,
        "status": event.status,
        "started_at": event.started_at,
        "duration_ms": event.duration_ms,
        "error_type": event.error_type,
        "safe_url": event.safe_url,
        "metadata": {
            "trace_id": event.metadata.trace_id,
            "task_id": event.metadata.task_id,
            "scenario_id": event.metadata.scenario_id,
            "run_id": event.metadata.run_id,
            "step_id": event.metadata.step_id,
        },
    }


def _event_from_payload(line: str) -> OperationEvent | None:
    """Проверяет JSON-событие и исключает любые посторонние поля."""
    try:
        decoded: object = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(decoded, dict):
        return None
    payload = cast(dict[str, object], decoded)
    operation = payload.get("operation")
    status = payload.get("status")
    started_at = payload.get("started_at")
    duration_ms = payload.get("duration_ms")
    error_type = payload.get("error_type")
    safe_url_value = payload.get("safe_url")
    metadata = payload.get("metadata")
    if (
        not isinstance(operation, str)
        or not isinstance(status, str)
        or status not in {"success", "error"}
    ):
        return None
    if not _finite_number(started_at) or not _finite_number(duration_ms):
        return None
    if float(duration_ms) < 0:
        return None
    if error_type is not None and not isinstance(error_type, str):
        return None
    if safe_url_value is not None and not isinstance(safe_url_value, str):
        return None
    if not isinstance(metadata, dict):
        return None
    metadata_values = cast(dict[str, object], metadata)
    identifiers: dict[str, str | None] = {}
    for field in _METADATA_FIELDS:
        value = metadata_values.get(field)
        if value is not None and not isinstance(value, str):
            return None
        identifiers[field] = value
    if identifiers["trace_id"] is None:
        return None
    event = OperationEvent(
        operation=operation,
        status=cast(_OperationStatus, status),
        started_at=float(started_at),
        duration_ms=float(duration_ms),
        error_type=error_type,
        safe_url=safe_url_value,
        metadata=ExecutionMetadata(**identifiers),
    )
    return _sanitize_event(event)


def _finite_number(value: object) -> TypeGuard[int | float]:
    """Проверяет, что значение является конечным числом, но не bool."""
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _decode_line(raw_line: bytes) -> str | None:
    """Декодирует непустую строку JSONL, пропуская повреждённые записи."""
    line = raw_line.rstrip(b"\r")
    if not line:
        return None
    try:
        return line.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _matches(
    event: OperationEvent,
    operation: str | None,
    status: _OperationStatus | None,
    task_id: str | None,
) -> bool:
    """Проверяет все необязательные фильтры списка событий."""
    return (
        (operation is None or event.operation == operation)
        and (status is None or event.status == status)
        and (task_id is None or event.metadata.task_id == task_id)
    )


__all__ = ["OperationTracer"]
