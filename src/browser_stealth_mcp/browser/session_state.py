"""Cookies и хранилища активной вкладки."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Final, Protocol

from browser_stealth_mcp.browser.driver import BrowserDriver
from browser_stealth_mcp.browser.driver_types import TabHandle
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.config.policy import URLPolicy
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import CookieSpec, StorageKind
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:

    class _SessionStateHost(Protocol):
        settings: Settings
        policy: URLPolicy
        _lock: asyncio.Lock
        _driver: BrowserDriver

        async def _require_page(self) -> TabHandle: ...

else:

    class _SessionStateHost:
        pass


_MAX_COOKIES: Final = 100
_MAX_STORAGE_ENTRIES: Final = 100
_MAX_KEY: Final = 256
_MAX_VALUE: Final = 100_000

_STORAGE_READ_SCRIPT: Final = """
(payload) => {
  const store = payload.kind === "session" ? window.sessionStorage : window.localStorage;
  if (payload.key !== null) {
    const value = store.getItem(payload.key);
    return value === null ? {} : { [payload.key]: value };
  }
  const out = {};
  for (let index = 0; index < store.length; index += 1) {
    const key = store.key(index);
    if (key !== null) out[key] = store.getItem(key);
  }
  return out;
}
"""

_STORAGE_WRITE_SCRIPT: Final = """
(payload) => {
  const store = payload.kind === "session" ? window.sessionStorage : window.localStorage;
  const entries = Object.entries(payload.values);
  for (const [key, value] of entries) store.setItem(key, value);
  return entries.length;
}
"""


def normalise_cookie(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Приводит cookie любого движка к общему виду.

    Args:
        raw: Cookie Playwright (camelCase) или CDP (snake_case).

    Returns:
        Cookie с полями name, value, domain, path, expires, http_only, secure,
        same_site.
    """
    return {
        "name": str(raw.get("name") or ""),
        "value": str(raw.get("value") or ""),
        "domain": raw.get("domain"),
        "path": raw.get("path") or "/",
        "expires": raw.get("expires"),
        "http_only": bool(_pick(raw, "http_only", "httpOnly")),
        "secure": bool(raw.get("secure")),
        "same_site": _pick(raw, "same_site", "sameSite"),
    }


def _pick(raw: Mapping[str, Any], *names: str) -> Any:
    for name in names:
        if name in raw:
            return raw[name]
    return None


class BrowserSessionStateMixin(_SessionStateHost):
    """Читает и записывает cookies, localStorage и sessionStorage."""

    async def cookies_get(self, *, urls: Sequence[str] | None = None) -> dict[str, Any]:
        """Возвращает cookies контекста.

        Args:
            urls: Адреса, для которых нужны cookies. По умолчанию — активная вкладка.

        Returns:
            Количество и список cookies с полями name, value, domain, path, expires,
            http_only, secure, same_site.
        """
        async with self._lock, translate_errors("чтение cookies"):
            page = await self._require_page()
            targets = [self.policy.validate(url) for url in urls] if urls else []
            if not targets:
                current = self._driver.url(page)
                if current:
                    targets = [current]
            raw = await self._driver.cookies(page, urls=targets or None)
            cookies = [normalise_cookie(item) for item in raw]
            return {"count": len(cookies), "cookies": cookies}

    async def cookies_set(self, *, cookies: Sequence[CookieSpec]) -> dict[str, Any]:
        """Записывает cookies в контекст.

        Args:
            cookies: Список cookies с обязательным domain или url.

        Returns:
            Сколько cookies записано и напоминание перезагрузить страницу.
        """
        async with self._lock, translate_errors("запись cookies"):
            if not cookies:
                raise BrowserMcpError("Передайте хотя бы одну cookie в списке cookies.")
            if len(cookies) > _MAX_COOKIES:
                raise BrowserMcpError(
                    f"За один вызов можно записать не больше {_MAX_COOKIES} cookies."
                )
            page = await self._require_page()
            payload = []
            for cookie in cookies:
                if cookie.url is not None:
                    self.policy.validate(cookie.url)
                payload.append(cookie.as_browser_dict())
            written = await self._driver.set_cookies(page, payload)
            return {
                "set": written,
                "hint": "Перезагрузите страницу, чтобы записанные cookies применились.",
            }

    async def storage_get(
        self,
        *,
        kind: StorageKind = "local",
        key: str | None = None,
    ) -> dict[str, Any]:
        """Читает хранилище активной вкладки.

        Args:
            kind: ``local`` для localStorage или ``session`` для sessionStorage.
            key: Конкретный ключ. Без него возвращаются все записи.

        Returns:
            Вид хранилища и найденные записи.
        """
        async with self._lock, translate_errors("чтение хранилища"):
            if key is not None and not key.strip():
                raise BrowserMcpError("Ключ хранилища не может быть пустым.")
            page = await self._require_page()
            values = await self._driver.evaluate(
                page,
                _STORAGE_READ_SCRIPT,
                {"kind": kind, "key": key},
            )
            entries = dict(values) if isinstance(values, Mapping) else {}
            return {
                "kind": kind,
                "count": len(entries),
                "values": {str(name): _as_text(value) for name, value in entries.items()},
            }

    async def storage_set(
        self,
        *,
        values: Mapping[str, Any],
        kind: StorageKind = "local",
    ) -> dict[str, Any]:
        """Записывает значения в хранилище активной вкладки.

        Args:
            values: Пары «ключ — значение».
            kind: ``local`` для localStorage или ``session`` для sessionStorage.

        Returns:
            Вид хранилища и количество записанных записей.
        """
        async with self._lock, translate_errors("запись хранилища"):
            if not values:
                raise BrowserMcpError("Передайте хотя бы одну пару ключ — значение.")
            if len(values) > _MAX_STORAGE_ENTRIES:
                raise BrowserMcpError(
                    f"За один вызов можно записать не больше {_MAX_STORAGE_ENTRIES} записей."
                )
            prepared: dict[str, str] = {}
            for name, value in values.items():
                text_key = str(name)
                if not text_key.strip() or len(text_key) > _MAX_KEY:
                    raise BrowserMcpError(
                        f"Ключ хранилища должен быть непустым и короче {_MAX_KEY} символов."
                    )
                text_value = _as_text(value)
                if len(text_value) > _MAX_VALUE:
                    raise BrowserMcpError(
                        f"Значение ключа {text_key!r} длиннее {_MAX_VALUE} символов."
                    )
                prepared[text_key] = text_value
            page = await self._require_page()
            written = await self._driver.evaluate(
                page,
                _STORAGE_WRITE_SCRIPT,
                {"kind": kind, "values": prepared},
            )
            return {"kind": kind, "set": int(written) if isinstance(written, int) else 0}


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return "" if value is None else str(value)


__all__ = ["BrowserSessionStateMixin", "normalise_cookie"]
