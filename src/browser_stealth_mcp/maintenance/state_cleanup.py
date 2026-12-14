"""Очистка каталога состояния от устаревших артефактов.

Куки и логины живут в профиле Chromium, поэтому каталог ``profiles`` и очередь
``tasks.sqlite3`` не удаляются никогда: очищаются только скриншоты, трассировки,
скачанные файлы, отчёты и каталоги параллельных запусков, а в профиле —
исключительно кэш браузера.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from chutils import setup_logger

logger = setup_logger(__name__, file_logging=False)

ARTIFACT_DIRS: tuple[str, ...] = (
    "screenshots",
    "traces",
    "downloads",
    "reports",
    "parallel",
)

PROFILE_CACHE_DIRS: tuple[str, ...] = (
    "Cache",
    "Code Cache",
    "GPUCache",
    "DawnCache",
    "ShaderCache",
    "GrShaderCache",
    "Service Worker/CacheStorage",
)

SECONDS_PER_DAY = 86_400


@dataclass(frozen=True)
class CleanupReport:
    """Итог очистки одного каталога."""

    removed_files: int = 0
    removed_bytes: int = 0
    skipped_files: int = 0
    targets: tuple[str, ...] = ()
    dry_run: bool = False

    @property
    def removed_megabytes(self) -> float:
        """Освобождённый объём в мегабайтах."""
        return self.removed_bytes / (1024 * 1024)


def _check_days(older_than_days: int) -> None:
    if older_than_days <= 0:
        raise ValueError("Возраст артефактов должен быть больше нуля дней.")


def _iter_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


def _prune_tree(root: Path) -> None:
    """Удаляет опустевшие каталоги снизу вверх, включая сам корень."""
    directories = sorted(
        (path for path in root.rglob("*") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for path in [*directories, root]:
        try:
            path.rmdir()
        except OSError:
            continue


def _remove_files(
    root: Path,
    *,
    cutoff: float,
    dry_run: bool,
) -> tuple[int, int, int]:
    removed = 0
    removed_bytes = 0
    skipped = 0
    for path in _iter_files(root):
        try:
            stat = path.stat()
        except OSError:
            skipped += 1
            continue
        if stat.st_mtime >= cutoff:
            continue
        if not dry_run:
            try:
                path.unlink()
            except OSError:
                skipped += 1
                continue
        removed += 1
        removed_bytes += stat.st_size
    return removed, removed_bytes, skipped


def clean_state(
    state_dir: Path,
    *,
    older_than_days: int = 7,
    dry_run: bool = False,
) -> CleanupReport:
    """Удаляет устаревшие артефакты из каталога состояния.

    Профили браузера и база задач не затрагиваются.

    Args:
        state_dir: Каталог состояния сервера.
        older_than_days: Минимальный возраст файла в днях; должен быть больше нуля.
        dry_run: Только подсчитать, ничего не удаляя.

    Returns:
        Отчёт с числом удалённых файлов, объёмом и пропущенными файлами.

    Raises:
        ValueError: Если возраст не положителен.
    """
    _check_days(older_than_days)
    cutoff = time.time() - older_than_days * SECONDS_PER_DAY
    removed_files = 0
    removed_bytes = 0
    skipped_files = 0
    targets: list[str] = []
    for name in ARTIFACT_DIRS:
        root = state_dir / name
        if not root.is_dir():
            continue
        targets.append(name)
        removed, freed, skipped = _remove_files(root, cutoff=cutoff, dry_run=dry_run)
        removed_files += removed
        removed_bytes += freed
        skipped_files += skipped
        if not dry_run and not skipped:
            _prune_tree(root)
    report = CleanupReport(
        removed_files=removed_files,
        removed_bytes=removed_bytes,
        skipped_files=skipped_files,
        targets=tuple(targets),
        dry_run=dry_run,
    )
    logger.info("Очистка состояния: %s", format_report(report))
    return report


def clean_profile_caches(
    profile_dir: Path,
    *,
    dry_run: bool = False,
) -> CleanupReport:
    """Удаляет кэш Chromium внутри профиля, сохраняя куки и логины.

    Args:
        profile_dir: Каталог профиля Chromium (``user-data-dir``).
        dry_run: Только подсчитать, ничего не удаляя.

    Returns:
        Отчёт с числом удалённых файлов, объёмом и пропущенными файлами.
    """
    removed_files = 0
    removed_bytes = 0
    skipped_files = 0
    targets: list[str] = []
    cutoff = float("inf")
    for base in (profile_dir, profile_dir / "Default"):
        for name in PROFILE_CACHE_DIRS:
            root = base / name
            if not root.is_dir():
                continue
            targets.append(root.relative_to(profile_dir).as_posix())
            removed, freed, skipped = _remove_files(root, cutoff=cutoff, dry_run=dry_run)
            removed_files += removed
            removed_bytes += freed
            skipped_files += skipped
            if not dry_run and not skipped:
                _prune_tree(root)
    report = CleanupReport(
        removed_files=removed_files,
        removed_bytes=removed_bytes,
        skipped_files=skipped_files,
        targets=tuple(targets),
        dry_run=dry_run,
    )
    logger.info("Очистка кэша профиля: %s", format_report(report))
    return report


def format_report(report: CleanupReport) -> str:
    """Собирает человекочитаемую строку отчёта об очистке.

    Args:
        report: Отчёт об очистке одного каталога.

    Returns:
        Строка вида «удалено файлов: 3 (1.2 МБ); каталоги: screenshots».
    """
    action = "будет удалено" if report.dry_run else "удалено"
    parts = [f"{action} файлов: {report.removed_files} ({report.removed_megabytes:.1f} МБ)"]
    if report.skipped_files:
        parts.append(f"пропущено: {report.skipped_files}")
    if report.targets:
        parts.append("каталоги: " + ", ".join(report.targets))
    return "; ".join(parts)


__all__ = [
    "ARTIFACT_DIRS",
    "PROFILE_CACHE_DIRS",
    "CleanupReport",
    "clean_profile_caches",
    "clean_state",
    "format_report",
]
