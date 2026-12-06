from __future__ import annotations

import subprocess
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from browser_stealth_mcp.browser.playwright_adapter import PlaywrightAdapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.extract_models import ExtractField, ExtractSpec

_HTML = b"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<title>MCP test</title></head>
<body><h1>Browser test</h1><label>Name <input id="name" name="name"></label>
<button id="submit" type="button">Send</button><p id="result" role="status"></p>
<div class="card"><a class="name" href="/p/1">GeForce RTX 5060</a>
<span class="price">10 499 &#8381; &#1086;&#1090; 1 023 &#8381;/&#1084;&#1077;&#1089;</span></div>
<div class="card"><a class="name" href="/p/2">GeForce RTX 5070</a>
<span class="price">&#1086;&#1090; 54 999 &#8381;</span></div>
<script>document.querySelector('#submit').addEventListener('click', () => {
  document.querySelector('#result').textContent = 'Hello, ' + document.querySelector('#name').value;
});</script></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(_HTML)))
        self.end_headers()
        self.wfile.write(_HTML)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


@pytest.fixture
def local_page_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _chrome_executable() -> Path | None:
    candidates = (
        Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
        Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
    )
    return next((candidate for candidate in candidates if candidate.is_file()), None)


def _browser_can_launch(executable: Path) -> bool:
    """Проверяет, запускается ли исполняемый файл Chrome в текущем окружении."""
    try:
        result = subprocess.run(
            [
                str(executable),
                "--headless=new",
                "--no-first-run",
                "--no-default-browser-check",
                "--dump-dom",
                "about:blank",
            ],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and b"<html" in result.stdout.lower()


@pytest.mark.e2e
async def test_browser_golden_path(local_page_url: str, tmp_path: Path) -> None:
    executable = _chrome_executable()
    if executable is None:
        pytest.skip("Для E2E необходим установленный Chrome или Chromium.")
    if not _browser_can_launch(executable):
        pytest.skip("Chrome установлен, но не запускается в текущем окружении.")
    settings = Settings(
        state_dir=tmp_path,
        browser_executable=executable,
        headless=True,
        humanize=False,
        allowed_domains=("127.0.0.1",),
        action_timeout_ms=5000,
        navigation_timeout_ms=10_000,
    )
    browser = PlaywrightAdapter(settings)
    try:
        launched = await browser.launch()
        assert launched["launched"] is True
        status = await browser.navigate(local_page_url)
        assert status["url"] == local_page_url
        snapshot = await browser.snapshot(max_nodes=50, text_limit=200)
        assert any(node.get("role") == "button" for node in snapshot["nodes"])
        await browser.type_text(selector="#name", text="Alice", clear=True, humanize=False)
        await browser.click(selector="#submit", x=None, y=None, button="left")
        await browser.wait_for(selector="#result", text=None, timeout_ms=5000)
        text = await browser.extract_text(max_chars=2000)
        assert "Hello, Alice" in text["text"]
        data = await browser.extract(
            spec=ExtractSpec(
                item=".card",
                fields={
                    "name": ExtractField(selector=".name"),
                    "price": ExtractField(selector=".price", type="money"),
                    "url": ExtractField(selector=".name", type="href"),
                },
            )
        )
        assert data["count"] == 2
        assert data["truncated"] is False
        assert data["items"][0]["price"] == {"amount": 10_499, "currency": "RUB"}
        assert data["items"][1]["price"] == {"amount": 54_999, "currency": "RUB", "from": True}
        assert data["items"][0]["url"].endswith("/p/1")
        screenshot = await browser.screenshot(full_page=False, image_format="png")
        assert screenshot.data.startswith(b"\x89PNG")
        assert screenshot.path.is_file()
        await browser.new_tab(local_page_url)
        assert len(await browser.list_tabs()) == 2
        profile = await browser.save_profile("smoke")
        assert profile.is_file()
        with pytest.raises(BrowserMcpError):
            await browser.navigate("https://example.com")

        launched = await browser.status()
        attach_settings = Settings(
            state_dir=tmp_path / "attached-state",
            connection_mode="auto",
            attach_profile_dirs=(settings.effective_profile_dir,),
            profile_search_roots=(),
            headless=True,
            humanize=False,
            allowed_domains=("127.0.0.1",),
            action_timeout_ms=5000,
            navigation_timeout_ms=10_000,
        )
        attached = PlaywrightAdapter(attach_settings)
        try:
            attached_status = await attached.launch()
            assert attached_status["connection_mode"] == "attach"
            assert attached_status["owns_browser"] is False
            assert attached_status["proxy"] == "inherited"
            assert attached_status["cdp_endpoint"] == launched["cdp_endpoint"]
            await attached.reload()
            await attached.close()
            assert (await browser.status())["launched"] is True
            await browser.reload()
        finally:
            await attached.close()
    finally:
        await browser.close()
