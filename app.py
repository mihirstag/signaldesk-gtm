"""Streamlit entry point for SignalDesk."""

import streamlit as st

from signaldesk.config import ConfigurationError, Settings, load_settings
from signaldesk.db.errors import DatabaseError
from signaldesk.db.migration_runner import initialize_database
from signaldesk.logging_config import configure_logging
from signaldesk.services.imports import ImportService
from signaldesk.services.email import EmailService
from signaldesk.services.analytics import AnalyticsService
from signaldesk.services.leads import LeadService
from signaldesk.services.research import ResearchService
from signaldesk.services.scoring import ScoringService
from signaldesk.services.campaigns import CampaignService
from signaldesk.services.outreach import OutreachService
from signaldesk.services.workspaces import WorkspaceService
from signaldesk.ui.app_shell import render_app


def main() -> None:
    """Validate startup configuration and render the initial application shell."""
    st.set_page_config(
        page_title="SignalDesk",
        page_icon="S",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    logger = configure_logging()

    try:
        with st.spinner("Loading local configuration..."):
            settings: Settings = load_settings()
            initialize_database(settings.database_path)
            workspace_service = WorkspaceService(settings.database_path)
            workspace_service.ensure_initial_workspaces()
            lead_service = LeadService(settings.database_path)
            import_service = ImportService(settings.database_path)
            research_service = ResearchService(
                settings.database_path,
                lead_service=lead_service,
            )
            scoring_service = ScoringService(settings.database_path)
            scoring_service.ensure_initial_configurations(
                workspace_service.list_workspaces()
            )
            email_service = EmailService(
                settings.database_path,
                openai_api_key=(
                    settings.openai_api_key.get_secret_value()
                    if settings.openai_api_key is not None
                    else None
                ),
                openai_model=settings.openai_model,
            )
            campaign_service = CampaignService(
                settings.database_path,
                scoring_service=scoring_service,
            )
            outreach_service = OutreachService(settings.database_path)
            analytics_service = AnalyticsService(settings.database_path)
    except ConfigurationError as exc:
        logger.error("Invalid application configuration: %s", exc)
        st.title("SignalDesk")
        st.error("SignalDesk could not start because its configuration is invalid.")
        st.caption(str(exc))
        return
    except DatabaseError as exc:
        logger.exception("Unable to initialize the SignalDesk database.")
        st.title("SignalDesk")
        st.error("SignalDesk could not initialize its local database.")
        st.caption(str(exc))
        return

    configure_logging(settings.log_level)
    render_app(
        workspace_service,
        lead_service,
        import_service,
        research_service,
        scoring_service,
        email_service,
        campaign_service,
        outreach_service,
        analytics_service,
    )


if __name__ == "__main__":
    main()
