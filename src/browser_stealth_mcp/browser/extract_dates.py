"""Разбор дат и даты-времени в ISO 8601 с учётом локали."""

from __future__ import annotations

import re
from datetime import date

_MONTHS: dict[str, int] = {}
for _index, _names in enumerate(
    (
        ("января", "январь", "january", "jan"),
        ("февраля", "февраль", "february", "feb"),
        ("марта", "март", "march", "mar"),
        ("апреля", "апрель", "april", "apr"),
        ("мая", "май", "may"),
        ("июня", "июнь", "june", "jun"),
        ("июля", "июль", "july", "jul"),
        ("августа", "август", "august", "aug"),
        ("сентября", "сентябрь", "september", "sep", "sept"),
        ("октября", "октябрь", "october", "oct"),
        ("ноября", "ноябрь", "november", "nov"),
        ("декабря", "декабрь", "december", "dec"),
    ),
    start=1,
):
    for _name in _names:
        _MONTHS[_name] = _index

_ISO_DATETIME = re.compile(
    r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})[T ]"
    r"(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?"
)
_ISO_DATE = re.compile(r"(?P<y>\d{4})-(?P<m>\d{1,2})-(?P<d>\d{1,2})")
_NUMERIC = re.compile(
    r"(?P<a>\d{1,2})(?P<sep>[./-])(?P<b>\d{1,2})(?P=sep)(?P<y>\d{4})"
    r"(?:[,\s]+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?"
)
_NAMED = re.compile(
    r"(?P<d>\d{1,2})\s+(?P<month>[^\W\d_]+)\.?\s+(?P<y>\d{4})"
    r"(?:\s+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?",
    re.IGNORECASE,
)
_NAMED_EN = re.compile(
    r"(?P<month>[^\W\d_]+)\.?\s+(?P<d>\d{1,2}),?\s+(?P<y>\d{4})"
    r"(?:\s+(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2}))?)?",
    re.IGNORECASE,
)


def _region(locale: str) -> str:
    parts = re.split(r"[-_]", locale, maxsplit=1)
    return parts[1].upper() if len(parts) > 1 else ""


def _build(
    year: int, month: int, day: int, hour: int | None, minute: int | None, second: int | None
) -> str | None:
    try:
        value = date(year, month, day)
    except ValueError:
        return None
    if hour is None:
        return value.isoformat()
    return f"{value.isoformat()}T{hour:02d}:{minute or 0:02d}:{second or 0:02d}"


def _day_month(first: str, second: str, locale: str) -> tuple[int, int]:
    if _region(locale) in {"US", "CA", "PH"}:
        return int(second), int(first)
    return int(first), int(second)


def parse_date(text: str, locale: str, *, with_time: bool = False) -> str | None:
    """Разбирает дату и при необходимости время в строку ISO 8601.

    Args:
        text: Текст с датой.
        locale: Локаль для порядка «день/месяц» и названий месяцев.
        with_time: Возвращать дату-время, если время есть в тексте.

    Returns:
        `YYYY-MM-DD` или `YYYY-MM-DDTHH:MM:SS` либо `None`.
    """
    match = _ISO_DATETIME.search(text)
    if match is not None:
        iso = _build(
            int(match["y"]),
            int(match["m"]),
            int(match["d"]),
            int(match["h"]),
            int(match["mi"]),
            int(match["s"]) if match["s"] else None,
        )
        if iso is not None:
            return iso if with_time else iso.split("T", 1)[0]
    match = _ISO_DATE.search(text)
    if match is not None:
        return _build(int(match["y"]), int(match["m"]), int(match["d"]), None, None, None)
    match = _NUMERIC.search(text)
    if match is not None:
        day, month = _day_month(match["a"], match["b"], locale)
        iso = _build(
            int(match["y"]),
            month,
            day,
            int(match["h"]) if match["h"] else None,
            int(match["mi"]) if match["mi"] else None,
            int(match["s"]) if match["s"] else None,
        )
        if iso is None:
            iso = _build(
                int(match["y"]),
                day,
                month,
                int(match["h"]) if match["h"] else None,
                int(match["mi"]) if match["mi"] else None,
                int(match["s"]) if match["s"] else None,
            )
        if iso is not None:
            return iso if with_time else iso.split("T", 1)[0]
    for pattern in (_NAMED, _NAMED_EN):
        match = pattern.search(text)
        if match is None:
            continue
        month_number = _MONTHS.get(match["month"].lower().rstrip("."))
        if month_number is None:
            continue
        iso = _build(
            int(match["y"]),
            month_number,
            int(match["d"]),
            int(match["h"]) if match["h"] else None,
            int(match["mi"]) if match["mi"] else None,
            int(match["s"]) if match["s"] else None,
        )
        if iso is not None:
            return iso if with_time else iso.split("T", 1)[0]
    return None


__all__ = ["parse_date"]
