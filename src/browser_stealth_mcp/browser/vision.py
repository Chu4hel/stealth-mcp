"""Локальное распознавание текста на снимке страницы."""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass
from importlib import import_module
from io import BytesIO
from typing import TYPE_CHECKING, Any

from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.contracts import VisionRegion
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:
    from browser_stealth_mcp.browser.driver import ScreenshotSource


@dataclass(frozen=True, slots=True)
class VisionMatch:
    """Распознанный текст и его прямоугольник в координатах снимка."""

    x: int
    y: int
    width: int
    height: int
    confidence: float
    text: str


class VisionLocator:
    """Ищет текст через Pillow и локальный Tesseract без сетевых запросов."""

    def __init__(self, settings: Settings) -> None:
        """Сохраняет настройки визуального fallback.

        Args:
            settings: Настройки сервера с флагом OCR и путём к Tesseract.
        """
        self._settings = settings

    async def locate_text(
        self,
        page: ScreenshotSource,
        text: str,
        region: VisionRegion | None,
        min_confidence: float,
    ) -> VisionMatch:
        """Находит текст на текущем снимке страницы.

        Args:
            page: Страница для снятия видимой области экрана.
            text: Искомый фрагмент текста.
            region: Область cropping в пикселях или None для всего снимка.
            min_confidence: Минимальная уверенность OCR в диапазоне от 0 до 1.

        Returns:
            Прямоугольник верхнего левого угла, размер, уверенность и распознанный текст.

        Raises:
            BrowserMcpError: Если OCR отключён, не настроен, изображение или регион
                некорректны, либо подходящий текст не найден.
        """
        target = " ".join(text.split()).casefold()
        if not target:
            raise BrowserMcpError("Искомый текст для визуального поиска не может быть пустым.")
        if not 0 <= min_confidence <= 1:
            raise BrowserMcpError("Минимальная уверенность OCR должна быть от 0 до 1.")
        if not self._settings.vision_fallback:
            raise BrowserMcpError("Визуальный fallback отключён настройками сервера.")
        executable = self._settings.tesseract_executable
        if executable is None or not executable.is_file():
            raise BrowserMcpError("Не настроен исполняемый файл Tesseract для визуального поиска.")
        screenshot = await page.screenshot(type="png", full_page=False)
        from PIL import Image, UnidentifiedImageError

        try:
            with Image.open(BytesIO(screenshot)) as source:
                source.load()
                image = source.convert("RGB")
        except (UnidentifiedImageError, OSError, ValueError) as exc:
            raise BrowserMcpError("Не удалось обработать снимок страницы для OCR.") from exc
        if region is None:
            cropped = image
        else:
            if region.x + region.width > image.width or region.y + region.height > image.height:
                raise BrowserMcpError("Область визуального поиска выходит за границы снимка.")
            cropped = image.crop(
                (region.x, region.y, region.x + region.width, region.y + region.height)
            )
        pytesseract = import_module("pytesseract")
        pytesseract.pytesseract.tesseract_cmd = str(executable)
        try:
            data = await asyncio.to_thread(
                pytesseract.image_to_data,
                cropped,
                lang="eng",
                config="--psm 11",
                output_type=pytesseract.Output.DICT,
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise BrowserMcpError("Исполняемый файл Tesseract не найден.") from exc
        except pytesseract.TesseractError as exc:
            raise BrowserMcpError("Tesseract не смог распознать текст на снимке.") from exc
        except OSError as exc:
            raise BrowserMcpError("Не удалось запустить локальный Tesseract.") from exc
        offset_x = region.x if region is not None else 0
        offset_y = region.y if region is not None else 0
        match = self._find_match(data, target, min_confidence, offset_x, offset_y)
        if match is None:
            raise BrowserMcpError("Искомый текст не найден на снимке страницы.")
        return match

    def close(self) -> None:
        """Освобождает ресурсы локального OCR.

        Returns:
            None; дополнительных ресурсов для освобождения нет.
        """

    @staticmethod
    def _find_match(
        data: dict[str, Any],
        target: str,
        min_confidence: float,
        offset_x: int,
        offset_y: int,
    ) -> VisionMatch | None:
        words: list[tuple[int, int, int, int, float, str, tuple[object, ...]]] = []
        texts = data.get("text", [])
        lefts = data.get("left", [])
        tops = data.get("top", [])
        widths = data.get("width", [])
        heights = data.get("height", [])
        confidences = data.get("conf", [])
        if not all(
            isinstance(values, list)
            for values in (texts, lefts, tops, widths, heights, confidences)
        ):
            raise BrowserMcpError("Tesseract вернул некорректные данные OCR.")
        size = min(len(values) for values in (texts, lefts, tops, widths, heights, confidences))
        for index in range(size):
            raw_text = texts[index]
            if not isinstance(raw_text, str) or not raw_text.strip():
                continue
            try:
                left = int(lefts[index])
                top = int(tops[index])
                width = int(widths[index])
                height = int(heights[index])
                confidence = float(confidences[index])
            except (TypeError, ValueError, OverflowError) as exc:
                raise BrowserMcpError("Tesseract вернул некорректные данные OCR.") from exc
            if confidence < 0 or confidence > 100:
                continue
            normalized_confidence = confidence / 100
            if normalized_confidence < min_confidence:
                continue
            line = tuple(
                data.get(key, [])[index]
                if isinstance(data.get(key, []), list) and index < len(data[key])
                else index
                for key in ("block_num", "par_num", "line_num")
            )
            words.append((left, top, width, height, normalized_confidence, raw_text.strip(), line))
        words.sort(key=lambda word: (word[6], word[1], word[0]))
        index = 0
        while index < len(words):
            line_key = words[index][6]
            end = index + 1
            while end < len(words) and words[end][6] == line_key:
                end += 1
            match = VisionLocator._match_line(words[index:end], target, offset_x, offset_y)
            if match is not None:
                return match
            index = end
        return None

    @staticmethod
    def _match_line(
        words: list[tuple[int, int, int, int, float, str, tuple[object, ...]]],
        target: str,
        offset_x: int,
        offset_y: int,
    ) -> VisionMatch | None:
        for start in range(len(words)):
            combined: list[str] = []
            selected: list[tuple[int, int, int, int, float, str, tuple[object, ...]]] = []
            for end in range(start, len(words)):
                selected.append(words[end])
                combined.append(words[end][5])
                normalized = " ".join(" ".join(combined).split()).casefold()
                if normalized != target and target not in normalized:
                    continue
                left = min(word[0] for word in selected)
                top = min(word[1] for word in selected)
                right = max(word[0] + word[2] for word in selected)
                bottom = max(word[1] + word[3] for word in selected)
                confidence = math.fsum(word[4] for word in selected) / len(selected)
                return VisionMatch(
                    x=offset_x + left,
                    y=offset_y + top,
                    width=right - left,
                    height=bottom - top,
                    confidence=confidence,
                    text=" ".join(combined),
                )
        return None


__all__ = ["VisionLocator", "VisionMatch"]
