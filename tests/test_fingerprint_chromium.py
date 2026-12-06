from __future__ import annotations

from pathlib import Path

import pytest

from browser_stealth_mcp.browser import fingerprint_chromium as module
from browser_stealth_mcp.config.settings import Settings
from browser_stealth_mcp.core.errors import BrowserMcpError


def _settings(**overrides: object) -> Settings:
    return Settings(_env_file=None, **overrides)  # type: ignore[arg-type]


def test_missing_build_reports_install_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        module,
        "discover_fingerprint_chromium_executable",
        lambda custom_path: None,
    )

    with pytest.raises(BrowserMcpError, match="--install-fingerprint-chromium"):
        module.fingerprint_chromium_executable(_settings(fingerprint_chromium=True))


def test_discovered_executable_is_returned(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    executable = tmp_path / "chrome.exe"
    executable.write_text("", encoding="utf-8")
    monkeypatch.setattr(
        module,
        "discover_fingerprint_chromium_executable",
        lambda custom_path: str(executable),
    )

    found = module.fingerprint_chromium_executable(_settings(fingerprint_chromium_path=executable))

    assert found == executable


def test_args_include_seed_timezone_and_locale() -> None:
    settings = _settings(
        session_seed=42,
        timezone_id="Europe/Berlin",
        locale="de-DE",
    )

    args = module.fingerprint_chromium_args(settings)

    assert "--fingerprint=42" in args
    assert "--timezone=Europe/Berlin" in args
    assert "--lang=de-DE" in args
