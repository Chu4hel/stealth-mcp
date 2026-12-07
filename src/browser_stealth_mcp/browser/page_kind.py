"""Определение вида страницы: обычная, проверка, блокировка или пустая."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    from browser_stealth import CaptchaInfo

PageKind = Literal["ok", "challenge", "blocked", "empty"]

EMPTY_TEXT_LIMIT: Final = 12

"""Маркеры ищутся без учёта регистра в заголовке, адресе и тексте страницы."""
_TEXT_MARKERS: Final[tuple[tuple[PageKind, str, re.Pattern[str]], ...]] = (
    (
        "blocked",
        "доступ ограничен",
        re.compile(r"доступ\s+(?:ограничен|запрещ[её]н|заблокирован)"),
    ),
    ("blocked", "проблема с IP", re.compile(r"проблем[аы]\s+с\s+ip")),
    ("blocked", "много запросов", re.compile(r"(?:очень\s+)?много\s+запросов")),
    ("blocked", "превышен лимит запросов", re.compile(r"превышен[ао]?\s+лимит")),
    ("blocked", "слишком много запросов", re.compile(r"too\s+many\s+requests")),
    ("blocked", "в доступе отказано", re.compile(r"access\s+denied|request\s+blocked")),
    ("blocked", "необычный трафик", re.compile(r"unusual\s+(?:traffic|activity)")),
    ("blocked", "заблокирован", re.compile(r"\bзаблокирован\w*")),
    ("blocked", "forbidden", re.compile(r"\bforbidden\b")),
    ("challenge", "проверка безопасности", re.compile(r"проверк[аиу]\s+безопасности")),
    ("challenge", "пройти проверку", re.compile(r"пройти\s+проверку")),
    ("challenge", "проверка на робота", re.compile(r"(?:вы|я)\s+не\s+робот|не\s+робот\b")),
    ("challenge", "just a moment", re.compile(r"just\s+a\s+moment")),
    ("challenge", "attention required", re.compile(r"attention\s+required")),
    ("challenge", "checking your browser", re.compile(r"checking\s+your\s+browser")),
    ("challenge", "verify you are human", re.compile(r"verify\s+you\s+are\s+(?:a\s+)?human")),
    ("challenge", "challenge в адресе", re.compile(r"showcaptcha|/captcha|cdn-cgi/challenge")),
)

"""Селекторы разметки: имя признака и правило, к какому виду он относится."""
MARKUP_SELECTORS: Final[dict[str, str]] = {
    "форма firewall": 'form[class*="firewall"], [class*="firewall"]',
    "виджет капчи": (
        'iframe[src*="hcaptcha.com"], div.h-captcha, [data-hcaptcha-widget-id], '
        'iframe[src*="recaptcha"], div.g-recaptcha, [data-sitekey], '
        '[class*="geetest"], img[src*="BotDetectCaptcha"], img[src*="Captcha.ashx"]'
    ),
    "виджет challenge": (
        'iframe[src*="challenges.cloudflare.com"], [class*="challenge"], [id*="challenge"]'
    ),
}

_MARKUP_KINDS: Final[dict[str, PageKind]] = {
    "форма firewall": "blocked",
    "виджет капчи": "challenge",
    "виджет challenge": "challenge",
}

_SUMMARIES: Final[dict[PageKind, str]] = {
    "ok": "Страница загрузилась и не похожа на проверку или блокировку.",
    "challenge": "Сайт требует проверки вместо содержимого.",
    "blocked": "Сайт ограничил доступ к содержимому.",
    "empty": "Страница пустая: текста на ней нет.",
}

_ADVICE: Final[dict[PageKind, str]] = {
    "ok": "",
    "challenge": "Пройдите проверку вручную или повторите запрос в другом профиле.",
    "blocked": "Смените IP или профиль и повторите запрос позже.",
    "empty": "Дождитесь загрузки или повторите навигацию.",
}


@dataclass(frozen=True, slots=True)
class PageState:
    """Вид страницы и признаки, на которых основан вывод."""

    kind: PageKind
    url: str | None = None
    title: str | None = None
    markers: tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        """Человекочитаемое объяснение вида страницы."""
        parts = [f"page_kind={self.kind}.", _SUMMARIES[self.kind]]
        if self.markers:
            parts.append(f"Признаки: {', '.join(self.markers)}.")
        advice = _ADVICE[self.kind]
        if advice:
            parts.append(advice)
        return " ".join(parts)

    def as_dict(self) -> dict[str, Any]:
        """Представление для ответа MCP.

        Returns:
            Словарь с видом страницы, адресом, заголовком, признаками и пояснением.
        """
        return {
            "page_kind": self.kind,
            "url": self.url,
            "title": self.title,
            "markers": list(self.markers),
            "summary": self.summary,
        }


def classify_page(
    *,
    url: str | None,
    title: str | None,
    text: str | None,
    markup: tuple[str, ...] | list[str] = (),
    http_status: int | None = None,
    captcha: CaptchaInfo | None = None,
) -> PageState:
    """Определяет вид страницы по адресу, заголовку, тексту и разметке.

    Args:
        url: адрес страницы.
        title: заголовок страницы.
        text: видимый текст страницы.
        markup: имена найденных селекторов разметки.
        http_status: код ответа основного документа, если известен.
        captcha: результат детекта капчи из browser-stealth.

    Returns:
        Вид страницы вместе с найденными признаками.
    """
    haystack = f"{url or ''}\n{title or ''}\n{text or ''}".casefold()
    detected: dict[PageKind, list[str]] = {"blocked": [], "challenge": []}
    for kind, name, pattern in _TEXT_MARKERS:
        if pattern.search(haystack):
            detected[kind].append(name)
    if http_status is not None and http_status >= 400:
        detected["blocked"].append(f"HTTP {http_status}")
    for name in markup:
        markup_kind = _MARKUP_KINDS.get(name)
        if markup_kind is not None and name not in detected[markup_kind]:
            detected[markup_kind].append(name)
    if captcha is not None and captcha.state.value != "solved":
        name = f"капча {captcha.vendor.value}"
        if name not in detected["challenge"]:
            detected["challenge"].append(name)
    elif captcha is not None:
        # Решённая капча оставляет виджет в DOM, но больше не блокирует страницу.
        detected["challenge"] = [
            name for name in detected["challenge"] if name not in _MARKUP_KINDS
        ]

    markers: list[str] = []
    for kind in ("blocked", "challenge"):
        for name in detected[kind]:
            if name not in markers:
                markers.append(name)

    if detected["blocked"]:
        return PageState("blocked", url=url, title=title, markers=tuple(markers))
    if detected["challenge"]:
        return PageState("challenge", url=url, title=title, markers=tuple(markers))
    if len(re.sub(r"\s+", " ", text or "").strip()) < EMPTY_TEXT_LIMIT:
        return PageState("empty", url=url, title=title, markers=tuple(markers))
    return PageState("ok", url=url, title=title, markers=tuple(markers))


def markup_probe_script() -> str:
    """Скрипт, возвращающий имена найденных в разметке признаков.

    Returns:
        JavaScript-выражение для ``evaluate``: массив имён совпавших селекторов.
    """
    selectors = json.dumps(MARKUP_SELECTORS, ensure_ascii=False)
    return (
        f"() => {{ const markers = {selectors};"
        " return Object.entries(markers)"
        " .filter(([, selector]) => { try { return document.querySelector(selector) !== null; }"
        " catch (error) { return false; } })"
        " .map(([name]) => name); }"
    )


__all__ = [
    "EMPTY_TEXT_LIMIT",
    "MARKUP_SELECTORS",
    "PageKind",
    "PageState",
    "classify_page",
    "markup_probe_script",
]
