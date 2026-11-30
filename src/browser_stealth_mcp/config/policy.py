"""Политика безопасности URL и навигации."""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from browser_stealth_mcp.core.errors import BrowserMcpError


def normalize_domain(value: str) -> str:
    """Приводит домен allowlist к нижнему регистру и каноничному виду.

    Args:
        value: Домен, wildcard-домен или HTTP(S)-URL для allowlist.

    Returns:
        Канонический ASCII-домен без wildcard-префикса и завершающей точки.
    """
    candidate = value.strip().casefold()
    if not candidate:
        raise ValueError("Домен в allowlist не может быть пустым.")
    if "://" in candidate:
        parsed = urlsplit(candidate)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError(f"Некорректный домен в allowlist: {value!r}.")
        candidate = parsed.hostname
    else:
        candidate = candidate.removeprefix("*.").lstrip(".").split("/", 1)[0].split(":", 1)[0]
    candidate = candidate.rstrip(".")
    if not candidate or any(char.isspace() for char in candidate):
        raise ValueError(f"Некорректный домен в allowlist: {value!r}.")
    try:
        return candidate.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise ValueError(f"Некорректный домен в allowlist: {value!r}.") from exc


@dataclass(frozen=True, slots=True)
class URLPolicy:
    """Разрешает только веб-навигацию и применяет настроенные ограничения."""

    allowed_domains: tuple[str, ...] = ()
    block_private_networks: bool = False

    def validate(self, url: str) -> str:
        """Проверяет URL и возвращает его нормализованное строковое представление.

        Args:
            url: HTTP(S)-URL для навигации или специальный адрес about:blank.

        Returns:
            Строка URL без обрамляющих пробелов, разрешённая текущей политикой.
        """
        candidate = url.strip()
        if candidate == "about:blank":
            return candidate
        try:
            parsed = urlsplit(candidate)
            port = parsed.port
        except ValueError as exc:
            raise BrowserMcpError(f"Некорректный URL: {url!r}.") from exc
        del port
        if parsed.scheme.casefold() not in {"http", "https"}:
            raise BrowserMcpError("Разрешены только URL со схемами http и https.")
        if parsed.username is not None or parsed.password is not None:
            raise BrowserMcpError("URL не должен содержать логин или пароль.")
        if not parsed.hostname:
            raise BrowserMcpError("В URL отсутствует имя хоста.")
        try:
            hostname = parsed.hostname.encode("idna").decode("ascii").casefold().rstrip(".")
        except UnicodeError as exc:
            raise BrowserMcpError(f"Некорректное имя хоста в URL: {url!r}.") from exc
        self._validate_domain(hostname, url)
        if self.block_private_networks and self._is_private_host(hostname):
            raise BrowserMcpError(
                f"Навигация к приватному или локальному хосту запрещена: {hostname}."
            )
        return candidate

    def _validate_domain(self, hostname: str, original_url: str) -> None:
        if not self.allowed_domains:
            return
        for allowed in self.allowed_domains:
            if hostname == allowed or hostname.endswith(f".{allowed}"):
                return
        raise BrowserMcpError(
            f"Домен {hostname!r} отсутствует в allowlist. Разрешённые домены: "
            f"{', '.join(self.allowed_domains)}."
        )

    @staticmethod
    def _is_private_host(hostname: str) -> bool:
        if hostname == "localhost" or hostname.endswith(".localhost"):
            return True
        try:
            address = ipaddress.ip_address(hostname)
        except ValueError:
            pass
        else:
            mapped = address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) else None
            return not address.is_global or (mapped is not None and not mapped.is_global)
        try:
            addresses = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return False
        for sockaddr in addresses:
            try:
                address = ipaddress.ip_address(sockaddr[0])
            except ValueError:
                continue
            mapped = address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) else None
            if not address.is_global or (mapped is not None and not mapped.is_global):
                return True
        return False


__all__ = ["URLPolicy", "normalize_domain"]
