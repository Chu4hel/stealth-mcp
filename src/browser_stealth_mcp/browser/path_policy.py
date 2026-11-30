"""Политика безопасного доступа к файлам загрузки и выгрузки."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

from browser_stealth_mcp.core.errors import BrowserMcpError

_WINDOWS_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


class PathPolicy:
    """Ограничивает файловые операции разрешёнными каталогами и размером."""

    def __init__(self, roots: Iterable[Path | str], max_bytes: int) -> None:
        """Создаёт политику для указанных корней.

        Args:
            roots: Каталоги, из которых разрешено читать файлы.
            max_bytes: Максимальный размер файла в байтах.

        Raises:
            BrowserMcpError: Если ограничение размера или один из корней некорректны.
        """
        if max_bytes < 1:
            raise BrowserMcpError("Максимальный размер файла должен быть больше нуля.")
        self.max_bytes = max_bytes
        self.roots = tuple(self._canonical(Path(root), strict=False) for root in roots)

    def resolve_input(self, value: str | Path) -> Path:
        """Разрешает существующий файл внутри одного из настроенных корней.

        Args:
            value: Путь к входному файлу.

        Returns:
            Канонический путь с применённым Windows normcase.

        Raises:
            BrowserMcpError: Если корни не настроены, путь ведёт вне разрешённого
                каталога, объект не является обычным файлом или превышает лимит.
        """
        if not self.roots:
            raise BrowserMcpError("Список разрешённых каталогов для файлов пуст.")
        raw = str(value).strip()
        if not raw:
            raise BrowserMcpError("Путь к входному файлу не может быть пустым.")
        candidate = self._canonical(Path(raw).expanduser(), strict=True)
        if not any(
            self._contains(self._canonical(root, strict=True), candidate) for root in self.roots
        ):
            raise BrowserMcpError("Путь к входному файлу ведёт вне разрешённых каталогов.")
        if not candidate.is_file():
            raise BrowserMcpError("Входной путь должен указывать на обычный файл.")
        self._check_size(candidate)
        return candidate

    def resolve_output(self, value: str | Path, directory: str | Path) -> Path:
        """Возвращает безопасное имя выходного файла внутри указанного каталога.

        Args:
            value: Имя файла без каталогов и компонентов перехода.
            directory: Каталог выгрузки, который может ещё не существовать.

        Returns:
            Канонический путь выходного файла. Никакие файлы или каталоги не создаются.

        Raises:
            BrowserMcpError: Если имя содержит путь, символьная ссылка ведёт вне
                каталога, каталог занят файлом или существующий файл слишком велик.
        """
        name = self._sanitize_name(value)
        output_directory = self._canonical(Path(directory).expanduser(), strict=False)
        if output_directory.exists() and not output_directory.is_dir():
            raise BrowserMcpError("Каталог выгрузки должен быть каталогом, а не файлом.")
        candidate = self._canonical(output_directory / name, strict=False)
        if not self._contains(output_directory, candidate):
            raise BrowserMcpError("Выходной путь ведёт вне каталога выгрузки.")
        if candidate.exists():
            if not candidate.is_file():
                raise BrowserMcpError("Выходной путь должен указывать на обычный файл.")
            self._check_size(candidate)
        return candidate

    @staticmethod
    def _canonical(path: Path, *, strict: bool) -> Path:
        try:
            resolved = path.resolve(strict=strict)
        except (OSError, RuntimeError) as exc:
            raise BrowserMcpError("Не удалось канонизировать файловый путь.") from exc
        return Path(os.path.normcase(str(resolved)))

    @staticmethod
    def _contains(root: Path, candidate: Path) -> bool:
        try:
            common = Path(os.path.commonpath((str(root), str(candidate))))
        except ValueError:
            return False
        return common == root

    def _check_size(self, path: Path) -> None:
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise BrowserMcpError("Не удалось определить размер файла.") from exc
        if size > self.max_bytes:
            raise BrowserMcpError(
                f"Размер файла {size} байт превышает разрешённые {self.max_bytes} байт."
            )

    @staticmethod
    def _sanitize_name(value: str | Path) -> str:
        raw = str(value).strip()
        if not raw:
            raise BrowserMcpError("Имя выходного файла не может быть пустым.")
        if raw in {".", ".."} or "/" in raw or "\\" in raw:
            raise BrowserMcpError("Имя выходного файла не должно содержать каталоги или переходы.")
        if Path(raw).is_absolute() or re.match(r"^[A-Za-z]:", raw):
            raise BrowserMcpError("Имя выходного файла не должно быть абсолютным путём.")
        sanitized = re.sub(r'[\x00-\x1f<>:"|?*]', "_", raw).rstrip(" .")
        if not sanitized:
            raise BrowserMcpError("После очистки имя выходного файла стало пустым.")
        if sanitized.split(".", 1)[0].upper() in _WINDOWS_RESERVED:
            sanitized = f"_{sanitized}"
        return sanitized


__all__ = ["PathPolicy"]
