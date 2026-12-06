from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from browser_stealth_mcp.config.settings import Settings


def test_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BROWSER_STEALTH_MCP_STATE_DIR", str(tmp_path))
    settings = Settings()

    assert settings.headless is True
    assert settings.humanize is True
    assert settings.allow_evaluate is False
    assert settings.allowed_domains == ()
    assert settings.effective_profile_dir == tmp_path / "profiles" / "default"
    assert settings.effective_screenshot_dir == tmp_path / "screenshots"
    assert settings.effective_task_queue_db_path == tmp_path / "tasks.sqlite3"
    assert settings.connection_mode == "launch"
    assert settings.expose_cdp is True
    assert settings.dialog_default_action == "dismiss"
    assert settings.proxy_geo_align is False
    assert settings.proxy_geo_online is False
    assert settings.fingerprint_chromium is False


def test_dialog_default_action_rejects_unknown_value() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, dialog_default_action="ignore")


def test_missing_fingerprint_chromium_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="fingerprint-chromium"):
        Settings(_env_file=None, fingerprint_chromium_path=tmp_path / "missing")


def test_fingerprint_chromium_path_accepts_existing_directory(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        fingerprint_chromium=True,
        fingerprint_chromium_path=tmp_path,
    )

    assert settings.fingerprint_chromium is True
    assert settings.fingerprint_chromium_path == tmp_path


def test_sequences_are_parsed_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "BROWSER_STEALTH_MCP_ALLOWED_DOMAINS",
        '["Example.COM", "https://api.example.org", "example.com"]',
    )
    monkeypatch.setenv(
        "BROWSER_STEALTH_MCP_EXTRA_BROWSER_ARGS",
        '["--disable-dev-shm-usage", "--no-first-run"]',
    )

    settings = Settings()

    assert settings.allowed_domains == ("example.com", "api.example.org")
    assert settings.extra_browser_args == ("--disable-dev-shm-usage", "--no-first-run")


def test_comma_separated_sequences_are_supported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BROWSER_STEALTH_MCP_ALLOWED_DOMAINS", "example.com, sub.example.org")

    assert Settings().allowed_domains == ("example.com", "sub.example.org")


def test_missing_browser_executable_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        Settings(browser_executable=tmp_path / "missing.exe")


def test_connection_and_proxy_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("BROWSER_STEALTH_MCP_CONNECTION_MODE", "auto")
    monkeypatch.setenv("BROWSER_STEALTH_MCP_CDP_ENDPOINT", "http://127.0.0.1:9222")
    monkeypatch.setenv("BROWSER_STEALTH_MCP_PROXY_SERVER", "http://user:secret@proxy.local:8080")
    monkeypatch.setenv(
        "BROWSER_STEALTH_MCP_ATTACH_PROFILE_DIRS",
        f'["{tmp_path.as_posix()}/one", "{tmp_path.as_posix()}/two"]',
    )

    settings = Settings()

    assert settings.connection_mode == "auto"
    assert settings.cdp_endpoint == "http://127.0.0.1:9222"
    assert settings.proxy_server is not None
    assert "secret" not in repr(settings.proxy_server)
    assert settings.attach_profile_dirs == (tmp_path / "one", tmp_path / "two")
