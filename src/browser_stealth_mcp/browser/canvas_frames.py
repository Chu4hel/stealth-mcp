"""Кадры WebGL-канваса внутри кадра отрисовки и их объединение."""

from __future__ import annotations

import asyncio
import base64
import io
import uuid
from collections.abc import Sequence
from statistics import median
from typing import TYPE_CHECKING, Any, Literal, Protocol

from chutils.fs import atomic_write, ensure_dir
from chutils.time import utc_now

from browser_stealth_mcp.browser.driver import BrowserDriver, TabHandle
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError

if TYPE_CHECKING:
    from PIL import Image

_CAPTURE_SCRIPT = """
([selector, count, intervalMs]) => new Promise((resolve) => {
  const canvas = document.querySelector(selector);
  if (!canvas) { resolve({ error: "canvas-not-found" }); return; }
  const gl = canvas.getContext("webgl2") || canvas.getContext("webgl");
  if (!gl) { resolve({ error: "webgl-unavailable" }); return; }
  const proto = Object.getPrototypeOf(gl);
  const nativeDraw = proto.drawArrays;
  const frames = [];
  let lastCapture = 0;
  let finished = false;
  const finish = (payload) => {
    if (finished) return;
    finished = true;
    clearTimeout(watchdog);
    try { proto.drawArrays = nativeDraw; } catch (error) {}
    resolve(payload);
  };
  const watchdog = setTimeout(() => finish({ error: "timeout" }), 30000);
  const grab = () => {
    const w = canvas.width;
    const h = canvas.height;
    const buffer = new Uint8Array(w * h * 4);
    gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, buffer);
    const copy = document.createElement("canvas");
    copy.width = w;
    copy.height = h;
    const ctx = copy.getContext("2d");
    const image = ctx.createImageData(w, h);
    for (let y = 0; y < h; y++) {
      const row = (h - 1 - y) * w * 4;
      image.data.set(buffer.subarray(row, row + w * 4), y * w * 4);
    }
    ctx.putImageData(image, 0, 0);
    frames.push(copy.toDataURL("image/png"));
  };
  proto.drawArrays = function (...args) {
    const result = nativeDraw.apply(this, args);
    if (finished || this !== gl) return result;
    try {
      const now = performance.now();
      if (frames.length === 0 || intervalMs === 0 || now - lastCapture >= intervalMs) {
        lastCapture = now;
        grab();
        if (frames.length >= count) finish({ frames });
      }
    } catch (error) {
      finish({ error: "capture-failed" });
    }
    return result;
  };
})
"""

_ASCII_RAMP = " .:-=+*#%@"

if TYPE_CHECKING:

    class _CanvasHost(Protocol):
        settings: Settings
        _lock: asyncio.Lock
        _driver: BrowserDriver

        async def _require_page(self) -> TabHandle: ...

else:

    class _CanvasHost:
        pass


class BrowserCanvasFramesMixin(_CanvasHost):
    """Снимает кадры WebGL-канваса внутри отрисовки и отдаёт их ASCII-вид."""

    async def canvas_frames(
        self,
        *,
        selector: str,
        count: int = 8,
        interval_ms: int = 250,
        merge: Literal["none", "median"] = "median",
        ascii_width: int = 96,
    ) -> dict[str, Any]:
        """Снимает заданное число кадров WebGL-канваса.

        Кадр читается через `readPixels` сразу после `drawArrays`, поэтому снимок
        работает и там, где обычный снимок экрана отдаёт пустое изображение:
        канвас без `preserveDrawingBuffer` и с анимацией в `requestAnimationFrame`.

        Args:
            selector: CSS-селектор канваса.
            count: Сколько кадров снять, от 1 до 32.
            interval_ms: Минимальный интервал между кадрами в миллисекундах.
            merge: `median` объединяет кадры медианой, `none` отключает объединение.
            ascii_width: Ширина ASCII-представления объединённого кадра.

        Returns:
            Число кадров, размер канваса, пути к файлам и ASCII-вид кадра.
        """
        if not 1 <= count <= 32:
            raise BrowserMcpError("count должен быть от 1 до 32.")
        if not 0 <= interval_ms <= 5000:
            raise BrowserMcpError("interval_ms должен быть от 0 до 5000.")
        if not 8 <= ascii_width <= 240:
            raise BrowserMcpError("ascii_width должен быть от 8 до 240.")
        from browser_stealth_mcp.browser.factory import supports

        if not supports(self.settings.browser_backend, "canvas_frames"):
            raise BrowserMcpError(
                f"Бэкенд «{self.settings.browser_backend}» не поддерживает кадры WebGL-канваса."
            )
        async with self._lock, translate_errors("снимок кадров канваса"):
            page = await self._require_page()
            payload = await self._driver.evaluate(
                page, _CAPTURE_SCRIPT, [selector, count, interval_ms]
            )
        data = _decode_frames(payload, selector)
        from PIL import Image

        images = [Image.open(io.BytesIO(item)) for item in data]
        merged = _median_image(images) if merge == "median" and len(images) > 1 else images[-1]
        directory = self.settings.effective_screenshot_dir
        ensure_dir(directory)
        stamp = utc_now().strftime("%Y%m%dT%H%M%S%fZ")
        prefix = f"{stamp}-{uuid.uuid4().hex[:8]}"
        paths = []
        for index, image in enumerate([*images, merged]):
            path = directory / f"{prefix}-{index}.png"
            atomic_write(path, _png_bytes(image), mode="wb")
            paths.append(str(path))
        return {
            "selector": selector,
            "frames": len(images),
            "size": [merged.width, merged.height],
            "merge": merge if len(images) > 1 else "none",
            "paths": paths,
            "ascii": _ascii_art(merged, ascii_width),
        }


