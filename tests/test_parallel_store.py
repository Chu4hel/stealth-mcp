from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.parallel.parallel_store import ParallelStore


def _settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, state_dir=tmp_path)


def _aggregate(run_id: str, *, started_at: str = "2026-01-01T00:00:00+00:00") -> dict[str, Any]:
    scenario_id = str(uuid.uuid4())
    return {
        "run_id": run_id,
        "status": "completed",
        "count": 1,
        "max_concurrency": 1,
        "started_at": started_at,
        "finished_at": "2026-01-01T00:00:01+00:00",
        "duration_ms": 1000.5,
        "slots": [
            {
                "index": 0,
                "run_id": scenario_id,
                "scenario_id": "demo",
                "status": "completed",
                "started_at": started_at,
                "finished_at": "2026-01-01T00:00:01+00:00",
                "duration_ms": 1000,
                "summary": {"total": 1, "succeeded": 1, "failed": 0},
                "steps": [
                    {
                        "index": 0,
                        "step_id": "step-1",
                        "operation": "navigate",
                        "status": "completed",
                        "started_at": started_at,
                        "finished_at": "2026-01-01T00:00:01+00:00",
                        "duration_ms": 1000,
                        "assertions": [{"kind": "url", "status": "passed"}],
                    }
                ],
                "reports": {
                    "json": "/reports/demo.json",
                    "markdown": "/reports/demo.md",
                    "html": "/reports/demo.html",
                },
            }
        ],
        "summary": {"total": 1, "succeeded": 1, "failed": 0, "cancelled": 0},
    }


def test_save_and_get_round_trip_safe_aggregate(tmp_path: Path) -> None:
    store = ParallelStore(_settings(tmp_path))
    run = _aggregate(str(uuid.uuid4()))

    saved = store.save(run)

    assert saved == run
    assert store.get(run["run_id"]) == run
    path = tmp_path / "parallel" / f"{run['run_id']}.json"
    assert path.is_file()
    assert json.loads(path.read_text(encoding="utf-8")) == run
    assert not list(path.parent.glob(".*.tmp"))


def test_save_generates_uuid_when_missing(tmp_path: Path) -> None:
    store = ParallelStore(_settings(tmp_path))

    saved = store.save({"status": "completed", "slots": [], "summary": {"total": 0}})

    assert str(uuid.UUID(saved["run_id"])) == saved["run_id"]
    assert store.get(saved["run_id"]) == saved


def test_storage_excludes_arguments_variables_results_and_secrets(tmp_path: Path) -> None:
    store = ParallelStore(_settings(tmp_path))
    run = _aggregate(str(uuid.uuid4()))
    slot = run["slots"][0]
    slot["variables"] = {"TOKEN": "variable-secret"}
    slot["steps"][0]["arguments"] = {"text": "argument-secret"}
    slot["steps"][0]["result"] = {"value": "result-secret"}
    slot["steps"][0]["assertions"][0]["expected"] = "assertion-secret"
    slot["error"] = "error-secret"
    slot["summary"]["password"] = "summary-secret"
    slot["reports"]["token"] = "report-secret"
    run["document"] = {"steps": [{"arguments": {"secret": "document-secret"}}]}
    run["summary"]["authorization"] = "header-secret"

    saved = store.save(run)
    serialized = (tmp_path / "parallel" / f"{run['run_id']}.json").read_text(encoding="utf-8")

    assert saved["slots"][0]["steps"][0]["operation"] == "navigate"
    assert saved["slots"][0]["reports"] == {
        "json": "/reports/demo.json",
        "markdown": "/reports/demo.md",
        "html": "/reports/demo.html",
    }
    for forbidden in (
        "arguments",
        "variables",
        "result",
        "password",
        "authorization",
        "variable-secret",
        "argument-secret",
        "result-secret",
        "assertion-secret",
        "error-secret",
        "summary-secret",
        "report-secret",
        "document-secret",
        "header-secret",
    ):
        assert forbidden not in serialized


def test_list_sorts_by_started_at_and_limits_results(tmp_path: Path) -> None:
    store = ParallelStore(_settings(tmp_path))
    identifiers = [str(uuid.uuid4()) for _ in range(3)]
    store.save(_aggregate(identifiers[0], started_at="2026-01-01T00:00:00+00:00"))
    store.save(_aggregate(identifiers[1], started_at="2026-01-03T00:00:00+00:00"))
    store.save(_aggregate(identifiers[2], started_at="2026-01-02T00:00:00+00:00"))
    (tmp_path / "parallel" / "not-a-uuid.json").write_text("{}", encoding="utf-8")

    runs = store.list(limit=2)

    assert [run["run_id"] for run in runs] == [identifiers[1], identifiers[2]]
    assert len(store.list()) == 3


def test_get_unknown_run_raises_key_error(tmp_path: Path) -> None:
    store = ParallelStore(_settings(tmp_path))

    with pytest.raises(KeyError):
        store.get(str(uuid.uuid4()))


@pytest.mark.parametrize("run_id", ["../escape", "not-a-uuid", ""])
def test_invalid_run_id_is_rejected(tmp_path: Path, run_id: str) -> None:
    store = ParallelStore(_settings(tmp_path))

    with pytest.raises(ValueError, match="UUID"):
        store.get(run_id)
    with pytest.raises(ValueError, match="UUID"):
        store.save({"run_id": run_id, "status": "completed"})


def test_corrupt_status_is_rejected(tmp_path: Path) -> None:
    store = ParallelStore(_settings(tmp_path))
    run_id = str(uuid.uuid4())
    (tmp_path / "parallel" / f"{run_id}.json").write_text("{", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        store.get(run_id)


@pytest.mark.parametrize("limit", [0, -1])
def test_list_rejects_non_positive_limit(tmp_path: Path, limit: int) -> None:
    store = ParallelStore(_settings(tmp_path))

    with pytest.raises(ValueError, match="больше нуля"):
        store.list(limit=limit)
