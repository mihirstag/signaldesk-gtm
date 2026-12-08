from unittest.mock import MagicMock, Mock, call

import app
from signaldesk.config import Settings


def test_main_validates_settings_before_rendering(monkeypatch) -> None:
    settings = Settings(
        environment="test",
        database_path="signaldesk.sqlite3",
        log_level="DEBUG",
    )
    set_page_config = Mock()
    configure_logging = Mock()
    spinner = MagicMock()
    render_app = Mock()
    workspace_service = Mock()
    lead_service = Mock()
    import_service = Mock()
    research_service = Mock()
    scoring_service = Mock()
    email_service = Mock()
    campaign_service = Mock()
    outreach_service = Mock()
    analytics_service = Mock()

    monkeypatch.setattr(app.st, "set_page_config", set_page_config)
    monkeypatch.setattr(app.st, "spinner", spinner)
    monkeypatch.setattr(app, "configure_logging", configure_logging)
    monkeypatch.setattr(app, "load_settings", lambda: settings)
    monkeypatch.setattr(app, "initialize_database", Mock())
    monkeypatch.setattr(app, "WorkspaceService", Mock(return_value=workspace_service))
    monkeypatch.setattr(app, "LeadService", Mock(return_value=lead_service))
    monkeypatch.setattr(app, "ImportService", Mock(return_value=import_service))
    monkeypatch.setattr(
        app,
        "ResearchService",
        Mock(return_value=research_service),
    )
    monkeypatch.setattr(
        app,
        "ScoringService",
        Mock(return_value=scoring_service),
    )
    monkeypatch.setattr(app, "EmailService", Mock(return_value=email_service))
    monkeypatch.setattr(app, "CampaignService", Mock(return_value=campaign_service))
    monkeypatch.setattr(app, "OutreachService", Mock(return_value=outreach_service))
    monkeypatch.setattr(app, "AnalyticsService", Mock(return_value=analytics_service))
    monkeypatch.setattr(app, "render_app", render_app)

    app.main()

    set_page_config.assert_called_once()
    spinner.assert_called_once_with("Loading local configuration...")
    configure_logging.assert_has_calls([call(), call("DEBUG")])
    workspace_service.ensure_initial_workspaces.assert_called_once()
    scoring_service.ensure_initial_configurations.assert_called_once_with(
        workspace_service.list_workspaces.return_value
    )
    render_app.assert_called_once_with(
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


def test_invalid_settings_show_error_without_rendering_app(monkeypatch) -> None:
    logger = Mock()
    set_page_config = Mock()
    spinner = MagicMock()
    configure_logging = Mock(return_value=logger)
    load_settings = Mock(
        side_effect=app.ConfigurationError("SIGNALDESK_LOG_LEVEL must be valid.")
    )
    title = Mock()
    show_error = Mock()
    caption = Mock()
    render_app = Mock()

    monkeypatch.setattr(app.st, "set_page_config", set_page_config)
    monkeypatch.setattr(app.st, "spinner", spinner)
    monkeypatch.setattr(app, "configure_logging", configure_logging)
    monkeypatch.setattr(app, "load_settings", load_settings)
    monkeypatch.setattr(app.st, "title", title)
    monkeypatch.setattr(app.st, "error", show_error)
    monkeypatch.setattr(app.st, "caption", caption)
    monkeypatch.setattr(app, "render_app", render_app)
    monkeypatch.setattr(app, "ResearchService", Mock())

    app.main()

    render_app.assert_not_called()
    spinner.assert_called_once_with("Loading local configuration...")
    show_error.assert_called_once()
    caption.assert_called_once()
    logger.error.assert_called_once()


def test_database_initialization_error_is_reported_without_rendering(
    monkeypatch,
) -> None:
    logger = Mock()
    configure_logging = Mock(return_value=logger)
    spinner = MagicMock()
    render_app = Mock()
    show_error = Mock()

    monkeypatch.setattr(app.st, "set_page_config", Mock())
    monkeypatch.setattr(app.st, "spinner", spinner)
    monkeypatch.setattr(app.st, "title", Mock())
    monkeypatch.setattr(app.st, "error", show_error)
    monkeypatch.setattr(app.st, "caption", Mock())
    monkeypatch.setattr(app, "configure_logging", configure_logging)
    monkeypatch.setattr(
        app,
        "load_settings",
        lambda: Settings(
            environment="test",
            database_path="unused.sqlite3",
            log_level="INFO",
        ),
    )
    monkeypatch.setattr(
        app,
        "initialize_database",
        Mock(side_effect=app.DatabaseError("database unavailable")),
    )
    monkeypatch.setattr(app, "render_app", render_app)
    monkeypatch.setattr(app, "ResearchService", Mock())

    app.main()

    show_error.assert_called_once_with(
        "SignalDesk could not initialize its local database."
    )
    render_app.assert_not_called()
    logger.exception.assert_called_once()
