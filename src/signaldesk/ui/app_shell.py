"""Initial Streamlit navigation and honest empty states."""

from dataclasses import dataclass
import logging

import streamlit as st
from pydantic import ValidationError

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import WorkspaceNotFoundError
from signaldesk.domain.models import Workspace, WorkspaceProfile
from signaldesk.services.workspaces import WorkspaceService
from signaldesk.services.leads import LeadService
from signaldesk.services.imports import ImportService
from signaldesk.services.research import ResearchService
from signaldesk.services.scoring import ScoringService
from signaldesk.services.email import EmailService
from signaldesk.services.campaigns import CampaignService
from signaldesk.services.outreach import OutreachService
from signaldesk.services.analytics import AnalyticsService
from signaldesk.ui.design_system import DESIGN_CSS
from signaldesk.ui.lead_management import render_lead_management
from signaldesk.ui.research_page import render_research_page
from signaldesk.ui.scoring_page import render_scoring_page
from signaldesk.ui.email_page import render_email_page
from signaldesk.ui.campaigns_page import render_campaigns_page
from signaldesk.ui.analytics_page import render_analytics_page
from signaldesk.ui.workspace_context import (
    get_active_workspace,
    set_active_workspace,
)

logger = logging.getLogger("signaldesk.ui")


@dataclass(frozen=True, slots=True)
class NavigationPage:
    label: str
    description: str
    implemented: bool = False


PAGES = (
    NavigationPage("Dashboard", "Workspace overview and campaign activity.", True),
    NavigationPage("Workspaces", "Business profiles and workspace configuration.", True),
    NavigationPage("Leads", "Workspace-scoped company, contact, and lead management.", True),
    NavigationPage(
        "Research",
        "Public website research and source-backed findings.",
        True,
    ),
    NavigationPage(
        "ICP & Scoring",
        "Workspace-specific fit rules and separate evidence confidence.",
        True,
    ),
    NavigationPage("Email Studio", "Evidence-backed email drafts.", True),
    NavigationPage(
        "Campaigns & Outreach",
        "Workspace-isolated campaigns and manually recorded outreach activity.",
        True,
    ),
    NavigationPage(
        "Analytics",
        "Counts and rates from persisted workspace and outreach records.",
        True,
    ),
    NavigationPage(
        "Deliverability",
        "DNS diagnostics are deferred from this release.",
        True,
    ),
)


def render_app(
    workspace_service: WorkspaceService,
    lead_service: LeadService,
    import_service: ImportService,
    research_service: ResearchService,
    scoring_service: ScoringService,
    email_service: EmailService,
    campaign_service: CampaignService,
    outreach_service: OutreachService,
    analytics_service: AnalyticsService,
) -> None:
    """Render implemented workspace, lead-management, research, and scoring workflows."""
    st.markdown(DESIGN_CSS, unsafe_allow_html=True)
    try:
        workspaces = workspace_service.list_workspaces()
    except DatabaseError as exc:
        logger.exception("Unable to load workspaces.")
        st.error(f"Workspace data could not be loaded: {exc}")
        return
    if not workspaces:
        st.error("No workspaces are available. Database initialization may have failed.")
        return

    active_workspace = _render_sidebar(workspaces)
    selected_page = st.session_state["navigation_page"]
    page = next(page for page in PAGES if page.label == selected_page)

    st.title(page.label)
    st.caption(f"{page.description} Active workspace: {active_workspace.name}.")
    st.divider()

    if page.label == "Workspaces":
        _render_workspace_profile(workspace_service, active_workspace)
        return

    if page.label == "Leads":
        render_lead_management(
            lead_service,
            import_service,
            scoring_service,
            active_workspace.id,
        )
        return

    if page.label == "Research":
        render_research_page(
            research_service,
            lead_service,
            active_workspace.id,
        )
        return

    if page.label == "ICP & Scoring":
        render_scoring_page(
            scoring_service,
            lead_service,
            active_workspace.id,
        )
        return

    if page.label == "Email Studio":
        render_email_page(
            email_service,
            lead_service,
            active_workspace.id,
            active_workspace.name,
        )
        return

    if page.label == "Campaigns & Outreach":
        render_campaigns_page(
            campaign_service,
            outreach_service,
            lead_service,
            scoring_service,
            email_service,
            active_workspace.id,
            active_workspace.name,
        )
        return

    if page.label == "Analytics":
        render_analytics_page(
            analytics_service,
            campaign_service,
            active_workspace.id,
        )
        return

    if page.label == "Deliverability":
        st.info(
            "DNS deliverability diagnostics are not included in this release. "
            "SPF, DKIM, DMARC, MX, and inbox-placement checks are deferred; "
            "SignalDesk does not send email."
        )
        return

    if page.implemented:
        st.info(
            "No lead or campaign activity is available yet. Later phases will show "
            "metrics from saved records and manually recorded events; no example "
            "performance data is displayed."
        )
        return

    st.info(
        f"{page.label} is planned for a later implementation phase. "
        f"This section is not interactive for {active_workspace.name} and does not "
        "read or change prospect data."
    )


