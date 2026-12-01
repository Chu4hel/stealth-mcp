"""Снимки экрана: заморозка анимаций и обрезка по элементу."""

from __future__ import annotations

import asyncio
import uuid
from typing import TYPE_CHECKING, Literal, Protocol

from chutils.fs import atomic_write, ensure_dir
from chutils.time import utc_now

from browser_stealth_mcp.browser.driver import BrowserDriver, Clip, TabHandle
from browser_stealth_mcp.browser.errors import translate_errors
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError
from browser_stealth_mcp.core.models import Screenshot

_FREEZE_SCRIPT = """
(() => {
  if (window.__bsmFreeze) return true;
  const paused = [];
  if (document.getAnimations) {
    for (const animation of document.getAnimations()) {
      try {
        if (animation.playState === "running") {
          animation.pause();
          paused.push(animation);
        }
      } catch (error) {}
    }
  }
  const queue = [];
  const nativeRaf = window.requestAnimationFrame.bind(window);
  window.__bsmFreeze = {
    raf: nativeRaf,
    caf: window.cancelAnimationFrame.bind(window),
    paused: paused,
    queue: queue,
  };
  window.requestAnimationFrame = (callback) => {
    queue.push(callback);
    return 0;
  };
  window.cancelAnimationFrame = () => {};
  return true;
})()
"""

_THAW_SCRIPT = """
(() => {
  const saved = window.__bsmFreeze;
  if (!saved) return false;
  window.requestAnimationFrame = saved.raf;
  window.cancelAnimationFrame = saved.caf;
  for (const animation of saved.paused) {
    try { animation.play(); } catch (error) {}
  }
  const pending = saved.queue.splice(0);
  delete window.__bsmFreeze;
  for (const callback of pending) {
    saved.raf(callback);
  }
  return true;
})()
"""

_CLIP_SCRIPT = """
(selector) => {
  const element = document.querySelector(selector);
  if (!element) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width < 1 || rect.height < 1) return null;
  const pad = 2;
  const root = document.documentElement;
  const x = Math.max(0, rect.left + window.scrollX - pad);
  const y = Math.max(0, rect.top + window.scrollY - pad);
  const right = Math.min(root.scrollWidth, rect.right + window.scrollX + pad);
  const bottom = Math.min(root.scrollHeight, rect.bottom + window.scrollY + pad);
  return {
    x: x,
    y: y,
    width: Math.max(1, right - x),
    height: Math.max(1, bottom - y),
  };
}
"""

if TYPE_CHECKING:

    class _ScreenshotHost(Protocol):
        settings: Settings
        _lock: asyncio.Lock
        _driver: BrowserDriver

        async def _require_page(self) -> TabHandle: ...

else:

    class _ScreenshotHost:
        pass


class BrowserScreenshotMixin(_ScreenshotHost):
    """Снимает экран страницы или отдельного элемента."""

    async def screenshot(
        self,
        *,
        full_page: bool,
        image_format: Literal["png", "jpeg"],
        selector: str | None = None,
        freeze: bool = False,
    ) -> Screenshot:
        """Снимает экран страницы или отдельного элемента.

        Args:
            full_page: снимать страницу целиком.
            image_format: формат изображения.
            selector: CSS-селектор элемента, по которому обрезать снимок.
            freeze: приостановить анимации на время снимка.

        Returns:
            Снимок экрана и путь к сохранённой копии.
        """
        async with self._lock, translate_errors("снимок экрана"):
            page = await self._require_page()
            frozen = False
            if freeze:
                frozen = bool(await self._driver.evaluate(page, _FREEZE_SCRIPT))
            try:
                clip: Clip | None = None
                if selector is not None:
                    clip = await _element_clip(self._driver, page, selector)
                    full_page = True
                data = await self._driver.screenshot(
                    page, full_page=full_page, image_format=image_format, clip=clip
                )
            finally:
                if frozen:
                    await self._driver.evaluate(page, _THAW_SCRIPT)
            directory = self.settings.effective_screenshot_dir
            ensure_dir(directory)
            timestamp = utc_now().strftime("%Y%m%dT%H%M%S%fZ")
            path = directory / f"{timestamp}-{uuid.uuid4().hex[:8]}.{image_format}"
            atomic_write(path, data, mode="wb")
            return Screenshot(data=data, image_format=image_format, path=path)


async def _element_clip(driver: BrowserDriver, page: TabHandle, selector: str) -> Clip:
    """Возвращает прямоугольник элемента в координатах документа.

    Args:
        driver: драйвер браузера.
        page: вкладка браузера.
        selector: CSS-селектор элемента.

    Returns:
        Кортеж (x, y, width, height) в координатах документа.

    Raises:
        BrowserMcpError: элемент не найден или не имеет размеров.
    """
    clip = await driver.evaluate(page, _CLIP_SCRIPT, selector)
    if not isinstance(clip, dict):
        raise BrowserMcpError(f"Элемент «{selector}» не найден или не имеет размеров.")
    try:
        return (
            float(clip["x"]),
            float(clip["y"]),
            float(clip["width"]),
            float(clip["height"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise BrowserMcpError(f"Не удалось определить область элемента «{selector}».") from exc
