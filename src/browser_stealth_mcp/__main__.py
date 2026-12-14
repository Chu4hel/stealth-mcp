"""Точка входа browser-stealth-mcp."""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Sequence

from browser_stealth.fingerprint import install_fingerprint_chromium
from chutils import setup_logger
from chutils.typing import LoggerProtocol

from .config.settings import Settings, load_settings
from .maintenance.state_cleanup import clean_profile_caches, clean_state
from .mcp.server import create_server


def _positive_days(value: str) -> int:
    """Разбирает возраст артефактов из командной строки."""
    try:
        days = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Ожидается целое число дней") from exc
    if days <= 0:
        raise argparse.ArgumentTypeError("Возраст должен быть больше нуля дней")
    return days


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
    parser.add_argument(
        "--clean-state",
        action="store_true",
        help="Удалить устаревшие скриншоты, трейсы, загрузки, отчёты и параллельные прогоны",
    )
    parser.add_argument(
        "--older-than",
        type=_positive_days,
        metavar="DAYS",
        help="Возраст артефактов в днях (по умолчанию STATE_RETENTION_DAYS)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Показать, что будет удалено, ничего не удаляя",
    )
    parser.add_argument(
        "--clean-profile-cache",
        action="store_true",
        help="Удалить кэш Chromium в профиле, сохранив куки и логины",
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


def _clean_storage(
    args: argparse.Namespace,
    settings: Settings,
    logger: LoggerProtocol,
) -> None:
    """Очищает каталог состояния и кэш профиля по флагам командной строки.

    Args:
        args: разобранные аргументы командной строки.
        settings: настройки сервера.
        logger: логгер сервера.
    """
    days = args.older_than if args.older_than is not None else settings.state_retention_days
    if days == 0:
        logger.info("Очистка отключена: STATE_RETENTION_DAYS=0")
        return
    if args.clean_state:
        clean_state(
            settings.state_dir,
            older_than_days=days,
            dry_run=args.dry_run,
        )
    if args.clean_profile_cache:
        clean_profile_caches(settings.effective_profile_dir, dry_run=args.dry_run)


def main(argv: Sequence[str] | None = None) -> None:
    """Запускает MCP-сервер, проверяет конфигурацию или обслуживает каталог состояния.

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
    if args.clean_state or args.clean_profile_cache:
        _clean_storage(args, settings, logger)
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
