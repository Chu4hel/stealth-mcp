"""Поиск и проверка CDP-эндпоинтов для подключения к существующему Chromium."""

from __future__ import annotations

import asyncio
import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


def ensure_local_no_proxy() -> None:
    """Шов для тестов: вызывает библиотеку без импорта на старте модуля.

    Returns:
        None. Отключает системный прокси для локальных адресов.
    """
    from browser_stealth import ensure_local_no_proxy as impl

    impl()


def discover_active_cdp_endpoint(profile_dir: Path) -> tuple[str, int] | None:
    """Шов для тестов: ищет CDP-эндпоинт без импорта библиотеки на старте.

    Args:
        profile_dir: Каталог профиля для поиска эндпоинта.

    Returns:
        Кортеж (хост, порт) или None, если эндпоинт не найден.
    """
    from browser_stealth import discover_active_cdp_endpoint as impl

    return impl(profile_dir)


ConnectionMode = Literal["launch", "attach", "auto"]

_SKIPPED_DIRECTORIES = frozenset(
    {
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".venv",
        "__pycache__",
        "build",
        "dist",
        "node_modules",
        "venv",
    }
)


@dataclass(frozen=True, slots=True)
class CDPEndpoint:
    """Адрес Chromium DevTools Protocol и связанный профиль, если он известен."""

    host: str
    port: int
    profile_dir: Path | None = None

    @property
    def url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"


def parse_cdp_endpoint(value: str, *, allow_remote: bool = False) -> CDPEndpoint:
    """Разбирает HTTP-адрес CDP, запрещая учётные данные и небезопасные хосты.

    Args:
        value: HTTP-адрес CDP или пара хост:порт без схемы.
        allow_remote: Разрешить не-loopback хост при явном разрешении удалённого CDP.

    Returns:
        Разобранный адрес CDP.
    """
    raw = value.strip()
    if "://" not in raw:
        raw = f"http://{raw}"
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise BrowserMcpError("Некорректный CDP-эндпоинт.") from exc
    if (
        parsed.scheme.lower() != "http"
        or host is None
        or port is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise BrowserMcpError(
            "CDP-эндпоинт должен иметь вид http://127.0.0.1:9222 без пути и учётных данных."
        )
    if not allow_remote and not _is_loopback(host):
        raise BrowserMcpError(
            "Удалённый CDP отключён. Используйте loopback-адрес или явно включите "
            "BROWSER_STEALTH_MCP_ALLOW_REMOTE_CDP=true."
        )
    return CDPEndpoint(host=host, port=port)


async def discover_cdp_endpoint(
    settings: Settings,
    explicit_endpoint: str | None = None,
) -> CDPEndpoint | None:
    """Ищет CDP в явном адресе, профилях browser-stealth и корнях проектов.

    Args:
        settings: Настройки подключения и поиска профилей.
        explicit_endpoint: Явный адрес CDP, имеющий приоритет над настройками.

    Returns:
        Найденный адрес CDP или None, если доступный браузер не обнаружен.
    """
    ensure_local_no_proxy()
    endpoint: CDPEndpoint | None
    if explicit_endpoint is not None or settings.cdp_endpoint is not None:
        return parse_cdp_endpoint(
            explicit_endpoint if explicit_endpoint is not None else settings.cdp_endpoint or "",
            allow_remote=settings.allow_remote_cdp,
        )
    if settings.cdp_port is not None:
        endpoint = CDPEndpoint(host=settings.cdp_host, port=settings.cdp_port)
        _validate_endpoint_host(endpoint.host, allow_remote=settings.allow_remote_cdp)
        return endpoint

    candidates = [settings.effective_profile_dir, *settings.attach_profile_dirs]
    for profile_dir in candidates:
        endpoint = await _discover_profile(profile_dir, allow_remote=settings.allow_remote_cdp)
        if endpoint is not None:
            return endpoint

    for root in settings.profile_search_roots:
        profile_dirs = await asyncio.to_thread(_find_profile_dirs, root, settings)
        for profile_dir in profile_dirs:
            endpoint = await _discover_profile(profile_dir, allow_remote=settings.allow_remote_cdp)
            if endpoint is not None:
                return endpoint
    return None


async def _discover_profile(profile_dir: Path, *, allow_remote: bool) -> CDPEndpoint | None:
    try:
        found = await asyncio.to_thread(discover_active_cdp_endpoint, profile_dir)
    except Exception as exc:
        raise BrowserMcpError(f"Не удалось проверить профиль {profile_dir}: {exc}") from exc
    if found is None:
        return None
    host, port = found
    _validate_endpoint_host(host, allow_remote=allow_remote)
    return CDPEndpoint(host=host, port=port, profile_dir=profile_dir)


def _find_profile_dirs(root: Path, settings: Settings) -> list[Path]:
    """Находит каталоги с DevToolsActivePort без обхода зависимостей и сборок."""
    if not root.is_dir():
        return []
    found: list[Path] = []
    for visited, (current, directories, files) in enumerate(
        os.walk(root, followlinks=False), start=1
    ):
        if visited > settings.profile_search_max_dirs:
            break
        current_path = Path(current)
        depth = len(current_path.relative_to(root).parts)
        directories[:] = [
            name
            for name in directories
            if name not in _SKIPPED_DIRECTORIES and depth < settings.profile_search_depth
        ]
        if "DevToolsActivePort" in files or (
            "Default" in directories and (current_path / "Default" / "DevToolsActivePort").is_file()
        ):
            found.append(current_path)
    return found


def _validate_endpoint_host(host: str, *, allow_remote: bool) -> None:
    if not allow_remote and not _is_loopback(host):
        raise BrowserMcpError(
            "Удалённый CDP отключён. Используйте loopback-адрес или явно включите "
            "BROWSER_STEALTH_MCP_ALLOW_REMOTE_CDP=true."
        )


def _is_loopback(host: str) -> bool:
    normalized = host.strip().strip("[]").casefold()
    if normalized == "localhost":
        return True
    try:
        return ipaddress.ip_address(normalized).is_loopback
    except ValueError:
        return False


__all__ = [
    "CDPEndpoint",
    "ConnectionMode",
    "discover_cdp_endpoint",
    "parse_cdp_endpoint",
]
