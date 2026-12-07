from pathlib import Path

import pytest

from signaldesk.config import ConfigurationError, load_settings


def test_defaults_resolve_database_path_without_creating_it(tmp_path: Path) -> None:
    settings = load_settings(
        environ={},
        project_root=tmp_path,
        load_dotenv_file=False,
    )

    assert settings.environment == "development"
    assert settings.log_level == "INFO"
    assert settings.database_path == (tmp_path / "data" / "signaldesk.sqlite3").resolve()
    assert not settings.database_path.exists()


def test_relative_database_path_resolves_from_project_root(tmp_path: Path) -> None:
    settings = load_settings(
        environ={"SIGNALDESK_DB_PATH": "local/custom.sqlite3"},
        project_root=tmp_path,
        load_dotenv_file=False,
    )

    assert settings.database_path == (tmp_path / "local" / "custom.sqlite3").resolve()


def test_absolute_database_path_is_preserved(tmp_path: Path) -> None:
    custom_path = tmp_path / "outside" / "signaldesk.sqlite3"
    settings = load_settings(
        environ={"SIGNALDESK_DB_PATH": str(custom_path)},
        project_root=tmp_path / "project",
        load_dotenv_file=False,
    )

    assert settings.database_path == custom_path.resolve()


def test_empty_database_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="SIGNALDESK_DB_PATH must not be empty"):
        load_settings(
            environ={"SIGNALDESK_DB_PATH": "   "},
            project_root=tmp_path,
            load_dotenv_file=False,
        )


def test_invalid_environment_and_log_level_are_rejected_safely(
    tmp_path: Path,
) -> None:
    with pytest.raises(ConfigurationError) as error:
        load_settings(
            environ={
                "SIGNALDESK_ENVIRONMENT": "staging",
                "SIGNALDESK_LOG_LEVEL": "not-a-level",
            },
            project_root=tmp_path,
            load_dotenv_file=False,
        )

    assert "SIGNALDESK_ENVIRONMENT" not in str(error.value)
    assert "SIGNALDESK_LOG_LEVEL" not in str(error.value)


def test_dotenv_values_load_without_overriding_existing_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (tmp_path / ".env").write_text(
        "SIGNALDESK_ENVIRONMENT=test\n"
        "SIGNALDESK_DB_PATH=from-dotenv.sqlite3\n"
        "SIGNALDESK_LOG_LEVEL=debug\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("SIGNALDESK_ENVIRONMENT", raising=False)
    monkeypatch.delenv("SIGNALDESK_DB_PATH", raising=False)
    monkeypatch.delenv("SIGNALDESK_LOG_LEVEL", raising=False)
    monkeypatch.setenv("SIGNALDESK_DB_PATH", "from-process.sqlite3")

    settings = load_settings(project_root=tmp_path)

    assert settings.environment == "test"
    assert settings.log_level == "DEBUG"
    assert settings.database_path == (tmp_path / "from-process.sqlite3").resolve()