def _render_sidebar(workspaces: tuple[Workspace, ...]) -> Workspace:
    st.sidebar.markdown(
        '<div class="sd-brand">SignalDesk</div>'
        '<div class="sd-brand-subtitle">Evidence-backed GTM workspace</div>',
        unsafe_allow_html=True,
    )
    st.sidebar.caption("Phase 7 · Analytics")
    st.sidebar.divider()
    current_workspace = get_active_workspace(workspaces, st.session_state)
    selected_workspace_slug = st.sidebar.selectbox(
        "Active workspace",
        options=[workspace.slug for workspace in workspaces],
        index=next(
            index
            for index, workspace in enumerate(workspaces)
            if workspace.slug == current_workspace.slug
        ),
        format_func=lambda slug: next(
            workspace.name for workspace in workspaces if workspace.slug == slug
        ),
        key="workspace_selector",
    )
    active_workspace = set_active_workspace(
        selected_workspace_slug,
        workspaces,
        st.session_state,
    )
    st.sidebar.caption(f"Workspace: {active_workspace.slug}")
    st.sidebar.divider()
    st.sidebar.radio(
        "Navigation",
        options=[page.label for page in PAGES],
        label_visibility="collapsed",
        key="navigation_page",
    )
    return active_workspace


def _render_workspace_profile(
    workspace_service: WorkspaceService,
    workspace: Workspace,
) -> None:
    if st.session_state.pop("workspace_profile_saved", False):
        st.success("Workspace profile saved.")

    st.subheader("Company and product profile")
    st.caption(f"Stable workspace slug: `{workspace.slug}`")
    with st.form(key=f"workspace_profile_{workspace.slug}"):
        name = st.text_input(
            "Workspace name",
            value=workspace.name,
            key=f"profile_{workspace.slug}_name",
        )
        company_name = st.text_input(
            "Company name",
            value=workspace.company_name,
            key=f"profile_{workspace.slug}_company",
        )
        product_name = st.text_input(
            "Product or service",
            value=workspace.product_name,
            key=f"profile_{workspace.slug}_product",
        )
        target_customer_summary = st.text_area(
            "Target customer summary",
            value=workspace.target_customer_summary,
            key=f"profile_{workspace.slug}_customers",
        )
        value_proposition = st.text_area(
            "Value proposition",
            value=workspace.value_proposition,
            key=f"profile_{workspace.slug}_value",
        )
        geography_summary = st.text_area(
            "Geographic summary",
            value=workspace.geography_summary,
            key=f"profile_{workspace.slug}_geography",
        )
        submitted = st.form_submit_button("Save workspace profile")

    if not submitted:
        return

    try:
        profile = WorkspaceProfile(
            name=name,
            company_name=company_name,
            product_name=product_name,
            target_customer_summary=target_customer_summary,
            value_proposition=value_proposition,
            geography_summary=geography_summary,
        )
        workspace_service.update_profile(workspace.slug, profile)
    except ValidationError as exc:
        messages = "; ".join(error["msg"] for error in exc.errors())
        st.error(f"Please correct the workspace profile: {messages}")
    except (DatabaseError, WorkspaceNotFoundError) as exc:
        logger.exception("Unable to save workspace profile.")
        st.error(f"Workspace profile could not be saved: {exc}")
    else:
        st.session_state["workspace_profile_saved"] = True
        st.rerun()
