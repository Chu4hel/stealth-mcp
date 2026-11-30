"""Точка входа browser-stealth-mcp."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from chutils import setup_logger

from .config.settings import load_settings
from .mcp.server import create_server


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="MCP-сервер browser-stealth для stdio")
    parser.add_argument("--env-file", help="Путь к .env файлу с настройками сервера")
    parser.add_argument(
        "--check", action="store_true", help="Проверить конфигурацию и список инструментов"
    )
    return parser


def main(argv: Sequence[str] | None = None) -> None:
    """Запускает MCP-сервер или проверяет его конфигурацию.

    Args:
        argv: Аргументы командной строки; None использует аргументы текущего процесса.
    """
    args = _parser().parse_args(argv)
    settings = load_settings(args.env_file)
    logger = setup_logger(__name__, file_logging=False)
    logger.setLevel(settings.log_level)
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
