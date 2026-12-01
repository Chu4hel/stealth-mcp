from __future__ import annotations

import asyncio
from base64 import b64encode
from collections.abc import AsyncIterator, Generator
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal, cast
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image

from browser_stealth_mcp.browser.canvas_frames import BrowserCanvasFramesMixin
from browser_stealth_mcp.browser.locators import LocatorResolution
from browser_stealth_mcp.browser.playwright_adapter import PlaywrightDriver
from browser_stealth_mcp.browser.playwright_capabilities import PlaywrightCapabilitiesMixin
from browser_stealth_mcp.browser.vision import VisionMatch
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import AssertionSpec, LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import AssertionFailure, BrowserMcpError


class _FakeLocator:
    def __init__(self) -> None:
        self.first = self
        self.hover = AsyncMock()
        self.drag_to = AsyncMock()
        self.set_input_files = AsyncMock()
        self.click = AsyncMock()
        self.wait_for = AsyncMock()
        self.count = AsyncMock(return_value=1)
        self.element_handle = AsyncMock(return_value=_FakeElement(None))
        self.evaluate_all = AsyncMock(return_value=[])
        self.bounding_box = AsyncMock(return_value={"x": 10, "y": 20, "width": 20, "height": 10})
        self.inner_text = AsyncMock(return_value="")
        self.input_value = AsyncMock(return_value="")
        self.get_attribute = AsyncMock(return_value=None)

    def locator(self, selector: str) -> _FakeLocator:
        return self


class _FakeElement:
    def __init__(self, frame: _FakeFrame | None) -> None:
        self.frame = frame

    async def content_frame(self) -> _FakeFrame | None:
        return self.frame


class _FakeFrame:
    def __init__(self, page: _FakePage, name: str, url: str) -> None:
        self.page = page
        self.name = name
        self.url = url
        self.detached = False
        self.container = _FakeLocator()

    def is_detached(self) -> bool:
        return self.detached

    def locator(self, selector: str) -> _FakeLocator:
        return self.container


class _FakeDownload:
    def __init__(self, data: bytes, suggested_filename: str) -> None:
        self.data = data
        self.suggested_filename = suggested_filename
        self.failure_value: str | None = None
        self.saved_paths: list[Path] = []

    async def failure(self) -> str | None:
        return self.failure_value

    async def save_as(self, path: str | Path) -> None:
        destination = Path(path)
        destination.write_bytes(self.data)
        self.saved_paths.append(destination)

    def __await__(self) -> Generator[Any, None, _FakeDownload]:
        async def resolve() -> _FakeDownload:
            return self

        return resolve().__await__()


class _FakeDownloadInfo:
    def __init__(self, value: _FakeDownload | None = None) -> None:
        self.value = value

    def __await__(self) -> Generator[Any, None, _FakeDownload]:
        async def resolve() -> _FakeDownload:
            assert self.value is not None
            return self.value

        return resolve().__await__()


class _FakeContext:
    def __init__(self, page: _FakePage) -> None:
        self.pages = [page]
        self.listeners: dict[str, list[Any]] = {}
        self.next_html = ""
        self.next_url = "about:blank"

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    async def new_page(self) -> _FakePage:
        page = _FakePage(url=self.next_url, html=self.next_html)
        self.pages.append(page)
        for handler in self.listeners.get("page", []):
            handler(page)
        return page


class _FakePage:
    def __init__(self, url: str = "https://example.com/", html: str = "") -> None:
        self.url = url
        self.html = html
        self.title_value = "Example"
        self.context = _FakeContext(self)
        self.listeners: dict[str, list[Any]] = {}
        self.locators: dict[str, _FakeLocator] = {}
        self.frames: list[_FakeFrame] = []
        self.mouse = SimpleNamespace(
            move=AsyncMock(),
            down=AsyncMock(),
            up=AsyncMock(),
            click=AsyncMock(),
        )
        self.download_info = _FakeDownloadInfo()
        self.download_timeout: int | None = None

    def on(self, event: str, handler: Any) -> None:
        self.listeners.setdefault(event, []).append(handler)

    def locator(self, selector: str) -> _FakeLocator:
        if selector not in self.locators:
            self.locators[selector] = _FakeLocator()
        return self.locators[selector]

    async def title(self) -> str:
        return self.title_value

    async def content(self) -> str:
        return self.html

    @asynccontextmanager
    async def expect_download(self, *, timeout: int) -> AsyncIterator[Any]:
        self.download_timeout = timeout
        yield self.download_info


class _FakeAdapterBase:
    def __init__(self, settings: Settings, policy: URLPolicy) -> None:
        self.settings = settings
        self.policy = policy
        self._lock = asyncio.Lock()
        self._pages: dict[str, Any] = {}
        self._active_tab_id: str | None = None
        self.page = _FakePage()
        self._driver = PlaywrightDriver(
            settings,
            policy=URLPolicy(
                allowed_domains=settings.allowed_domains,
                block_private_networks=settings.block_private_networks,
            ),
            on_page=None,
            has_pages=lambda: False,
            on_context_closed=None,
            connection=cast(Any, SimpleNamespace(require_context=lambda: self.page.context)),
        )
        self.navigated: list[str] = []
        self._register_page(self.page)

    def _register_page(self, page: _FakePage) -> None:
        tab_id = f"tab-{len(self._pages) + 1}"
        self._pages[tab_id] = page
        self._active_tab_id = tab_id

    async def _require_page(self) -> _FakePage:
        assert self._active_tab_id is not None
        return self._pages[self._active_tab_id]

    async def _move_cursor(self, page: Any, x: float, y: float) -> None:
        return None

    async def _move_cursor_to_locator(self, page: Any, locator: Any | None) -> None:
        return None

    async def _status_unlocked(self) -> dict[str, Any]:
        page = await self._require_page()
        return {"url": page.url, "active_tab_id": self._active_tab_id}

    async def _navigate_unlocked(self, url: str) -> None:
        page = await self._require_page()
        page.url = url
        self.navigated.append(url)


