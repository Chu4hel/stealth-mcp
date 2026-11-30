from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from browser_stealth_mcp.browser.adapter import BrowserAdapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import AssertionSpec, LocatorSpec, VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.services.capability_service import BrowserCapabilities


@pytest.fixture
def adapter() -> AsyncMock:
    return AsyncMock(spec=BrowserAdapter)


@pytest.fixture
def locator() -> LocatorSpec:
    return LocatorSpec(role="button", name="Продолжить", exact=True)


@pytest.fixture
def capabilities(adapter: AsyncMock) -> BrowserCapabilities:
    settings = Settings(
        _env_file=None,
        allow_uploads=False,
        accept_downloads=False,
        file_access_roots=(),
    )
    return BrowserCapabilities(adapter, settings)


@pytest.fixture
def upload_capabilities(adapter: AsyncMock, tmp_path: Path) -> BrowserCapabilities:
    settings = Settings(
        _env_file=None,
        allow_uploads=True,
        file_access_roots=(tmp_path,),
    )
    return BrowserCapabilities(adapter, settings)


@pytest.fixture
def download_capabilities(adapter: AsyncMock) -> BrowserCapabilities:
    settings = Settings(_env_file=None, accept_downloads=True)
    return BrowserCapabilities(adapter, settings)


async def test_hover_forwards_locator_and_result(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
) -> None:
    expected = {"hovered": True}
    adapter.hover.return_value = expected

    result = await capabilities.hover(locator=locator)

    assert result is expected
    adapter.hover.assert_awaited_once_with(locator=locator)


async def test_drag_forwards_source_target_and_result(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
) -> None:
    source = LocatorSpec(selector="#source")
    target = LocatorSpec(selector="#target")
    expected = {"dragged": True}
    adapter.drag.return_value = expected

    result = await capabilities.drag(source=source, target=target)

    assert result is expected
    adapter.drag.assert_awaited_once_with(source=source, target=target)


@pytest.mark.parametrize("file_count", [1, 20])
async def test_upload_accepts_boundary_file_counts(
    upload_capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
    tmp_path: Path,
    file_count: int,
) -> None:
    file_paths = [str(tmp_path / f"file-{index}.txt") for index in range(file_count)]
    expected = {"uploaded": file_paths}
    adapter.upload.return_value = expected

    result = await upload_capabilities.upload(locator=locator, file_paths=file_paths)

    assert result is expected
    adapter.upload.assert_awaited_once_with(locator=locator, file_paths=file_paths)


async def test_upload_rejects_disabled_setting(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^Загрузка файлов отключена настройкой allow_uploads\.$",
    ):
        await capabilities.upload(locator=locator, file_paths=["file.txt"])

    adapter.upload.assert_not_awaited()


async def test_upload_requires_access_roots(
    adapter: AsyncMock,
    locator: LocatorSpec,
) -> None:
    settings = Settings(_env_file=None, allow_uploads=True, file_access_roots=())
    capabilities = BrowserCapabilities(adapter, settings)

    with pytest.raises(
        BrowserMcpError,
        match=r"^Для загрузки файлов задайте file_access_roots\.$",
    ):
        await capabilities.upload(locator=locator, file_paths=["file.txt"])

    adapter.upload.assert_not_awaited()


@pytest.mark.parametrize(
    "file_paths",
    [
        pytest.param([], id="empty"),
        pytest.param(["   "], id="blank"),
        pytest.param(["file.txt", "\t"], id="one-blank"),
        pytest.param(["file.txt"] * 21, id="too-many"),
    ],
)
async def test_upload_rejects_invalid_file_lists(
    upload_capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
    file_paths: list[str],
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^file_paths должен содержать от 1 до 20 непустых путей\.$",
    ):
        await upload_capabilities.upload(locator=locator, file_paths=file_paths)

    adapter.upload.assert_not_awaited()


@pytest.mark.parametrize(
    ("file_name", "timeout_ms"),
    [(None, 100), ("result.txt", 120_000)],
)
async def test_download_accepts_boundary_timeouts_and_forwards_arguments(
    download_capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
    file_name: str | None,
    timeout_ms: int,
) -> None:
    expected = {"file_name": file_name, "timeout_ms": timeout_ms}
    adapter.download.return_value = expected

    result = await download_capabilities.download(
        locator=locator,
        file_name=file_name,
        timeout_ms=timeout_ms,
    )

    assert result is expected
    adapter.download.assert_awaited_once_with(
        locator=locator,
        file_name=file_name,
        timeout_ms=timeout_ms,
    )


