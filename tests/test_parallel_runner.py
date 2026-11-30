from __future__ import annotations

import asyncio
import json
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any, ClassVar

import pytest

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


class FakeAdapter:
    instances: ClassVar[list[FakeAdapter]] = []
    close_fail_indices: ClassVar[set[int]] = set()

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.index = int(settings.state_dir.name.removeprefix("slot-"))
        self.closed = False
        self.close_calls = 0
        type(self).instances.append(self)

    async def close(self) -> None:
        self.close_calls += 1
        self.closed = True
        await asyncio.sleep(0)
        if self.index in type(self).close_fail_indices:
            raise RuntimeError("close-secret")


class FakeBrowserService:
    instances: ClassVar[list[FakeBrowserService]] = []

    def __init__(
        self,
        adapter: FakeAdapter,
        settings: Settings | None = None,
        observer: Any = None,
    ) -> None:
        self.adapter = adapter
        self.settings = settings
        self.observer = observer
        type(self).instances.append(self)


class FakeObserver:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def observe(self, event: Any) -> None:
        self.events.append(event)


class FakeScenarioRunner:
    instances: ClassVar[list[FakeScenarioRunner]] = []
    active: ClassVar[int] = 0
    max_active: ClassVar[int] = 0
    fail_indices: ClassVar[set[int]] = set()
    mutate_document: ClassVar[bool] = False
    started_event: ClassVar[asyncio.Event | None] = None
    release_event: ClassVar[asyncio.Event | None] = None
    expected_active: ClassVar[int] = 1

    def __init__(
        self,
        settings: Settings,
        service: FakeBrowserService,
        observer: Any = None,
        operation_names: tuple[str, ...] = (),
    ) -> None:
        self.settings = settings
        self.service = service
        self.observer = observer
        self.operation_names = operation_names
        self.index = int(settings.state_dir.name.removeprefix("slot-"))
        self.document: dict[str, Any] = {}
        self.variables: dict[str, str] = {}
        self.report_format = ""
        type(self).instances.append(self)

    async def run(
        self,
        document: dict[str, Any],
        variables: dict[str, str] | None = None,
        report_format: str = "both",
    ) -> dict[str, Any]:
        self.document = document
        self.variables = dict(variables or {})
        self.report_format = report_format
        type(self).active += 1
        type(self).max_active = max(type(self).max_active, type(self).active)
        if type(self).started_event is not None and type(self).active >= type(self).expected_active:
            type(self).started_event.set()
        try:
            if type(self).release_event is not None:
                await asyncio.wait_for(type(self).release_event.wait(), timeout=5)
            else:
                await asyncio.sleep(0)
            if type(self).mutate_document:
                document["steps"][0]["arguments"]["mutated"] = "yes"
            if self.index in type(self).fail_indices:
                raise RuntimeError("slot-secret")
            timestamp = "2026-01-01T00:00:00+00:00"
            return {
                "run_id": str(uuid.UUID(int=self.index + 1)),
                "scenario_id": "demo",
                "status": "completed",
                "started_at": timestamp,
                "finished_at": timestamp,
                "summary": {"total": 1, "succeeded": 1, "failed": 0},
                "variables": {"TOKEN": "variable-secret"},
                "steps": [
                    {
                        "index": 0,
                        "step_id": "step-1",
                        "operation": "navigate",
                        "status": "completed",
                        "arguments": {"url": "https://argument-secret.test"},
                        "result": {"token": "result-secret"},
                    }
                ],
                "reports": {
                    "json": str(self.settings.state_dir / "reports" / "demo.json"),
                    "markdown": str(self.settings.state_dir / "reports" / "demo.md"),
                    "html": str(self.settings.state_dir / "reports" / "demo.html"),
                },
                "report": {"markdown": "report-secret"},
            }
        finally:
            type(self).active -= 1


@pytest.fixture
def parallel_module(monkeypatch: pytest.MonkeyPatch) -> Any:
    FakeAdapter.instances.clear()
    FakeAdapter.close_fail_indices.clear()
    FakeBrowserService.instances.clear()
    FakeScenarioRunner.instances.clear()
    FakeScenarioRunner.active = 0
    FakeScenarioRunner.max_active = 0
    FakeScenarioRunner.fail_indices.clear()
    FakeScenarioRunner.mutate_document = False
    FakeScenarioRunner.started_event = None
    FakeScenarioRunner.release_event = None
    FakeScenarioRunner.expected_active = 1
    from browser_stealth_mcp.parallel import parallel_runner as parallel_module

    monkeypatch.setattr(parallel_module, "create_adapter", lambda settings: FakeAdapter(settings))
    monkeypatch.setattr(parallel_module, "BrowserService", FakeBrowserService)
    monkeypatch.setattr(parallel_module, "ScenarioRunner", FakeScenarioRunner)
    return parallel_module


