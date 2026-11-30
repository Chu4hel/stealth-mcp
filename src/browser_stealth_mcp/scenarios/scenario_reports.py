"""Модели безопасных отчётов о шагах и запусках сценариев."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from browser_stealth_mcp.core.locator_models import AssertionKind

Identifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
]


class StepReport(BaseModel):
    """Безопасный результат шага без аргументов, ожиданий и фактических значений.

    Args:
        step_id: Идентификатор шага сценария.
        operation: Выполненная операция.
        phase: Основная последовательность или cleanup.
        status: Успех, ошибка или пропуск в dry-run.
        started_at: Время начала в UTC-секундах.
        finished_at: Время завершения в UTC-секундах.
        duration_ms: Длительность операции и проверок в миллисекундах.
        error_type: Только имя класса ошибки, без её сообщения.
        assertion_kind: Вид проверки шага.
        assertion_kinds: Виды выполненных проверок.
        healed: Признак использования исцеления локатора.
        screenshot_path: Путь к необязательному скриншоту ошибки.
    """

    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)

    step_id: Identifier
    operation: str = Field(min_length=1, max_length=100)
    phase: Literal["main", "cleanup"] = "main"
    status: Literal["success", "error", "skipped"] = "success"
    started_at: float = Field(default=0.0, ge=0.0)
    finished_at: float = Field(default=0.0, ge=0.0)
    duration_ms: float = Field(default=0.0, ge=0.0)
    error_type: str | None = Field(default=None, max_length=200)
    assertion_kind: AssertionKind | None = None
    assertion_kinds: list[AssertionKind] = Field(default_factory=list)
    healed: bool = False
    screenshot_path: str | None = Field(default=None, max_length=4096)


class ScenarioReport(BaseModel):
    """Итог запуска сценария и безопасные сведения о каждом шаге.

    Args:
        schema_version: Версия схемы отчёта.
        run_id: UUID запуска в канонической hex-форме.
        scenario_id: Идентификатор сценария.
        trace_id: Идентификатор трассы операций.
        scenario_hash: SHA-256 сохранённого документа сценария.
        replay_of_run_id: Исходный запуск для отчёта replay.
        status: Итог запуска: passed или failed.
        started_at: Время начала в UTC-секундах.
        finished_at: Время завершения в UTC-секундах.
        duration_ms: Полная длительность запуска.
        total_steps: Количество записей о шагах.
        successful_steps: Количество успешных шагов.
        failed_steps: Количество ошибок.
        skipped_steps: Количество пропущенных dry-run шагов.
        error_type: Имя класса первой ошибки запуска.
        report_format: Сохранённые форматы отчёта.
        dry_run: Признак replay без выполнения операций.
        steps: Безопасные результаты основных и cleanup шагов.
        snapshot_path: Путь к неизменяемому снимку сценария.
        report_path: Путь к каноническому JSON-отчёту.
        html_report_path: Путь к HTML-отчёту или None.
    """

    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)

    schema_version: Literal[1] = 1
    run_id: str
    scenario_id: Identifier
    trace_id: str | None = None
    scenario_hash: str = Field(min_length=64, max_length=64)
    replay_of_run_id: str | None = None
    status: Literal["passed", "failed"] = "passed"
    started_at: float = Field(default=0.0, ge=0.0)
    finished_at: float = Field(default=0.0, ge=0.0)
    duration_ms: float = Field(default=0.0, ge=0.0)
    total_steps: int = Field(default=0, ge=0)
    successful_steps: int = Field(default=0, ge=0)
    failed_steps: int = Field(default=0, ge=0)
    skipped_steps: int = Field(default=0, ge=0)
    error_type: str | None = Field(default=None, max_length=200)
    report_format: Literal["json", "html", "both"] = "both"
    dry_run: bool = False
    steps: list[StepReport] = Field(default_factory=list)
    snapshot_path: str | None = Field(default=None, max_length=4096)
    report_path: str | None = Field(default=None, max_length=4096)
    html_report_path: str | None = Field(default=None, max_length=4096)

    @field_validator("run_id", "replay_of_run_id", mode="before")
    @classmethod
    def _validate_run_id(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("run_id должен быть UUID в строковой форме.")
        try:
            from uuid import UUID

            return UUID(value).hex
        except ValueError as exc:
            raise ValueError("run_id должен быть корректным UUID.") from exc

    @field_validator("scenario_hash")
    @classmethod
    def _validate_hash(cls, value: str) -> str:
        import re

        if re.fullmatch(r"[0-9a-f]{64}", value) is None:
            raise ValueError("scenario_hash должен быть SHA-256 в hex-форме.")
        return value


__all__ = ["ScenarioReport", "StepReport"]
