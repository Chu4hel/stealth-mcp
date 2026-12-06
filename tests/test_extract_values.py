from __future__ import annotations

import pytest
from pydantic import ValidationError

from browser_stealth_mcp.browser.extract_dates import parse_date
from browser_stealth_mcp.browser.extract_numbers import (
    decimal_separator,
    parse_money,
    parse_number,
    parse_percent,
    resolve_locale,
)
from browser_stealth_mcp.browser.extract_values import coerce_value, normalize_text
from browser_stealth_mcp.core.extract_models import ExtractField, ExtractSpec


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10 499 ₽", {"amount": 10_499, "currency": "RUB"}),
        ("10\u00a0499\u202f₽", {"amount": 10_499, "currency": "RUB"}),
        ("1 499,50 руб.", {"amount": 1499.5, "currency": "RUB"}),
        ("$1,234.56", {"amount": 1234.56, "currency": "USD"}),
        ("1.234,56 €", {"amount": 1234.56, "currency": "EUR"}),
        ("2 990 грн", {"amount": 2990, "currency": "UAH"}),
    ],
)
def test_parse_money_locale_separators(text: str, expected: dict[str, object]) -> None:
    assert parse_money(text, "ru-RU") == expected


def test_parse_money_ignores_monthly_installment_next_to_price() -> None:
    text = "10 499 ₽ от 1 023 ₽/мес"

    assert parse_money(text, "ru-RU") == {"amount": 10_499, "currency": "RUB"}


def test_parse_money_keeps_installment_when_it_is_the_only_price() -> None:
    assert parse_money("1 023 ₽/мес", "ru-RU") == {
        "amount": 1023,
        "currency": "RUB",
        "installment": True,
    }
    assert parse_money("от 1 023 ₽/мес", "ru-RU") == {
        "amount": 1023,
        "currency": "RUB",
        "installment": True,
        "from": True,
    }


def test_parse_money_marks_starting_price() -> None:
    assert parse_money("от 54 999 ₽", "ru-RU") == {
        "amount": 54_999,
        "currency": "RUB",
        "from": True,
    }


def test_parse_money_without_currency_returns_amount_only() -> None:
    assert parse_money("10 499", "ru-RU") == {"amount": 10_499}
    assert parse_money("нет цены", "ru-RU") is None


def test_ambiguous_dot_follows_locale() -> None:
    assert parse_number("10.499", "ru-RU") == 10_499
    assert parse_number("10.499", "en-US") == pytest.approx(10.499)
    assert decimal_separator("en-US") == "."
    assert decimal_separator("de-DE") == ","


def test_parse_number_and_percent() -> None:
    assert parse_number("1 023 шт.", "ru-RU") == 1023
    assert parse_number("12,5", "ru-RU") == pytest.approx(12.5)
    assert parse_number("1,234.5", "en-US") == pytest.approx(1234.5)
    assert parse_number("1.234.567", "ru-RU") == 1_234_567
    assert parse_number("1,234,567", "en-US") == 1_234_567
    assert parse_percent("15,5%", "ru-RU") == pytest.approx(15.5)
    assert parse_percent("20 %", "ru-RU") == 20
    assert parse_percent("нет", "ru-RU") is None


@pytest.mark.parametrize(
    ("text", "locale", "expected"),
    [
        ("07.12.2026", "ru-RU", "2026-12-07"),
        ("2026-12-07", "en-US", "2026-12-07"),
        ("7 декабря 2026", "ru-RU", "2026-12-07"),
        ("December 7, 2026", "en-US", "2026-12-07"),
        ("12/07/2026", "en-US", "2026-12-07"),
        ("12.07.2026", "ru-RU", "2026-07-12"),
        ("32.13.2026", "ru-RU", None),
    ],
)
def test_parse_date(text: str, locale: str, expected: str | None) -> None:
    assert parse_date(text, locale) == expected


def test_parse_datetime_keeps_time() -> None:
    assert parse_date("07.12.2026 15:30", "ru-RU", with_time=True) == "2026-12-07T15:30:00"
    assert parse_date("2026-12-07T15:30:45", "ru-RU", with_time=True) == ("2026-12-07T15:30:45")
    assert parse_date("07.12.2026 15:30", "ru-RU") == "2026-12-07"


def test_resolve_locale_prefers_override_then_page_then_russian() -> None:
    assert resolve_locale("en-US", "de-DE") == "de-DE"
    assert resolve_locale("en-US", None) == "en-US"
    assert resolve_locale("", "  ") == "ru"


def test_normalize_text_collapses_spaces() -> None:
    assert normalize_text("  Комплектующие\n\tдля ПК  ") == "Комплектующие для ПК"


def test_coerce_value_types_and_missing() -> None:
    money = ExtractField(selector=".price", type="money")
    assert coerce_value("10 499 ₽", money, "ru-RU") == {"amount": 10_499, "currency": "RUB"}
    assert coerce_value(None, money, "ru-RU") is None
    assert coerce_value("", money, "ru-RU") is None
    assert coerce_value("нет цены", money, "ru-RU") is None
    assert coerce_value("12", ExtractField(type="number"), "ru-RU") == 12
    assert coerce_value("07.12.2026", ExtractField(type="date"), "ru-RU") == "2026-12-07"
    assert coerce_value("https://x", ExtractField(type="href"), "ru-RU") == "https://x"
    assert coerce_value("data-id", ExtractField(type="attr", attr="data-id"), "ru-RU") == (
        "data-id"
    )
    assert coerce_value("есть", ExtractField(type="bool"), "ru-RU") is True
    assert coerce_value(["10 ₽", "20 ₽"], money, "ru-RU") == [
        {"amount": 10, "currency": "RUB"},
        {"amount": 20, "currency": "RUB"},
    ]


def test_coerce_value_applies_regex_group() -> None:
    field = ExtractField(selector=".code", regex=r"Артикул:\s*(\w+)", group=1)

    assert coerce_value("Артикул: RTX5060", field, "ru-RU") == "RTX5060"
    assert coerce_value("Артикул RTX5060", field, "ru-RU") is None


def test_spec_rejects_invalid_fields() -> None:
    with pytest.raises(ValidationError):
        ExtractSpec(fields={})
    with pytest.raises(ValidationError):
        ExtractSpec(fields={"1price": ExtractField(selector=".p")})
    with pytest.raises(ValidationError):
        ExtractSpec(fields={"price": ExtractField(type="attr")})
    with pytest.raises(ValidationError):
        ExtractSpec(fields={"price": ExtractField(regex="([")})
    with pytest.raises(ValidationError):
        ExtractSpec(fields={"price": ExtractField(regex=r"(\d+)", group=2)})
    with pytest.raises(ValidationError):
        ExtractSpec(fields={"price": ExtractField(selector=".p")}, limit=0)
    with pytest.raises(ValidationError):
        ExtractSpec(fields={"price": {"selector": ".p", "type": "html"}})


def test_spec_accepts_universal_selectors() -> None:
    spec = ExtractSpec(
        item="div[data-id]",
        limit=50,
        locale="ru-RU",
        fields={
            "name": ExtractField(selector="a.name"),
            "price": ExtractField(selector=".price", type="money"),
        },
    )

    assert spec.limit == 50
    assert spec.fields["price"].type == "money"


def test_spec_accepts_flat_field_map_from_request() -> None:
    spec = ExtractSpec.model_validate(
        {"item": ".card", "price": {"selector": ".price", "type": "money"}}
    )

    assert spec.item == ".card"
    assert spec.fields["price"].type == "money"
    assert spec.fields["price"].selector == ".price"