def _png_bytes(image: Image.Image) -> bytes:
    """Кодирует изображение в PNG.

    Args:
        image: Изображение в любом режиме.

    Returns:
        Содержимое PNG-файла.
    """
    stream = io.BytesIO()
    image.convert("RGB").save(stream, format="PNG")
    return stream.getvalue()


def _decode_frames(payload: Any, selector: str) -> list[bytes]:
    """Достаёт PNG-кадры из ответа страницы.

    Args:
        payload: Ответ JavaScript-снимка.
        selector: CSS-селектор канваса для текста ошибки.

    Returns:
        Список PNG-кадров.

    Raises:
        BrowserMcpError: страница вернула ошибку или пустой результат.
    """
    if not isinstance(payload, dict):
        raise BrowserMcpError("Страница вернула неожиданный ответ при снимке кадров.")
    error = payload.get("error")
    if error == "canvas-not-found":
        raise BrowserMcpError(f"Канвас «{selector}» не найден.")
    if error == "webgl-unavailable":
        raise BrowserMcpError(f"Канвас «{selector}» не использует WebGL.")
    if error == "timeout":
        raise BrowserMcpError("Кадр канваса не отрисовался за отведённое время.")
    if error == "capture-failed":
        raise BrowserMcpError(f"Не удалось прочитать пиксели канваса «{selector}».")
    raw = payload.get("frames")
    if not isinstance(raw, list) or not raw:
        raise BrowserMcpError("Страница не вернула ни одного кадра.")
    frames = []
    for item in raw:
        if not isinstance(item, str) or "," not in item:
            raise BrowserMcpError("Страница вернула кадр неизвестного формата.")
        frames.append(base64.b64decode(item.split(",", 1)[1]))
    return frames


def _median_image(images: Sequence[Image.Image]) -> Image.Image:
    """Считает поэлементную медиану набора изображений.

    Args:
        images: Кадры одинакового размера.

    Returns:
        Изображение из медианных значений по каждому каналу.
    """
    from PIL import Image

    size = images[0].size
    channels = []
    for number in range(3):
        planes = [image.convert("RGB").getchannel(number).tobytes() for image in images]
        merged = bytes(int(median(values)) for values in zip(*planes, strict=False))
        channels.append(Image.frombytes("L", size, merged))
    return Image.merge("RGB", channels)


def _ascii_art(image: Image.Image, width: int) -> str:
    """Превращает изображение в ASCII-представление.

    Args:
        image: Исходное изображение.
        width: Ширина результата в символах.

    Returns:
        Многострочный текст, где символами закодирована яркость.
    """
    from PIL import Image

    ratio = image.height / max(image.width, 1)
    height = max(1, round(width * ratio * 0.5))
    small = image.convert("L").resize((width, height), Image.Resampling.BOX)
    pixels = small.tobytes()
    ramp = len(_ASCII_RAMP) - 1
    lines = []
    for row in range(height):
        chunk = pixels[row * width : (row + 1) * width]
        lines.append("".join(_ASCII_RAMP[(255 - value) * ramp // 255] for value in chunk))
    return "\n".join(lines)


__all__ = ["BrowserCanvasFramesMixin"]
