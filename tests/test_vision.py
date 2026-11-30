from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any

import PIL.Image
import pytesseract
import pytest

from browser_stealth_mcp.browser.vision import VisionLocator
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError


class FakePage:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.calls: list[dict[str, Any]] = []

    async def screenshot(self, **kwargs: Any) -> bytes:
        self.calls.append(kwargs)
        return self.data


def _page(data: bytes) -> Any:
    return FakePage(data)


def _png(width: int = 100, height: int = 80) -> bytes:
    output = BytesIO()
    PIL.Image.new("RGB", (width, height), "white").save(output, format="PNG")
    return output.getvalue()


def _ocr_data(*words: tuple[str, int, int, int, int, float]) -> dict[str, list[Any]]:
    return {
        "text": [word[0] for word in words],
        "left": [word[1] for word in words],
        "top": [word[2] for word in words],
        "width": [word[3] for word in words],
        "height": [word[4] for word in words],
        "conf": [word[5] for word in words],
        "block_num": [1] * len(words),
        "par_num": [1] * len(words),
        "line_num": [1] * len(words),
    }


@pytest.fixture
def vision_settings(tmp_path: Path) -> Settings:
    executable = tmp_path / "tesseract.exe"
    executable.write_bytes(b"fake")
    return Settings(
        _env_file=None,
        state_dir=tmp_path / "state",
        vision_fallback=True,
        tesseract_executable=executable,
    )


async def test_locate_text_crops_region_and_returns_page_coordinates(
    vision_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = _page(_png())
    captured: dict[str, Any] = {}

    def fake_ocr(image: PIL.Image.Image, **kwargs: Any) -> dict[str, list[Any]]:
        captured["size"] = image.size
        captured["kwargs"] = kwargs
        return _ocr_data(("Hello", 2, 3, 10, 8, 92))

    monkeypatch.setattr(pytesseract, "image_to_data", fake_ocr)
    monkeypatch.setattr(
        pytesseract.pytesseract,
        "tesseract_cmd",
        str(vision_settings.tesseract_executable),
    )

    match = await VisionLocator(vision_settings).locate_text(
        page,
        "hello",
        VisionRegion(x=10, y=20, width=30, height=40),
        0.6,
    )

    assert captured["size"] == (30, 40)
    assert captured["kwargs"]["output_type"] == pytesseract.Output.DICT
    assert page.calls == [{"type": "png", "full_page": False}]
    assert (match.x, match.y, match.width, match.height) == (12, 23, 10, 8)
    assert match.confidence == pytest.approx(0.92)
    assert match.text == "Hello"


async def test_locate_text_joins_words_and_averages_confidence(
    vision_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        pytesseract,
        "image_to_data",
        lambda image, **kwargs: _ocr_data(
            ("Hello", 5, 10, 20, 12, 90),
            ("world", 30, 10, 25, 12, 80),
        ),
    )

    match = await VisionLocator(vision_settings).locate_text(
        _page(_png()),
        "HELLO WORLD",
        None,
        0.6,
    )

    assert (match.x, match.y, match.width, match.height) == (5, 10, 50, 12)
    assert match.confidence == pytest.approx(0.85)
    assert match.text == "Hello world"


async def test_locate_text_rejects_low_confidence_and_missing_text(
    vision_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        pytesseract,
        "image_to_data",
        lambda image, **kwargs: _ocr_data(("Hello", 0, 0, 10, 10, 20)),
    )
    locator = VisionLocator(vision_settings)

    with pytest.raises(BrowserMcpError, match="не найден"):
        await locator.locate_text(_page(_png()), "Hello", None, 0.6)
    with pytest.raises(BrowserMcpError, match="не найден"):
        await locator.locate_text(_page(_png()), "Absent", None, 0.1)


async def test_locate_text_requires_opt_in_and_tesseract(tmp_path: Path) -> None:
    disabled = Settings(_env_file=None, state_dir=tmp_path, vision_fallback=False)
    missing = Settings(_env_file=None, state_dir=tmp_path, vision_fallback=True)
    page = _page(_png())

    with pytest.raises(BrowserMcpError, match="отключён"):
        await VisionLocator(disabled).locate_text(page, "text", None, 0.6)
    with pytest.raises(BrowserMcpError, match="Tesseract"):
        await VisionLocator(missing).locate_text(page, "text", None, 0.6)


async def test_locate_text_rejects_out_of_bounds_region(vision_settings: Settings) -> None:
    with pytest.raises(BrowserMcpError, match="выходит"):
        await VisionLocator(vision_settings).locate_text(
            _page(_png()),
            "text",
            VisionRegion(x=90, y=70, width=20, height=20),
            0.6,
        )


async def test_locate_text_wraps_tesseract_and_image_errors(
    vision_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_ocr(image: PIL.Image.Image, **kwargs: Any) -> dict[str, list[Any]]:
        raise pytesseract.TesseractError(1, "failure")

    monkeypatch.setattr(pytesseract, "image_to_data", fail_ocr)
    locator = VisionLocator(vision_settings)

    with pytest.raises(BrowserMcpError, match="Tesseract"):
        await locator.locate_text(_page(_png()), "text", None, 0.6)
    with pytest.raises(BrowserMcpError, match="снимок"):
        await locator.locate_text(_page(b"not an image"), "text", None, 0.6)
    assert locator.close() is None


async def test_locate_text_validates_query_and_confidence(vision_settings: Settings) -> None:
    locator = VisionLocator(vision_settings)
    page = _page(_png())

    with pytest.raises(BrowserMcpError, match="пустым"):
        await locator.locate_text(page, " ", None, 0.6)
    with pytest.raises(BrowserMcpError, match="уверенность"):
        await locator.locate_text(page, "text", None, 1.1)
