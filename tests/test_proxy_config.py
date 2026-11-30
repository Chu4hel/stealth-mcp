from __future__ import annotations

import pytest

from browser_stealth_mcp.browser.proxy_config import (
    masked_proxy,
    parse_proxy_server,
    playwright_proxy,
)
from browser_stealth_mcp.core.errors import BrowserMcpError


def test_proxy_credentials_are_separate_and_masked() -> None:
    config = parse_proxy_server("http://user:p%40ss@proxy.local:8080")

    assert config is not None
    assert playwright_proxy(config) == {
        "server": "http://proxy.local:8080",
        "username": "user",
        "password": "p@ss",
    }
    assert masked_proxy(config) == "http://user:***@proxy.local:8080"


def test_invalid_proxy_does_not_expose_input() -> None:
    secret = "http://user:super-secret@proxy.local:bad"

    with pytest.raises(BrowserMcpError) as error:
        parse_proxy_server(secret)

    assert "super-secret" not in str(error.value)
    assert secret not in str(error.value)
