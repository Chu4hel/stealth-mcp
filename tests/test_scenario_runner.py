from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import ExecutionMetadata
from browser_stealth_mcp.core.errors import AssertionFailure, BrowserMcpError
from browser_stealth_mcp.scenarios.scenario_runner import ScenarioRunner


class FakeService:
    """Записывает вызовы и воспроизводит заранее заданные ошибки.

    Args:
        failures: Очереди ошибок для отдельных операций.
        healed_operations: Операции, результат которых содержит healed=True.
        screenshot_result: Результат операции screenshot.
        raw_result: Безопасный для fake результат остальных операций.
    """

    def __init__(
        self,
        *,
        failures: dict[str, list[Exception]] | None = None,
        healed_operations: set[str] | None = None,
        screenshot_result: Any = b"fake-image",
        raw_result: Any = None,
    ) -> None:
        """Создаёт fake-сервис с пустой историей вызовов.

        Args:
            failures: Очереди ошибок для отдельных операций.
            healed_operations: Операции с признаком исцеления локатора.
            screenshot_result: Результат операции screenshot.
            raw_result: Результат остальных операций.
        """
        self.failures = {name: list(errors) for name, errors in (failures or {}).items()}
        self.healed_operations = set(healed_operations or ())
        self.screenshot_result = screenshot_result
        self.raw_result = raw_result
        self.calls: list[tuple[str, dict[str, Any], ExecutionMetadata]] = []

    async def execute(
        self,
        operation: str,
        arguments: dict[str, Any],
        *,
        metadata: ExecutionMetadata,
    ) -> Any:
        """Выполняет fake-операцию и сохраняет копию её runtime-аргументов.

        Args:
            operation: Имя вызываемой операции.
            arguments: Аргументы вызова.
            metadata: Идентификаторы запуска и шага.

        Returns:
            Настроенный результат операции.

        Raises:
            Exception: Следующая ошибка из очереди для операции, если она задана.
        """
        self.calls.append((operation, copy.deepcopy(arguments), metadata))
        pending = self.failures.get(operation)
        if pending:
            raise pending.pop(0)
        if operation == "screenshot":
            return copy.deepcopy(self.screenshot_result)
        return {
            "raw": self.raw_result,
            "healed": operation in self.healed_operations,
        }


def _settings(tmp_path: Path, *, max_scenario_steps: int = 10) -> Settings:
    return Settings.model_validate(
        {
            "state_dir": tmp_path,
            "max_scenario_steps": max_scenario_steps,
            "_env_file": None,
        }
    )


def _step(
    step_id: str,
    operation: str = "navigate",
    arguments: dict[str, Any] | None = None,
    *,
    continue_on_error: bool = False,
) -> dict[str, Any]:
    return {
        "id": step_id,
        "operation": operation,
        "arguments": arguments or {},
        "continue_on_error": continue_on_error,
    }


def _document(
    steps: list[dict[str, Any]],
    *,
    cleanup: list[dict[str, Any]] | None = None,
    variables: dict[str, str] | None = None,
    secrets: list[str] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "id": "scenario-1",
        "base_url": "https://example.test",
        "variables": variables or {},
        "secrets": secrets or [],
        "options": options or {"screenshot_on_failure": False, "report_format": "both"},
        "steps": steps,
        "cleanup": cleanup or [],
    }


def _runner(
    tmp_path: Path,
    service: FakeService,
    *,
    max_scenario_steps: int = 10,
) -> ScenarioRunner:
    return ScenarioRunner(
        _settings(tmp_path, max_scenario_steps=max_scenario_steps),
        service,
        operation_names=(
            "navigate",
            "click",
            "status",
            "close",
            "assert_expectation",
            "locator_resolve",
        ),
    )


def _persisted_text(tmp_path: Path) -> str:
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in tmp_path.rglob("*")
        if path.suffix in {".json", ".html"}
    )


def test_validation_substitutes_nested_variables_and_base_url(tmp_path: Path) -> None:
    service = FakeService()
    runner = _runner(tmp_path, service)
    document = _document(
        [
            _step(
                "open",
                arguments={
                    "url": "${BASE_URL}/users/${NAME}",
                    "nested": ["${PROFILE}", {"label": "Hello, ${NAME}"}],
                    "number": 3,
                },
            )
        ],
        variables={"NAME": "Ada", "PROFILE": "${BASE_URL}/profile"},
    )

    validated = runner.validate(document, variables={"NAME": "Grace"})

    assert validated["steps"][0]["arguments"] == {
        "url": "https://example.test/users/Grace",
        "nested": ["https://example.test/profile", {"label": "Hello, Grace"}],
        "number": 3,
    }
    assert service.calls == []


