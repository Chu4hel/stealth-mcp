"""Последовательное выполнение сценариев, проверок, cleanup и replay."""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from chutils.fs import atomic_write, ensure_dir
from chutils.secret_manager import EnvProvider
from chutils.time import utc_now
from pydantic import ValidationError

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import AssertionSpec, ExecutionMetadata, OperationObserver
from browser_stealth_mcp.core.errors import BrowserMcpError

from .scenario_models import (
    ReportFormat,
    ScenarioDocument,
    ScenarioReport,
    ScenarioStep,
    StepReport,
    ensure_no_secret_values,
)
from .scenario_store import ScenarioStore

_PLACEHOLDER = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_VARIABLE_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class _ScenarioService(Protocol):
    """Минимальный контракт сервиса, необходимый runner."""

    async def execute(
        self,
        operation: str,
        arguments: dict[str, Any],
        *,
        metadata: ExecutionMetadata,
    ) -> Any:
        """Выполняет операцию с метаданными сценария.

        Args:
            operation: Имя разрешённой операции.
            arguments: Разрешённые аргументы операции.
            metadata: Идентификаторы трассы, запуска и шага.

        Returns:
            Результат операции, который runner не сохраняет.
        """
        ...


@dataclass(frozen=True, slots=True)
class _RunContext:
    """Идентификаторы и параметры одного запуска."""

    trace_id: str
    run_id: str
    scenario_id: str
    replay_of_run_id: str | None
    screenshot_on_failure: bool

    def metadata(self, step_id: str) -> ExecutionMetadata:
        """Создаёт метаданные операции для указанного шага.

        Args:
            step_id: Идентификатор шага сценария.

        Returns:
            Неизменяемые идентификаторы для BrowserService.execute.
        """
        return ExecutionMetadata(
            trace_id=self.trace_id,
            scenario_id=self.scenario_id,
            run_id=self.run_id,
            step_id=step_id,
        )