async def test_download_rejects_disabled_setting(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^Скачивание файлов отключено настройкой accept_downloads\.$",
    ):
        await capabilities.download(locator=locator)

    adapter.download.assert_not_awaited()


@pytest.mark.parametrize("timeout_ms", [99, 120_001])
async def test_download_rejects_out_of_range_timeouts(
    download_capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
    timeout_ms: int,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^timeout_ms должен быть в диапазоне от 100 до 120000\.$",
    ):
        await download_capabilities.download(locator=locator, timeout_ms=timeout_ms)

    adapter.download.assert_not_awaited()


@pytest.mark.parametrize(
    ("action", "prompt_text"),
    [("accept", None), ("dismiss", "Отмена")],
)
async def test_handle_dialog_forwards_action_and_prompt(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    action: str,
    prompt_text: str | None,
) -> None:
    expected = {"action": action, "prompt_text": prompt_text}
    adapter.handle_dialog.return_value = expected

    result = await capabilities.handle_dialog(action=action, prompt_text=prompt_text)

    assert result is expected
    adapter.handle_dialog.assert_awaited_once_with(action=action, prompt_text=prompt_text)


@pytest.mark.parametrize(
    "selection",
    [
        pytest.param({}, id="main-frame"),
        pytest.param({"selector": "iframe#payment"}, id="selector"),
        pytest.param({"name": "payment"}, id="name"),
        pytest.param({"url": "https://example.test/payment"}, id="url"),
    ],
)
async def test_select_frame_forwards_single_selection_or_main_context(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    selection: dict[str, str],
) -> None:
    expected = {"selection": selection}
    adapter.select_frame.return_value = expected

    result = await capabilities.select_frame(**selection)

    assert result is expected
    adapter.select_frame.assert_awaited_once_with(
        selector=selection.get("selector"),
        name=selection.get("name"),
        url=selection.get("url"),
    )


@pytest.mark.parametrize(
    "selection",
    [
        pytest.param({"selector": "iframe", "name": "payment"}, id="selector-name"),
        pytest.param({"selector": "iframe", "url": "https://example.test"}, id="selector-url"),
        pytest.param(
            {"name": "payment", "url": "https://example.test"},
            id="name-url",
        ),
    ],
)
async def test_select_frame_rejects_multiple_selection_fields(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    selection: dict[str, str],
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^Укажите ровно одно из полей: selector, name или url\.$",
    ):
        await capabilities.select_frame(**selection)

    adapter.select_frame.assert_not_awaited()


@pytest.mark.parametrize(
    ("field", "value"),
    [("selector", ""), ("name", "   "), ("url", "\t")],
)
async def test_select_frame_rejects_blank_selection(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    field: str,
    value: str,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^Параметры выбора frame не могут быть пустыми\.$",
    ):
        await capabilities.select_frame(**{field: value})

    adapter.select_frame.assert_not_awaited()


@pytest.mark.parametrize("timeout_ms", [100, 120_000])
async def test_locator_resolve_accepts_boundary_timeouts(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
    timeout_ms: int,
) -> None:
    expected = {"strategy": "role", "timeout_ms": timeout_ms}
    adapter.locator_resolve.return_value = expected

    result = await capabilities.locator_resolve(locator=locator, timeout_ms=timeout_ms)

    assert result is expected
    adapter.locator_resolve.assert_awaited_once_with(locator=locator, timeout_ms=timeout_ms)


@pytest.mark.parametrize("timeout_ms", [99, 120_001])
async def test_locator_resolve_rejects_out_of_range_timeouts(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    locator: LocatorSpec,
    timeout_ms: int,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^timeout_ms должен быть в диапазоне от 100 до 120000\.$",
    ):
        await capabilities.locator_resolve(locator=locator, timeout_ms=timeout_ms)

    adapter.locator_resolve.assert_not_awaited()


@pytest.mark.parametrize(
    ("text", "region", "min_confidence"),
    [
        pytest.param("Оплатить", None, 0.0, id="minimum-confidence"),
        pytest.param(
            "Я" * 200,
            VisionRegion(x=10, y=20, width=300, height=100),
            1.0,
            id="maximum-boundaries",
        ),
    ],
)
async def test_vision_locate_accepts_text_and_confidence_boundaries(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    text: str,
    region: VisionRegion | None,
    min_confidence: float,
) -> None:
    expected = {"text": text, "confidence": min_confidence}
    adapter.vision_locate.return_value = expected

    result = await capabilities.vision_locate(
        text=text,
        region=region,
        min_confidence=min_confidence,
    )

    assert result is expected
    adapter.vision_locate.assert_awaited_once_with(
        text=text,
        region=region,
        min_confidence=min_confidence,
    )


