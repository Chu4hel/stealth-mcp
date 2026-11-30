"""Изолированное параллельное выполнение сценариев браузера."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from copy import deepcopy
from typing import Any, cast

from chutils.time import utc_now

from browser_stealth_mcp.browser.base import BrowserAdapterBase
from browser_stealth_mcp.browser.factory import create_adapter
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import OperationObserver
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.scenarios.scenario_models import ReportFormat
from browser_stealth_mcp.scenarios.scenario_runner import ScenarioRunner
from browser_stealth_mcp.services.service import BrowserService

from .parallel_store import ParallelStore

_SUCCESS_STATUSES = {"completed", "success", "passed"}


def _slot_status(slot: dict[str, Any]) -> str:
    status = slot.get("status")
    return status if isinstance(status, str) else ""


def _validate_report_format(report_format: str) -> ReportFormat:
    if report_format not in {"json", "html", "both"}:
        raise BrowserMcpError("report_format должен быть json, html или both.")
    return cast(ReportFormat, report_format)


def _exception_slot(index: int, error: BaseException, *, started_at: str) -> dict[str, Any]:
    cancelled = isinstance(error, asyncio.CancelledError)
    return {
        "index": index,
        "status": "cancelled" if cancelled else "error",
        "started_at": started_at,
        "finished_at": utc_now().isoformat(),
        "error_type": type(error).__name__,
    }


class ParallelRunner:
    """Запускает каждый слот сценария в отдельном профиле и браузере.

    Args:
        settings: Базовые настройки сервера.
        observer: Необязательный приёмник безопасных событий операций.
        operation_names: Допустимые операции для сценарного исполнителя.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        observer: OperationObserver | None = None,
        operation_names: Sequence[str] = (),
    ) -> None:
        self._settings = settings
        self._observer = observer
        self._operation_names = tuple(operation_names)
        self._store = ParallelStore(settings)

    async def run(
        self,
        document: dict[str, Any],
        *,
        count: int = 2,
        max_concurrency: int = 2,
        variables: dict[str, str] | None = None,
        report_format: ReportFormat = "both",
    ) -> dict[str, Any]:
        """Выполняет документ в изолированных слотах и сохраняет агрегированный статус.

        Индексы слотов и переменная ITEM_INDEX являются нумерацией с нуля. Ошибка одного
        слота не отменяет остальные. Отмена внешней задачи отменяет и дожидается всех слотов.

        Args:
            document: JSON-документ сценария с шагами и необязательными переменными.
            count: Количество слотов от 1 до settings.max_parallel.
            max_concurrency: Максимальное число одновременно выполняемых слотов.
            variables: Общие переменные; ITEM_INDEX устанавливается отдельно для каждого слота.
            report_format: Формат отчёта, передаваемый сценарному исполнителю.

        Returns:
            Безопасный агрегированный отчёт, сохранённый в ParallelStore.

        Raises:
            TypeError: Если document или variables не являются JSON-объектами.
            ValueError: Если count или max_concurrency выходят за допустимые пределы.
            BrowserMcpError: Если формат отчёта не поддерживается.
            asyncio.CancelledError: Если внешняя задача отменена до завершения запуска.
            OSError: Если не удалось сохранить агрегированный статус.
        """
        self._validate_limits(count, max_concurrency)
        normalized_format = _validate_report_format(report_format)
        if not isinstance(document, dict):
            raise TypeError("document должен быть JSON-объектом.")
        if variables is not None and not isinstance(variables, dict):
            raise TypeError("variables должен быть JSON-объектом или None.")
        base_variables = dict(variables or {})
        run_id = str(uuid.uuid4())
        started_at = utc_now().isoformat()
        semaphore = asyncio.Semaphore(max_concurrency)
        tasks = [
            asyncio.create_task(
                self._run_slot(
                    index,
                    run_id=run_id,
                    document=document,
                    variables=base_variables,
                    report_format=normalized_format,
                    semaphore=semaphore,
                ),
                name=f"parallel-{run_id}-slot-{index}",
            )
            for index in range(count)
        ]
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
        except asyncio.CancelledError:
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise
        slots = [
            result
            if isinstance(result, dict)
            else _exception_slot(index, result, started_at=started_at)
            for index, result in enumerate(results)
        ]
        succeeded = sum(_slot_status(slot) in _SUCCESS_STATUSES for slot in slots)
        cancelled = sum(_slot_status(slot) == "cancelled" for slot in slots)
        failed = count - succeeded - cancelled
        if succeeded == count:
            status = "completed"
        elif cancelled == count:
            status = "cancelled"
        else:
            status = "failed"
        aggregate = {
            "run_id": run_id,
            "status": status,
            "count": count,
            "max_concurrency": max_concurrency,
            "started_at": started_at,
            "finished_at": utc_now().isoformat(),
            "slots": slots,
            "summary": {
                "total": count,
                "succeeded": succeeded,
                "failed": failed,
                "cancelled": cancelled,
            },
        }
        return self._store.save(aggregate)

    def get(self, run_id: str) -> dict[str, Any]:
        """Возвращает сохранённый агрегированный статус параллельного запуска.

        Args:
            run_id: UUID параллельного запуска.

        Returns:
            Безопасный агрегированный отчёт.

        Raises:
            ValueError: Если run_id не является UUID или файл статуса повреждён.
            KeyError: Если параллельный запуск не найден.
            OSError: Если не удалось прочитать файл статуса.
        """
        return self._store.get(run_id)

    def _validate_limits(self, count: int, max_concurrency: int) -> None:
        if isinstance(count, bool) or not isinstance(count, int):
            raise TypeError("count должен быть целым числом.")
        if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int):
            raise TypeError("max_concurrency должен быть целым числом.")
        if not 1 <= count <= self._settings.max_parallel:
            raise ValueError(
                f"count должен быть в диапазоне от 1 до {self._settings.max_parallel}."
            )
        if not 1 <= max_concurrency <= count:
            raise ValueError("max_concurrency должен быть в диапазоне от 1 до count.")

    def _derive_settings(self, run_id: str, index: int) -> Settings:
        slot_dir = self._settings.effective_parallel_dir / run_id / f"slot-{index}"
        seed = uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"{self._settings.session_seed}:{run_id}:{index}",
        ).int
        return self._settings.model_copy(
            update={
                "state_dir": slot_dir,
                "profile_dir": slot_dir / "profiles" / "default",
                "screenshot_dir": slot_dir / "screenshots",
                "download_dir": slot_dir / "downloads",
                "connection_mode": "launch",
                "cdp_endpoint": None,
                "expose_cdp": False,
                "task_queue_db_path": slot_dir / "tasks.sqlite3",
                "session_seed": seed,
            }
        )

    async def _run_slot(
        self,
        index: int,
        *,
        run_id: str,
        document: dict[str, Any],
        variables: dict[str, str],
        report_format: ReportFormat,
        semaphore: asyncio.Semaphore,
    ) -> dict[str, Any]:
        async with semaphore:
            started_at = utc_now().isoformat()
            adapter: BrowserAdapterBase | None = None
            try:
                settings = self._derive_settings(run_id, index)
                adapter = create_adapter(settings)
                service = BrowserService(adapter, settings=settings, observer=self._observer)
                runner = ScenarioRunner(
                    settings,
                    service,
                    observer=self._observer,
                    operation_names=self._operation_names,
                )
                slot_variables = dict(variables)
                slot_variables["ITEM_INDEX"] = str(index)
                report = await runner.run(
                    deepcopy(document),
                    variables=slot_variables,
                    report_format=report_format,
                )
                if not isinstance(report, dict):
                    raise TypeError("ScenarioRunner.run должен вернуть JSON-объект.")
                return {
                    **report,
                    "index": index,
                    "started_at": report.get("started_at", started_at),
                    "finished_at": report.get("finished_at", utc_now().isoformat()),
                }
            except Exception as error:
                return _exception_slot(index, error, started_at=started_at)
            finally:
                if adapter is not None:
                    await adapter.close()


__all__ = ["ParallelRunner"]
