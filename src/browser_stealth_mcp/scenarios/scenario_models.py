"""Строгие модели сценариев и безопасных отчётов без runtime-аргументов."""

from __future__ import annotations

import math
from typing import Annotated, Any, Literal

from chutils.secret_manager import EnvProvider
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.locator_models import AssertionKind as AssertionKind

from .scenario_reports import ScenarioReport as ScenarioReport
from .scenario_reports import StepReport as StepReport

ReportFormat = Literal["json", "html", "both"]
Identifier = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
]
VariableName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=128,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*$",
    ),
]
OperationName = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
        pattern=r"^[a-z][a-z0-9_]*$",
    ),
]


class ScenarioOptions(BaseModel):
    """Параметры захвата скриншота и формата отчёта.

    Attributes:
        screenshot_on_failure: Снимать экран после ошибки шага.
        report_format: Форматы сохраняемого отчёта.
    """

    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)

    screenshot_on_failure: bool = True
    report_format: ReportFormat = "both"


class _StrictModel(BaseModel):
    """Общая конфигурация строгих моделей сценария."""

    model_config = ConfigDict(extra="forbid", strict=True, validate_assignment=True)


class ScenarioStep(_StrictModel):
    """Одна операция сценария.

    Args:
        id: Уникальный идентификатор шага.
        operation: Имя операции из allowlist сервиса.
        arguments: JSON-аргументы операции с возможными плейсхолдерами.
        continue_on_error: Продолжать сценарий после ошибки этого шага.
    """

    id: Identifier
    operation: OperationName
    arguments: dict[str, Any]
    continue_on_error: bool = False

    @field_validator("arguments")
    @classmethod
    def _validate_arguments(cls, value: dict[str, Any]) -> dict[str, Any]:
        _require_json_value(value)
        return value


class ScenarioDocument(_StrictModel):
    """Версионированный документ сценария с шаблонами вместо секретов.

    Args:
        schema_version: Версия схемы документа.
        id: Идентификатор сценария.
        base_url: Базовый URL для плейсхолдера ${BASE_URL}.
        variables: Значения переменных по умолчанию.
        secrets: Имена переменных окружения с секретными значениями.
        options: Параметры выполнения и отчёта.
        steps: Основные шаги сценария.
        cleanup: Шаги, выполняемые в блоке finally.
    """

    schema_version: Literal[1] = 1
    id: Identifier
    base_url: str | None = Field(default=None, max_length=2048)
    variables: dict[VariableName, str] = Field(default_factory=dict)
    secrets: list[VariableName] = Field(default_factory=list)
    options: ScenarioOptions
    steps: list[ScenarioStep]
    cleanup: list[ScenarioStep] = Field(default_factory=list)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("base_url не может быть пустым.")
        return value

    @field_validator("secrets")
    @classmethod
    def _validate_secrets(cls, value: list[VariableName]) -> list[VariableName]:
        if len(value) != len(set(value)):
            raise ValueError("Имена секретов не должны повторяться.")
        return value

    @model_validator(mode="after")
    def _validate_unique_steps(self) -> ScenarioDocument:
        steps = [*self.steps, *self.cleanup]
        identifiers = [step.id for step in steps]
        if len(identifiers) != len(set(identifiers)):
            raise ValueError("Идентификаторы основных и cleanup-шагов должны быть уникальны.")
        overlap = sorted(set(self.variables) & set(self.secrets))
        if overlap:
            raise ValueError("Переменная не может одновременно быть обычной и секретной.")
        return self


def ensure_no_secret_values(value: Any, secret_names: list[str]) -> None:
    """Проверяет, что сохраняемое значение не содержит значения секретов окружения.

    Args:
        value: JSON-совместимое значение документа или отчёта.
        secret_names: Имена переменных окружения, значения которых запрещено сохранять.

    Returns:
        None, если сохраняемое значение не содержит значений секретов.

    Raises:
        BrowserMcpError: Если значение содержит непустой секрет из окружения.
    """
    provider = EnvProvider()
    secrets = [
        secret
        for name in secret_names
        if (secret := provider.get(name, "browser-stealth-mcp")) not in (None, "")
    ]
    if not secrets:
        return
    if _contains_secret(value, frozenset(secrets)):
        raise BrowserMcpError("Значение секрета обнаружено в сохраняемых данных.")


def _contains_secret(value: Any, secrets: frozenset[str]) -> bool:
    if isinstance(value, str):
        return any(secret in value for secret in secrets)
    if isinstance(value, dict):
        return any(
            _contains_secret(key, secrets) or _contains_secret(item, secrets)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_contains_secret(item, secrets) for item in value)
    return False


def _require_json_value(value: Any) -> None:
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Аргументы не могут содержать NaN или бесконечность.")
        return
    if isinstance(value, list):
        for item in value:
            _require_json_value(item)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Ключи аргументов должны быть строками.")
            _require_json_value(item)
        return
    raise ValueError("Аргументы операции должны быть JSON-совместимыми.")


__all__ = [
    "AssertionKind",
    "ReportFormat",
    "ScenarioDocument",
    "ScenarioOptions",
    "ScenarioReport",
    "ScenarioStep",
    "StepReport",
    "ensure_no_secret_values",
]