class ScenarioRunner:
    """Выполняет документы сценариев и создаёт безопасные отчёты.

    Args:
        settings: Настройки каталогов и максимального количества шагов.
        service: Сервис с методом execute и поддержкой ExecutionMetadata.
        observer: Необязательный наблюдатель; сервис самостоятельно наблюдает за операциями.
        operation_names: Allowlist имён операций для основных и cleanup шагов.
    """

    def __init__(
        self,
        settings: Settings,
        service: _ScenarioService,
        *,
        observer: OperationObserver | None = None,
        operation_names: tuple[str, ...] = (),
    ) -> None:
        """Инициализирует runner и неизменяемое хранилище запусков.

        Args:
            settings: Настройки лимитов и каталогов состояния.
            service: Сервис выполнения браузерных операций.
            observer: Совместимый наблюдатель; runner полагается на наблюдателя сервиса.
            operation_names: Разрешённые имена операций.
        """
        self.settings = settings
        self.service = service
        self.observer = observer
        self.operation_names = frozenset(operation_names)
        self.store = ScenarioStore(settings)

    def validate(
        self,
        document: dict[str, Any],
        *,
        variables: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Проверяет схему, allowlist, лимиты и разрешает все плейсхолдеры.

        Args:
            document: JSON-документ сценария.
            variables: Необязательные переопределения обычных переменных.

        Returns:
            Нормализованный документ с разрешёнными обычными переменными;
            секретные значения остаются в виде плейсхолдеров.

        Raises:
            BrowserMcpError: Если документ, операция, переменная или секрет неверны.
        """
        scenario, resolved = self._prepare(document, variables)
        return cast(
            dict[str, Any],
            _redact_secret_values(resolved.model_dump(mode="json"), scenario.secrets),
        )

    async def run(
        self,
        document: dict[str, Any],
        *,
        variables: dict[str, str] | None = None,
        report_format: ReportFormat = "both",
    ) -> dict[str, Any]:
        """Сохраняет снимок, выполняет сценарий и cleanup, затем сохраняет отчёт.

        Args:
            document: JSON-документ сценария.
            variables: Необязательные переопределения обычных переменных.
            report_format: Форматы отчёта: json, html или both.

        Returns:
            Безопасный отчёт с путями к снимку и сохранённым форматам.

        Raises:
            BrowserMcpError: Если валидация или сохранение состояния завершились ошибкой.
        """
        normalized_format = _validate_report_format(report_format)
        scenario, resolved = self._prepare(document, variables)
        return await self._run_prepared(
            scenario,
            resolved,
            report_format=normalized_format,
            replay_of_run_id=None,
            screenshot_on_failure=scenario.options.screenshot_on_failure,
            dry_run=False,
        )

    def get(self, run_id: str) -> dict[str, Any]:
        """Получает отчёт сохранённого запуска по UUID.

        Args:
            run_id: UUID запуска.

        Returns:
            Проверенный безопасный отчёт.

        Raises:
            BrowserMcpError: Если UUID неверен либо отчёт отсутствует или повреждён.
        """
        return self.store.get_report(run_id)

    async def replay(
        self,
        run_id: str,
        *,
        variables: dict[str, str] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Повторяет только документ из проверенного снимка, создавая новый запуск.

        Args:
            run_id: UUID исходного запуска.
            variables: Необязательные переопределения переменных исходного документа.
            dry_run: Проверить и сохранить отчёт без вызовов браузерного сервиса.

        Returns:
            Отчёт нового запуска со ссылкой на исходный run_id.

        Raises:
            BrowserMcpError: Если снимок отсутствует, повреждён или не проходит валидацию.
        """
        snapshot = self.store.load_snapshot(run_id)
        scenario, resolved = self._prepare(snapshot["document"], variables)
        return await self._run_prepared(
            scenario,
            resolved,
            report_format=scenario.options.report_format,
            replay_of_run_id=snapshot["run_id"],
            screenshot_on_failure=scenario.options.screenshot_on_failure,
            dry_run=dry_run,
        )

    def _prepare(
        self,
        document: dict[str, Any],
        variables: dict[str, str] | None,
    ) -> tuple[ScenarioDocument, ScenarioDocument]:
        """Валидирует исходный документ и создаёт его разрешённую runtime-копию."""
        try:
            scenario = ScenarioDocument.model_validate(document, strict=True)
        except ValidationError as exc:
            raise BrowserMcpError(_validation_message(exc)) from exc
        self._validate_boundaries(scenario)
        ensure_no_secret_values(scenario.model_dump(mode="json"), scenario.secrets)
        values = _resolve_values(scenario, _validate_variable_overrides(variables))
        data = scenario.model_dump(mode="json")
        if scenario.base_url is not None:
            data["base_url"] = values["BASE_URL"]
        for step_data in [*data["steps"], *data["cleanup"]]:
            step_data["arguments"] = _substitute_value(step_data["arguments"], values)
        try:
            resolved = ScenarioDocument.model_validate(data, strict=True)
        except ValidationError as exc:
            raise BrowserMcpError(_validation_message(exc)) from exc
        self._validate_boundaries(resolved)
        return scenario, resolved

    def _validate_boundaries(self, scenario: ScenarioDocument) -> None:
        """Проверяет лимит шагов и allowlist до любых вызовов сервиса."""
        total_steps = len(scenario.steps) + len(scenario.cleanup)
        if total_steps > self.settings.max_scenario_steps:
            raise BrowserMcpError(
                f"Сценарий содержит {total_steps} шагов; "
                f"максимум равен {self.settings.max_scenario_steps}."
            )
        for step in [*scenario.steps, *scenario.cleanup]:
            if step.operation not in self.operation_names:
                raise BrowserMcpError(
                    f"Операция {step.operation!r} шага {step.id!r} отсутствует в allowlist."
                )
            if step.operation == "assert_expectation":
                _assertion_from_arguments(step.arguments)

    async def _run_prepared(
        self,
        scenario: ScenarioDocument,
        resolved: ScenarioDocument,
        *,
        report_format: ReportFormat,
        replay_of_run_id: str | None,
        screenshot_on_failure: bool,
        dry_run: bool,
    ) -> dict[str, Any]:
        """Запускает подготовленную пару исходного и разрешённого документов."""
        context = _RunContext(
            trace_id=uuid.uuid4().hex,
            run_id=uuid.uuid4().hex,
            scenario_id=scenario.id,
            replay_of_run_id=replay_of_run_id,
            screenshot_on_failure=screenshot_on_failure,
        )
        snapshot = self.store.save_snapshot(scenario, context.run_id)
        started_at = _utc_timestamp()
        started = time.perf_counter()
        steps: list[StepReport] = []
        try:
            if dry_run:
                steps.extend(_skipped_step(step, "main") for step in resolved.steps)
            else:
                for index, step in enumerate(resolved.steps, start=1):
                    step_report = await self._execute_step(context, step, index, "main")
                    steps.append(step_report)
                    if step_report.status == "error" and not step.continue_on_error:
                        break
        finally:
            offset = len(resolved.steps) + 1
            for index, step in enumerate(resolved.cleanup, start=offset):
                step_report = await self._execute_step(context, step, index, "cleanup", dry_run)
                steps.append(step_report)
                if step_report.status == "error" and not step.continue_on_error:
                    break
        finished_at = _utc_timestamp()
        failed_steps = sum(step.status == "error" for step in steps)
        first_error = next((step.error_type for step in steps if step.status == "error"), None)
        report = ScenarioReport(
            run_id=context.run_id,
            scenario_id=scenario.id,
            trace_id=context.trace_id,
            scenario_hash=snapshot["scenario_hash"],
            replay_of_run_id=context.replay_of_run_id,
            status="failed" if failed_steps else "passed",
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=(time.perf_counter() - started) * 1000,
            total_steps=len(steps),
            successful_steps=sum(step.status == "success" for step in steps),
            failed_steps=failed_steps,
            skipped_steps=sum(step.status == "skipped" for step in steps),
            error_type=first_error,
            report_format=report_format,
            dry_run=dry_run,
            steps=steps,
        )
        return self.store.save_report(report)

    async def _execute_step(
        self,
        context: _RunContext,
        step: ScenarioStep,
        index: int,
        phase: Literal["main", "cleanup"],
        dry_run: bool = False,
    ) -> StepReport:
        """Выполняет один шаг и необязательный скриншот ошибки."""
        if dry_run:
            return _skipped_step(step, phase)
        assertion = (
            _assertion_from_arguments(step.arguments)
            if step.operation == "assert_expectation"
            else None
        )
        started_at = _utc_timestamp()
        started = time.perf_counter()
        error_type: str | None = None
        healed = False
        screenshot_path: str | None = None
        metadata = context.metadata(step.id)
        try:
            result = await self.service.execute(step.operation, step.arguments, metadata=metadata)
            healed = _was_healed(result)
        except Exception as exc:
            error_type = type(exc).__name__
            if context.screenshot_on_failure:
                screenshot_path = await _capture_screenshot(
                    self.service,
                    self.settings,
                    metadata,
                    context.run_id,
                    index,
                )
        return StepReport(
            step_id=step.id,
            operation=step.operation,
            phase=phase,
            status="error" if error_type else "success",
            started_at=started_at,
            finished_at=_utc_timestamp(),
            duration_ms=(time.perf_counter() - started) * 1000,
            error_type=error_type,
            assertion_kind=assertion.kind if assertion else None,
            assertion_kinds=[assertion.kind] if assertion else [],
            healed=healed,
            screenshot_path=screenshot_path,
        )


def _skipped_step(step: ScenarioStep, phase: Literal["main", "cleanup"]) -> StepReport:
    """Создаёт безопасную запись пропущенного шага."""
    assertion = (
        _assertion_from_arguments(step.arguments)
        if step.operation == "assert_expectation"
        else None
    )
    return StepReport(
        step_id=step.id,
        operation=step.operation,
        phase=phase,
        status="skipped",
        assertion_kind=assertion.kind if assertion else None,
        assertion_kinds=[assertion.kind] if assertion else [],
    )


def _validate_variable_overrides(variables: dict[str, str] | None) -> dict[str, str]:
    """Проверяет типы и имена runtime-переопределений."""
    if variables is None:
        return {}
    if not isinstance(variables, dict):
        raise BrowserMcpError("variables должен быть словарём строк.")
    for name, value in variables.items():
        if not isinstance(name, str) or _VARIABLE_NAME.fullmatch(name) is None:
            raise BrowserMcpError("Имена переменных должны соответствовать шаблону окружения.")
        if not isinstance(value, str):
            raise BrowserMcpError("Значения переменных должны быть строками.")
    return dict(variables)


def _resolve_values(scenario: ScenarioDocument, overrides: dict[str, str]) -> dict[str, str]:
    """Разрешает переменные, секреты и BASE_URL с проверкой циклов."""
    values = {**scenario.variables, **overrides}
    overlap = sorted(set(values) & set(scenario.secrets))
    if overlap:
        raise BrowserMcpError("Секрет нельзя переопределить обычной переменной.")
    provider = EnvProvider()
    for name in scenario.secrets:
        secret = provider.get(name, "browser-stealth-mcp")
        if secret in (None, ""):
            raise BrowserMcpError(f"Секрет {name!r} отсутствует в окружении.")
        values[name] = secret
    if scenario.base_url is not None:
        if "BASE_URL" in scenario.secrets:
            raise BrowserMcpError("BASE_URL нельзя одновременно задавать как секрет и URL.")
        values["BASE_URL"] = scenario.base_url
    resolved: dict[str, str] = {}

    def _resolve(name: str, trail: tuple[str, ...]) -> str:
        """Разрешает одну переменную рекурсивно."""
        if name in resolved:
            return resolved[name]
        if name in trail:
            raise BrowserMcpError("Обнаружен цикл переменных сценария.")
        if name not in values:
            raise BrowserMcpError(f"Переменная {name!r} не определена.")
        if name in scenario.secrets:
            resolved[name] = values[name]
        else:
            resolved[name] = _substitute(
                values[name],
                lambda dependency: _resolve(dependency, (*trail, name)),
            )
        return resolved[name]

    for name in values:
        _resolve(name, ())
    return resolved


def _substitute(value: str, replacement: Callable[[str], str]) -> str:
    """Заменяет корректные плейсхолдеры в строке."""
    return _PLACEHOLDER.sub(lambda match: replacement(match.group(1)), value)


def _substitute_value(value: Any, values: dict[str, str]) -> Any:
    """Рекурсивно разрешает плейсхолдеры в значениях JSON-аргументов."""
    if isinstance(value, str):
        return _substitute(value, values.__getitem__)
    if isinstance(value, list):
        return [_substitute_value(item, values) for item in value]
    if isinstance(value, dict):
        return {key: _substitute_value(item, values) for key, item in value.items()}
    return value


def _redact_secret_values(value: Any, secret_names: list[str]) -> Any:
    """Возвращает публичную копию документа с плейсхолдерами вместо секретов."""
    provider = EnvProvider()
    replacements: dict[str, str] = {}
    for name in secret_names:
        secret = provider.get(name, "browser-stealth-mcp")
        if secret not in (None, ""):
            replacements.setdefault(secret, name)
    if not replacements:
        return value
    pattern = re.compile(
        "|".join(re.escape(secret) for secret in sorted(replacements, key=len, reverse=True))
    )

    def _redact(item: Any) -> Any:
        """Рекурсивно заменяет секретные подстроки в значениях документа."""
        if isinstance(item, str):
            return pattern.sub(lambda match: f"${{{replacements[match.group(0)]}}}", item)
        if isinstance(item, list):
            return [_redact(child) for child in item]
        if isinstance(item, dict):
            return {key: _redact(child) for key, child in item.items()}
        return item

    return _redact(value)


def _assertion_from_arguments(arguments: dict[str, Any]) -> AssertionSpec:
    """Извлекает и строго проверяет AssertionSpec операции assert_expectation."""
    try:
        return AssertionSpec.model_validate(arguments.get("assertion"), strict=True)
    except ValidationError as exc:
        raise BrowserMcpError("Некорректная спецификация проверки assertion.") from exc


def _was_healed(result: Any) -> bool:
    """Извлекает только строгий булев признак исцеления из результата."""
    if isinstance(result, dict):
        if result.get("healed") is True:
            return True
        locator = result.get("locator")
        return isinstance(locator, dict) and locator.get("healed") is True
    return getattr(result, "healed", False) is True


async def _capture_screenshot(
    service: _ScenarioService,
    settings: Settings,
    metadata: ExecutionMetadata,
    run_id: str,
    index: int,
) -> str | None:
    """Запрашивает скриншот ошибки и безопасно сохраняет путь без данных изображения."""
    try:
        result = await service.execute(
            "screenshot",
            {"full_page": True, "image_format": "png"},
            metadata=metadata,
        )
        path = _screenshot_path(result)
        if path is not None:
            return str(path)
        data, image_format = _screenshot_bytes(result)
        directory = ensure_dir(settings.effective_screenshot_dir)
        extension = "png" if image_format == "png" else "jpeg"
        path = directory / f"{run_id}-{index:04d}.{extension}"
        atomic_write(path, data, mode="wb")
        return str(path)
    except Exception:
        return None


def _screenshot_path(result: Any) -> Path | None:
    """Извлекает путь из безопасных форм результата скриншота."""
    if isinstance(result, (str, Path)):
        return Path(result)
    if isinstance(result, dict) and isinstance(result.get("path"), (str, Path)):
        return Path(result["path"])
    path = getattr(result, "path", None)
    return Path(path) if isinstance(path, (str, Path)) else None


def _screenshot_bytes(result: Any) -> tuple[bytes, Literal["png", "jpeg"]]:
    """Извлекает байты и формат скриншота, если сервис не вернул путь."""
    if isinstance(result, bytes):
        return result, "png"
    if isinstance(result, dict):
        data = result.get("data")
        image_format = result.get("image_format", "png")
    else:
        data = getattr(result, "data", None)
        image_format = getattr(result, "image_format", "png")
    if not isinstance(data, bytes):
        raise BrowserMcpError("Сервис не вернул данные скриншота.")
    if image_format == "jpeg":
        return data, "jpeg"
    if image_format == "png":
        return data, "png"
    raise BrowserMcpError("Неподдерживаемый формат скриншота.")


def _validation_message(error: ValidationError) -> str:
    """Создаёт сообщение валидации без входных значений и контекста ошибок."""
    details = [
        f"{'.'.join(str(part) for part in item['loc']) or 'document'}: {item['msg']}"
        for item in error.errors(include_url=False, include_context=False, include_input=False)
    ]
    return "Некорректный сценарий: " + "; ".join(details)


def _validate_report_format(report_format: str) -> ReportFormat:
    """Проверяет формат отчёта, выбранный вызывающей стороной."""
    if not isinstance(report_format, str) or report_format not in {"json", "html", "both"}:
        raise BrowserMcpError("report_format должен быть json, html или both.")
    return cast(ReportFormat, report_format)


def _utc_timestamp() -> float:
    """Возвращает текущее время UTC в секундах."""
    return float(utc_now().timestamp())


__all__ = ["ScenarioRunner"]
