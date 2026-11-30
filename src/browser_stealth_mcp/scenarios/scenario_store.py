"""Неизменяемое хранение снимков сценариев и отчётов о запусках."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal
from uuid import UUID

from chutils.fs import atomic_write, ensure_dir
from chutils.time import utc_now
from pydantic import BaseModel, ConfigDict, Field

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

from .reports import render_html, render_json
from .scenario_models import ScenarioDocument, ScenarioReport, ensure_no_secret_values


class _Snapshot(BaseModel):
    """Внутренняя неизменяемая запись запуска."""

    model_config = ConfigDict(extra="forbid", strict=True)

    schema_version: Literal[1] = 1
    run_id: str
    scenario_id: str
    created_at: str
    scenario_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    document: ScenarioDocument


class ScenarioStore:
    """Хранит снимки под state_dir/runs и отчёты в effective_report_dir.

    Args:
        settings: Настройки каталогов состояния и ограничений сценариев.
    """

    def __init__(self, settings: Settings) -> None:
        """Создаёт хранилище в каталогах из настроек.

        Args:
            settings: Настройки state_dir и effective_report_dir.
        """
        self.settings = settings

    def save_snapshot(
        self,
        document: ScenarioDocument | dict[str, Any],
        run_id: str,
    ) -> dict[str, Any]:
        """Атомарно сохраняет новый снимок и запрещает перезапись запуска.

        Args:
            document: Проверенный документ с шаблонами переменных и секретов.
            run_id: UUID запуска; в пути используется только его hex-форма.

        Returns:
            Сохранённые метаданные, hash и исходный документ сценария.

        Raises:
            BrowserMcpError: Если UUID неверен, запуск уже существует или данные содержат секрет.
        """
        normalized_run_id = _normalize_run_id(run_id)
        scenario = _coerce_document(document)
        document_data = scenario.model_dump(mode="json")
        ensure_no_secret_values(document_data, scenario.secrets)
        scenario_hash = _document_hash(document_data)
        snapshot = _Snapshot(
            schema_version=1,
            run_id=normalized_run_id,
            scenario_id=scenario.id,
            created_at=utc_now().isoformat(),
            scenario_hash=scenario_hash,
            document=scenario,
        )
        path = self._snapshot_path(normalized_run_id)
        _publish_new(path, _render_snapshot(snapshot))
        return snapshot.model_dump(mode="json")

    def load_snapshot(self, run_id: str) -> dict[str, Any]:
        """Загружает снимок по UUID и проверяет его хеш и схему.

        Args:
            run_id: UUID сохранённого запуска.

        Returns:
            Метаданные запуска, hash и исходный документ сценария.

        Raises:
            BrowserMcpError: Если запуск отсутствует, повреждён или hash не совпадает.
        """
        normalized_run_id = _normalize_run_id(run_id)
        path = self._snapshot_path(normalized_run_id)
        try:
            raw = path.read_text(encoding="utf-8")
            snapshot = _Snapshot.model_validate(json.loads(raw), strict=True)
        except (OSError, ValueError, TypeError) as exc:
            raise BrowserMcpError("Снимок сценария не найден или повреждён.") from exc
        if snapshot.run_id != normalized_run_id:
            raise BrowserMcpError("Метаданные снимка не соответствуют запуску.")
        document_data = snapshot.document.model_dump(mode="json")
        if _document_hash(document_data) != snapshot.scenario_hash:
            raise BrowserMcpError("Hash документа сценария не совпадает со снимком.")
        ensure_no_secret_values(document_data, snapshot.document.secrets)
        return snapshot.model_dump(mode="json")

    def save_report(self, report: ScenarioReport | dict[str, Any]) -> dict[str, Any]:
        """Сохраняет канонический JSON и запрошенный HTML без перезаписи запуска.

        Args:
            report: Безопасный отчёт с корректным UUID запуска.

        Returns:
            Отчёт с добавленными путями к сохранённым файлам.

        Raises:
            BrowserMcpError: Если отчёт неверен, уже сохранён или содержит секрет.
        """
        safe_report = _coerce_report(report)
        run_id = safe_report.run_id
        secret_names: list[str] = []
        snapshot_path = self._snapshot_path(run_id)
        if snapshot_path.is_file():
            snapshot = self.load_snapshot(run_id)
            if (
                safe_report.scenario_id != snapshot["scenario_id"]
                or safe_report.scenario_hash != snapshot["scenario_hash"]
            ):
                raise BrowserMcpError("Отчёт не соответствует снимку сценария.")
            secret_names = list(snapshot["document"]["secrets"])
        json_path = self._report_path(run_id, "json")
        html_path = self._report_path(run_id, "html")
        safe_report = safe_report.model_copy(
            update={
                "snapshot_path": str(snapshot_path.resolve()),
                "report_path": str(json_path.resolve()),
                "html_report_path": (
                    str(html_path.resolve())
                    if safe_report.report_format in {"html", "both"}
                    else None
                ),
            }
        )
        report_data = safe_report.model_dump(mode="json")
        ensure_no_secret_values(report_data, secret_names)
        if json_path.exists() or (safe_report.html_report_path is not None and html_path.exists()):
            raise BrowserMcpError("Отчёт для этого запуска уже сохранён.")
        _publish_new(json_path, render_json(safe_report))
        if safe_report.html_report_path is not None:
            _publish_new(html_path, render_html(safe_report))
        return safe_report.model_dump(mode="json")

    def get_report(self, run_id: str) -> dict[str, Any]:
        """Возвращает сохранённый JSON-отчёт по UUID запуска.

        Args:
            run_id: UUID запуска, для которого сохранён отчёт.

        Returns:
            Проверенный отчёт без исходных аргументов и результатов операций.

        Raises:
            BrowserMcpError: Если UUID неверен либо отчёт отсутствует или повреждён.
        """
        normalized_run_id = _normalize_run_id(run_id)
        path = self._report_path(normalized_run_id, "json")
        try:
            report = ScenarioReport.model_validate(
                json.loads(path.read_text(encoding="utf-8")),
                strict=True,
            )
        except (OSError, ValueError, TypeError) as exc:
            raise BrowserMcpError("Отчёт сценария не найден или повреждён.") from exc
        if report.run_id != normalized_run_id:
            raise BrowserMcpError("Метаданные отчёта не соответствуют запуску.")
        snapshot_path = self._snapshot_path(normalized_run_id)
        if snapshot_path.is_file():
            snapshot = self.load_snapshot(normalized_run_id)
            if (
                report.scenario_id != snapshot["scenario_id"]
                or report.scenario_hash != snapshot["scenario_hash"]
            ):
                raise BrowserMcpError("Отчёт не соответствует снимку сценария.")
            ensure_no_secret_values(
                report.model_dump(mode="json"),
                list(snapshot["document"]["secrets"]),
            )
        return report.model_dump(mode="json")

    def _snapshot_path(self, run_id: str) -> Path:
        return self.settings.state_dir / "runs" / f"{run_id}.json"

    def _report_path(self, run_id: str, extension: str) -> Path:
        return self.settings.effective_report_dir / f"{run_id}.{extension}"


def _render_snapshot(snapshot: _Snapshot) -> str:
    """Сериализует внутренний снимок в канонический JSON.

    Args:
        snapshot: Проверенная запись снимка.

    Returns:
        JSON-строка с поддержкой Unicode и без NaN.
    """
    return json.dumps(
        snapshot.model_dump(mode="json"),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _coerce_document(document: ScenarioDocument | dict[str, Any]) -> ScenarioDocument:
    if isinstance(document, ScenarioDocument):
        return document
    try:
        return ScenarioDocument.model_validate(document, strict=True)
    except ValueError as exc:
        raise BrowserMcpError("Некорректный документ сценария.") from exc


def _coerce_report(report: ScenarioReport | dict[str, Any]) -> ScenarioReport:
    if isinstance(report, ScenarioReport):
        return report
    try:
        return ScenarioReport.model_validate(report, strict=True)
    except ValueError as exc:
        raise BrowserMcpError("Некорректный отчёт сценария.") from exc


def _normalize_run_id(run_id: str) -> str:
    if not isinstance(run_id, str):
        raise BrowserMcpError("run_id должен быть UUID в строковой форме.")
    try:
        return UUID(run_id).hex
    except ValueError as exc:
        raise BrowserMcpError("run_id должен быть корректным UUID.") from exc


def _document_hash(document_data: dict[str, Any]) -> str:
    canonical = json.dumps(
        document_data,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _publish_new(path: Path, content: str) -> None:
    directory = ensure_dir(path.parent)
    if path.exists():
        raise BrowserMcpError("Запуск уже сохранён; перезапись запрещена.")
    temporary = directory / f".{path.name}.{os.urandom(8).hex()}.tmp"
    try:
        atomic_write(temporary, content)
        try:
            os.link(temporary, path)
        except FileExistsError as exc:
            raise BrowserMcpError("Запуск уже сохранён; перезапись запрещена.") from exc
    finally:
        temporary.unlink(missing_ok=True)


__all__ = ["ScenarioStore"]
