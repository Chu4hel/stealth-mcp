from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from browser_stealth_mcp.browser.extract_mixin import BrowserExtractMixin
from browser_stealth_mcp.browser.extract_script import EXTRACT_SCRIPT, build_arguments
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.extract_models import ExtractField, ExtractSpec


class _FakeDriver:
    def __init__(self, result: Any) -> None:
        self.result = result
        self.calls: list[tuple[str, Any]] = []

    async def evaluate(self, page: object, script: str, arg: Any = None) -> Any:
        self.calls.append((script, arg))
        return self.result


class _Host(BrowserExtractMixin):
    def __init__(self, result: Any) -> None:
        self._driver = _FakeDriver(result)
        self._lock = asyncio.Lock()

    async def _require_page(self) -> object:
        return "page"


def _page_payload() -> dict[str, Any]:
    return {
        "url": "https://www.dns-shop.ru/search/?q=rtx",
        "title": "Купить видеокарты",
        "locale": "ru-RU",
        "matched": 3,
        "items": [
            {
                "name": "Видеокарта GeForce RTX 5060",
                "price": "10 499 ₽ от 1 023 ₽/мес",
                "url": "/product/abc/",
                "rating": "4.8",
            },
            {
                "name": "Видеокарта GeForce RTX 5070",
                "price": "от 54 999 ₽",
                "url": "/product/def/",
                "rating": None,
            },
        ],
    }


def _spec() -> ExtractSpec:
    return ExtractSpec(
        item=".catalog-product",
        limit=2,
        fields={
            "name": ExtractField(selector="a.name"),
            "price": ExtractField(selector=".price", type="money"),
            "url": ExtractField(selector="a.name", type="href"),
            "rating": ExtractField(selector=".rating", type="number"),
        },
    )


def test_build_arguments_is_json_and_has_no_code() -> None:
    arguments = build_arguments(_spec())
    encoded = json.dumps(arguments)

    assert arguments["item"] == ".catalog-product"
    assert arguments["fields"]["price"] == {
        "selector": ".price",
        "type": "money",
        "attr": None,
        "all": False,
    }
    assert "querySelector" not in encoded
    assert "function" not in encoded


def test_extract_script_is_a_fixed_function() -> None:
    assert EXTRACT_SCRIPT.startswith("(root) =>")
    assert "querySelectorAll" in EXTRACT_SCRIPT


def test_extract_shapes_records_and_counts_missing() -> None:
    host = _Host(_page_payload())

    result = asyncio.run(host.extract(spec=_spec()))

    assert result["locale"] == "ru-RU"
    assert result["count"] == 2
    assert result["matched"] == 3
    assert result["truncated"] is True
    assert result["missing"] == {"rating": 1}
    assert result["items"][0] == {
        "name": "Видеокарта GeForce RTX 5060",
        "price": {"amount": 10_499, "currency": "RUB"},
        "url": "/product/abc/",
        "rating": 4.8,
    }
    assert result["items"][1]["price"] == {
        "amount": 54_999,
        "currency": "RUB",
        "from": True,
    }
    script, argument = host._driver.calls[0]
    assert script == EXTRACT_SCRIPT
    assert argument["limit"] == 2


def test_extract_uses_spec_locale_over_page_language() -> None:
    payload = _page_payload()
    payload["items"] = [{"price": "10.499"}]
    spec = ExtractSpec(
        locale="en-US",
        fields={"price": ExtractField(selector=".price", type="money")},
    )

    result = asyncio.run(_Host(payload).extract(spec=spec))

    assert result["items"][0]["price"] == {"amount": 10.499}


def test_extract_rejects_unexpected_dom_payload() -> None:
    with pytest.raises(BrowserMcpError):
        asyncio.run(_Host({"items": "broken"}).extract(spec=_spec()))
    with pytest.raises(BrowserMcpError):
        asyncio.run(_Host({"items": ["broken"]}).extract(spec=_spec()))


def test_extract_keeps_all_matches_when_field_asks_for_them() -> None:
    payload = {
        "url": "https://example.com/",
        "title": "Example",
        "locale": "en-GB",
        "matched": 1,
        "items": [{"tags": ["Видеокарты", "NVIDIA"]}],
    }
    spec = ExtractSpec(fields={"tags": ExtractField(selector=".tag", all=True)})

    result = asyncio.run(_Host(payload).extract(spec=spec))

    assert result["items"] == [{"tags": ["Видеокарты", "NVIDIA"]}]
