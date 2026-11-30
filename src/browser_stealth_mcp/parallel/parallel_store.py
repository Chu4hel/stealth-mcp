"""Безопасное хранение агрегированных результатов параллельных запусков."""

from __future__ import annotations

import json
import math
import uuid
from typing import Any

from chutils.fs import atomic_write, ensure_dir

from browser_stealth_mcp.config.settings import Settings

_SENSITIVE_KEY_PARTS = (
    "apikey",
    "argument",
    "auth",
    "authorization",
    "cookie",
    "credential",
    "header",
    "input",
    "payload",
    "password",
    "passwd",
    "proxy",
    "result",
    "script",
    "secret",
    "token",
    "variable",
)
_RUN_FIELDS = (
    "run_id",
    "status",
    "count",
    "max_concurrency",
    "started_at",
    "finished_at",
    "duration_ms",
)


def _safe_uuid(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _safe_text(value: Any, *, limit: int = 500) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if text and len(text) <= limit else None


def _safe_identifier(value: Any) -> str | None:
    if not isinstance(value, str) or not value.isidentifier():
        return None
    return value[:100]


def _safe_count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _safe_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _safe_key(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.strip()
    normalized = "".join(character for character in key.lower() if character.isalnum())
    if not key or len(key) > 100 or any(part in normalized for part in _SENSITIVE_KEY_PARTS):
        return None
    return key


def _safe_summary(value: Any) -> dict[str, str | int | float | bool | None]:
    if not isinstance(value, dict):
        return {}
    summary: dict[str, str | int | float | bool | None] = {}
    for raw_key, raw_value in value.items():
        key = _safe_key(raw_key)
        if key is None:
            continue
        if (
            raw_value is None
            or isinstance(raw_value, (bool, int))
            or (isinstance(raw_value, float) and math.isfinite(raw_value))
            or (isinstance(raw_value, str) and len(raw_value) <= 500)
        ):
            summary[key] = raw_value
    return summary


def _safe_reports(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    reports: dict[str, str] = {}
    for report_format, raw_path in value.items():
        if report_format not in {"json", "markdown", "html"}:
            continue
        if isinstance(raw_path, dict):
            raw_path = raw_path.get("path")
        path = _safe_text(raw_path, limit=2000)
        if path is not None:
            reports[report_format] = path
    return reports


def _safe_assertions(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    assertions: list[dict[str, str]] = []
    for raw_assertion in value:
        if not isinstance(raw_assertion, dict):
            continue
        assertion: dict[str, str] = {}
        for field in ("kind", "status"):
            safe_value = _safe_text(raw_assertion.get(field), limit=100)
            if safe_value is not None:
                assertion[field] = safe_value
        error_type = _safe_identifier(raw_assertion.get("error_type"))
        if error_type is not None:
            assertion["error_type"] = error_type
        if assertion:
            assertions.append(assertion)
    return assertions


def _safe_steps(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    steps: list[dict[str, Any]] = []
    for position, raw_step in enumerate(value):
        if not isinstance(raw_step, dict):
            continue
        step: dict[str, Any] = {}
        index = _safe_count(raw_step.get("index", position))
        if index is not None:
            step["index"] = index
        for field in ("step_id", "operation", "status", "started_at", "finished_at"):
            safe_value = _safe_text(raw_step.get(field), limit=200)
            if safe_value is not None:
                step[field] = safe_value
        duration = _safe_number(raw_step.get("duration_ms"))
        if duration is not None:
            step["duration_ms"] = duration
        error_type = _safe_identifier(raw_step.get("error_type"))
        if error_type is not None:
            step["error_type"] = error_type
        assertions = _safe_assertions(raw_step.get("assertions"))
        if assertions:
            step["assertions"] = assertions
        if step:
            steps.append(step)
    return steps


def _safe_slot(value: Any, *, position: int) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {"index": position, "status": "error", "error_type": "TypeError"}
    slot: dict[str, Any] = {}
    index = _safe_count(value.get("index", position))
    if index is not None:
        slot["index"] = index
    run_id = _safe_uuid(value.get("run_id"))
    if run_id is not None:
        slot["run_id"] = run_id
    for field in ("scenario_id", "status", "started_at", "finished_at"):
        safe_value = _safe_text(value.get(field), limit=200)
        if safe_value is not None:
            slot[field] = safe_value
    duration = _safe_number(value.get("duration_ms"))
    if duration is not None:
        slot["duration_ms"] = duration
    error_type = _safe_identifier(value.get("error_type"))
    if error_type is not None:
        slot["error_type"] = error_type
    if "summary" in value:
        slot["summary"] = _safe_summary(value["summary"])
    steps = _safe_steps(value.get("steps"))
    if steps:
        slot["steps"] = steps
    reports = _safe_reports(value.get("reports"))
    if reports:
        slot["reports"] = reports
    return slot


def _safe_run(value: dict[str, Any]) -> dict[str, Any]:
    run_id = _safe_uuid(value.get("run_id"))
    if run_id is None:
        raise ValueError("run_id должен быть корректным UUID.")
    run: dict[str, Any] = {"run_id": run_id}
    for field in _RUN_FIELDS[1:]:
        if field not in value:
            continue
        if field in {"count", "max_concurrency"}:
            safe_value: Any = _safe_count(value[field])
        elif field == "duration_ms":
            safe_value = _safe_number(value[field])
        else:
            safe_value = _safe_text(value[field], limit=200)
        if safe_value is not None:
            run[field] = safe_value
    raw_slots = value.get("slots", [])
    if not isinstance(raw_slots, list):
        raise ValueError("slots должен быть списком отчётов слотов.")
    run["slots"] = [_safe_slot(slot, position=position) for position, slot in enumerate(raw_slots)]
    run["summary"] = _safe_summary(value.get("summary"))
    return run


class ParallelStore:
    """Хранилище агрегированных статусов без аргументов, переменных и результатов.

    Args:
        settings: Настройки сервера с каталогом параллельных запусков.
    """

    def __init__(self, settings: Settings) -> None:
        self._directory = settings.effective_parallel_dir
        ensure_dir(self._directory)

    def save(self, run: dict[str, Any]) -> dict[str, Any]:
        """Безопасно сохраняет агрегированный статус параллельного запуска.

        Args:
            run: Агрегированный отчёт. Если run_id отсутствует, создаётся новый UUID.

        Returns:
            Нормализованный отчёт, содержащий только безопасные поля.

        Raises:
            TypeError: Если run не является JSON-объектом.
            ValueError: Если идентификатор, слоты или их структура некорректны.
            OSError: Если не удалось записать файл статуса.
        """
        if not isinstance(run, dict):
            raise TypeError("run должен быть JSON-объектом.")
        payload = dict(run)
        if payload.get("run_id") is None:
            payload["run_id"] = str(uuid.uuid4())
        safe_run = _safe_run(payload)
        path = self._directory / f"{safe_run['run_id']}.json"
        ensure_dir(self._directory)
        atomic_write(path, safe_run, indent=2, ensure_ascii=False, sort_keys=True)
        return safe_run

    def get(self, run_id: str) -> dict[str, Any]:
        """Читает безопасный агрегированный статус по идентификатору запуска.

        Args:
            run_id: UUID параллельного запуска.

        Returns:
            Нормализованный отчёт без исходных аргументов и секретов.

        Raises:
            ValueError: Если run_id не является UUID или файл повреждён.
            KeyError: Если параллельный запуск не найден.
            OSError: Если не удалось прочитать файл статуса.
        """
        canonical_id = _safe_uuid(run_id)
        if canonical_id is None:
            raise ValueError("run_id должен быть корректным UUID.")
        path = self._directory / f"{canonical_id}.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise KeyError(f"Параллельный запуск {canonical_id!r} не найден.") from None
        if not isinstance(payload, dict):
            raise ValueError("Файл параллельного запуска должен содержать JSON-объект.")
        if _safe_uuid(payload.get("run_id")) != canonical_id:
            raise ValueError("run_id в файле не соответствует имени файла.")
        return _safe_run(payload)

    def list(self, limit: int = 20) -> list[dict[str, Any]]:
        """Возвращает последние безопасные статусы параллельных запусков.

        Args:
            limit: Максимальное количество запусков; должно быть положительным.

        Returns:
            Отчёты в порядке убывания времени начала.

        Raises:
            TypeError: Если limit не является целым числом.
            ValueError: Если limit неположительный.
            OSError: Если не удалось прочитать файл статуса.
        """
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit должен быть целым числом.")
        if limit < 1:
            raise ValueError("limit должен быть больше нуля.")
        runs: list[dict[str, Any]] = []
        for path in self._directory.glob("*.json"):
            if _safe_uuid(path.stem) is None:
                continue
            runs.append(self.get(path.stem))
        runs.sort(
            key=lambda run: (str(run.get("started_at", "")), str(run["run_id"])),
            reverse=True,
        )
        return runs[:limit]


__all__ = ["ParallelStore"]
