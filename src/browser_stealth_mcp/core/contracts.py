"""Общие контракты расширенных браузерных операций."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .extract_models import ExtractField, ExtractSpec, ExtractType
from .locator_models import AssertionSpec, LocatorSpec


class VisionRegion(BaseModel):
    """Прямоугольная область экрана для локального распознавания текста."""

    model_config = ConfigDict(extra="forbid")

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


StorageKind = Literal["local", "session"]


class CookieSpec(BaseModel):
    """Cookie для записи в контекст браузера."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=256)
    value: str = Field(max_length=4096)
    domain: str | None = Field(default=None, min_length=1, max_length=253)
    path: str = Field(default="/", min_length=1, max_length=1024)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    expires: float | None = None
    http_only: bool = False
    secure: bool = False
    same_site: Literal["Strict", "Lax", "None"] | None = None

    @model_validator(mode="after")
    def _require_domain_or_url(self) -> CookieSpec:
        if not self.domain and not self.url:
            raise ValueError("Укажите domain или url, чтобы браузер знал, куда писать cookie.")
        return self

    def as_browser_dict(self) -> dict[str, Any]:
        """Представление cookie без пустых полей для драйвера.

        Returns:
            Словарь с заполненными полями cookie в общем для драйверов виде.
        """
        payload: dict[str, Any] = {
            "name": self.name,
            "value": self.value,
            "path": self.path,
            "http_only": self.http_only,
            "secure": self.secure,
        }
        if self.domain is not None:
            payload["domain"] = self.domain
        if self.url is not None:
            payload["url"] = self.url
        if self.expires is not None:
            payload["expires"] = self.expires
        if self.same_site is not None:
            payload["same_site"] = self.same_site
        return payload


@dataclass(frozen=True, slots=True)
class ExecutionMetadata:
    """Идентификаторы для связи операции с задачей, сценарием или трассой."""

    trace_id: str | None = None
    task_id: str | None = None
    scenario_id: str | None = None
    run_id: str | None = None
    step_id: str | None = None


@dataclass(frozen=True, slots=True)
class OperationEvent:
    """Безопасное событие операции без исходных аргументов и результатов."""

    operation: str
    status: Literal["success", "error"]
    started_at: float
    duration_ms: float
    error_type: str | None
    safe_url: str | None
    metadata: ExecutionMetadata


class OperationObserver(Protocol):
    """Приёмник событий выполнения браузерных операций."""

    async def observe(self, event: OperationEvent) -> None:
        """Сохраняет или агрегирует завершённую операцию.

        Args:
            event: Безопасное событие без аргументов, результатов и секретов.
        """
        ...


__all__ = [
    "AssertionSpec",
    "CookieSpec",
    "ExecutionMetadata",
    "ExtractField",
    "ExtractSpec",
    "ExtractType",
    "LocatorSpec",
    "OperationEvent",
    "OperationObserver",
    "StorageKind",
    "VisionRegion",
]
