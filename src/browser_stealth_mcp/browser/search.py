"""Построение поисковых URL и независимый разбор выдачи."""

from __future__ import annotations

import base64
from html.parser import HTMLParser
from typing import Literal
from urllib.parse import parse_qs, quote_plus, urljoin, urlsplit

from browser_stealth_mcp.core.errors import BrowserMcpError

SearchEngine = Literal["duckduckgo", "bing"]
_SEARCH_URLS: dict[SearchEngine, str] = {
    "duckduckgo": "https://duckduckgo.com/",
    "bing": "https://www.bing.com/search",
}
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


def build_search_url(engine: SearchEngine, query: str) -> str:
    """Строит фиксированный HTTPS URL поисковой системы.

    Args:
        engine: Поддерживаемая поисковая система.
        query: Непустой поисковый запрос.

    Returns:
        URL с кодированным query-параметром.

    Raises:
        BrowserMcpError: Если система не поддерживается или запрос пуст.
    """
    normalized_query = query.strip()
    if not normalized_query:
        raise BrowserMcpError("Поисковый запрос не может быть пустым.")
    try:
        base = _SEARCH_URLS[engine]
    except KeyError as exc:
        raise BrowserMcpError("Поддерживаются только поисковые системы duckduckgo и bing.") from exc
    return f"{base}?q={quote_plus(normalized_query)}"


def parse_duckduckgo(html: str) -> list[dict[str, str]]:
    """Разбирает DOM-выдачу DuckDuckGo без сетевых зависимостей.

    Args:
        html: HTML текущей страницы поисковой выдачи.

    Returns:
        Список словарей с title, url и snippet.
    """
    parser = _DuckDuckGoParser()
    parser.feed(html)
    parser.close()
    results: list[dict[str, str]] = []
    for item in parser.items:
        url = _normalize_url(item["url"], engine="duckduckgo")
        if url is not None:
            results.append({"title": item["title"], "url": url, "snippet": item["snippet"]})
    return results


def parse_bing(html: str) -> list[dict[str, str]]:
    """Разбирает DOM-выдачу Bing без сетевых зависимостей.

    Args:
        html: HTML текущей страницы поисковой выдачи.

    Returns:
        Список словарей с title, url и snippet.
    """
    parser = _BingParser()
    parser.feed(html)
    parser.close()
    results: list[dict[str, str]] = []
    for item in parser.items:
        url = _normalize_url(item["url"], engine="bing")
        if url is not None:
            results.append({"title": item["title"], "url": url, "snippet": item["snippet"]})
    return results


def _normalize_url(value: str, *, engine: SearchEngine) -> str | None:
    candidate = value.strip()
    if not candidate:
        return None
    if candidate.startswith("//"):
        candidate = urljoin("https://duckduckgo.com/", candidate)
    try:
        parsed = urlsplit(candidate)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    if engine == "duckduckgo" and parsed.hostname.casefold() == "duckduckgo.com":
        redirected = parse_qs(parsed.query).get("uddg", [None])[0]
        if redirected is not None:
            return _normalize_url(redirected, engine=engine)
    if engine == "bing" and parsed.path == "/ck/a":
        encoded = parse_qs(parsed.query).get("u", [None])[0]
        if encoded is not None and encoded.startswith("a1"):
            payload = encoded[2:]
            try:
                decoded = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
                redirected = decoded.decode("utf-8")
            except (ValueError, UnicodeDecodeError):
                return candidate
            return _normalize_url(redirected, engine=engine)
    return candidate


class _TextCapture:
    """Накопитель нормализованного текста одного фрагмента поисковой выдачи."""

    def __init__(self, tag: str, depth: int, href: str = "") -> None:
        self.tag = tag
        self.depth = depth
        self.href = href
        self.parts: list[str] = []

    @property
    def text(self) -> str:
        return " ".join("".join(self.parts).split())


class _DepthParser(HTMLParser):
    """Отслеживает глубину вложенности непустых HTML-элементов."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Увеличивает глубину для элемента с возможным содержимым.

        Args:
            tag: Имя открывающего HTML-тега.
            attrs: Атрибуты тега; для учёта глубины не используются.
        """
        if tag not in _VOID_TAGS:
            self._depth += 1

    def handle_endtag(self, tag: str) -> None:
        """Уменьшает глубину для элемента с возможным содержимым.

        Args:
            tag: Имя закрывающего HTML-тега.
        """
        if tag not in _VOID_TAGS:
            self._depth = max(0, self._depth - 1)


