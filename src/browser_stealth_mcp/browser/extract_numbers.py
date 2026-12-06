"""Разбор чисел, цен и процентов с учётом локали страницы.

Локаль влияет только на выбор десятичного разделителя: результат всегда
машиночитаемый — число и код валюты ISO 4217, без форматирования для людей.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

_DOT_DECIMAL = frozenset(
    {"en", "zh", "ja", "ko", "th", "he", "hi", "id", "ms", "sw", "vi", "fil", "tl"}
)

_NUMBER = r"\d(?:[\d\s\u00a0\u202f\u2009.,'’]*\d)?"
_CURRENCY = (
    r"(?:R\$|US\$|руб(?:\.|лей|ля|ль)?|р\.|грн\.?|тенге|евро|долл[а-я]*|лари|"
    r"zł|kč|CHF|RUB|UAH|KZT|BYN|EUR|USD|GBP|JPY|CNY|GEL|AZN|INR|TRY|PLN|CZK|BRL|"
    r"₽|₴|₸|€|\$|£|¥|₾|₼|₹|₺)"
)
_AFTER = re.compile(rf"(?P<num>{_NUMBER})\s*(?P<cur>{_CURRENCY})", re.IGNORECASE)
_BEFORE = re.compile(rf"(?P<cur>{_CURRENCY})\s*(?P<num>{_NUMBER})", re.IGNORECASE)
_PERCENT = re.compile(rf"(?P<num>{_NUMBER})\s*(?:%|проц[а-я]*|percent|pct)", re.IGNORECASE)
_FROM = re.compile(r"(?:^|[\s(])от\s*$", re.IGNORECASE)
_MONTHLY = re.compile(
    r"^\s*(?:/\s*(?:мес|месяц|month|mo|monat|mois|mese|mes|mies)\b"
    r"|в\s+месяц|per\s+month)",
    re.IGNORECASE,
)

_SYMBOLS: dict[str, str] = {
    "₽": "RUB",
    "руб": "RUB",
    "руб.": "RUB",
    "р.": "RUB",
    "rub": "RUB",
    "₴": "UAH",
    "грн": "UAH",
    "грн.": "UAH",
    "uah": "UAH",
    "₸": "KZT",
    "тг": "KZT",
    "тенге": "KZT",
    "kzt": "KZT",
    "€": "EUR",
    "eur": "EUR",
    "евро": "EUR",
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "долл": "USD",
    "£": "GBP",
    "gbp": "GBP",
    "₾": "GEL",
    "gel": "GEL",
    "лари": "GEL",
    "₼": "AZN",
    "azn": "AZN",
    "₹": "INR",
    "inr": "INR",
    "₺": "TRY",
    "try": "TRY",
    "zł": "PLN",
    "pln": "PLN",
    "kč": "CZK",
    "czk": "CZK",
    "chf": "CHF",
    "r$": "BRL",
    "brl": "BRL",
    "¥": "JPY",
}

_CURRENCY_LOCALE = {
    "RUB": "ru",
    "UAH": "uk",
    "KZT": "ru",
    "BYN": "ru",
    "EUR": "de",
    "USD": "en",
    "GBP": "en",
    "PLN": "pl",
    "CZK": "cs",
}


def resolve_locale(page_locale: str | None, override: str | None) -> str:
    """Выбирает локаль разбора: явная настройка, затем `lang` страницы, затем ru.

    Args:
        page_locale: Значение атрибута `lang` у страницы.
        override: Локаль из схемы извлечения.

    Returns:
        Непустая локаль.
    """
    for candidate in (override, page_locale):
        if candidate and candidate.strip():
            return candidate.strip()
    return "ru"


def decimal_separator(locale: str) -> str:
    """Возвращает десятичный разделитель для языка локали.

    Args:
        locale: Локаль вида `ru-RU` или `en`.

    Returns:
        Точка для языков с точкой, иначе запятая.
    """
    language = re.split(r"[-_]", locale, maxsplit=1)[0].lower()
    return "." if language in _DOT_DECIMAL else ","


def _to_number(text: str, locale: str) -> int | float | None:
    cleaned = re.sub(r"[^\d.,\-]", "", text)
    if not cleaned or not any(char.isdigit() for char in cleaned):
        return None
    decimal = _pick_decimal(cleaned, locale)
    if decimal is None:
        normalized = cleaned.replace(".", "").replace(",", "")
    else:
        other = "," if decimal == "." else "."
        normalized = cleaned.replace(other, "").replace(decimal, ".")
    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def _grouped(text: str, sep: str) -> bool:
    return re.fullmatch(rf"\d{{1,3}}(?:{re.escape(sep)}\d{{3}})+", text) is not None


def _pick_decimal(text: str, locale: str) -> str | None:
    has_dot, has_comma = "." in text, "," in text
    if has_dot and has_comma:
        return "." if text.rfind(".") > text.rfind(",") else ","
    if not (has_dot or has_comma):
        return None
    sep = "." if has_dot else ","
    if sep == decimal_separator(locale):
        return sep if text.count(sep) == 1 else None
    return None if _grouped(text, sep) else sep


def _currency_code(token: str, locale: str) -> str | None:
    key = token.strip().lower()
    if key == "¥":
        language = re.split(r"[-_]", locale, maxsplit=1)[0].lower()
        return "CNY" if language == "zh" else "JPY"
    if key in _SYMBOLS:
        return _SYMBOLS[key]
    for prefix, code in _SYMBOLS.items():
        if len(prefix) > 2 and key.startswith(prefix):
            return code
    return None


def _monthly(tail: str) -> bool:
    return _MONTHLY.match(tail) is not None


def parse_number(text: str, locale: str) -> int | float | None:
    """Разбирает число с разделителями групп и локале-зависимой дробью.

    Args:
        text: Текст с числом.
        locale: Локаль для разрешения неоднозначного разделителя.

    Returns:
        Целое или дробное число либо `None`.
    """
    match = re.search(_NUMBER, text)
    if match is None:
        return None
    return _to_number(match.group(0), locale)


def parse_percent(text: str, locale: str) -> int | float | None:
    """Разбирает процентное значение в процентных пунктах.

    Args:
        text: Текст с процентом.
        locale: Локаль для разрешения разделителя.

    Returns:
        Число процентов либо `None`.
    """
    match = _PERCENT.search(text)
    if match is None:
        return None
    return _to_number(match.group("num"), locale)


def parse_money(text: str, locale: str) -> dict[str, Any] | None:
    """Разбирает цену, отбрасывая рассрочку «₽/мес» и сохраняя признак «от».

    Args:
        text: Текст элемента с ценой.
        locale: Локаль страницы или схемы.

    Returns:
        Сумма, код валюты и признаки либо `None`, если цены нет.
    """
    candidates: list[dict[str, Any]] = []
    for pattern in (_AFTER, _BEFORE):
        for match in pattern.finditer(text):
            code = _currency_code(match.group("cur"), locale)
            amount = _to_number(match.group("num"), locale)
            if amount is None or code is None:
                continue
            candidates.append(
                {
                    "amount": amount,
                    "currency": code,
                    "start": match.start(),
                    "monthly": _monthly(text[match.end() :]),
                }
            )
    if not candidates:
        amount = parse_number(text, locale)
        return None if amount is None else {"amount": amount}
    candidates.sort(key=lambda candidate: candidate["start"])
    chosen = next((item for item in candidates if not item["monthly"]), candidates[0])
    result: dict[str, Any] = {
        "amount": chosen["amount"],
        "currency": chosen["currency"],
    }
    if chosen["monthly"]:
        result["installment"] = True
    prefix = text[max(0, chosen["start"] - 4) : chosen["start"]]
    if _FROM.search(prefix) is not None:
        result["from"] = True
    return result


__all__ = [
    "decimal_separator",
    "parse_money",
    "parse_number",
    "parse_percent",
    "resolve_locale",
]
