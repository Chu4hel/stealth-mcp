"""Конфигурация browser-stealth-mcp."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from .policy import normalize_domain


class Settings(BaseSettings):
    """Настройки сервера, загружаемые из префиксованных переменных окружения."""

    model_config = SettingsConfigDict(
        env_prefix="BROWSER_STEALTH_MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    headless: bool = True
    browser_backend: Literal["playwright", "nodriver"] = "playwright"
    browser_channel: Literal["chromium", "chrome", "msedge"] | None = None
    browser_executable: Path | None = None
    fingerprint_chromium: bool = False
    fingerprint_chromium_path: Path | None = None
    connection_mode: Literal["launch", "attach", "auto"] = "launch"
    cdp_endpoint: str | None = None
    cdp_host: str = "127.0.0.1"
    cdp_port: int | None = Field(default=None, ge=1, le=65535)
    allow_remote_cdp: bool = False
    attach_profile_dirs: Annotated[tuple[Path, ...], NoDecode] = ()
    profile_search_roots: Annotated[tuple[Path, ...], NoDecode] = Field(
        default_factory=lambda: (Path.cwd(),)
    )
    profile_search_depth: int = Field(default=4, ge=0, le=20)
    profile_search_max_dirs: int = Field(default=2000, ge=1, le=100_000)
    expose_cdp: bool = True
    proxy_server: SecretStr | None = None
    proxy_geo_align: bool = False
    proxy_geo_online: bool = False
    proxy_geo_timeout: float = Field(default=3.0, gt=0.0, le=30.0)
    state_dir: Path = Field(default_factory=lambda: Path.home() / ".browser-stealth-mcp")
    state_retention_days: int = Field(default=7, ge=0)
    profile_dir: Path | None = None
    profile_password: SecretStr | None = None
    screenshot_dir: Path | None = None
    download_dir: Path | None = None
    task_queue_db_path: Path | None = None
    task_retry_backoff_seconds: float = Field(default=0.5, ge=0.0, le=60.0)
    file_access_roots: Annotated[tuple[Path, ...], NoDecode] = ()
    allow_uploads: bool = False
    max_file_bytes: int = Field(default=20_000_000, ge=1, le=1_000_000_000)
    vision_fallback: bool = False
    tesseract_executable: Path | None = None
    trace_enabled: bool = True
    max_parallel: int = Field(default=2, ge=1, le=8)
    max_scenario_steps: int = Field(default=100, ge=1, le=500)
    max_tabs: int = Field(default=7, ge=1, le=50)

    locale: str = "en-US"
    timezone_id: str | None = None
    user_agent: str | None = None
    viewport_width: int = Field(default=1440, ge=320, le=7680)
    viewport_height: int = Field(default=900, ge=240, le=4320)
    session_seed: str | int = 1337
    extra_browser_args: Annotated[tuple[str, ...], NoDecode] = ()

    humanize: bool = True
    typing_speed_wpm: float = Field(default=55.0, gt=0.0, le=1000.0)
    typing_error_rate: float = Field(default=0.0, ge=0.0, le=0.5)
    action_timeout_ms: int = Field(default=15_000, gt=0)
    navigation_timeout_ms: int = Field(default=30_000, gt=0)
    idle_timeout_seconds: float = Field(default=300.0, ge=0.0, le=86_400.0)

    allowed_domains: Annotated[tuple[str, ...], NoDecode] = ()
    block_private_networks: bool = False
    allow_evaluate: bool = False
    accept_downloads: bool = False
    dialog_default_action: Literal["accept", "dismiss"] = "dismiss"
    max_text_chars: int = Field(default=12_000, ge=100, le=100_000)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator(
        "allowed_domains",
        "extra_browser_args",
        "attach_profile_dirs",
        "profile_search_roots",
        "file_access_roots",
        mode="before",
    )
    @classmethod
    def _parse_sequence(cls, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        raw = value.strip()
        if not raw:
            return ()
        if raw.startswith("["):
            try:
                decoded = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError("Ожидался JSON-массив строк.") from exc
            if not isinstance(decoded, list) or not all(isinstance(item, str) for item in decoded):
                raise ValueError("Ожидался JSON-массив строк.")
            return tuple(decoded)
        return tuple(item.strip() for item in raw.split(",") if item.strip())

    @field_validator("allowed_domains")
    @classmethod
    def _normalize_domains(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(normalize_domain(domain) for domain in value))

    @model_validator(mode="after")
    def _validate_paths(self) -> Settings:
        if self.browser_executable is not None and not self.browser_executable.is_file():
            raise ValueError(f"Исполняемый файл браузера не найден: {self.browser_executable}.")
        if self.tesseract_executable is not None and not self.tesseract_executable.is_file():
            raise ValueError(f"Исполняемый файл Tesseract не найден: {self.tesseract_executable}.")
        if (
            self.fingerprint_chromium_path is not None
            and not self.fingerprint_chromium_path.exists()
        ):
            raise ValueError(
                "Путь к fingerprint-chromium не найден: "
                f"{self.fingerprint_chromium_path}. Укажите файл или каталог сборки."
            )
        return self

    @property
    def effective_profile_dir(self) -> Path:
        """Каталог постоянного профиля Chromium."""
        return self.profile_dir or self.state_dir / "profiles" / "default"

    @property
    def effective_screenshot_dir(self) -> Path:
        """Каталог для сохранения скриншотов."""
        return self.screenshot_dir or self.state_dir / "screenshots"

    @property
    def effective_task_queue_db_path(self) -> Path:
        """Файл SQLite с задачами и их результатами."""
        return self.task_queue_db_path or self.state_dir / "tasks.sqlite3"

    @property
    def effective_download_dir(self) -> Path:
        """Каталог для сохранения скачанных файлов."""
        return self.download_dir or self.state_dir / "downloads"

    @property
    def effective_scenario_dir(self) -> Path:
        """Каталог сохранённых сценариев."""
        return self.state_dir / "scenarios"

    @property
    def effective_report_dir(self) -> Path:
        """Каталог отчётов о выполнении сценариев."""
        return self.state_dir / "reports"

    @property
    def effective_trace_dir(self) -> Path:
        """Каталог событий трассировки операций."""
        return self.state_dir / "traces"

    @property
    def effective_parallel_dir(self) -> Path:
        """Каталог изолированных параллельных запусков."""
        return self.state_dir / "parallel"

    @property
    def effective_profile_password(self) -> str | None:
        """Пароль архива профиля без хранения открытого значения в модели."""
        return (
            self.profile_password.get_secret_value() if self.profile_password is not None else None
        )


def load_settings(env_file: str | None = None) -> Settings:
    """Загружает настройки из окружения и опционального .env файла.

    Args:
        env_file: Путь к .env файлу; None использует стандартный порядок pydantic-settings.

    Returns:
        Проверенные настройки сервера.
    """
    options: dict[str, Any] = {}
    if env_file is not None:
        options["_env_file"] = env_file
    return Settings(**options)


__all__ = ["Settings", "load_settings"]
