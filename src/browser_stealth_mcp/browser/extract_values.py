"""Приведение сырых значений страницы к типам схемы извлечения."""

from __future__ import annotations

import re
from typing import Any

from browser_stealth_mcp.browser.extract_dates import parse_date
from browser_stealth_mcp.browser.extract_numbers import (
    parse_money,
    parse_number,
    parse_percent,
)
from browser_stealth_mcp.core.extract_models import ExtractField

_SPACES = re.compile(r"[\s\u00a0\u202f\u2009]+")
_MAX_REGEX_INPUT = 2000


def normalize_text(value: str) -> str:
    """Схлопывает пробелы и обрезает края.

    Args:
        value: Исходный текст элемента.

    Returns:
        Нормализованный текст без пустых краёв.
    """
    return _SPACES.sub(" ", value).strip()


def _apply_regex(value: str, field: ExtractField) -> str | None:
    if field.regex is None:
        return value
    match = re.search(field.regex, value[:_MAX_REGEX_INPUT], re.DOTALL)
    if match is None:
        return None
    try:
        return match.group(field.group)
    except IndexError:
        return None


def coerce_value(raw: Any, field: ExtractField, locale: str) -> Any:
    """Приводит одно сырое значение к типу поля.

    Args:
        raw: Строка из DOM, `True` для `bool` или `None`.
        field: Описание поля схемы.
        locale: Локаль разбора чисел и дат.

    Returns:
        Значение нужного типа либо `None`, если данные не разобраны.
    """
    if raw is None:
        return None
    if isinstance(raw, list):
        values = [coerce_value(item, field, locale) for item in raw]
        return [value for value in values if value is not None]
    if field.type == "bool":
        return True
    if not isinstance(raw, str):
        return None
    text = normalize_text(raw) if field.type == "text" else raw.strip()
    if not text:
        return None
    narrowed = _apply_regex(text, field)
    if narrowed is None:
        return None
    text = narrowed.strip()
    if not text:
        return None
    if field.type in {"text", "attr", "href", "src"}:
        return normalize_text(text) if field.type == "text" else text
    if field.type == "number":
        return parse_number(text, locale)
    if field.type == "money":
        return parse_money(text, locale)
    if field.type == "percent":
        return parse_percent(text, locale)
    if field.type == "date":
        return parse_date(text, locale, with_time=False)
    if field.type == "datetime":
        return parse_date(text, locale, with_time=True)
    return None


__all__ = ["coerce_value", "normalize_text"]