async def test_environment_secret_is_resolved_but_never_persisted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "runner-secret-987"
    monkeypatch.setenv("RUNNER_TEST_SECRET", secret)
    service = FakeService(raw_result=f"raw-result-{secret}")
    runner = _runner(tmp_path, service)
    document = _document(
        [
            _step(
                "open",
                arguments={
                    "url": "${BASE_URL}",
                    "headers": {"Authorization": "Bearer ${RUNNER_TEST_SECRET}"},
                },
            )
        ],
        variables={"TOKEN_TEMPLATE": "${RUNNER_TEST_SECRET}"},
        secrets=["RUNNER_TEST_SECRET"],
    )

    validated = runner.validate(document)
    assert secret not in json.dumps(validated)
    assert validated["steps"][0]["arguments"]["headers"]["Authorization"] == (
        "Bearer ${RUNNER_TEST_SECRET}"
    )

    report = await runner.run(document)

    assert service.calls[0][1]["headers"]["Authorization"] == f"Bearer {secret}"
    persisted = _persisted_text(tmp_path)
    assert secret not in persisted
    assert "raw-result" not in persisted
    assert report["status"] == "passed"
    snapshot = runner.store.load_snapshot(report["run_id"])
    assert snapshot["document"]["variables"] == {"TOKEN_TEMPLATE": "${RUNNER_TEST_SECRET}"}
    assert snapshot["document"]["steps"][0]["arguments"]["headers"] == {
        "Authorization": "Bearer ${RUNNER_TEST_SECRET}",
    }


async def test_literal_secret_and_secret_error_message_are_not_persisted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "runner-secret-654"
    monkeypatch.setenv("RUNNER_TEST_SECRET", secret)
    document = _document(
        [_step("open", arguments={"token": secret})],
        secrets=["RUNNER_TEST_SECRET"],
    )
    service = FakeService()
    runner = _runner(tmp_path, service)

    with pytest.raises(BrowserMcpError, match="секрета"):
        await runner.run(document)
    assert service.calls == []
    assert not list((tmp_path / "runs").glob("*.json"))

    document["steps"][0]["arguments"] = {"token": "${RUNNER_TEST_SECRET}"}
    service.failures["navigate"] = [BrowserMcpError(f"private failure: {secret}")]
    report = await runner.run(document)

    assert report["steps"][0]["error_type"] == "BrowserMcpError"
    assert secret not in _persisted_text(tmp_path)
    assert "private failure" not in _persisted_text(tmp_path)


@pytest.mark.parametrize(
    ("variables", "message"),
    [
        ({"A": "${B}", "B": "${A}"}, "цикл"),
        ({"A": "${MISSING}"}, "не определена"),
    ],
)
def test_variable_cycles_and_unknown_names_are_rejected(
    tmp_path: Path,
    variables: dict[str, str],
    message: str,
) -> None:
    runner = _runner(tmp_path, FakeService())
    document = _document([_step("open")], variables=variables)

    with pytest.raises(BrowserMcpError, match=message):
        runner.validate(document)


def test_secret_overrides_missing_values_and_base_url_conflict_are_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("RUNNER_TEST_SECRET", "secret-value")
    runner = _runner(tmp_path, FakeService())
    document = _document([_step("open")], secrets=["RUNNER_TEST_SECRET"])

    with pytest.raises(BrowserMcpError, match="переопределить"):
        runner.validate(document, variables={"RUNNER_TEST_SECRET": "override"})
    monkeypatch.delenv("RUNNER_TEST_SECRET")
    with pytest.raises(BrowserMcpError, match="отсутствует"):
        runner.validate(document)
    document["secrets"] = ["BASE_URL"]
    monkeypatch.setenv("BASE_URL", "https://secret-base.test")
    with pytest.raises(BrowserMcpError, match="одновременно"):
        runner.validate(document)