class _FakeAdapter(PlaywrightCapabilitiesMixin, _FakeAdapterBase):
    @property
    def action(self) -> Literal["accept", "dismiss"] | None:
        return self._dialog_action

    @property
    def prompt_text(self) -> str | None:
        return self._dialog_text


@pytest.fixture
def adapter(tmp_path: Path) -> _FakeAdapter:
    files = tmp_path / "files"
    files.mkdir()
    settings = Settings(
        _env_file=None,
        state_dir=tmp_path / "state",
        file_access_roots=(files,),
        allow_uploads=True,
        accept_downloads=True,
        max_file_bytes=1024,
        action_timeout_ms=200,
    )
    policy = URLPolicy(
        allowed_domains=("example.com", "example.org", "duckduckgo.com", "www.bing.com")
    )
    instance = _FakeAdapter(settings, policy)
    instance._init_capabilities(settings)
    return instance


def _resolution(
    locator: _FakeLocator | None = None,
    *,
    point: tuple[float, float] | None = None,
    strategy: Literal["selector", "role", "text", "vision"] = "selector",
    healed: bool = False,
) -> LocatorResolution:
    return LocatorResolution(
        locator=locator,
        point=point,
        strategy=strategy,
        healed=healed,
    )


def _use_dom_resolution(adapter: _FakeAdapter, locator: _FakeLocator) -> LocatorResolution:
    resolution = _resolution(locator)
    adapter._resolver.resolve = AsyncMock(return_value=resolution)
    return resolution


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


async def test_drag_uses_drag_to_or_mouse_coordinates(adapter: _FakeAdapter) -> None:
    source = _FakeLocator()
    target = _FakeLocator()
    adapter._resolver.resolve = AsyncMock(side_effect=[_resolution(source), _resolution(target)])

    await adapter.drag(
        source=LocatorSpec(selector="#source"), target=LocatorSpec(selector="#target")
    )

    source.drag_to.assert_awaited_once_with(target, timeout=adapter.settings.action_timeout_ms)

    adapter._resolver.resolve = AsyncMock(
        side_effect=[
            _resolution(point=(1.0, 2.0), strategy="vision"),
            _resolution(target),
        ]
    )
    await adapter.drag(source=LocatorSpec(vision="Source"), target=LocatorSpec(selector="#target"))
    adapter.page.mouse.move.assert_any_await(1.0, 2.0)
    adapter.page.mouse.move.assert_any_await(20.0, 25.0, steps=10)
    adapter.page.mouse.down.assert_awaited_once_with()
    adapter.page.mouse.up.assert_awaited_once_with()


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


class _CanvasHost(BrowserCanvasFramesMixin):
    def __init__(self, *, backend: str, payload: Any, directory: Path) -> None:
        self.settings = SimpleNamespace(browser_backend=backend, effective_screenshot_dir=directory)
        self._lock = asyncio.Lock()
        self._driver = SimpleNamespace(evaluate=AsyncMock(return_value=payload))
        self._page = object()

    async def _require_page(self) -> Any:
        return self._page


def _frame_payload(*colors: tuple[int, int, int]) -> dict[str, Any]:
    frames = []
    for color in colors:
        stream = BytesIO()
        Image.new("RGB", (8, 4), color).save(stream, format="PNG")
        frames.append("data:image/png;base64," + b64encode(stream.getvalue()).decode("ascii"))
    return {"frames": frames}


async def test_canvas_frames_merges_by_median_and_writes_files(tmp_path: Path) -> None:
    host = _CanvasHost(
        backend="playwright",
        payload=_frame_payload((0, 0, 0), (255, 255, 255), (10, 10, 10)),
        directory=tmp_path,
    )

    result = await host.canvas_frames(selector="#wavy-canvas", count=3, interval_ms=0)

    assert result["frames"] == 3
    assert result["size"] == [8, 4]
    assert result["merge"] == "median"
    assert len(result["paths"]) == 4
    assert all(Path(path).exists() for path in result["paths"])
    assert result["ascii"].count("\n") >= 1
    script = host._driver.evaluate.await_args.args[1]
    assert "readPixels" in script and "drawArrays" in script


async def test_canvas_frames_reports_page_errors(tmp_path: Path) -> None:
    host = _CanvasHost(
        backend="playwright", payload={"error": "canvas-not-found"}, directory=tmp_path
    )

    with pytest.raises(BrowserMcpError, match="не найден"):
        await host.canvas_frames(selector="#missing")


async def test_canvas_frames_rejects_bad_arguments_and_backend(tmp_path: Path) -> None:
    host = _CanvasHost(backend="playwright", payload=_frame_payload((1, 2, 3)), directory=tmp_path)
    with pytest.raises(BrowserMcpError, match="count"):
        await host.canvas_frames(selector="#canvas", count=0)

    nodriver = _CanvasHost(backend="nodriver", payload={}, directory=tmp_path)
    with pytest.raises(BrowserMcpError, match="nodriver"):
        await nodriver.canvas_frames(selector="#canvas")
