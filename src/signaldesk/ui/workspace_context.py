"""Active workspace selection stored in the Streamlit session."""

from collections.abc import MutableMapping, Sequence

from signaldesk.domain.errors import WorkspaceContextError
from signaldesk.domain.models import Workspace

ACTIVE_WORKSPACE_KEY = "active_workspace_slug"
DEFAULT_WORKSPACE_SLUG = "silicon-bricks"


def get_active_workspace(
    workspaces: Sequence[Workspace],
    session_state: MutableMapping[str, object],
) -> Workspace:
    """Resolve the current workspace, defaulting to Silicon Bricks."""
    if not workspaces:
        raise WorkspaceContextError("No workspaces are available.")

    by_slug = {workspace.slug: workspace for workspace in workspaces}
    slug = session_state.get(ACTIVE_WORKSPACE_KEY)
    if not isinstance(slug, str) or slug not in by_slug:
        slug = (
            DEFAULT_WORKSPACE_SLUG
            if DEFAULT_WORKSPACE_SLUG in by_slug
            else workspaces[0].slug
        )
        session_state[ACTIVE_WORKSPACE_KEY] = slug
    return by_slug[slug]


def set_active_workspace(
    slug: str,
    workspaces: Sequence[Workspace],
    session_state: MutableMapping[str, object],
) -> Workspace:
    """Select a workspace by stable slug and persist it in session state."""
    for workspace in workspaces:
        if workspace.slug == slug:
            session_state[ACTIVE_WORKSPACE_KEY] = slug
            return workspace
    raise WorkspaceContextError(f"Workspace '{slug}' is not available.")