def test_allowlist_and_total_step_limit_are_enforced(tmp_path: Path) -> None:
    runner = _runner(tmp_path, FakeService(), max_scenario_steps=2)
    document = _document([_step("open", "unsupported")])
    with pytest.raises(BrowserMcpError, match="allowlist"):
        runner.validate(document)

    document = _document(
        [_step("open"), _step("next", "click")],
        cleanup=[_step("close", "close")],
    )
    with pytest.raises(BrowserMcpError, match="максимум равен 2"):
        runner.validate(document)

    document["steps"] = [_step("open")]
    document["cleanup"] = [_step("close", "unsupported")]
    with pytest.raises(BrowserMcpError, match="allowlist"):
        runner.validate(document)


def test_assertion_specification_is_strictly_validated(tmp_path: Path) -> None:
    runner = _runner(tmp_path, FakeService())
    document = _document(
        [
            _step(
                "check",
                "assert_expectation",
                {"assertion": {"kind": "visible", "locator": {"selector": "#ok"}}},
            )
        ]
    )

    assert runner.validate(document)["steps"][0]["operation"] == "assert_expectation"
    document["steps"][0]["arguments"]["assertion"]["locator"]["selector"] = 7
    with pytest.raises(BrowserMcpError, match="спецификация проверки"):
        runner.validate(document)


def test_validation_errors_do_not_echo_input_values(tmp_path: Path) -> None:
    runner = _runner(tmp_path, FakeService())
    secret = "validation-input-secret"
    document = _document([_step("open")])
    document["unexpected"] = secret

    with pytest.raises(BrowserMcpError) as error:
        runner.validate(document)

    assert secret not in str(error.value)


async def test_failure_short_circuits_main_steps_and_runs_cleanup(tmp_path: Path) -> None:
    service = FakeService(failures={"navigate": [BrowserMcpError("private-message")]})
    runner = _runner(tmp_path, service)
    document = _document(
        [_step("status", "status"), _step("open"), _step("next", "click")],
        cleanup=[_step("close", "close")],
    )

    report = await runner.run(document)

    assert [call[0] for call in service.calls] == ["status", "navigate", "close"]
    assert report["status"] == "failed"
    assert report["total_steps"] == 3
    assert report["successful_steps"] == 2
    assert report["failed_steps"] == 1
    assert report["error_type"] == "BrowserMcpError"
    assert [step["status"] for step in report["steps"]] == ["success", "error", "success"]
    assert [step["phase"] for step in report["steps"]] == ["main", "main", "cleanup"]
    assert "private-message" not in _persisted_text(tmp_path)
    assert all(call[2].run_id == report["run_id"] for call in service.calls)
    assert all(call[2].scenario_id == "scenario-1" for call in service.calls)
    assert all(call[2].trace_id == report["trace_id"] for call in service.calls)


async def test_continue_on_error_executes_following_steps(tmp_path: Path) -> None:
    service = FakeService(failures={"navigate": [BrowserMcpError("failed")]})
    runner = _runner(tmp_path, service)
    document = _document(
        [_step("open", continue_on_error=True), _step("next", "click")],
    )

    report = await runner.run(document)

    assert [call[0] for call in service.calls] == ["navigate", "click"]
    assert report["status"] == "failed"
    assert report["successful_steps"] == 1
    assert report["failed_steps"] == 1


async def test_failure_screenshot_is_saved_and_linked_to_failed_step(tmp_path: Path) -> None:
    service = FakeService(
        failures={"navigate": [BrowserMcpError("failed")]},
        screenshot_result={"data": b"png-bytes", "image_format": "png"},
    )
    runner = _runner(tmp_path, service)
    document = _document([_step("open")], options={"report_format": "json"})

    report = await runner.run(document, report_format="json")

    assert [call[0] for call in service.calls] == ["navigate", "screenshot"]
    screenshot_call = service.calls[1]
    assert screenshot_call[1] == {"full_page": True, "image_format": "png"}
    assert screenshot_call[2].step_id == "open"
    screenshot_path = Path(report["steps"][0]["screenshot_path"])
    assert screenshot_path.read_bytes() == b"png-bytes"
    assert screenshot_path.name.startswith(f"{report['run_id']}-")
    assert report["html_report_path"] is None


async def test_screenshot_failure_does_not_replace_original_error(tmp_path: Path) -> None:
    service = FakeService(
        failures={
            "navigate": [BrowserMcpError("original")],
            "screenshot": [RuntimeError("screenshot failed")],
        },
    )
    runner = _runner(tmp_path, service)
    document = _document([_step("open")], options={"screenshot_on_failure": True})

    report = await runner.run(document)

    assert report["error_type"] == "BrowserMcpError"
    assert report["steps"][0]["screenshot_path"] is None
    assert report["failed_steps"] == 1


