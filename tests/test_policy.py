from __future__ import annotations

import pytest

from browser_stealth_mcp.config.policy import URLPolicy, normalize_domain
from browser_stealth_mcp.core.errors import BrowserMcpError


def test_normalize_domain() -> None:
    assert normalize_domain(" Example.COM ") == "example.com"
    assert normalize_domain("https://API.Example.org/path") == "api.example.org"
    assert normalize_domain(".example.net") == "example.net"


@pytest.mark.parametrize("url", ["https://example.com", "http://sub.example.com/path?q=1"])
def test_allowed_domain_and_subdomains(url: str) -> None:
    policy = URLPolicy(allowed_domains=("example.com",))

    assert policy.validate(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "file:///C:/Windows/system32",
        "data:text/html,<h1>x</h1>",
        "https://user:password@example.com",
        "https://",
    ],
)
def test_unsafe_urls_are_rejected(url: str) -> None:
    with pytest.raises(BrowserMcpError):
        URLPolicy().validate(url)


def test_domain_not_in_allowlist_is_rejected() -> None:
    with pytest.raises(BrowserMcpError, match="allowlist"):
        URLPolicy(allowed_domains=("example.com",)).validate("https://example.org")


def test_private_network_policy() -> None:
    policy = URLPolicy(block_private_networks=True)

    assert policy.validate("https://8.8.8.8") == "https://8.8.8.8"
    with pytest.raises(BrowserMcpError, match="приватному"):
        policy.validate("http://127.0.0.1:8080")
    with pytest.raises(BrowserMcpError, match="приватному"):
        policy.validate("http://localhost:3000")


def test_about_blank_is_allowed_for_internal_pages() -> None:
    assert URLPolicy(block_private_networks=True).validate("about:blank") == "about:blank"
