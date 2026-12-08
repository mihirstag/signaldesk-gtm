import sqlite3
from pathlib import Path

import pytest

from signaldesk.db.connection import connect_database, database_connection, transaction
from signaldesk.db.errors import MigrationError
from signaldesk.db.migration_runner import get_schema_version, initialize_database


def test_initialization_tracks_schema_version_and_is_repeatable(
    database_path: Path,
) -> None:
    initialize_database(database_path)
    with database_connection(database_path) as connection:
        applied_before = connection.execute(
            "SELECT version, name, applied_at FROM schema_migrations"
        ).fetchall()
        workspace_table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("workspaces",),
        ).fetchone()

    initialize_database(database_path)
    with database_connection(database_path) as connection:
        applied_after = connection.execute(
            "SELECT version, name, applied_at FROM schema_migrations"
        ).fetchall()

    assert get_schema_version(database_path) == 8
    assert len(applied_before) == 8
    assert tuple(applied_before[0]) == tuple(applied_after[0])
    assert workspace_table is not None


def test_failed_migration_rolls_back_schema_and_version_marker(
    database_path: Path,
    tmp_path: Path,
) -> None:
    migration_directory = tmp_path / "migrations"
    migration_directory.mkdir()
    (migration_directory / "001_broken_migration.sql").write_text(
        "CREATE TABLE should_rollback (id INTEGER PRIMARY KEY);\n"
        "THIS IS NOT VALID SQL;\n",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="Migration 001_broken_migration failed"):
        initialize_database(database_path, migration_directory)

    with database_connection(database_path) as connection:
        rolled_back_table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("should_rollback",),
        ).fetchone()
        applied_versions = connection.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()

    assert rolled_back_table is None
    assert applied_versions == []


def test_foreign_keys_are_enabled_and_invalid_references_fail(
    database_path: Path,
) -> None:
    initialize_database(database_path)
    connection = connect_database(database_path)
    try:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        connection.execute(
            """
            CREATE TABLE test_workspace_reference (
                workspace_id INTEGER NOT NULL REFERENCES workspaces(id)
            )
            """
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO test_workspace_reference (workspace_id) VALUES (?)",
                (999_999,),
            )
    finally:
        connection.close()

    with database_connection(database_path) as next_connection:
        assert next_connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_transaction_commits_and_rolls_back(database_path: Path) -> None:
    initialize_database(database_path)
    with database_connection(database_path) as connection:
        with transaction(connection):
            connection.execute(
                """
                INSERT INTO workspaces (
                    slug, name, company_name, product_name, value_proposition,
                    target_customer_summary, geography_summary, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "committed-test",
                    "Committed",
                    "Committed",
                    "Product",
                    "Value",
                    "Customers",
                    "Geography",
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
        with pytest.raises(RuntimeError, match="abort transaction"):
            with transaction(connection):
                connection.execute(
                    "DELETE FROM workspaces WHERE slug = ?",
                    ("committed-test",),
                )
                raise RuntimeError("abort transaction")
        persisted = connection.execute(
            "SELECT slug FROM workspaces WHERE slug = ?",
            ("committed-test",),
        ).fetchone()

    assert persisted["slug"] == "committed-test"


def test_campaign_migration_rolls_back_partial_schema_changes(
    database_path: Path,
    tmp_path: Path,
) -> None:
    migration_directory = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "signaldesk"
        / "db"
        / "migrations"
    )
    six_migrations = tmp_path / "migrations_001_to_006"
    six_migrations.mkdir()
    for path in sorted(migration_directory.glob("00[1-6]_*.sql")):
        (six_migrations / path.name).write_text(
            path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    initialize_database(database_path, six_migrations)
    assert get_schema_version(database_path) == 6

    broken_migrations = tmp_path / "broken_migrations"
    broken_migrations.mkdir()
    for path in six_migrations.glob("*.sql"):
        (broken_migrations / path.name).write_text(
            path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    version_seven = migration_directory / "007_create_campaigns_and_outreach.sql"
    (broken_migrations / version_seven.name).write_text(
        version_seven.read_text(encoding="utf-8")
        + "\nTHIS IS NOT VALID SQL;\n",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="Migration 007_create_campaigns_and_outreach failed"):
        initialize_database(database_path, broken_migrations)

    assert get_schema_version(database_path) == 6
    with database_connection(database_path) as connection:
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'campaigns'"
        ).fetchone() is None
        assert connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'suppression_records'"
        ).fetchone() is None
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_suppression_history_migration_preserves_rows_and_allows_multiple_reasons(
    database_path: Path,
    tmp_path: Path,
) -> None:
    source_directory = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "signaldesk"
        / "db"
        / "migrations"
    )
    migration_directory = tmp_path / "migrations_001_to_007"
    migration_directory.mkdir()
    for path in sorted(source_directory.glob("00[1-7]_*.sql")):
        (migration_directory / path.name).write_text(
            path.read_text(encoding="utf-8"),
            encoding="utf-8",
        )

    initialize_database(database_path, migration_directory)
    with database_connection(database_path) as connection:
        connection.execute(
            """
            INSERT INTO suppression_records (
                normalized_email, reason, created_at
            )
            VALUES (?, ?, ?)
            """,
            ("shared@example.test", "bounce", "2026-03-01T00:00:00+00:00"),
        )
        original = connection.execute(
            "SELECT id, reason FROM suppression_records"
        ).fetchone()

    migration_path = source_directory / "008_allow_suppression_history.sql"
    (migration_directory / migration_path.name).write_text(
        migration_path.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    initialize_database(database_path, migration_directory)

    with database_connection(database_path) as connection:
        preserved = connection.execute(
            "SELECT id, reason FROM suppression_records"
        ).fetchone()
        connection.execute(
            """
            INSERT INTO suppression_records (
                normalized_email, reason, created_at
            )
            VALUES (?, ?, ?)
            """,
            ("shared@example.test", "unsubscribe", "2026-03-02T00:00:00+00:00"),
        )
        records = connection.execute(
            """
            SELECT reason, reactivated_at FROM suppression_records
            WHERE normalized_email = ?
            ORDER BY id
            """,
            ("shared@example.test",),
        ).fetchall()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []

    assert get_schema_version(database_path) == 8
    assert tuple(preserved) == tuple(original)
    assert [row["reason"] for row in records] == ["bounce", "unsubscribe"]
    assert all(row["reactivated_at"] is None for row in records)
