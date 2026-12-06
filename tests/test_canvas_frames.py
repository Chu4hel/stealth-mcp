"""Тесты кадров WebGL-канваса через Playwright."""

from __future__ import annotations

import asyncio
from base64 import b64encode
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from browser_stealth_mcp.browser.canvas_frames import BrowserCanvasFramesMixin
from browser_stealth_mcp.core.errors import BrowserMcpError


class _CanvasHost(BrowserCanvasFramesMixin):
    def __init__(self, *, backend: str, payload: Any, directory: Path) -> None:
        self.settings = SimpleNamespace(browser_backend=backend, effective_screenshot_dir=directory)
        self._lock = asyncio.Lock()
        self._driver = SimpleNamespace(evaluate=AsyncMock(return_value=payload))
        self._page = object()

    async def _require_page(self) -> Any:
        return self._page


def _frame_payload(*colors: tuple[int, int, int]) -> dict[str, Any]:
    frames = []
    for color in colors:
        stream = BytesIO()
        Image.new("RGB", (8, 4), color).save(stream, format="PNG")
        frames.append("data:image/png;base64," + b64encode(stream.getvalue()).decode("ascii"))
    return {"frames": frames}


async def test_canvas_frames_merges_by_median_and_writes_files(tmp_path: Path) -> None:
    host = _CanvasHost(
        backend="playwright",
        payload=_frame_payload((0, 0, 0), (255, 255, 255), (10, 10, 10)),
        directory=tmp_path,
    )

    result = await host.canvas_frames(selector="#wavy-canvas", count=3, interval_ms=0)

    assert result["frames"] == 3
    assert result["size"] == [8, 4]
    assert result["merge"] == "median"
    assert len(result["paths"]) == 4
    assert all(Path(path).exists() for path in result["paths"])
    assert result["ascii"].count("\n") >= 1
    script = host._driver.evaluate.await_args.args[1]
    assert "readPixels" in script and "drawArrays" in script


async def test_canvas_frames_reports_page_errors(tmp_path: Path) -> None:
    host = _CanvasHost(
        backend="playwright", payload={"error": "canvas-not-found"}, directory=tmp_path
    )

    with pytest.raises(BrowserMcpError, match="не найден"):
        await host.canvas_frames(selector="#missing")


async def test_canvas_frames_rejects_bad_arguments_and_backend(tmp_path: Path) -> None:
    host = _CanvasHost(backend="playwright", payload=_frame_payload((1, 2, 3)), directory=tmp_path)
    with pytest.raises(BrowserMcpError, match="count"):
        await host.canvas_frames(selector="#canvas", count=0)

    nodriver = _CanvasHost(backend="nodriver", payload={}, directory=tmp_path)
    with pytest.raises(BrowserMcpError, match="nodriver"):
        await nodriver.canvas_frames(selector="#canvas")
