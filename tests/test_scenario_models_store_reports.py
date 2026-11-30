from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.scenarios.reports import render_html, render_json
from browser_stealth_mcp.scenarios.scenario_models import (
    ScenarioDocument,
    ScenarioOptions,
    ScenarioReport,
    StepReport,
)
from browser_stealth_mcp.scenarios.scenario_store import ScenarioStore


def _settings(tmp_path: Path) -> Settings:
    return Settings.model_validate({"state_dir": tmp_path, "_env_file": None})


def _document() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "scenario-1",
        "base_url": "https://example.test",
        "variables": {"USER": "Ada"},
        "secrets": [],
        "options": {"screenshot_on_failure": False, "report_format": "both"},
        "steps": [
            {
                "id": "open",
                "operation": "navigate",
                "arguments": {"url": "${BASE_URL}/${USER}"},
            }
        ],
        "cleanup": [],
    }


def _report(run_id: str, scenario_hash: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "run_id": run_id,
        "scenario_id": "scenario-1",
        "trace_id": "trace-1",
        "scenario_hash": scenario_hash,
        "status": "passed",
        "report_format": "both",
        "total_steps": 1,
        "successful_steps": 1,
        "steps": [
            {
                "step_id": "open",
                "operation": "navigate",
                "phase": "main",
                "status": "success",
                "duration_ms": 1.25,
            }
        ],
    }


def test_scenario_model_defaults_and_strict_fields() -> None:
    options = ScenarioOptions()
    document = _document()
    document["options"] = {}

    parsed = ScenarioDocument.model_validate(document, strict=True)

    assert options.screenshot_on_failure is True
    assert options.report_format == "both"
    assert parsed.schema_version == 1
    assert parsed.variables == {"USER": "Ada"}
    assert parsed.steps[0].continue_on_error is False
    document["options"] = {"unexpected": True}
    with pytest.raises(ValidationError):
        ScenarioDocument.model_validate(document, strict=True)
    document["options"] = {}
    document["steps"][0]["unexpected"] = True
    with pytest.raises(ValidationError):
        ScenarioDocument.model_validate(document, strict=True)


def test_step_identifiers_are_unique_across_main_and_cleanup() -> None:
    document = _document()
    document["cleanup"] = [
        {"id": "open", "operation": "close", "arguments": {}},
    ]

    with pytest.raises(ValidationError, match="уникальны"):
        ScenarioDocument.model_validate(document, strict=True)


def test_secret_names_and_variables_cannot_overlap_or_repeat() -> None:
    document = _document()
    document["secrets"] = ["TOKEN", "TOKEN"]
    with pytest.raises(ValidationError, match="не должны повторяться"):
        ScenarioDocument.model_validate(document, strict=True)

    document["secrets"] = ["USER"]
    with pytest.raises(ValidationError, match="одновременно"):
        ScenarioDocument.model_validate(document, strict=True)


@pytest.mark.parametrize(
    "arguments",
    [
        {"value": {1, 2}},
        {"value": float("nan")},
        {"value": float("inf")},
        {"value": {1: "not-a-string-key"}},
        {"value": object()},
    ],
)
def test_operation_arguments_must_be_json_compatible(arguments: dict[str, Any]) -> None:
    document = _document()
    document["steps"][0]["arguments"] = arguments

    with pytest.raises(ValidationError):
        ScenarioDocument.model_validate(document, strict=True)


def test_report_models_reject_runtime_payloads_and_normalize_uuid() -> None:
    run_id = str(uuid4())
    data = _report(run_id, "a" * 64)
    parsed = ScenarioReport.model_validate(data, strict=True)
    data["steps"][0]["arguments"] = {"password": "not-allowed"}
    data["result"] = {"raw": "not-allowed"}

    assert parsed.run_id == run_id.replace("-", "")
    assert parsed.steps[0] == StepReport.model_validate(
        {
            "step_id": "open",
            "operation": "navigate",
            "duration_ms": 1.25,
        },
        strict=True,
    )
    with pytest.raises(ValidationError):
        ScenarioReport.model_validate(data, strict=True)


def test_snapshot_round_trip_hash_and_immutability(tmp_path: Path) -> None:
    store = ScenarioStore(_settings(tmp_path))
    run_id = str(uuid4())

    snapshot = store.save_snapshot(_document(), run_id)

    assert snapshot["run_id"] == run_id.replace("-", "")
    assert len(snapshot["scenario_hash"]) == 64
    assert store.load_snapshot(run_id) == snapshot
    assert snapshot["document"]["steps"][0]["arguments"] == {
        "url": "${BASE_URL}/${USER}",
    }
    path = tmp_path / "runs" / f"{snapshot['run_id']}.json"
    original = path.read_bytes()
    with pytest.raises(BrowserMcpError, match="перезапись"):
        store.save_snapshot(_document(), run_id)
    assert path.read_bytes() == original
    assert not list(path.parent.glob(".*.tmp"))


