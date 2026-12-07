import sqlite3
from pathlib import Path

import pytest

from signaldesk.db.connection import database_connection
from signaldesk.db.migration_runner import initialize_database
from signaldesk.domain.errors import WorkspaceContextError, WorkspaceNotFoundError
from signaldesk.domain.models import WorkspaceProfile
from signaldesk.services.workspaces import WorkspaceService
from signaldesk.ui.workspace_context import (
    ACTIVE_WORKSPACE_KEY,
    DEFAULT_WORKSPACE_SLUG,
    get_active_workspace,
    set_active_workspace,
)


@pytest.fixture
def workspace_service(database_path: Path) -> WorkspaceService:
    initialize_database(database_path)
    service = WorkspaceService(database_path)
    service.ensure_initial_workspaces()
    return service


def test_initial_workspaces_exist_and_silicon_bricks_is_default(
    workspace_service: WorkspaceService,
) -> None:
    workspaces = workspace_service.list_workspaces()

    assert {workspace.slug for workspace in workspaces} == {
        "general-machines",
        "silicon-bricks",
    }
    active = get_active_workspace(workspaces, {})
    assert active.slug == DEFAULT_WORKSPACE_SLUG == "silicon-bricks"


def test_workspace_seeding_is_idempotent_and_preserves_profile_edits(
    workspace_service: WorkspaceService,
    database_path: Path,
) -> None:
    edited = WorkspaceProfile(
        name="Silicon Bricks Demo",
        company_name="Silicon Bricks",
        product_name="3D render",
        target_customer_summary="Updated target customer summary",
        value_proposition="Updated value proposition",
        geography_summary="India and Thailand",
    )
    workspace_service.update_profile("silicon-bricks", edited)

    initialize_database(database_path)
    restarted_service = WorkspaceService(database_path)
    workspaces = restarted_service.ensure_initial_workspaces()

    assert len(workspaces) == 2
    assert restarted_service.get_workspace("silicon-bricks").name == "Silicon Bricks Demo"
    assert (
        restarted_service.get_workspace("silicon-bricks").target_customer_summary
        == "Updated target customer summary"
    )


def test_duplicate_workspace_slug_is_rejected(
    workspace_service: WorkspaceService,
    database_path: Path,
) -> None:
    with database_connection(database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO workspaces (
                    slug, name, company_name, product_name, value_proposition,
                    target_customer_summary, geography_summary, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "silicon-bricks",
                    "Duplicate",
                    "Duplicate",
                    "Duplicate",
                    "Duplicate",
                    "Duplicate",
                    "Duplicate",
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-01T00:00:00+00:00",
                ),
            )
    assert len(workspace_service.list_workspaces()) == 2


def test_workspace_retrieval_and_profile_updates_are_isolated(
    workspace_service: WorkspaceService,
) -> None:
    original_silicon_bricks = workspace_service.get_workspace("silicon-bricks")
    update = WorkspaceProfile(
        name="General Machines StoreScore",
        company_name="General Machines",
        product_name="StoreScore",
        target_customer_summary="Updated e-commerce target summary",
        value_proposition="Updated StoreScore value proposition",
        geography_summary="Not specified",
    )

    updated = workspace_service.update_profile("general-machines", update)

    assert updated.slug == "general-machines"
    assert updated.target_customer_summary == "Updated e-commerce target summary"
    assert workspace_service.get_workspace("silicon-bricks") == original_silicon_bricks
    with pytest.raises(WorkspaceNotFoundError):
        workspace_service.get_workspace("missing-workspace")


def test_workspace_context_switching_uses_stable_slugs(
    workspace_service: WorkspaceService,
) -> None:
    workspaces = workspace_service.list_workspaces()
    session_state: dict[str, object] = {}

    initial = get_active_workspace(workspaces, session_state)
    selected = set_active_workspace("general-machines", workspaces, session_state)
    current = get_active_workspace(workspaces, session_state)

    assert initial.slug == "silicon-bricks"
    assert selected.slug == current.slug == "general-machines"
    assert session_state[ACTIVE_WORKSPACE_KEY] == "general-machines"

    with pytest.raises(WorkspaceContextError):
        set_active_workspace("unknown", workspaces, session_state)
