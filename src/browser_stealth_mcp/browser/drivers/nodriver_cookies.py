"""Cookies nodriver-драйвера: преобразование и запись через CDP."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlsplit

from nodriver import cdp

from browser_stealth_mcp.browser.driver import TabHandle


def _same_site_value(value: Any) -> Any:
    """Приводит SameSite к имени значения enum, если драйвер вернул enum."""
    return getattr(value, "value", value)


def _cookie_item(cookie: Any) -> dict[str, Any]:
    """Переводит cookie CDP в общий вид."""
    return {
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path,
        "expires": cookie.expires,
        "http_only": cookie.http_only,
        "secure": cookie.secure,
        "same_site": _same_site_value(cookie.same_site),
    }


def _cookie_matches_url(cookie: Mapping[str, Any], url: str) -> bool:
    """Проверяет, подходит ли cookie под адрес по домену и пути."""
    parts = urlsplit(url)
    host = (parts.hostname or "").casefold()
    domain = str(cookie.get("domain") or "").lstrip(".").casefold()
    if not host or not domain:
        return False
    if host != domain and not host.endswith(f".{domain}"):
        return False
    return (parts.path or "/").startswith(str(cookie.get("path") or "/"))


if TYPE_CHECKING:

    class _CookieHost(Protocol):
        _browser: Any

        def ensure_ready(self) -> None:
            """Проверяет, что браузер запущен."""

else:

    class _CookieHost:
        pass


class NodriverCookiesMixin(_CookieHost):
    """Читает и записывает cookies через CDP."""

    async def cookies(
        self,
        page: TabHandle,
        *,
        urls: Sequence[str] | None = None,
    ) -> list[Mapping[str, Any]]:
        """Возвращает cookies браузера.

        Args:
            page: вкладка браузера.
            urls: адреса для фильтра по домену и пути.

        Returns:
            Cookies в общем виде.
        """
        self.ensure_ready()
        raw = await self._browser.cookies.get_all()
        items: list[Mapping[str, Any]] = [_cookie_item(cookie) for cookie in raw]
        if not urls:
            return items
        return [item for item in items if any(_cookie_matches_url(item, url) for url in urls)]

    async def set_cookies(
        self,
        page: TabHandle,
        cookies: Sequence[Mapping[str, Any]],
    ) -> int:
        """Записывает cookies через CDP.

        Args:
            page: вкладка браузера.
            cookies: cookie с полями name, value, domain или url, path, expires,
                http_only, secure, same_site.

        Returns:
            Количество записанных cookies.
        """
        self.ensure_ready()
        params = [
            cdp.network.CookieParam(
                name=cookie["name"],
                value=cookie["value"],
                url=cookie.get("url"),
                domain=cookie.get("domain"),
                path=cookie.get("path") or "/",
                expires=cookie.get("expires"),
                http_only=bool(cookie.get("http_only")),
                secure=bool(cookie.get("secure")),
                same_site=(
                    cdp.network.CookieSameSite(cookie["same_site"])
                    if cookie.get("same_site")
                    else None
                ),
            )
            for cookie in cookies
        ]
        await self._browser.cookies.set_all(params)
        return len(params)


__all__ = ["NodriverCookiesMixin"]