def test_snapshot_tampering_is_rejected(tmp_path: Path) -> None:
    store = ScenarioStore(_settings(tmp_path))
    run_id = str(uuid4())
    snapshot = store.save_snapshot(_document(), run_id)
    path = tmp_path / "runs" / f"{snapshot['run_id']}.json"
    tampered = json.loads(path.read_text(encoding="utf-8"))
    tampered["document"]["steps"][0]["arguments"]["url"] = "https://changed.test"

    path.write_text(json.dumps(tampered), encoding="utf-8")

    with pytest.raises(BrowserMcpError, match="Hash"):
        store.load_snapshot(run_id)


@pytest.mark.parametrize("run_id", ["../escape", "not-a-uuid", "", "g" * 32])
def test_storage_rejects_non_uuid_paths(tmp_path: Path, run_id: str) -> None:
    store = ScenarioStore(_settings(tmp_path))

    with pytest.raises(BrowserMcpError):
        store.save_snapshot(_document(), run_id)
    with pytest.raises(BrowserMcpError):
        store.load_snapshot(run_id)
    with pytest.raises(BrowserMcpError):
        store.get_report(run_id)
    assert not (tmp_path.parent / "escape.json").exists()


@pytest.mark.parametrize("report_format", ["json", "html", "both"])
def test_report_round_trip_and_retrieval(
    tmp_path: Path,
    report_format: str,
) -> None:
    store = ScenarioStore(_settings(tmp_path))
    run_id = str(uuid4())
    snapshot = store.save_snapshot(_document(), run_id)
    data = _report(run_id, snapshot["scenario_hash"])
    data["report_format"] = report_format

    saved = store.save_report(data)

    assert saved == store.get_report(run_id)
    assert (tmp_path / "reports" / f"{saved['run_id']}.json").is_file()
    html_path = tmp_path / "reports" / f"{saved['run_id']}.html"
    assert html_path.is_file() is (report_format in {"html", "both"})
    assert saved["html_report_path"] == (str(html_path.resolve()) if html_path.is_file() else None)
    assert json.loads(render_json(saved)) == saved
    with pytest.raises(BrowserMcpError, match="уже сохранён"):
        store.save_report(data)


def test_report_must_match_snapshot_and_cannot_contain_secret(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "scenario-secret-123"
    monkeypatch.setenv("SCENARIO_TEST_SECRET", secret)
    store = ScenarioStore(_settings(tmp_path))
    run_id = str(uuid4())
    document = _document()
    document["secrets"] = ["SCENARIO_TEST_SECRET"]
    snapshot = store.save_snapshot(document, run_id)
    data = _report(run_id, snapshot["scenario_hash"])
    data["scenario_id"] = "other-scenario"
    with pytest.raises(BrowserMcpError, match="не соответствует"):
        store.save_report(data)

    data["scenario_id"] = "scenario-1"
    data["steps"][0]["screenshot_path"] = f"C:/screenshots/{secret}.png"
    with pytest.raises(BrowserMcpError, match="секрета"):
        store.save_report(data)


def test_literal_secret_is_rejected_in_source_document(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "scenario-secret-456"
    monkeypatch.setenv("SCENARIO_TEST_SECRET", secret)
    store = ScenarioStore(_settings(tmp_path))
    document = _document()
    document["secrets"] = ["SCENARIO_TEST_SECRET"]
    document["steps"][0]["arguments"] = {"token": secret}

    with pytest.raises(BrowserMcpError, match="секрета"):
        store.save_snapshot(document, str(uuid4()))
    assert not list((tmp_path / "runs").glob("*.json"))


def test_html_escapes_dynamic_content_and_has_static_csp() -> None:
    malicious_id = '</title><script>alert("x")</script>'
    report = ScenarioReport.model_validate(
        {
            **_report(str(uuid4()), "a" * 64),
            "scenario_id": malicious_id,
            "error_type": '<img src=x onerror="alert(1)">',
            "steps": [
                {
                    "step_id": '<svg onload="alert(1)">',
                    "operation": '"><img src=x>',
                    "status": "error",
                    "error_type": "<script>alert(2)</script>",
                    "screenshot_path": "C:/screenshots/<unsafe>.png",
                }
            ],
        },
        strict=True,
    )

    html = render_html(report)

    assert "&lt;/title&gt;&lt;script&gt;" in html
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html
    assert "&lt;svg onload=&quot;alert(1)&quot;&gt;" in html
    assert "C:/screenshots/&lt;unsafe&gt;.png" in html
    assert "<script" not in html
    assert "<img" not in html
    assert "<svg" not in html
    assert 'src="' not in html
    assert "<link" not in html
    assert "@import" not in html
    assert "content=\"default-src 'none'; style-src 'unsafe-inline'" in html
    assert "Сводка" in html
    assert "Шаги" in html
    assert malicious_id not in html
