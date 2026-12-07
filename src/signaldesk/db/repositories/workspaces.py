"""Parameterized SQLite persistence for workspace profiles."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import WorkspaceNotFoundError
from signaldesk.domain.models import (
    INITIAL_WORKSPACE_PROFILES,
    Workspace,
    WorkspaceProfile,
)


class WorkspaceRepository:
    """Database-backed workspace access; profile edits never change a slug."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def seed_initial_workspaces(self) -> tuple[Workspace, ...]:
        """Insert the two initial profiles without overwriting existing edits."""
        now = _utc_timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    for profile in INITIAL_WORKSPACE_PROFILES:
                        connection.execute(
                            """
                            INSERT INTO workspaces (
                                slug, name, company_name, product_name,
                                target_customer_summary, value_proposition,
                                geography_summary, is_active, created_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                            ON CONFLICT(slug) DO NOTHING
                            """,
                            (
                                profile.slug,
                                profile.name,
                                profile.company_name,
                                profile.product_name,
                                profile.target_customer_summary,
                                profile.value_proposition,
                                profile.geography_summary,
                                now,
                                now,
                            ),
                        )
        except DatabaseError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to seed the initial workspaces.") from exc
        return self.list_workspaces()

    def list_workspaces(self) -> tuple[Workspace, ...]:
        """Return persisted workspaces in stable display order."""
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    """
                    SELECT id, slug, name, company_name, product_name,
                           target_customer_summary, value_proposition,
                           geography_summary, is_active, created_at, updated_at
                    FROM workspaces
                    ORDER BY CASE slug
                        WHEN 'silicon-bricks' THEN 0
                        WHEN 'general-machines' THEN 1
                        ELSE 2
                    END, name COLLATE NOCASE
                    """
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list workspaces.") from exc
        return tuple(_workspace_from_row(row) for row in rows)

    def get_by_slug(self, slug: str) -> Workspace:
        """Retrieve one workspace by its stable slug."""
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    """
                    SELECT id, slug, name, company_name, product_name,
                           target_customer_summary, value_proposition,
                           geography_summary, is_active, created_at, updated_at
                    FROM workspaces
                    WHERE slug = ?
                    """,
                    (slug,),
                ).fetchone()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to retrieve the requested workspace.") from exc
        if row is None:
            raise WorkspaceNotFoundError(f"Workspace '{slug}' does not exist.")
        return _workspace_from_row(row)

    def update_profile(self, slug: str, profile: WorkspaceProfile) -> Workspace:
        """Persist editable profile fields without changing the workspace slug."""
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    result = connection.execute(
                        """
                        UPDATE workspaces
                        SET name = ?,
                            company_name = ?,
                            product_name = ?,
                            target_customer_summary = ?,
                            value_proposition = ?,
                            geography_summary = ?,
                            updated_at = ?
                        WHERE slug = ?
                        """,
                        (
                            profile.name,
                            profile.company_name,
                            profile.product_name,
                            profile.target_customer_summary,
                            profile.value_proposition,
                            profile.geography_summary,
                            _utc_timestamp(),
                            slug,
                        ),
                    )
                    if result.rowcount == 0:
                        raise WorkspaceNotFoundError(
                            f"Workspace '{slug}' does not exist."
                        )
                    row = connection.execute(
                        """
                        SELECT id, slug, name, company_name, product_name,
                               target_customer_summary, value_proposition,
                               geography_summary, is_active, created_at, updated_at
                        FROM workspaces
                        WHERE slug = ?
                        """,
                        (slug,),
                    ).fetchone()
        except (DatabaseError, WorkspaceNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to update the workspace profile.") from exc
        if row is None:
            raise DatabaseError("Updated workspace profile could not be retrieved.")
        return _workspace_from_row(row)


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _workspace_from_row(row: sqlite3.Row) -> Workspace:
    values = dict(row)
    values["is_active"] = bool(values["is_active"])
    return Workspace.model_validate(values)
