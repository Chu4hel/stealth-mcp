from __future__ import annotations

import base64
from typing import Any, cast
from urllib.parse import quote_plus

import pytest

from browser_stealth_mcp.browser.search import build_search_url, parse_bing, parse_duckduckgo
from browser_stealth_mcp.core.errors import BrowserMcpError

_DUCKDUCKGO_HTML = """
<html><body>
<div class="result results_links">
  <a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fa%3Fx%3D1">
    Alpha &amp; <strong>Beta</strong>
  </a>
  <a class="result__snippet">First <b>snippet</b> with details.</a>
</div>
<div class="result">
  <a class="result__a" href="https://example.org/second">Second result</a>
  <div class="result__snippet">Another snippet.</div>
</div>
<div class="result">
  <a class="result__a" href="javascript:alert(1)">Unsafe result</a>
  <a class="result__snippet">Ignored.</a>
</div>
</body></html>
"""


def _bing_redirect(url: str) -> str:
    payload = base64.urlsafe_b64encode(url.encode()).decode().rstrip("=")
    return f"https://www.bing.com/ck/a?u=a1{payload}"


_BING_HTML = f"""
<html><body>
<ol>
  <li class="b_algo">
    <h2><a href="{_bing_redirect("https://example.com/path?q=1")}">
      First <em>Bing</em> result
    </a></h2>
    <div class="b_caption"><p>Bing <strong>snippet</strong> text.</p></div>
  </li>
  <li class="b_algo">
    <h2><a href="https://example.org/second">Second result</a></h2>
    <p>Other details.</p>
  </li>
</ol>
</body></html>
"""


def test_build_search_urls_are_fixed_https() -> None:
    query = "cats & dogs"

    assert build_search_url("duckduckgo", query) == (
        f"https://duckduckgo.com/?q={quote_plus(query)}"
    )
    assert build_search_url("bing", query) == (f"https://www.bing.com/search?q={quote_plus(query)}")


def test_build_search_url_rejects_empty_query_and_unknown_engine() -> None:
    with pytest.raises(BrowserMcpError):
        build_search_url("duckduckgo", "  ")
    with pytest.raises(BrowserMcpError):
        build_search_url(cast(Any, "google"), "query")


def test_parse_duckduckgo_extracts_titles_snippets_and_unwraps_redirects() -> None:
    assert parse_duckduckgo(_DUCKDUCKGO_HTML) == [
        {
            "title": "Alpha & Beta",
            "url": "https://example.com/a?x=1",
            "snippet": "First snippet with details.",
        },
        {
            "title": "Second result",
            "url": "https://example.org/second",
            "snippet": "Another snippet.",
        },
    ]


def test_parse_bing_extracts_nested_text_and_decodes_tracking_urls() -> None:
    assert parse_bing(_BING_HTML) == [
        {
            "title": "First Bing result",
            "url": "https://example.com/path?q=1",
            "snippet": "Bing snippet text.",
        },
        {
            "title": "Second result",
            "url": "https://example.org/second",
            "snippet": "Other details.",
        },
    ]


def test_search_parsers_ignore_empty_or_unsafe_results() -> None:
    assert parse_duckduckgo("<html><body>No results</body></html>") == []
    assert parse_bing("<html><body>No results</body></html>") == []
    assert (
        parse_duckduckgo(
            '<div class="result"><a class="result__a" href="mailto:a@example.com">Mail</a></div>'
        )
        == []
    )
