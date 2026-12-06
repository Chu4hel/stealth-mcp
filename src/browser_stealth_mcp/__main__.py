"""Точка входа browser-stealth-mcp."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from browser_stealth.fingerprint import install_fingerprint_chromium
from chutils import setup_logger
from chutils.typing import LoggerProtocol

from .config.settings import load_settings
from .mcp.server import create_server


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MCP-сервер browser-stealth для stdio")
    parser.add_argument("--env-file", help="Путь к .env файлу с настройками сервера")
    parser.add_argument(
        "--check", action="store_true", help="Проверить конфигурацию и список инструментов"
    )
    parser.add_argument(
        "--install-fingerprint-chromium",
        action="store_true",
        help="Скачать сборку fingerprint-chromium и выйти",
    )
    parser.add_argument(
        "--fingerprint-chromium-dir",
        help="Каталог установки fingerprint-chromium (по умолчанию общий каталог системы)",
    )
    return parser


def _install_fingerprint_chromium(logger: LoggerProtocol, target_dir: str | None) -> None:
    """Скачивает сборку fingerprint-chromium и сообщает путь к бинарнику.

    Args:
        logger: логгер сервера.
        target_dir: каталог установки или None для системного по умолчанию.

    Raises:
        SystemExit: установка не удалась.
    """
    try:
        path = install_fingerprint_chromium(target_dir)
    except Exception as exc:
        logger.error("Не удалось установить fingerprint-chromium: %s", exc)
        raise SystemExit(1) from exc
    logger.info("fingerprint-chromium установлен: %s", path)
    logger.info("Включите его в настройках: BROWSER_STEALTH_MCP_FINGERPRINT_CHROMIUM=true")


def main(argv: Sequence[str] | None = None) -> None:
    """Запускает MCP-сервер или проверяет его конфигурацию.

    Args:
        argv: Аргументы командной строки; None использует аргументы текущего процесса.
    """
    args = _parser().parse_args(argv)
    settings = load_settings(args.env_file)
    logger = setup_logger(__name__, file_logging=False)
    logger.setLevel(settings.log_level)
    if args.install_fingerprint_chromium:
        _install_fingerprint_chromium(logger, args.fingerprint_chromium_dir)
        return
    server = create_server(settings)
    if args.check:
        tools = asyncio.run(server.list_tools())
        logger.info("Конфигурация корректна. Зарегистрировано инструментов: %d", len(tools))
        for tool in tools:
            logger.info("MCP tool: %s", tool.name)
        return
    server.run(transport="stdio")


if __name__ == "__main__":
    main()


__all__ = ["main"]
