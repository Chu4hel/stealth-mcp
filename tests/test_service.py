from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from browser_stealth_mcp.browser.adapter import BrowserAdapter
from browser_stealth_mcp.core.contracts import (
    CookieSpec,
    ExecutionMetadata,
    LocatorSpec,
    OperationObserver,
)
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.services.service import BrowserService


@pytest.fixture
def adapter() -> AsyncMock:
    return AsyncMock(spec=BrowserAdapter)


@pytest.fixture
def service(adapter: AsyncMock) -> BrowserService:
    return BrowserService(adapter)


async def test_snapshot_limits(service: BrowserService, adapter: AsyncMock) -> None:
    adapter.snapshot.return_value = {"nodes": []}

    result = await service.snapshot(max_nodes=25, text_limit=200)

    assert result == {"nodes": []}
    adapter.snapshot.assert_awaited_once_with(max_nodes=25, text_limit=200)


async def test_snapshot_rejects_invalid_limits(service: BrowserService, adapter: AsyncMock) -> None:
    with pytest.raises(BrowserMcpError):
        await service.snapshot(max_nodes=0, text_limit=200)
    adapter.snapshot.assert_not_awaited()


async def test_find_requires_criterion(service: BrowserService, adapter: AsyncMock) -> None:
    with pytest.raises(BrowserMcpError):
        await service.find(text=None, role=None, selector=None, exact=False, limit=10)
    adapter.find.assert_not_awaited()


async def test_click_requires_coordinate_pair(service: BrowserService, adapter: AsyncMock) -> None:
    with pytest.raises(BrowserMcpError):
        await service.click(selector=None, x=10, y=None, button="left")
    adapter.click.assert_not_awaited()


async def test_type_rejects_oversized_text(service: BrowserService, adapter: AsyncMock) -> None:
    with pytest.raises(BrowserMcpError):
        await service.type_text(selector="#name", text="x" * 100_001, clear=True, humanize=False)
    adapter.type_text.assert_not_awaited()


async def test_wait_for_requires_one_criterion(service: BrowserService, adapter: AsyncMock) -> None:
    with pytest.raises(BrowserMcpError):
        await service.wait_for(selector=None, text=None, timeout_ms=None)
    adapter.wait_for.assert_not_awaited()


async def test_wait_for_rejects_invalid_timeout(
    service: BrowserService, adapter: AsyncMock
) -> None:
    with pytest.raises(BrowserMcpError):
        await service.wait_for(selector="#ready", text=None, timeout_ms=10)
    adapter.wait_for.assert_not_awaited()


async def test_evaluate_rejects_empty_script(service: BrowserService, adapter: AsyncMock) -> None:
    with pytest.raises(BrowserMcpError):
        await service.evaluate("  ")
    adapter.evaluate.assert_not_awaited()


async def test_save_profile_returns_path(service: BrowserService, adapter: AsyncMock) -> None:
    adapter.save_profile.return_value = Path("profiles/default.chprofile")

    result = await service.save_profile("default")

    assert result == {"path": str(Path("profiles/default.chprofile")), "name": "default"}
    adapter.save_profile.assert_awaited_once_with("default")


