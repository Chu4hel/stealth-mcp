"""Декларативная схема извлечения данных со страницы."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ExtractType = Literal[
    "text",
    "number",
    "money",
    "percent",
    "date",
    "datetime",
    "attr",
    "href",
    "src",
    "bool",
]

_FIELD_NAME = re.compile(r"[^\W\d]\w{0,63}", re.UNICODE)
_RESERVED = frozenset({"fields", "item", "limit", "locale"})


class ExtractField(BaseModel):
    """Одно поле записи: где его взять и как привести значение.

    Attributes:
        selector: CSS-селектор внутри элемента-записи; `None` — сама запись.
        type: Тип значения: текст, число, деньги, проценты, дата, атрибут, ссылка,
            источник изображения или признак наличия.
        attr: Имя атрибута для `type="attr"`.
        regex: Необязательное регулярное выражение для сужения значения.
        group: Номер группы регулярного выражения, из которой берётся значение.
        all: Собирать все совпадения селектора в список вместо первого.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    selector: str | None = None
    type: ExtractType = "text"
    attr: str | None = None
    regex: str | None = None
    group: int = Field(default=0, ge=0)
    all: bool = False

    @model_validator(mode="after")
    def _validate_field(self) -> ExtractField:
        if self.selector is not None and not self.selector.strip():
            raise ValueError("Селектор поля не может быть пустым.")
        if self.type == "attr" and not (self.attr and self.attr.strip()):
            raise ValueError("Для поля с type='attr' требуется имя атрибута.")
        if self.attr is not None and self.type != "attr":
            raise ValueError("Атрибут указывается только для поля с type='attr'.")
        if self.regex is not None:
            try:
                pattern = re.compile(self.regex)
            except re.error as exc:
                raise ValueError(f"Некорректное регулярное выражение: {exc}") from exc
            if self.group > (pattern.groups or 0):
                raise ValueError(f"В регулярном выражении нет группы {self.group}.")
        return self


class ExtractSpec(BaseModel):
    """Схема извлечения: повторяющиеся записи и поля внутри них.

    Attributes:
        fields: Именованные поля записи; имена становятся ключами результата.
            Поля можно передать и на верхнем уровне схемы, без обёртки `fields`.
        item: CSS-селектор повторяющейся записи; `None` — одна запись на страницу.
        limit: Максимальное количество записей.
        locale: Локаль для разбора чисел и дат; по умолчанию берётся `lang` страницы.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    fields: dict[str, ExtractField] = Field(min_length=1, max_length=40)
    item: str | None = None
    limit: int = Field(default=20, ge=1, le=200)
    locale: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _accept_flat_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict) or "fields" in data:
            return data
        flat = {key: value for key, value in data.items() if key not in _RESERVED}
        if not flat:
            return data
        nested = {key: value for key, value in data.items() if key in _RESERVED}
        nested["fields"] = flat
        return nested

    @model_validator(mode="after")
    def _validate_spec(self) -> ExtractSpec:
        for name in self.fields:
            if not _FIELD_NAME.fullmatch(name):
                raise ValueError(
                    f"Недопустимое имя поля {name!r}: нужно слово из букв, цифр "
                    "и подчёркиваний, начинающееся с буквы."
                )
        if self.item is not None and not self.item.strip():
            raise ValueError("Селектор записи не может быть пустым.")
        if self.locale is not None and not self.locale.strip():
            raise ValueError("Локаль не может быть пустой строкой.")
        return self


__all__ = ["ExtractField", "ExtractSpec", "ExtractType"]