@pytest.mark.parametrize(
    "text",
    [pytest.param(" \t\n", id="blank"), pytest.param("Я" * 201, id="too-long")],
)
async def test_vision_locate_rejects_invalid_text(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    text: str,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^text должен содержать от 1 до 200 символов\.$",
    ):
        await capabilities.vision_locate(text=text)

    adapter.vision_locate.assert_not_awaited()


@pytest.mark.parametrize("min_confidence", [-0.01, 1.01])
async def test_vision_locate_rejects_out_of_range_confidence(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    min_confidence: float,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^min_confidence должен быть в диапазоне от 0 до 1\.$",
    ):
        await capabilities.vision_locate(text="Оплатить", min_confidence=min_confidence)

    adapter.vision_locate.assert_not_awaited()


@pytest.mark.parametrize(
    ("query", "engine", "limit", "new_tab"),
    [
        pytest.param("python", "duckduckgo", 1, True, id="minimum-limit"),
        pytest.param("Я" * 500, "bing", 20, False, id="maximum-boundaries"),
    ],
)
async def test_web_search_accepts_query_and_limit_boundaries(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    query: str,
    engine: str,
    limit: int,
    new_tab: bool,
) -> None:
    expected = {"query": query, "results": []}
    adapter.web_search.return_value = expected

    result = await capabilities.web_search(
        query=query,
        engine=engine,
        limit=limit,
        new_tab=new_tab,
    )

    assert result is expected
    adapter.web_search.assert_awaited_once_with(
        query=query,
        engine=engine,
        limit=limit,
        new_tab=new_tab,
    )


@pytest.mark.parametrize(
    "query",
    [pytest.param("   ", id="blank"), pytest.param("Я" * 501, id="too-long")],
)
async def test_web_search_rejects_invalid_queries(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    query: str,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^query должен содержать от 1 до 500 символов\.$",
    ):
        await capabilities.web_search(query=query)

    adapter.web_search.assert_not_awaited()


@pytest.mark.parametrize("limit", [0, 21])
async def test_web_search_rejects_out_of_range_limits(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    limit: int,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^limit должен быть в диапазоне от 1 до 20\.$",
    ):
        await capabilities.web_search(query="python", limit=limit)

    adapter.web_search.assert_not_awaited()


@pytest.mark.parametrize(
    ("selector", "limit", "same_domain_only"),
    [("body", 1, True), ("main a", 200, False)],
)
async def test_discover_links_accepts_selector_and_limit_boundaries(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    selector: str,
    limit: int,
    same_domain_only: bool,
) -> None:
    expected = [{"url": "https://example.test", "text": "Главная", "external": False}]
    adapter.discover_links.return_value = expected

    result = await capabilities.discover_links(
        selector=selector,
        limit=limit,
        same_domain_only=same_domain_only,
    )

    assert result is expected
    adapter.discover_links.assert_awaited_once_with(
        selector=selector,
        limit=limit,
        same_domain_only=same_domain_only,
    )


@pytest.mark.parametrize("selector", ["", " \t "])
async def test_discover_links_rejects_blank_selectors(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    selector: str,
) -> None:
    with pytest.raises(BrowserMcpError, match=r"^selector не может быть пустым\.$"):
        await capabilities.discover_links(selector=selector)

    adapter.discover_links.assert_not_awaited()


@pytest.mark.parametrize("limit", [0, 201])
async def test_discover_links_rejects_out_of_range_limits(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
    limit: int,
) -> None:
    with pytest.raises(
        BrowserMcpError,
        match=r"^limit должен быть в диапазоне от 1 до 200\.$",
    ):
        await capabilities.discover_links(limit=limit)

    adapter.discover_links.assert_not_awaited()


async def test_assert_expectation_forwards_specification_and_result(
    capabilities: BrowserCapabilities,
    adapter: AsyncMock,
) -> None:
    assertion = AssertionSpec(
        kind="text",
        locator=LocatorSpec(selector="#status"),
        expected="Готово",
        timeout_ms=1_000,
        exact=True,
    )
    expected = {"passed": True, "kind": "text"}
    adapter.assert_expectation.return_value = expected

    result = await capabilities.assert_expectation(assertion=assertion)

    assert result is expected
    adapter.assert_expectation.assert_awaited_once_with(assertion=assertion)
