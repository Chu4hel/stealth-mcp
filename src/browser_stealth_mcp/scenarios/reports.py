"""Безопасные JSON- и автономные HTML-отчёты о сценариях."""

from __future__ import annotations

import json
from html import escape
from typing import Any

from .scenario_models import ScenarioReport, StepReport


def render_json(report: ScenarioReport | dict[str, Any]) -> str:
    """Сериализует проверенный отчёт без исходных аргументов и результатов.

    Args:
        report: Модель отчёта либо словарь с её полями.

    Returns:
        Отформатированный JSON с Unicode и конечными числами.

    Raises:
        ValueError: Если передан словарь, не соответствующий схеме отчёта.
    """
    safe_report = _coerce_report(report)
    return json.dumps(
        safe_report.model_dump(mode="json"),
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
        sort_keys=True,
    )


def render_html(report: ScenarioReport | dict[str, Any]) -> str:
    """Создаёт автономный HTML-отчёт с CSP и экранированием динамических данных.

    Args:
        report: Модель отчёта либо словарь с её полями.

    Returns:
        HTML со сводкой и таблицей шагов, без JavaScript и внешних ресурсов.

    Raises:
        ValueError: Если передан словарь, не соответствующий схеме отчёта.
    """
    safe_report = _coerce_report(report)
    summary = (
        ("Статус", safe_report.status),
        ("Сценарий", safe_report.scenario_id),
        ("Запуск", safe_report.run_id),
        ("Трасса", safe_report.trace_id or "—"),
        ("Хеш сценария", safe_report.scenario_hash),
        ("Повтор запуска", safe_report.replay_of_run_id or "—"),
        ("Начало (UTC)", _format_time(safe_report.started_at)),
        ("Завершение (UTC)", _format_time(safe_report.finished_at)),
        ("Длительность, мс", _format_number(safe_report.duration_ms)),
        ("Всего шагов", str(safe_report.total_steps)),
        ("Успешно", str(safe_report.successful_steps)),
        ("Ошибок", str(safe_report.failed_steps)),
        ("Пропущено", str(safe_report.skipped_steps)),
        ("Тип ошибки", safe_report.error_type or "—"),
        ("Режим", "dry-run" if safe_report.dry_run else "выполнение"),
    )
    summary_rows = "\n".join(
        f'<tr><th scope="row">{_escape(label)}</th><td>{_escape(value)}</td></tr>'
        for label, value in summary
    )
    step_rows = "\n".join(_render_step_row(step) for step in safe_report.steps)
    if not step_rows:
        step_rows = '<tr><td colspan="9" class="empty">Нет шагов для отображения.</td></tr>'
    return f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Отчёт сценария {_escape(safe_report.scenario_id)}</title>
<style>
:root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
body {{ margin: 0 auto; max-width: 1200px; padding: 2rem; line-height: 1.5; }}
h1 {{ overflow-wrap: anywhere; }}
table {{ border-collapse: collapse; width: 100%; margin: 1rem 0 2rem; }}
th, td {{ border: 1px solid #888; padding: .55rem; text-align: left; vertical-align: top; }}
th {{ background: #8882; }}
.summary th {{ width: 220px; }}
.status-success, .status-passed {{ color: #16834a; }}
.status-error, .status-failed {{ color: #c43838; }}
.status-skipped {{ color: #767676; }}
.empty {{ text-align: center; }}
code {{ overflow-wrap: anywhere; }}
@media (max-width: 800px) {{ .steps {{ display: block; overflow-x: auto; }} }}
</style>
</head>
<body>
<main>
<h1>Отчёт сценария: {_escape(safe_report.scenario_id)}</h1>
<section aria-labelledby="summary-heading">
<h2 id="summary-heading">Сводка</h2>
<table class="summary">
<tbody>
{summary_rows}
</tbody>
</table>
</section>
<section aria-labelledby="steps-heading">
<h2 id="steps-heading">Шаги</h2>
<div class="steps">
<table>
<thead>
<tr><th>Шаг</th><th>Фаза</th><th>Операция</th><th>Статус</th>
<th>Длительность, мс</th><th>Тип ошибки</th><th>Проверка</th>
<th>Исцеление</th><th>Скриншот</th></tr>
</thead>
<tbody>
{step_rows}
</tbody>
</table>
</div>
</section>
</main>
</body>
</html>
"""


def _render_step_row(step: StepReport) -> str:
    status_class = {
        "success": "status-success",
        "passed": "status-passed",
        "error": "status-error",
        "failed": "status-failed",
        "skipped": "status-skipped",
    }.get(step.status, "status-unknown")
    assertion = ", ".join(step.assertion_kinds) or step.assertion_kind or "—"
    values = (
        step.step_id,
        step.phase,
        step.operation,
        step.status,
        _format_number(step.duration_ms),
        step.error_type or "—",
        assertion,
        "да" if step.healed else "нет",
        step.screenshot_path or "—",
    )
    cells = []
    for index, value in enumerate(values):
        content = _escape(str(value))
        if index == 3:
            content = f'<span class="{status_class}">{content}</span>'
        elif index in {0, 2, 5, 8}:
            content = f"<code>{content}</code>"
        cells.append(f"<td>{content}</td>")
    return "<tr>" + "".join(cells) + "</tr>"


def _coerce_report(report: ScenarioReport | dict[str, Any]) -> ScenarioReport:
    if isinstance(report, ScenarioReport):
        return report
    return ScenarioReport.model_validate(report, strict=True)


def _escape(value: str) -> str:
    return escape(value, quote=True)


def _format_time(value: float) -> str:
    return f"{value:.6f}"


def _format_number(value: float) -> str:
    return f"{value:.3f}"


__all__ = ["render_html", "render_json"]
