from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def test_stdio_server_lists_tools_and_calls_status() -> None:
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as state_dir:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "browser_stealth_mcp"],
            cwd=str(root),
            env={"BROWSER_STEALTH_MCP_STATE_DIR": state_dir},
        )
        with tempfile.TemporaryFile(mode="w+", encoding="utf-8") as errlog:
            async with (
                stdio_client(params, errlog=errlog) as (read, write),
                ClientSession(read, write) as session,
            ):
                initialized = await session.initialize()
                tools = await session.list_tools()
                status = await session.call_tool("browser_status", {})
                queue_status = await session.call_tool("browser_queue_status", {})
                submitted = await session.call_tool("browser_task_submit", {"operation": "status"})
                task_id = str(submitted.structured_content["task_id"])
                for _ in range(100):
                    task_status = await session.call_tool("browser_task_get", {"task_id": task_id})
                    if task_status.structured_content["status"] == "completed":
                        break
                    await asyncio.sleep(0.01)

    assert initialized.server_info.name == "browser-stealth"
    assert len(tools.tools) == 51
    assert not status.is_error
    assert not queue_status.is_error
    assert not submitted.is_error
    assert task_status.structured_content["status"] == "completed"
