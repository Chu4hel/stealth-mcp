from __future__ import annotations

import pytest
from browser_stealth import CaptchaInfo, CaptchaState, CaptchaVendor

from browser_stealth_mcp.browser.page_kind import (
    EMPTY_TEXT_LIMIT,
    PageState,
    classify_page,
    markup_probe_script,
)

AVITO_BLOCK_TEXT = (
    "Доступ ограничен: проблема с IP. Страница не загрузилась из-за проблем с IP. "
    "Как правило, это происходит, если с него идёт очень много запросов. "
    "Поставьте галочку и нажмите «Продолжить». Пройти проверку"
)


def test_avito_403_is_blocked_with_real_markers() -> None:
    state = classify_page(
        url="https://www.avito.ru/cheboksary/telefony",
        title="Доступ ограничен: проблема с IP",
        text=AVITO_BLOCK_TEXT,
        markup=("виджет капчи",),
    )

    assert state.kind == "blocked"
    assert "доступ ограничен" in state.markers
    assert "проблема с IP" in state.markers
    assert "виджет капчи" in state.markers
    assert state.summary.startswith("page_kind=blocked.")
    assert "Смените IP" in state.summary


def test_challenge_page_from_address_and_text() -> None:
    state = classify_page(
        url="https://example.com/showcaptcha?target=listing",
        title="Проверка безопасности",
        text="Подтвердите, что вы не робот, и нажмите «Продолжить».",
    )

    assert state.kind == "challenge"
    assert "проверка безопасности" in state.markers
    assert "challenge в адресе" in state.markers


def test_http_error_page_is_blocked() -> None:
    state = classify_page(
        url="https://example.com/broken",
        title="502 Bad Gateway",
        text="",
        http_status=502,
    )

    assert state.kind == "blocked"
    assert "HTTP 502" in state.markers


def test_word_captcha_in_text_is_not_a_challenge() -> None:
    state = classify_page(
        url="https://2captcha.com/demo",
        title="Captcha demo: Find out how captcha verification works",
        text="Captcha demos showcase the functionality of captcha systems.",
    )

    assert state.kind == "ok"


def test_captcha_from_library_is_a_challenge() -> None:
    info = CaptchaInfo(vendor=CaptchaVendor.HCAPTCHA, state=CaptchaState.PRESENT)
    state = classify_page(
        url="https://example.com/",
        title="Example",
        text="Some content",
        captcha=info,
    )

    assert state.kind == "challenge"
    assert "капча hcaptcha" in state.markers

    solved = CaptchaInfo(vendor=CaptchaVendor.HCAPTCHA, state=CaptchaState.SOLVED)
    resolved_page = classify_page(
        url="https://example.com/",
        title="Example",
        text="Some content",
        markup=("виджет капчи",),
        captcha=solved,
    )
    assert resolved_page.kind == "ok"
    assert resolved_page.markers == ()


def test_cloudflare_challenge_from_markup() -> None:
    state = classify_page(
        url="https://shop.test/",
        title="Just a moment...",
        text="",
        markup=("виджет challenge",),
    )

    assert state.kind == "challenge"
    assert "виджет challenge" in state.markers


def test_ordinary_page_is_ok() -> None:
    state = classify_page(
        url="https://example.com/",
        title="Example Domain",
        text="This domain is for use in illustrative examples in documents.",
    )

    assert state.kind == "ok"
    assert state.markers == ()
    assert state.as_dict() == {
        "page_kind": "ok",
        "url": "https://example.com/",
        "title": "Example Domain",
        "markers": [],
        "summary": state.summary,
    }


@pytest.mark.parametrize("text", ["", "   \n\t ", "short"])
def test_page_without_text_is_empty(text: str) -> None:
    state = classify_page(url="about:blank", title="", text=text)

    assert state.kind == "empty"


def test_summary_for_each_kind_is_explained() -> None:
    assert EMPTY_TEXT_LIMIT == 12
    assert "Пройдите проверку" in PageState("challenge").summary
    assert "Дождитесь загрузки" in PageState("empty").summary
    assert PageState("ok").summary == (
        "page_kind=ok. Страница загрузилась и не похожа на проверку или блокировку."
    )


def test_probe_script_asks_for_every_markup_marker() -> None:
    script = markup_probe_script()

    assert "querySelector" in script
    assert "firewall" in script
    assert "captcha" in script
    assert "challenge" in script