class _DuckDuckGoParser(_DepthParser):
    """Извлекает заголовки, ссылки и описания результатов DuckDuckGo."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._result_depth: int | None = None
        self._capture: _TextCapture | None = None
        self._capture_kind: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Находит начало результата, ссылки заголовка и блока описания.

        Args:
            tag: Имя открывающего HTML-тега.
            attrs: Атрибуты текущего тега.
        """
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if self._current is None and "result" in classes:
            self._current = {"title": "", "url": "", "snippet": ""}
            self._result_depth = self._depth + 1
        elif self._current is not None and self._capture is None:
            if tag == "a" and "result__a" in classes:
                self._start_capture(tag, "title", attributes.get("href") or "")
            elif "result__snippet" in classes:
                self._start_capture(tag, "snippet")
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        """Завершает захват текста или результат при закрытии их контейнера.

        Args:
            tag: Имя закрывающего HTML-тега.
        """
        if (
            self._capture is not None
            and tag == self._capture.tag
            and self._depth == self._capture.depth
        ):
            self._finish_capture()
        if (
            self._current is not None
            and self._result_depth is not None
            and tag == "div"
            and self._depth == self._result_depth
        ):
            self._finish_result()
        super().handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        """Добавляет текстовые данные текущего захваченного фрагмента.

        Args:
            data: Текстовые данные HTML-тега.
        """
        if self._capture is not None:
            self._capture.parts.append(data)

    def close(self) -> None:
        """Завершает разбор и сохраняет последний незакрытый результат."""
        super().close()
        self._finish_result()

    def _start_capture(self, tag: str, kind: str, href: str = "") -> None:
        self._capture = _TextCapture(tag=tag, depth=self._depth + 1, href=href)
        self._capture_kind = kind

    def _finish_capture(self) -> None:
        capture = self._capture
        kind = self._capture_kind
        self._capture = None
        self._capture_kind = None
        if capture is None or kind is None or self._current is None:
            return
        if kind == "title":
            self._current["title"] = capture.text
            self._current["url"] = capture.href
        else:
            self._current["snippet"] = capture.text

    def _finish_result(self) -> None:
        if self._current is not None and self._current["url"]:
            self.items.append(self._current)
        self._current = None
        self._result_depth = None
        self._capture = None
        self._capture_kind = None


class _BingParser(_DepthParser):
    """Извлекает заголовки, ссылки и описания органических результатов Bing."""

    def __init__(self) -> None:
        super().__init__()
        self.items: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._result_depth: int | None = None
        self._heading_depth: int | None = None
        self._snippet_depth: int | None = None
        self._capture: _TextCapture | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Находит начало результата, ссылки заголовка и блока описания.

        Args:
            tag: Имя открывающего HTML-тега.
            attrs: Атрибуты текущего тега.
        """
        attributes = dict(attrs)
        classes = set((attributes.get("class") or "").split())
        if self._current is None and tag == "li" and "b_algo" in classes:
            self._current = {"title": "", "url": "", "snippet": ""}
            self._result_depth = self._depth + 1
        elif self._current is not None:
            if tag == "h2":
                self._heading_depth = self._depth + 1
            elif (
                tag == "a"
                and self._heading_depth is not None
                and self._capture is None
                and not self._current["title"]
            ):
                self._capture = _TextCapture(
                    tag=tag,
                    depth=self._depth + 1,
                    href=attributes.get("href") or "",
                )
            elif tag == "p" and self._snippet_depth is None:
                self._snippet_depth = self._depth + 1
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        """Завершает захват заголовка, описания или всего результата.

        Args:
            tag: Имя закрывающего HTML-тега.
        """
        if (
            self._capture is not None
            and tag == self._capture.tag
            and self._depth == self._capture.depth
        ):
            capture = self._capture
            self._capture = None
            if self._current is not None and not self._current["title"]:
                self._current["title"] = capture.text
                self._current["url"] = capture.href
        if tag == "h2" and self._heading_depth == self._depth:
            self._heading_depth = None
        if tag == "p" and self._snippet_depth == self._depth:
            self._snippet_depth = None
        if (
            self._current is not None
            and self._result_depth is not None
            and tag == "li"
            and self._depth == self._result_depth
        ):
            self._finish_result()
        super().handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        """Добавляет данные заголовка или описания текущего результата.

        Args:
            data: Текстовые данные HTML-тега.
        """
        if self._current is None:
            return
        if self._capture is not None:
            self._capture.parts.append(data)
        elif self._snippet_depth is not None:
            self._current["snippet"] += data

    def close(self) -> None:
        """Завершает разбор и сохраняет последний незакрытый результат."""
        super().close()
        self._finish_result()

    def _finish_result(self) -> None:
        if self._current is not None and self._current["url"]:
            self._current["snippet"] = " ".join(self._current["snippet"].split())
            self.items.append(self._current)
        self._current = None
        self._result_depth = None
        self._heading_depth = None
        self._snippet_depth = None
        self._capture = None


__all__ = [
    "SearchEngine",
    "build_search_url",
    "parse_bing",
    "parse_duckduckgo",
]
