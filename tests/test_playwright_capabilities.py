"""Тесты возможностей адаптера: файлы, диалоги, фреймы, vision и поиск."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import AsyncMock, Mock

import pytest
from capabilities_support import (
    _adapter_fixture,  # noqa: F401
    _FakeAdapter,
    _FakeDownload,
    _FakeElement,
    _FakeFrame,
    _FakeLocator,
    _resolution,
    _use_dom_resolution,
)

from browser_stealth_mcp.browser import playwright_capabilities as capabilities
from browser_stealth_mcp.browser.vision import VisionMatch
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.core.contracts import AssertionSpec, LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import AssertionFailure, BrowserMcpError


async def test_dialog_defaults_to_dismiss_and_can_be_armed(adapter: _FakeAdapter) -> None:
    assert adapter._dialog_action == "dismiss"
    handler = adapter.page.listeners["dialog"][0]
    first = SimpleNamespace(accept=AsyncMock(), dismiss=AsyncMock())

    await handler(first)

    first.dismiss.assert_awaited_once_with()
    await adapter.handle_dialog(action="accept", prompt_text="confirmed")
    second = SimpleNamespace(accept=AsyncMock(), dismiss=AsyncMock())
    await handler(second)
    second.accept.assert_awaited_once_with("confirmed")
    second.dismiss.assert_not_awaited()

    new_page = await adapter.page.context.new_page()
    assert new_page.listeners["dialog"][0] == handler


async def test_hover_supports_dom_and_vision(adapter: _FakeAdapter) -> None:
    locator = _FakeLocator()
    _use_dom_resolution(adapter, locator)

    result = await adapter.hover(locator=LocatorSpec(selector="#button"))

    locator.hover.assert_awaited_once_with(timeout=adapter.settings.action_timeout_ms)
    assert result["url"] == adapter.page.url

    adapter._resolver.resolve = AsyncMock(
        return_value=_resolution(point=(12.0, 34.0), strategy="vision", healed=True)
    )
    await adapter.hover(locator=LocatorSpec(vision="Buy"))
    adapter.page.mouse.move.assert_awaited_once_with(12.0, 34.0)


async def test_drag_delegates_to_humanized_motion(
    adapter: _FakeAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    human_drag = AsyncMock()
    human_drag_offset = AsyncMock()
    monkeypatch.setattr(capabilities, "human_drag", human_drag)
    monkeypatch.setattr(capabilities, "human_drag_offset", human_drag_offset)

    source = _FakeLocator()
    target = _FakeLocator()
    adapter._resolver.resolve = AsyncMock(side_effect=[_resolution(source), _resolution(target)])

    await adapter.drag(
        source=LocatorSpec(selector="#source"), target=LocatorSpec(selector="#target")
    )

    human_drag.assert_awaited_once()
    assert human_drag.await_args is not None
    assert human_drag.await_args.args[0] is adapter.page
    assert human_drag.await_args.args[1] is source
    assert human_drag.await_args.args[2] is target
    source.drag_to.assert_not_awaited()

    adapter._resolver.resolve = AsyncMock(
        side_effect=[
            _resolution(point=(1.0, 2.0), strategy="vision"),
            _resolution(target),
        ]
    )
    await adapter.drag(source=LocatorSpec(vision="Source"), target=LocatorSpec(selector="#target"))
    human_drag_offset.assert_awaited_once_with(adapter.page, 1, 2, 19, 23)
    adapter.page.mouse.down.assert_not_awaited()
    adapter.page.mouse.up.assert_not_awaited()


async def test_drag_offset_delegates_to_driver(adapter: _FakeAdapter) -> None:
    adapter._driver.drag_offset = AsyncMock()

    result = await adapter.drag_offset(x=10, y=20, dx=100, dy=5)

    adapter._driver.drag_offset.assert_awaited_once_with(adapter.page, 10, 20, 100, 5)
    assert result["url"] == adapter.page.url


async def test_captcha_tools_delegate_to_library(
    adapter: _FakeAdapter, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = SimpleNamespace(
        vendor=SimpleNamespace(value="hcaptcha"),
        state=SimpleNamespace(value="present"),
    )
    detect = AsyncMock(return_value=info)
    solve = AsyncMock(return_value=True)
    monkeypatch.setattr(capabilities, "detect_captcha", detect)
    monkeypatch.setattr(capabilities, "solve_cf_turnstile", solve)

    assert await adapter.captcha_detect() == {"captcha": {"vendor": "hcaptcha", "state": "present"}}
    detect.assert_awaited_once_with(adapter.page)

    status = await adapter.captcha_solve_turnstile(timeout_ms=5000)
    solve.assert_awaited_once_with(adapter.page, timeout=5.0)
    assert status["solved"] is True

    detect.return_value = None
    assert await adapter.captcha_detect() == {"captcha": None}


async def test_upload_enforces_settings_and_file_policy(
    adapter: _FakeAdapter, tmp_path: Path
) -> None:
    locator = _FakeLocator()
    _use_dom_resolution(adapter, locator)
    source = tmp_path / "files" / "upload.txt"
    source.write_text("payload", encoding="utf-8")

    result = await adapter.upload(locator=LocatorSpec(selector="input"), file_paths=[str(source)])

    expected = str(adapter._path_policy.resolve_input(source))
    locator.set_input_files.assert_awaited_once_with(
        [expected],
        timeout=adapter.settings.action_timeout_ms,
    )
    assert result["uploaded_files"] == [expected]

    adapter.settings.allow_uploads = False
    with pytest.raises(BrowserMcpError, match="отключена"):
        await adapter.upload(locator=LocatorSpec(selector="input"), file_paths=[str(source)])
    adapter.settings.allow_uploads = True
    adapter.settings.file_access_roots = ()
    with pytest.raises(BrowserMcpError, match="file_access_roots"):
        await adapter.upload(locator=LocatorSpec(selector="input"), file_paths=[str(source)])


async def test_upload_rejects_empty_oversize_and_outside_files(
    adapter: _FakeAdapter,
    tmp_path: Path,
) -> None:
    _use_dom_resolution(adapter, _FakeLocator())
    spec = LocatorSpec(selector="input")
    with pytest.raises(BrowserMcpError, match="пуст"):
        await adapter.upload(locator=spec, file_paths=[])
    oversize = tmp_path / "files" / "large.bin"
    oversize.write_bytes(b"x" * 1025)
    with pytest.raises(BrowserMcpError, match="превыш"):
        await adapter.upload(locator=spec, file_paths=[str(oversize)])
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    with pytest.raises(BrowserMcpError, match="вне"):
        await adapter.upload(locator=spec, file_paths=[str(outside)])


async def test_download_saves_artifact_and_checks_size(adapter: _FakeAdapter) -> None:
    locator = _FakeLocator()
    _use_dom_resolution(adapter, locator)
    artifact = _FakeDownload(b"1234", "report.csv")
    adapter.page.download_info.value = artifact

    result = await adapter.download(
        locator=LocatorSpec(selector="#download"),
        file_name="safe.csv",
        timeout_ms=1234,
    )

    assert result["suggested_name"] == "report.csv"
    assert result["size_bytes"] == 4
    assert Path(result["path"]).read_bytes() == b"1234"
    assert adapter.page.download_timeout == 1234
    locator.click.assert_awaited_once_with(timeout=adapter.settings.action_timeout_ms)

    artifact = _FakeDownload(b"x" * 1025, "large.bin")
    adapter.page.download_info.value = artifact
    with pytest.raises(BrowserMcpError, match="превыш"):
        await adapter.download(locator=LocatorSpec(selector="#download"))
    assert artifact.saved_paths[0].exists() is False


async def test_download_refuses_to_overwrite_existing_file(adapter: _FakeAdapter) -> None:
    _use_dom_resolution(adapter, _FakeLocator())
    artifact = _FakeDownload(b"new data", "report.csv")
    adapter.page.download_info.value = artifact
    existing = adapter.settings.effective_download_dir / "report.csv"
    existing.parent.mkdir(parents=True, exist_ok=True)
    existing.write_bytes(b"original")

    with pytest.raises(BrowserMcpError, match="перезапись"):
        await adapter.download(locator=LocatorSpec(selector="#download"))

    assert existing.read_bytes() == b"original"
    assert artifact.saved_paths == []


async def test_download_requires_opt_in_and_handles_failure(adapter: _FakeAdapter) -> None:
    adapter.settings.accept_downloads = False
    with pytest.raises(BrowserMcpError, match="отключено"):
        await adapter.download(locator=LocatorSpec(selector="#download"))
    adapter.settings.accept_downloads = True
    _use_dom_resolution(adapter, _FakeLocator())
    artifact = _FakeDownload(b"data", "file.bin")
    artifact.failure_value = "network failure"
    adapter.page.download_info.value = artifact
    with pytest.raises(BrowserMcpError, match="завершить"):
        await adapter.download(locator=LocatorSpec(selector="#download"))


async def test_select_frame_by_selector_name_url_and_reset(adapter: _FakeAdapter) -> None:
    frame = _FakeFrame(adapter.page, "checkout", "https://example.com/checkout")
    adapter.page.frames = [frame]
    selector_locator = adapter.page.locator("#payment-frame")
    selector_locator.element_handle.return_value = _FakeElement(frame)

    selected = await adapter.select_frame(selector="#payment-frame")
    assert selected["frame"] == {"name": "checkout", "url": frame.url}
    assert adapter._active_frame is frame
    assert await adapter._locator_context() is frame

    await adapter.select_frame(name="checkout")
    assert adapter._active_frame is frame
    await adapter.select_frame(url="/checkout")
    assert adapter._active_frame is frame

    reset = await adapter.select_frame()
    assert reset["frame"] is None
    assert adapter._active_frame is None


async def test_select_frame_rejects_ambiguous_or_multiple_criteria(adapter: _FakeAdapter) -> None:
    frame = _FakeFrame(adapter.page, "same", "https://example.com/one")
    adapter.page.frames = [frame, _FakeFrame(adapter.page, "same", "https://example.com/two")]

    with pytest.raises(BrowserMcpError, match=r"(?i)нескольк"):
        await adapter.select_frame(name="same")
    with pytest.raises(BrowserMcpError, match="только один"):
        await adapter.select_frame(name="same", url="example.com")


async def test_locator_resolve_and_vision_locate_return_metadata(adapter: _FakeAdapter) -> None:
    adapter._resolver.resolve = AsyncMock(
        return_value=_resolution(point=(20.0, 30.0), strategy="vision", healed=True)
    )

    resolved = await adapter.locator_resolve(locator=LocatorSpec(vision="Buy"), timeout_ms=123)

    assert resolved == {"strategy": "vision", "healed": True, "point": {"x": 20.0, "y": 30.0}}
    adapter._vision.locate_text = AsyncMock(return_value=VisionMatch(1, 2, 3, 4, 0.75, "Buy"))
    located = await adapter.vision_locate(
        text="Buy",
        region=VisionRegion(x=0, y=0, width=100, height=100),
        min_confidence=0.7,
    )
    assert located == {"x": 1, "y": 2, "width": 3, "height": 4, "confidence": 0.75, "text": "Buy"}


_DUCKDUCKGO_HTML = """
<div class="result">
  <a class="result__a" href="https://example.com/one">One</a>
  <a class="result__snippet">First snippet</a>
