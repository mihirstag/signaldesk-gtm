"""Short-lived SQLite connections and explicit transaction management."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from signaldesk.db.errors import DatabaseError

SQLITE_TIMEOUT_SECONDS = 5.0


def connect_database(database_path: Path | str) -> sqlite3.Connection:
    """Open one SQLite connection with foreign keys enabled."""
    path = Path(database_path).expanduser().resolve()
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            path,
            timeout=SQLITE_TIMEOUT_SECONDS,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {int(SQLITE_TIMEOUT_SECONDS * 1000)}")
        enabled = connection.execute("PRAGMA foreign_keys").fetchone()
        if enabled is None or enabled[0] != 1:
            raise DatabaseError("SQLite foreign key enforcement could not be enabled.")
        return connection
    except sqlite3.Error as exc:
        if connection is not None:
            connection.close()
        raise DatabaseError("Unable to open the local SQLite database.") from exc
    except DatabaseError:
        if connection is not None:
            connection.close()
        raise


@contextmanager
def database_connection(
    database_path: Path | str,
) -> Generator[sqlite3.Connection, None, None]:
    """Yield a short-lived SQLite connection and always close it."""
    connection = connect_database(database_path)
    try:
        yield connection
    finally:
        connection.close()


@contextmanager
def transaction(
    connection: sqlite3.Connection,
) -> Generator[sqlite3.Connection, None, None]:
    """Run a block in an explicit immediate transaction with rollback on error."""
    if connection.in_transaction:
        raise DatabaseError("Nested SQLite transactions are not supported.")

    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.commit()
    except sqlite3.Error as exc:
        rollback_error: sqlite3.Error | None = None
        if connection.in_transaction:
            try:
                connection.rollback()
            except sqlite3.Error as error:
                rollback_error = error
        if rollback_error is not None:
            raise DatabaseError(
                "SQLite transaction failed and its rollback also failed."
            ) from rollback_error
        raise DatabaseError("SQLite transaction failed; changes were rolled back.") from exc
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