async def test_execute_dispatches_only_allowlisted_operations(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    adapter.snapshot.return_value = {"nodes": []}

    result = await service.execute("snapshot", {"max_nodes": 20, "text_limit": 500})

    assert result == {"nodes": []}
    adapter.snapshot.assert_awaited_once_with(max_nodes=20, text_limit=500)


async def test_execute_rejects_unknown_operation(service: BrowserService) -> None:
    with pytest.raises(BrowserMcpError, match="Неизвестная операция"):
        await service.execute("__dict__", {})


async def test_execute_rejects_unknown_and_missing_arguments(service: BrowserService) -> None:
    with pytest.raises(BrowserMcpError, match="Неизвестные аргументы"):
        service.prepare_operation("snapshot", {"unexpected": True})
    with pytest.raises(BrowserMcpError, match="Некорректные аргументы"):
        service.prepare_operation("navigate", {})


async def test_execute_validates_literal_and_scalar_types(service: BrowserService) -> None:
    with pytest.raises(BrowserMcpError, match="Некорректный тип аргумента"):
        service.prepare_operation(
            "navigate",
            {"url": "https://example.test", "wait_until": "eventually"},
        )
    with pytest.raises(BrowserMcpError, match="Некорректный тип аргумента"):
        service.prepare_operation("snapshot", {"max_nodes": "many", "text_limit": 100})


async def test_execute_dispatches_capability_with_validated_locator(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    adapter.hover.return_value = {"hovered": True}

    result = await service.execute(
        "hover",
        {"locator": {"role": "button", "name": "Continue", "exact": True}},
    )

    assert result == {"hovered": True}
    locator = adapter.hover.await_args.kwargs["locator"]
    assert isinstance(locator, LocatorSpec)
    assert locator.role == "button"
    assert locator.name == "Continue"
    assert locator.exact is True


async def test_execute_forwards_fallback_locator_to_core_action(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    adapter.type_text.return_value = {"typed": True}

    await service.execute(
        "type_text",
        {
            "selector": "#legacy-name",
            "text": "Ada",
            "clear": True,
            "humanize": False,
            "fallback_locator": {"name": "Name"},
        },
    )

    arguments = adapter.type_text.await_args.kwargs
    assert arguments["selector"] == "#legacy-name"
    assert isinstance(arguments["fallback_locator"], LocatorSpec)
    assert arguments["fallback_locator"].name == "Name"


async def test_execute_emits_safe_operation_event(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    observer = AsyncMock(spec=OperationObserver)
    observed_service = BrowserService(adapter, observer=observer)
    adapter.navigate.return_value = {"navigated": True}
    metadata = ExecutionMetadata(task_id="task-1", trace_id="trace-1")

    await observed_service.execute(
        "navigate",
        {"url": "https://example.test/path?token=secret-value#fragment"},
        metadata=metadata,
    )

    event = observer.observe.await_args.args[0]
    assert event.operation == "navigate"
    assert event.status == "success"
    assert event.safe_url == "https://example.test/path"
    assert event.metadata.task_id == "task-1"
    assert event.metadata.trace_id == "trace-1"
    assert not hasattr(event, "arguments")
    assert not hasattr(event, "result")


async def test_observer_failure_does_not_break_browser_operation(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    observer = AsyncMock(spec=OperationObserver)
    observer.observe.side_effect = OSError("trace unavailable")
    observed_service = BrowserService(adapter, observer=observer)
    adapter.status.return_value = {"launched": False}

    result = await observed_service.execute("status", {})

    assert result == {"launched": False}
    observer.observe.assert_awaited_once()


async def test_execute_dispatches_cookies_and_storage(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    adapter.cookies_get.return_value = {"count": 0, "cookies": []}
    adapter.cookies_set.return_value = {"set": 1, "hint": "Перезагрузите страницу"}
    adapter.storage_get.return_value = {"kind": "local", "count": 0, "values": {}}
    adapter.storage_set.return_value = {"kind": "session", "set": 1}

    assert await service.execute("cookies_get", {"urls": ["https://example.com/"]}) == {
        "count": 0,
        "cookies": [],
    }
    assert await service.execute(
        "cookies_set",
        {"cookies": [{"name": "current_path", "value": "city", "domain": ".dns-shop.ru"}]},
    ) == {"set": 1, "hint": "Перезагрузите страницу"}
    cookie = adapter.cookies_set.await_args.kwargs["cookies"][0]
    assert isinstance(cookie, CookieSpec)
    assert cookie.domain == ".dns-shop.ru"
    assert await service.execute("storage_get", {"kind": "session", "key": "city"}) == {
        "kind": "local",
        "count": 0,
        "values": {},
    }
    assert await service.execute("storage_set", {"values": {"city": "Чебоксары"}}) == {
        "kind": "session",
        "set": 1,
    }


async def test_execute_rejects_cookie_without_target(
    service: BrowserService,
    adapter: AsyncMock,
) -> None:
    with pytest.raises(BrowserMcpError, match="domain или url"):
        await service.execute("cookies_set", {"cookies": [{"name": "a", "value": "b"}]})

    adapter.cookies_set.assert_not_awaited()
