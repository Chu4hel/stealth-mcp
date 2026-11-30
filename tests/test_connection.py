from __future__ import annotations

from pathlib import Path

import pytest

from browser_stealth_mcp.browser import connection
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


def test_parse_cdp_endpoint_normalizes_ipv6() -> None:
    endpoint = connection.parse_cdp_endpoint("http://[::1]:9222/")

    assert endpoint.host == "::1"
    assert endpoint.port == 9222
    assert endpoint.url == "http://[::1]:9222"


def test_parse_cdp_endpoint_rejects_remote_by_default() -> None:
    with pytest.raises(BrowserMcpError, match="Удалённый CDP"):
        connection.parse_cdp_endpoint("http://192.168.1.10:9222")


def test_parse_cdp_endpoint_rejects_credentials_and_paths() -> None:
    with pytest.raises(BrowserMcpError):
        connection.parse_cdp_endpoint("http://user:secret@127.0.0.1:9222/json")
    with pytest.raises(BrowserMcpError):
        connection.parse_cdp_endpoint("http://127.0.0.1:9222/json")


async def test_discover_explicit_endpoint_does_not_scan_profiles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected_scan(profile_dir: Path) -> tuple[str, int] | None:
        raise AssertionError(f"Профиль не должен сканироваться: {profile_dir}")

    monkeypatch.setattr(connection, "discover_active_cdp_endpoint", unexpected_scan)
    settings = Settings(cdp_endpoint="127.0.0.1:9333", profile_search_roots=())

    endpoint = await connection.discover_cdp_endpoint(settings)

    assert endpoint is not None
    assert endpoint.url == "http://127.0.0.1:9333"


async def test_discover_endpoint_from_project_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    profile = tmp_path / "project" / "profiles" / "work"
    default = profile / "Default"
    default.mkdir(parents=True)
    (default / "DevToolsActivePort").write_text("9222\n", encoding="utf-8")
    ignored = tmp_path / "project" / "node_modules" / "ignored"
    ignored.mkdir(parents=True)
    (ignored / "DevToolsActivePort").write_text("9333\n", encoding="utf-8")

    def discover(profile_dir: Path) -> tuple[str, int] | None:
        return ("127.0.0.1", 9222) if profile_dir == profile else None

    monkeypatch.setattr(connection, "discover_active_cdp_endpoint", discover)
    settings = Settings(
        profile_search_roots=(tmp_path / "project",),
        profile_search_depth=4,
    )

    endpoint = await connection.discover_cdp_endpoint(settings)

    assert endpoint is not None
    assert endpoint.profile_dir == profile
    assert endpoint.port == 9222
