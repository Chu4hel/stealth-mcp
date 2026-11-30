"""Внутренние модели результатов."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Screenshot:
    """Снимок экрана в памяти и сохранённая копия на диске."""

    data: bytes
    image_format: str
    path: Path


@dataclass(frozen=True, slots=True)
class DownloadArtifact:
    """Скачанный файл и метаданные сохранённой копии."""

    path: Path
    suggested_name: str
    size_bytes: int


__all__ = ["DownloadArtifact", "Screenshot"]
