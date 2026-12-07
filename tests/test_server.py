from __future__ import annotations

import asyncio

from browser_stealth_mcp.mcp.server import create_server


def test_expected_tools_are_registered() -> None:
    tools = asyncio.run(create_server().list_tools())
    names = {tool.name for tool in tools}

    assert names == {
        "browser_launch",
        "browser_close",
        "browser_status",
        "browser_navigate",
        "browser_page_kind",
        "browser_cookies_get",
        "browser_cookies_set",
        "browser_storage_get",
        "browser_storage_set",
        "browser_snapshot",
        "browser_find",
        "browser_click",
        "browser_type",
        "browser_press",
        "browser_select",
        "browser_scroll",
        "browser_wait",
        "browser_text",
        "browser_extract",
        "browser_screenshot",
        "browser_tab_new",
        "browser_tabs",
        "browser_tab_select",
        "browser_tab_close",
        "browser_back",
        "browser_forward",
        "browser_reload",
        "browser_evaluate",
        "browser_profile_save",
        "browser_profile_load",
        "browser_task_submit",
        "browser_task_get",
        "browser_task_result",
        "browser_task_cancel",
        "browser_task_list",
        "browser_queue_status",
        "browser_assert",
        "browser_upload",
        "browser_download",
        "browser_canvas_frames",
        "browser_dialog_handle",
        "browser_frame_select",
        "browser_hover",
        "browser_drag",
        "browser_drag_offset",
        "browser_captcha_detect",
        "browser_captcha_solve_turnstile",
        "browser_locator_resolve",
        "browser_vision_locate",
        "browser_search",
        "browser_links",
        "browser_scenario_validate",
        "browser_scenario_run",
        "browser_scenario_get",
        "browser_scenario_replay",
        "browser_traces",
        "browser_trace_get",
        "browser_metrics",
        "browser_parallel_run",
        "browser_parallel_get",
    }


def test_read_only_tool_annotations() -> None:
    tools = asyncio.run(create_server().list_tools())
    snapshot = next(tool for tool in tools if tool.name == "browser_snapshot")

    assert snapshot.annotations is not None
    assert snapshot.annotations.read_only_hint is True


def test_core_actions_expose_fallback_locators() -> None:
    tools = {tool.name: tool for tool in asyncio.run(create_server().list_tools())}

    for name in (
        "browser_click",
        "browser_type",
        "browser_press",
        "browser_select",
        "browser_wait",
    ):
        properties = tools[name].input_schema["properties"]
        assert "fallback_locator" in properties
    assert {"dialog_action", "dialog_text"} <= set(
        tools["browser_click"].input_schema["properties"]
    )
