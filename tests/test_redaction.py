from __future__ import annotations

import pytest

from browser_stealth_mcp.core.redaction import redact_text, safe_error_type, safe_url


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", ""),
        (
            "https://user:password@example.test:8443/path?token=secret#fragment",
            "https://example.test:8443/path",
        ),
        ("https://example.test/path?query=1#fragment", "https://example.test/path"),
        ("https://user:password@[::1]:8080/path?q=1", "https://[::1]:8080/path"),
        ("//user:password@example.test/path?q=1", "//example.test/path"),
        ("/relative/path?token=secret#fragment", "/relative/path"),
        ("not a url?token=secret#fragment", "not a url"),
        (
            "https://user:password@[invalid/path?token=secret#fragment",
            "https://[invalid/path",
        ),
    ],
)
def test_safe_url_golden_cases(value: str | None, expected: str | None) -> None:
    assert safe_url(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ""),
        ("ordinary text", "ordinary text"),
        ("password=hunter2", "password=***"),
        ("PASSWORD: 'hunter2'", "PASSWORD: '***'"),
        ('{"password": "hunter2"}', '{"password": "***"}'),
        ("api_key=abc123&view=1", "api_key=***&view=1"),
        ("api-key: abc123; next=value", "api-key: ***; next=value"),
        ('accessToken = "abc def"', 'accessToken = "***"'),
        ("db_password='first'; refresh_token=second", "db_password='***'; refresh_token=***"),
        (
            '{"accessToken": "abc", "token_count": 12}',
            '{"accessToken": "***", "token_count": 12}',
        ),
        (
            "url=https://example.test/?token=secret&view=1",
            "url=https://example.test/?token=***&view=1",
        ),
    ],
)
def test_redact_text_golden_cases(value: str, expected: str) -> None:
    assert redact_text(value) == expected


def test_safe_error_type_never_returns_exception_message() -> None:
    error = LookupError("password=do-not-store token=do-not-store")

    assert safe_error_type(error) == "LookupError"
    assert "do-not-store" not in safe_error_type(error)