async def test_assertion_kind_and_healed_flag_are_reported_without_payloads(
    tmp_path: Path,
) -> None:
    service = FakeService(
        failures={"assert_expectation": [AssertionFailure("visible", "private-expected")]},
        healed_operations={"locator_resolve"},
    )
    runner = _runner(tmp_path, service)
    document = _document(
        [
            _step("resolve", "locator_resolve", {"selector": "#submit"}),
            _step(
                "check",
                "assert_expectation",
                {
                    "assertion": {
                        "kind": "visible",
                        "locator": {"selector": "#submit"},
                        "expected": "private-expected",
                    }
                },
            ),
        ]
    )

    report = await runner.run(document)

    assert report["steps"][0]["healed"] is True
    assert report["steps"][1]["assertion_kind"] == "visible"
    assert report["steps"][1]["assertion_kinds"] == ["visible"]
    assert report["steps"][1]["error_type"] == "AssertionFailure"
    serialized = json.dumps(report)
    for forbidden in ("arguments", "result", "expected", "actual", "private-expected"):
        assert forbidden not in serialized


async def test_replay_uses_snapshot_with_new_run_and_variable_overrides(tmp_path: Path) -> None:
    service = FakeService()
    runner = _runner(tmp_path, service)
    document = _document(
        [_step("open", arguments={"url": "${BASE_URL}/${NAME}"})],
        variables={"NAME": "Ada"},
        cleanup=[_step("close", "close")],
    )
    original = await runner.run(document, report_format="json")

    service.calls.clear()
    replayed = await runner.replay(original["run_id"], variables={"NAME": "Grace"})

    assert replayed["run_id"] != original["run_id"]
    assert replayed["replay_of_run_id"] == original["run_id"]
    assert replayed["scenario_hash"] == original["scenario_hash"]
    assert replayed["report_format"] == "both"
    assert replayed["html_report_path"] is not None
    assert [call[0] for call in service.calls] == ["navigate", "close"]
    assert service.calls[0][1]["url"] == "https://example.test/Grace"
    assert all(call[2].run_id == replayed["run_id"] for call in service.calls)
    assert runner.get(original["run_id"]) == original


async def test_dry_run_replay_skips_main_and_cleanup_once_without_service_calls(
    tmp_path: Path,
) -> None:
    service = FakeService()
    runner = _runner(tmp_path, service)
    document = _document(
        [_step("open"), _step("next", "click")],
        cleanup=[_step("close", "close")],
    )
    original = await runner.run(document)

    service.calls.clear()
    dry_run = await runner.replay(original["run_id"], dry_run=True)

    assert service.calls == []
    assert dry_run["dry_run"] is True
    assert dry_run["status"] == "passed"
    assert dry_run["total_steps"] == 3
    assert dry_run["skipped_steps"] == 3
    assert [step["step_id"] for step in dry_run["steps"]] == ["open", "next", "close"]
    assert all(step["status"] == "skipped" for step in dry_run["steps"])


async def test_replay_rejects_tampered_snapshot(tmp_path: Path) -> None:
    service = FakeService()
    runner = _runner(tmp_path, service)
    original = await runner.run(_document([_step("open")]))
    snapshot_path = tmp_path / "runs" / f"{original['run_id']}.json"
    tampered = json.loads(snapshot_path.read_text(encoding="utf-8"))
    tampered["document"]["steps"][0]["operation"] = "click"
    snapshot_path.write_text(json.dumps(tampered), encoding="utf-8")

    with pytest.raises(BrowserMcpError, match="Hash"):
        await runner.replay(original["run_id"])


@pytest.mark.parametrize("report_format", ["xml", None, []])
async def test_invalid_report_format_is_rejected_before_execution(
    tmp_path: Path,
    report_format: Any,
) -> None:
    service = FakeService()
    runner = _runner(tmp_path, service)

    with pytest.raises(BrowserMcpError, match="report_format"):
        await runner.run(_document([_step("open")]), report_format=report_format)
    assert service.calls == []
    assert not list((tmp_path / "runs").glob("*.json"))


def test_report_retrieval_requires_valid_existing_uuid(tmp_path: Path) -> None:
    runner = _runner(tmp_path, FakeService())

    with pytest.raises(BrowserMcpError):
        runner.get("../escape")
    with pytest.raises(BrowserMcpError, match="не найден"):
        runner.get(str(UUID("00000000-0000-0000-0000-000000000001")))
