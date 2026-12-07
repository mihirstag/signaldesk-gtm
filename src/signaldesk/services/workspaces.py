"""Use cases for initializing and managing SignalDesk workspaces."""

from pathlib import Path

from signaldesk.db.repositories.workspaces import WorkspaceRepository
from signaldesk.domain.models import Workspace, WorkspaceProfile


class WorkspaceService:
    """Workspace use cases without SQL or Streamlit dependencies."""

    def __init__(self, database_path: Path | str) -> None:
        self._repository = WorkspaceRepository(database_path)

    def ensure_initial_workspaces(self) -> tuple[Workspace, ...]:
        """Ensure both initial workspaces exist without replacing saved profiles."""
        return self._repository.seed_initial_workspaces()

    def list_workspaces(self) -> tuple[Workspace, ...]:
        return self._repository.list_workspaces()

    def get_workspace(self, slug: str) -> Workspace:
        return self._repository.get_by_slug(slug)

    def update_profile(self, slug: str, profile: WorkspaceProfile) -> Workspace:
        return self._repository.update_profile(slug, profile)
