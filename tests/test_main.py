from __future__ import annotations

import runpy
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from browser_stealth_mcp import __main__ as cli_module
from browser_stealth_mcp.config.settings import Settings


@pytest.fixture
def cli(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    settings = Settings(_env_file=None, log_level="DEBUG")
    logger = Mock()
    server = Mock()
    server.list_tools = AsyncMock(
        return_value=[
            SimpleNamespace(name="browser_hover"),
            SimpleNamespace(name="browser_search"),
        ]
    )
    load_settings = Mock(return_value=settings)
    create_server = Mock(return_value=server)
    setup_logger = Mock(return_value=logger)
    monkeypatch.setattr(cli_module, "load_settings", load_settings)
    monkeypatch.setattr(cli_module, "create_server", create_server)
    monkeypatch.setattr(cli_module, "setup_logger", setup_logger)
    return SimpleNamespace(
        settings=settings,
        logger=logger,
        server=server,
        load_settings=load_settings,
        create_server=create_server,
        setup_logger=setup_logger,
    )


def test_check_forwards_env_file_and_logs_registered_tools(cli: SimpleNamespace) -> None:
    cli_module.main(["--env-file", "config/test.env", "--check"])

    cli.load_settings.assert_called_once_with("config/test.env")
    cli.setup_logger.assert_called_once_with(
        "browser_stealth_mcp.__main__",
        file_logging=False,
    )
    cli.logger.setLevel.assert_called_once_with("DEBUG")
    cli.create_server.assert_called_once_with(cli.settings)
    cli.server.list_tools.assert_awaited_once_with()
    cli.server.run.assert_not_called()
    assert cli.logger.info.call_args_list == [
        call("Конфигурация корректна. Зарегистрировано инструментов: %d", 2),
        call("MCP tool: %s", "browser_hover"),
        call("MCP tool: %s", "browser_search"),
    ]


def test_stdio_mode_uses_default_env_file_and_runs_server(cli: SimpleNamespace) -> None:
    cli_module.main([])

    cli.load_settings.assert_called_once_with(None)
    cli.setup_logger.assert_called_once_with(
        "browser_stealth_mcp.__main__",
        file_logging=False,
    )
    cli.logger.setLevel.assert_called_once_with("DEBUG")
    cli.create_server.assert_called_once_with(cli.settings)
    cli.server.list_tools.assert_not_awaited()
    cli.server.run.assert_called_once_with(transport="stdio")
    cli.logger.info.assert_not_called()


def test_install_flag_downloads_build_without_starting_server(
    cli: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    installer = Mock(return_value="C:/build/chrome.exe")
    monkeypatch.setattr(cli_module, "install_fingerprint_chromium", installer)

    cli_module.main(["--install-fingerprint-chromium", "--fingerprint-chromium-dir", "C:/build"])

    installer.assert_called_once_with("C:/build")
    cli.create_server.assert_not_called()
    cli.server.run.assert_not_called()
    assert cli.logger.info.call_args_list[0] == call(
        "fingerprint-chromium установлен: %s", "C:/build/chrome.exe"
    )


def test_install_flag_reports_failure_with_exit_code(
    cli: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        cli_module,
        "install_fingerprint_chromium",
        Mock(side_effect=RuntimeError("нет сети")),
    )

    with pytest.raises(SystemExit) as error:
        cli_module.main(["--install-fingerprint-chromium"])

    assert error.value.code == 1
    cli.logger.error.assert_called_once()
    cli.create_server.assert_not_called()


def test_module_entry_guard_runs_main_without_a_real_server(
    cli: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delitem(sys.modules, "browser_stealth_mcp.__main__", raising=False)
    monkeypatch.setattr("browser_stealth_mcp.config.settings.load_settings", cli.load_settings)
    monkeypatch.setattr("browser_stealth_mcp.mcp.server.create_server", cli.create_server)
    monkeypatch.setattr("chutils.setup_logger", cli.setup_logger)
    monkeypatch.setattr(sys, "argv", ["browser-stealth-mcp"])

    namespace = runpy.run_module("browser_stealth_mcp.__main__", run_name="__main__")

    assert namespace["__name__"] == "__main__"
    cli.load_settings.assert_called_once_with(None)
    cli.setup_logger.assert_called_once_with("__main__", file_logging=False)
    cli.logger.setLevel.assert_called_once_with("DEBUG")
    cli.create_server.assert_called_once_with(cli.settings)
    cli.server.run.assert_called_once_with(transport="stdio")
    cli.server.list_tools.assert_not_awaited()
