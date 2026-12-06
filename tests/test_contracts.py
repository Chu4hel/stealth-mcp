from __future__ import annotations

import pytest
from pydantic import ValidationError

from browser_stealth_mcp.core.contracts import CookieSpec


def test_cookie_spec_requires_domain_or_url() -> None:
    with pytest.raises(ValidationError, match="domain или url"):
        CookieSpec(name="current_path", value="city")


def test_cookie_spec_builds_browser_payload() -> None:
    spec = CookieSpec(
        name="current_path",
        value="city=cheboksary",
        domain=".avito.ru",
        expires=1900000000,
        http_only=True,
        same_site="Lax",
    )

    assert spec.as_browser_dict() == {
        "name": "current_path",
        "value": "city=cheboksary",
        "path": "/",
        "http_only": True,
        "secure": False,
        "domain": ".avito.ru",
        "expires": 1900000000.0,
        "same_site": "Lax",
    }


def test_cookie_spec_ignores_empty_optional_fields() -> None:
    payload = CookieSpec(name="a", value="b", url="https://example.com/").as_browser_dict()

    assert "domain" not in payload
    assert "expires" not in payload
    assert "same_site" not in payload


DNS_CURRENT_PATH = (
    "O%3A8%3A%22stdClass%22%3A2%3A%7Bs%3A4%3A%22city%22%3Bs%3A36%3A%22"
    "0b1f0f6a-1c4f-4b7e-9a1d-2f3c4d5e6f70"
    "%22%3Bs%3A8%3A%22cityName%22%3Bs%3A20%3A%22"
    "%D0%A7%D0%B5%D0%B1%D0%BE%D0%BA%D1%81%D0%B0%D1%80%D1%8B%22%3B%7D"
)


def test_dns_city_cookie_keeps_php_serialisation_as_is() -> None:
    """Город DNS лежит в current_path как PHP-объект и не должен разбираться."""
    spec = CookieSpec(
        name="current_path",
        value=DNS_CURRENT_PATH,
        domain=".dns-shop.ru",
        path="/",
    )

    payload = spec.as_browser_dict()

    assert payload["value"] == DNS_CURRENT_PATH
    assert payload["domain"] == ".dns-shop.ru"


def test_dns_city_cookie_accepts_url_instead_of_domain() -> None:
    payload = CookieSpec(
        name="current_path",
        value=DNS_CURRENT_PATH,
        url="https://www.dns-shop.ru/",
    ).as_browser_dict()

    assert payload["url"] == "https://www.dns-shop.ru/"
    assert "domain" not in payload
