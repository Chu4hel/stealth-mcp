"""Строгие модели локаторов и проверок страницы."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

AssertionKind = Literal[
    "visible",
    "hidden",
    "text",
    "value",
    "attribute",
    "url",
    "title",
    "count",
]


class LocatorSpec(BaseModel):
    """Описание элемента с DOM- и семантическими стратегиями поиска."""

    model_config = ConfigDict(extra="forbid", strict=True)

    selector: str | None = None
    role: str | None = None
    name: str | None = None
    text: str | None = None
    vision: str | None = None
    exact: bool = False

    @model_validator(mode="after")
    def _require_strategy(self) -> LocatorSpec:
        values = (
            self.selector,
            self.role,
            self.name,
            self.text,
            self.vision,
        )
        if not any(isinstance(value, str) and value.strip() for value in values):
            raise ValueError("Локатор должен содержать хотя бы одну стратегию поиска.")
        return self


class AssertionSpec(BaseModel):
    """Проверка состояния страницы без выполнения произвольного JavaScript."""

    model_config = ConfigDict(extra="forbid", strict=True)

    kind: AssertionKind
    locator: LocatorSpec | None = None
    expected: str | int | bool | None = None
    attribute: str | None = None
    timeout_ms: int = Field(default=5000, ge=100, le=120_000)
    exact: bool = True

    @model_validator(mode="after")
    def _validate_kind(self) -> AssertionSpec:
        if (
            self.kind
            in {
                "visible",
                "hidden",
                "text",
                "value",
                "attribute",
                "count",
            }
            and self.locator is None
        ):
            raise ValueError("Для этой проверки требуется locator.")
        if (
            self.kind
            in {
                "text",
                "value",
                "attribute",
                "url",
                "title",
                "count",
            }
            and self.expected is None
        ):
            raise ValueError("Для этой проверки требуется expected.")
        if self.kind == "attribute" and not self.attribute:
            raise ValueError("Для проверки attribute требуется имя атрибута.")
        if self.kind == "count" and (
            isinstance(self.expected, bool) or not isinstance(self.expected, int)
        ):
            raise ValueError("Для проверки count expected должен быть целым числом.")
        return self


__all__ = ["AssertionKind", "AssertionSpec", "LocatorSpec"]