</div>
<div class="result">
  <a class="result__a" href="https://example.org/two">Two</a>
  <a class="result__snippet">Second snippet</a>
</div>
"""


async def test_web_search_validates_fixed_url_and_parses_current_dom(adapter: _FakeAdapter) -> None:
    adapter.page.html = _DUCKDUCKGO_HTML
    real_validate = adapter.policy.validate
    adapter.policy = Mock(spec=URLPolicy)
    adapter.policy.validate.side_effect = real_validate

    result = await adapter.web_search(query="cats & dogs", limit=1, new_tab=False)

    adapter.policy.validate.assert_called_once_with("https://duckduckgo.com/?q=cats+%26+dogs")
    assert adapter.navigated == ["https://duckduckgo.com/?q=cats+%26+dogs"]
    assert result["results"] == [
        {"title": "One", "url": "https://example.com/one", "snippet": "First snippet"}
    ]


async def test_web_search_can_open_new_tab(adapter: _FakeAdapter) -> None:
    adapter.page.context.next_html = _DUCKDUCKGO_HTML

    result = await adapter.web_search(query="query", new_tab=True)

    assert result["url"] == "https://duckduckgo.com/?q=query"
    assert adapter._active_tab_id == "tab-2"
    assert len(adapter._pages) == 2
    assert adapter.page.context.pages[1].listeners["dialog"]


async def test_discover_links_filters_domain_scheme_and_duplicates(adapter: _FakeAdapter) -> None:
    container = adapter.page.locator("body")
    container.evaluate_all.return_value = [
        {"text": "One", "url": "https://example.com/one", "title": "First"},
        {"text": "External", "url": "https://example.org/two", "title": ""},
        {"text": "Duplicate", "url": "https://example.com/one", "title": ""},
        {"text": "Unsafe", "url": "javascript:alert(1)", "title": ""},
        {"text": "Three", "url": "https://example.com/three", "title": "Third"},
    ]

    links = await adapter.discover_links(limit=2)

    assert links == [
        {"text": "One", "url": "https://example.com/one", "title": "First"},
        {"text": "Three", "url": "https://example.com/three", "title": "Third"},
    ]
    all_links = await adapter.discover_links(limit=10, same_domain_only=False)
    assert len(all_links) == 3


async def test_discover_links_uses_active_frame(adapter: _FakeAdapter) -> None:
    frame = _FakeFrame(adapter.page, "content", "https://example.com/frame")
    frame.container.evaluate_all.return_value = [
        {"text": "Inside", "url": "https://example.com/inside", "title": ""}
    ]
    adapter._active_frame = frame

    links = await adapter.discover_links(selector="#links")

    assert links[0]["text"] == "Inside"


@pytest.mark.parametrize(
    ("kind", "method", "actual", "expected"),
    [
        ("text", "inner_text", "Hello world", "Hello"),
        ("value", "input_value", "user@example.com", "user@"),
        ("attribute", "get_attribute", "btn-primary", "primary"),
    ],
)
async def test_dom_assertions_support_exact_and_substring_modes(
    adapter: _FakeAdapter,
    kind: Literal["text", "value", "attribute"],
    method: str,
    actual: str,
    expected: str,
) -> None:
    locator = _FakeLocator()
    getattr(locator, method).return_value = actual
    _use_dom_resolution(adapter, locator)
    spec = AssertionSpec(
        kind=kind,
        locator=LocatorSpec(selector="#element"),
        expected=expected,
        attribute="class" if kind == "attribute" else None,
        exact=False,
        timeout_ms=100,
    )

    result = await adapter.assert_expectation(assertion=spec)

    assert result["passed"] is True
    assert result["kind"] == kind
    assert result["actual"] == actual


async def test_count_visibility_url_and_title_assertions(adapter: _FakeAdapter) -> None:
    locator = _FakeLocator()
    _use_dom_resolution(adapter, locator)
    adapter._resolver.resolve_hidden = AsyncMock(return_value=_resolution(locator))

    visible = await adapter.assert_expectation(
        assertion=AssertionSpec(
            kind="visible", locator=LocatorSpec(selector="#element"), timeout_ms=100
        )
    )
    hidden = await adapter.assert_expectation(
        assertion=AssertionSpec(
            kind="hidden", locator=LocatorSpec(selector="#element"), timeout_ms=100
        )
    )
    assert visible["passed"] is True
    assert hidden["passed"] is True

    adapter._resolver.count = AsyncMock(return_value=(2, "selector", False))
    count = await adapter.assert_expectation(
        assertion=AssertionSpec(
            kind="count", locator=LocatorSpec(selector=".item"), expected=2, timeout_ms=100
        )
    )
    assert count["actual"] == 2

    adapter.page.title_value = "Example page"
    title = await adapter.assert_expectation(
        assertion=AssertionSpec(kind="title", expected="Example", exact=False, timeout_ms=100)
    )
    url = await adapter.assert_expectation(
        assertion=AssertionSpec(kind="url", expected="https://example.com/", timeout_ms=100)
    )
    assert title["actual"] == "Example page"
    assert url["actual"] == "https://example.com/"


async def test_failed_assertions_raise_assertion_failure(adapter: _FakeAdapter) -> None:
    locator = _FakeLocator()
    locator.inner_text.return_value = "Actual"
    _use_dom_resolution(adapter, locator)

    with pytest.raises(AssertionFailure) as failure:
        await adapter.assert_expectation(
            assertion=AssertionSpec(
                kind="text",
                locator=LocatorSpec(selector="#element"),
                expected="Expected",
                timeout_ms=100,
            )
        )

    assert failure.value.kind == "text"
    adapter._resolver.resolve = AsyncMock(side_effect=BrowserMcpError("missing"))
    with pytest.raises(AssertionFailure):
        await adapter.assert_expectation(
            assertion=AssertionSpec(
                kind="visible", locator=LocatorSpec(selector="#missing"), timeout_ms=100
            )
        )


async def test_web_search_rejects_invalid_limit(adapter: _FakeAdapter) -> None:
    with pytest.raises(BrowserMcpError, match="Лимит"):
        await adapter.web_search(query="query", limit=0)
