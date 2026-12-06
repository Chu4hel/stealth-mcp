"""Извлечение структурированных данных по декларативной схеме."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.browser.extract_numbers import resolve_locale
from browser_stealth_mcp.browser.extract_script import EXTRACT_SCRIPT, build_arguments
from browser_stealth_mcp.browser.extract_values import coerce_value
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.extract_models import ExtractSpec

if TYPE_CHECKING:
    from browser_stealth_mcp.browser.driver import BrowserDriver, TabHandle

    class _ExtractHost(Protocol):
        _lock: asyncio.Lock
        _driver: BrowserDriver

        async def _require_page(self) -> TabHandle: ...

else:

    class _ExtractHost:
        pass


class BrowserExtractMixin(_ExtractHost):
    """Извлекает записи страницы без произвольного JS и без HTML в ответе."""

    async def extract(self, *, spec: ExtractSpec) -> dict[str, Any]:
        """Собирает записи по схеме и приводит значения к типам полей.

        Args:
            spec: Поля записи, селектор повторяющихся записей, лимит и локаль.

        Returns:
            Записи, счётчики пропусков и признаки усечения.

        Raises:
            BrowserMcpError: Если DOM вернул неожиданные данные.
        """
        async with self._lock, translate_errors("извлечение данных"):
            page = await self._require_page()
            raw = await self._driver.evaluate(page, EXTRACT_SCRIPT, build_arguments(spec))
            if not isinstance(raw, dict) or not isinstance(raw.get("items"), list):
                raise BrowserMcpError("Страница вернула некорректные данные извлечения.")
            locale = resolve_locale(
                raw.get("locale") if isinstance(raw.get("locale"), str) else None,
                spec.locale,
            )
            missing = dict.fromkeys(spec.fields, 0)
            items: list[dict[str, Any]] = []
            for record in raw["items"]:
                if not isinstance(record, dict):
                    raise BrowserMcpError("Страница вернула некорректные данные извлечения.")
                parsed: dict[str, Any] = {}
                for name, field in spec.fields.items():
                    value = coerce_value(record.get(name), field, locale)
                    if value is None:
                        missing[name] += 1
                    else:
                        parsed[name] = value
                items.append(parsed)
            matched = raw.get("matched")
            matched_count = matched if isinstance(matched, int) else len(items)
            return {
                "url": raw.get("url") or "",
                "title": raw.get("title") or "",
                "locale": locale,
                "count": len(items),
                "matched": matched_count,
                "truncated": matched_count > len(items),
                "missing": {name: count for name, count in missing.items() if count},
                "items": items,
            }


__all__ = ["BrowserExtractMixin"]
