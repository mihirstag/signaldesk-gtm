"""Environment-backed application settings."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal, Mapping

from dotenv import load_dotenv
from pydantic import (
    BaseModel,
    ConfigDict,
    SecretStr,
    ValidationError,
    field_validator,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class ConfigurationError(ValueError):
    """Raised when SignalDesk configuration is invalid."""


class Settings(BaseModel):
    """Validated settings needed to start the application shell."""

    model_config = ConfigDict(frozen=True)

    environment: Literal["development", "test", "production"] = "development"
    database_path: Path
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    openai_api_key: SecretStr | None = None
    openai_model: str | None = None

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    @field_validator("openai_model", mode="before")
    @classmethod
    def normalize_openai_model(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value


def load_settings(
    environ: Mapping[str, str] | None = None,
    project_root: Path | None = None,
    *,
    load_dotenv_file: bool = True,
) -> Settings:
    """Load, validate, and resolve settings without creating local data files."""
    root = (project_root or PROJECT_ROOT).expanduser().resolve()
    if environ is None and load_dotenv_file:
        load_dotenv(root / ".env", override=False)

    values = os.environ if environ is None else environ
    raw_database_path = values.get(
        "SIGNALDESK_DB_PATH", "data/signaldesk.sqlite3"
    ).strip()
    if not raw_database_path:
        raise ConfigurationError("SIGNALDESK_DB_PATH must not be empty.")

    configured_path = Path(raw_database_path).expanduser()
    if not configured_path.is_absolute():
        configured_path = root / configured_path

    try:
        return Settings(
            environment=values.get("SIGNALDESK_ENVIRONMENT", "development").strip(),
            database_path=configured_path.resolve(),
            log_level=values.get("SIGNALDESK_LOG_LEVEL", "INFO"),
            openai_api_key=values.get("OPENAI_API_KEY") or None,
            openai_model=values.get("OPENAI_MODEL") or None,
        )
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
            for error in exc.errors()
        )
        raise ConfigurationError(details) from None
