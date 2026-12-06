"""Запуск fingerprint-chromium: поиск сборки и аргументы отпечатка."""

from __future__ import annotations

from pathlib import Path

from browser_stealth.fingerprint import (
    build_fingerprint_chromium_args,
    discover_fingerprint_chromium_executable,
)

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

_INSTALL_HINT = (
    "Сборка fingerprint-chromium не найдена. Установите её командой "
    "`browser-stealth-mcp --install-fingerprint-chromium` или укажите путь в "
    "BROWSER_STEALTH_MCP_FINGERPRINT_CHROMIUM_PATH."
)


def fingerprint_chromium_executable(settings: Settings) -> Path:
    """Находит исполняемый файл fingerprint-chromium.

    Обычный Chrome из `browser_executable` намеренно не используется: он не умеет
    подменять отпечаток на уровне движка, и запуск выглядел бы успешным.

    Args:
        settings: настройки сервера.

    Returns:
        Путь к исполняемому файлу сборки.

    Raises:
        BrowserMcpError: сборка не найдена.
    """
    found = discover_fingerprint_chromium_executable(settings.fingerprint_chromium_path)
    if not found:
        raise BrowserMcpError(_INSTALL_HINT)
    return Path(found)


def fingerprint_chromium_args(settings: Settings) -> list[str]:
    """Формирует аргументы отпечатка для CLI fingerprint-chromium.

    Args:
        settings: настройки сервера.

    Returns:
        Аргументы запуска, включая `--fingerprint` и согласованные локаль с часовым поясом.
    """
    return build_fingerprint_chromium_args(
        settings.session_seed,
        timezone=settings.timezone_id,
        locale=settings.locale,
    )


__all__ = ["fingerprint_chromium_args", "fingerprint_chromium_executable"]