def _settings(tmp_path: Path, *, max_parallel: int = 4) -> Settings:
    return Settings(
        _env_file=None,
        state_dir=tmp_path,
        profile_dir=tmp_path / "shared-profile",
        screenshot_dir=tmp_path / "shared-screenshots",
        download_dir=tmp_path / "shared-downloads",
        task_queue_db_path=tmp_path / "shared-tasks.sqlite3",
        connection_mode="attach",
        cdp_endpoint="http://127.0.0.1:9222",
        expose_cdp=True,
        session_seed=1337,
        max_parallel=max_parallel,
        allowed_domains=("example.test",),
        block_private_networks=True,
    )


def _document() -> dict[str, Any]:
    return {
        "name": "demo",
        "variables": {"DOCUMENT_VALUE": "kept"},
        "steps": [{"operation": "navigate", "arguments": {"url": "https://example.test"}}],
    }


async def test_slot_settings_services_and_item_index_are_isolated(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    observer = FakeObserver()
    operation_names = ("navigate", "snapshot")
    runner = parallel_module.ParallelRunner(
        settings,
        observer=observer,
        operation_names=operation_names,
    )
    document = _document()
    original_document = deepcopy(document)
    variables = {"SHARED": "yes", "ITEM_INDEX": "99"}
    FakeScenarioRunner.mutate_document = True

    result = await runner.run(
        document,
        count=3,
        max_concurrency=2,
        variables=variables,
        report_format="html",
    )

    assert result["status"] == "completed"
    assert result["summary"] == {"total": 3, "succeeded": 3, "failed": 0, "cancelled": 0}
    assert len(FakeAdapter.instances) == 3
    assert len(FakeScenarioRunner.instances) == 3
    root = settings.effective_parallel_dir / result["run_id"]
    seeds: set[int] = set()
    for scenario in sorted(FakeScenarioRunner.instances, key=lambda item: item.index):
        index = scenario.index
        slot_dir = root / f"slot-{index}"
        slot_settings = scenario.settings
        assert slot_settings is scenario.service.settings
        assert scenario.service.adapter.settings is slot_settings
        assert scenario.service.observer is observer
        assert scenario.observer is observer
        assert scenario.operation_names == operation_names
        assert slot_settings.state_dir == slot_dir
        assert slot_settings.profile_dir == slot_dir / "profiles" / "default"
        assert slot_settings.screenshot_dir == slot_dir / "screenshots"
        assert slot_settings.download_dir == slot_dir / "downloads"
        assert slot_settings.task_queue_db_path == slot_dir / "tasks.sqlite3"
        assert slot_settings.connection_mode == "launch"
        assert slot_settings.cdp_endpoint is None
        assert slot_settings.expose_cdp is False
        assert slot_settings.allowed_domains == settings.allowed_domains
        assert slot_settings.block_private_networks is True
        seeds.add(slot_settings.session_seed)
        assert scenario.variables == {
            "SHARED": "yes",
            "ITEM_INDEX": str(index),
        }
        assert scenario.document["variables"] == {"DOCUMENT_VALUE": "kept"}
        assert scenario.report_format == "html"
        assert scenario.service.adapter.closed
    assert len(seeds) == 3
    assert settings.state_dir == tmp_path
    assert settings.profile_dir == tmp_path / "shared-profile"
    assert settings.connection_mode == "attach"
    assert settings.expose_cdp is True
    assert settings.session_seed == 1337
    assert variables == {"SHARED": "yes", "ITEM_INDEX": "99"}
    assert document == original_document


async def test_concurrency_is_bounded_and_all_slots_finish(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    FakeScenarioRunner.started_event = started
    FakeScenarioRunner.release_event = release
    FakeScenarioRunner.expected_active = 2
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    task = asyncio.create_task(runner.run(_document(), count=4, max_concurrency=2))
    await asyncio.wait_for(started.wait(), timeout=1)

    assert FakeScenarioRunner.active == 2
    assert FakeScenarioRunner.max_active == 2
    release.set()
    result = await asyncio.wait_for(task, timeout=2)

    assert result["summary"]["succeeded"] == 4
    assert FakeScenarioRunner.max_active == 2
    assert FakeScenarioRunner.active == 0
    assert len(FakeScenarioRunner.instances) == 4
    assert all(adapter.closed for adapter in FakeAdapter.instances)


async def test_slot_failure_does_not_cancel_peers_and_every_adapter_closes(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    FakeScenarioRunner.fail_indices = {1}
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    result = await runner.run(_document(), count=3, max_concurrency=2)

    assert result["status"] == "failed"
    assert result["summary"] == {"total": 3, "succeeded": 2, "failed": 1, "cancelled": 0}
    assert [slot["status"] for slot in result["slots"]] == ["completed", "error", "completed"]
    assert result["slots"][1]["error_type"] == "RuntimeError"
    assert "message" not in result["slots"][1]
    assert len(FakeScenarioRunner.instances) == 3
    assert all(adapter.closed and adapter.close_calls == 1 for adapter in FakeAdapter.instances)
    assert FakeScenarioRunner.active == 0
    assert "slot-secret" not in json.dumps(result)


async def test_close_failure_is_collected_without_skipping_other_cleanup(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    FakeAdapter.close_fail_indices = {0}
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    result = await runner.run(_document(), count=2, max_concurrency=2)

    assert result["status"] == "failed"
    assert result["summary"] == {"total": 2, "succeeded": 1, "failed": 1, "cancelled": 0}
    assert result["slots"][0]["error_type"] == "RuntimeError"
    assert all(adapter.closed for adapter in FakeAdapter.instances)
    assert "close-secret" not in json.dumps(result)


async def test_external_cancellation_cancels_and_awaits_slot_cleanup(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    started = asyncio.Event()
    FakeScenarioRunner.started_event = started
    FakeScenarioRunner.release_event = asyncio.Event()
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    task = asyncio.create_task(runner.run(_document(), count=3, max_concurrency=1))
    await asyncio.wait_for(started.wait(), timeout=1)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    assert FakeScenarioRunner.active == 0
    assert FakeAdapter.instances
    assert all(adapter.closed and adapter.close_calls == 1 for adapter in FakeAdapter.instances)


async def test_run_rejects_invalid_report_format_before_creating_slots(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    with pytest.raises(BrowserMcpError, match="report_format"):
        await runner.run(_document(), report_format="markdown")

    assert FakeAdapter.instances == []
    assert FakeScenarioRunner.instances == []
    assert list((tmp_path / "parallel").glob("*.json")) == []


@pytest.mark.parametrize(
    ("count", "max_concurrency"),
    [(0, 1), (5, 1), (1, 0), (1, 2), (2, 3)],
)
async def test_run_rejects_out_of_range_limits_before_creating_slots(
    parallel_module: Any,
    tmp_path: Path,
    count: int,
    max_concurrency: int,
) -> None:
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    with pytest.raises(ValueError):
        await runner.run(_document(), count=count, max_concurrency=max_concurrency)

    assert FakeAdapter.instances == []
    assert FakeScenarioRunner.instances == []
    assert list((tmp_path / "parallel").glob("*.json")) == []


@pytest.mark.parametrize(("count", "max_concurrency"), [(True, 1), (1, False), (1.5, 1)])
async def test_run_rejects_non_integer_limits(
    parallel_module: Any,
    tmp_path: Path,
    count: Any,
    max_concurrency: Any,
) -> None:
    runner = parallel_module.ParallelRunner(_settings(tmp_path))

    with pytest.raises(TypeError):
        await runner.run(_document(), count=count, max_concurrency=max_concurrency)

    assert FakeAdapter.instances == []


async def test_aggregate_is_persisted_and_readable_without_raw_data(
    parallel_module: Any,
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    runner = parallel_module.ParallelRunner(settings)

    result = await runner.run(
        _document(),
        count=2,
        max_concurrency=1,
        variables={"TOKEN": "variable-secret"},
    )

    required = {
        "run_id",
        "status",
        "count",
        "max_concurrency",
        "started_at",
        "finished_at",
        "slots",
        "summary",
    }
    assert required <= result.keys()
    assert str(uuid.UUID(result["run_id"])) == result["run_id"]
    assert runner.get(result["run_id"]) == result
    assert parallel_module.ParallelRunner(settings).get(result["run_id"]) == result
    assert parallel_module.ParallelStore(settings).get(result["run_id"]) == result
    assert parallel_module.ParallelStore(settings).list() == [result]
    path = settings.effective_parallel_dir / f"{result['run_id']}.json"
    serialized = path.read_text(encoding="utf-8")
    assert json.loads(serialized) == result
    for forbidden in (
        "arguments",
        "variables",
        "result",
        "report-secret",
        "variable-secret",
        "argument-secret",
        "result-secret",
    ):
        assert forbidden not in serialized
    assert all("arguments" not in slot["steps"][0] for slot in result["slots"])
