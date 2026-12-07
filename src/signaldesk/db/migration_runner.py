"""Discovery, tracking, and transactional application of SQL migrations."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError, MigrationError

_MIGRATION_FILE = re.compile(r"^(?P<version>\d{3,})_(?P<name>[a-z0-9_]+)\.sql$")


@dataclass(frozen=True, slots=True)
class Migration:
    version: int
    name: str
    sql: str


def discover_migrations(migration_directory: Path | None = None) -> tuple[Migration, ...]:
    """Read ordered SQL migrations from the packaged directory or a supplied path."""
    directory = migration_directory or Path(__file__).parent / "migrations"
    if not directory.is_dir():
        raise MigrationError("The SQL migration directory is unavailable.")

    migrations: list[Migration] = []
    seen_versions: set[int] = set()
    for path in sorted(directory.glob("*.sql")):
        match = _MIGRATION_FILE.fullmatch(path.name)
        if match is None:
            raise MigrationError(f"Invalid migration filename: {path.name}")
        version = int(match.group("version"))
        if version in seen_versions:
            raise MigrationError(f"Duplicate migration version: {version}.")
        seen_versions.add(version)
        try:
            sql = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise MigrationError(f"Unable to read migration {path.name}.") from exc
        if not sql.strip():
            raise MigrationError(f"Migration {path.name} is empty.")
        migrations.append(
            Migration(version=version, name=match.group("name"), sql=sql)
        )

    return tuple(sorted(migrations, key=lambda migration: migration.version))


def initialize_database(
    database_path: Path | str,
    migration_directory: Path | None = None,
) -> None:
    """Create the local database, track schema versions, and apply pending migrations."""
    path = Path(database_path).expanduser().resolve()
    if path.exists() and not path.is_file():
        raise DatabaseError("The configured database path is not a file.")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DatabaseError("Unable to create the local database directory.") from exc

    migrations = discover_migrations(migration_directory)
    try:
        with database_connection(path) as connection:
            with transaction(connection):
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY CHECK (version > 0),
                        name TEXT NOT NULL,
                        applied_at TEXT NOT NULL
                    )
                    """
                )
            apply_migrations(connection, migrations)
    except MigrationError:
        raise
    except DatabaseError:
        raise
    except sqlite3.Error as exc:
        raise DatabaseError("Unable to initialize the local SQLite database.") from exc


def apply_migrations(
    connection: sqlite3.Connection,
    migrations: Iterable[Migration],
) -> None:
    """Apply each unapplied migration exactly once in its own transaction."""
    ordered = tuple(sorted(migrations, key=lambda migration: migration.version))
    _validate_migration_versions(ordered)
    try:
        applied_rows = connection.execute(
            "SELECT version, name FROM schema_migrations ORDER BY version"
        ).fetchall()
    except sqlite3.Error as exc:
        raise MigrationError("Unable to read the database schema version.") from exc

    applied_names = {int(row["version"]): str(row["name"]) for row in applied_rows}
    available_versions = {migration.version for migration in ordered}
    unknown_versions = set(applied_names) - available_versions
    if unknown_versions:
        versions = ", ".join(str(version) for version in sorted(unknown_versions))
        raise MigrationError(f"Database has unknown applied migration versions: {versions}.")

    for migration in ordered:
        existing_name = applied_names.get(migration.version)
        if existing_name is not None:
            if existing_name != migration.name:
                raise MigrationError(
                    f"Applied migration {migration.version} has a different name."
                )
            continue
        if any(version > migration.version for version in applied_names):
            raise MigrationError(
                f"Migration history is missing version {migration.version}."
            )

        try:
            with transaction(connection):
                _execute_sql(connection, migration.sql)
                connection.execute(
                    """
                    INSERT INTO schema_migrations (version, name, applied_at)
                    VALUES (?, ?, ?)
                    """,
                    (
                        migration.version,
                        migration.name,
                        datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    ),
                )
        except (DatabaseError, MigrationError) as exc:
            raise MigrationError(
                f"Migration {migration.version:03d}_{migration.name} failed."
            ) from exc
        applied_names[migration.version] = migration.name


def get_schema_version(database_path: Path | str) -> int:
    """Return the newest applied migration version, or zero for an empty schema."""
    with database_connection(database_path) as connection:
        try:
            row = connection.execute(
                "SELECT MAX(version) AS version FROM schema_migrations"
            ).fetchone()
        except sqlite3.Error as exc:
            raise MigrationError("Unable to read the database schema version.") from exc
    return 0 if row is None or row["version"] is None else int(row["version"])


def _validate_migration_versions(migrations: tuple[Migration, ...]) -> None:
    versions = [migration.version for migration in migrations]
    if any(version <= 0 for version in versions):
        raise MigrationError("Migration versions must be positive integers.")
    if len(versions) != len(set(versions)):
        raise MigrationError("Migration versions must be unique.")


def _execute_sql(connection: sqlite3.Connection, sql: str) -> None:
    """Execute individual complete statements without executescript's implicit commit."""
    pending = ""
    for line in sql.splitlines():
        pending += line + "\n"
        if sqlite3.complete_statement(pending):
            statement = pending.strip()
            if statement:
                connection.execute(statement)
            pending = ""

    if pending.strip():
        raise MigrationError("Migration contains an incomplete SQL statement.")
