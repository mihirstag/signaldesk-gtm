from pathlib import Path

from streamlit.testing.v1 import AppTest

from signaldesk.db.migration_runner import initialize_database
from signaldesk.domain.leads import CompanyInput, LeadInput
from signaldesk.services.leads import LeadService
from signaldesk.services.email import EmailService
from signaldesk.services.scoring import ScoringService
from signaldesk.services.workspaces import WorkspaceService
from signaldesk.services.campaigns import CampaignService

def test_sidebar_navigation_renders_research_page(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(tmp_path / "signaldesk.sqlite3"),
    )
    database_path = tmp_path / "signaldesk.sqlite3"
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    silicon_bricks = next(
        workspace
        for workspace in workspaces.list_workspaces()
        if workspace.slug == "silicon-bricks"
    )
    LeadService(database_path).create_company(
        silicon_bricks.id,
        CompanyInput(name="Research UI test company"),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()

    assert app.title[0].value == "Dashboard"
    assert "no example performance data" in app.info[0].value
    assert app.sidebar.selectbox[0].value == "silicon-bricks"

    app.sidebar.radio[0].set_value("Research").run()

    assert app.title[0].value == "Research"
    assert any(element.label == "Company to research" for element in app.selectbox)
    assert any(
        element.label == "Research Website" and element.disabled
        for element in app.button
    )


def test_sidebar_navigation_renders_icp_configuration_and_scoring(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(tmp_path / "signaldesk.sqlite3"),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()

    app.sidebar.radio[0].set_value("ICP & Scoring").run()

    assert app.title[0].value == "ICP & Scoring"
    assert any(element.label == "Qualification threshold" for element in app.slider)
    assert any(
        element.label == "Save as a new ICP version" for element in app.button
    )
    assert not app.exception


def test_icp_configuration_ui_saves_a_new_persistent_version(
    monkeypatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "signaldesk.sqlite3"
    monkeypatch.setenv("SIGNALDESK_DB_PATH", str(database_path))
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()
    app.sidebar.radio[0].set_value("ICP & Scoring").run()

    next(
        element for element in app.slider
        if element.label == "Qualification threshold"
    ).set_value(85)
    next(
        element for element in app.button
        if element.label == "Save as a new ICP version"
    ).click().run()

    workspace_id = WorkspaceService(database_path).get_workspace("silicon-bricks").id
    configuration = ScoringService(database_path).get_configuration(workspace_id)
    assert configuration.rule_set.version == 2
    assert configuration.rule_set.qualification_threshold == 85
    assert any("Saved ICP configuration version 2" in item.value for item in app.success)
    assert not app.exception


def test_email_studio_generates_saves_and_edits_template_draft(
    monkeypatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "signaldesk.sqlite3"
    monkeypatch.setenv("SIGNALDESK_DB_PATH", str(database_path))
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id
    leads = LeadService(database_path)
    company = leads.create_company(
        workspace_id,
        CompanyInput(name="Email Studio UI test company"),
    )
    lead = leads.create_lead(
        workspace_id,
        LeadInput(company_id=company.id),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run(timeout=10)
    app.sidebar.radio[0].set_value("Email Studio").run(timeout=10)

    assert app.title[0].value == "Email Studio"
    assert any("never sends email" in item.value for item in app.info)
    app.button(key=f"generate_email_{workspace_id}_{lead.id}").click().run(timeout=10)
    assert any(
        element.value.startswith("A quick note about")
        for element in app.code
    )
    editor_key = f"email_editor_{workspace_id}_{lead.id}"
    app.text_input(key=f"{editor_key}_subject_a").set_value("Preserve this work").run(
        timeout=10
    )
    app.radio(key=f"email_generation_mode_{workspace_id}_{lead.id}").set_value(
        "OpenAI API"
    ).run(timeout=10)
    app.button(key=f"generate_email_{workspace_id}_{lead.id}").click().run(timeout=10)
    assert any("Set OPENAI_API_KEY" in item.value for item in app.error)
    assert (
        app.text_input(key=f"{editor_key}_subject_a").value
        == "Preserve this work"
    )
    app.radio(key=f"email_generation_mode_{workspace_id}_{lead.id}").set_value(
        "Template"
    ).run(timeout=10)
    next(
        button for button in app.button if button.label == "Save as draft"
    ).click().run(timeout=10)

    saved = EmailService(database_path).list_drafts(workspace_id, lead_id=lead.id)
    assert len(saved) == 1
    assert saved[0].generation_method == "template"
    assert saved[0].status == "draft"

    app.button(key=f"load_email_draft_{workspace_id}_{lead.id}").click().run(timeout=10)
    app.text_input(key=f"{editor_key}_subject_a").set_value("Edited UI subject")
    app.text_input(key=f"{editor_key}_subject_b").set_value("Alternative UI subject")
    app.text_area(key=f"{editor_key}_body").set_value("Edited UI body.")
    next(
        button for button in app.button if button.label == "Save draft edits"
    ).click().run(timeout=10)

    updated = EmailService(database_path).get_draft(workspace_id, saved[0].id)
    assert updated.subject_a == "Edited UI subject"
    assert updated.subject_b == "Alternative UI subject"
    assert updated.body == "Edited UI body."
    assert not app.exception


def test_campaigns_ui_creates_campaign_and_opens_workspace_detail(
    monkeypatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "signaldesk.sqlite3"
    monkeypatch.setenv("SIGNALDESK_DB_PATH", str(database_path))
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run(timeout=10)

    app.sidebar.radio[0].set_value("Campaigns & Outreach").run(timeout=10)

    assert app.title[0].value == "Campaigns & Outreach"
    assert any("Nothing is sent automatically" in item.value for item in app.info)
    next(
        element for element in app.text_input if element.label == "Campaign name"
    ).set_value("UI campaign")
    next(
        button for button in app.button if button.label == "Create campaign"
    ).click().run(timeout=10)

    workspace_id = WorkspaceService(database_path).get_workspace("silicon-bricks").id
    campaign = CampaignService(database_path).list_campaigns(workspace_id)[0]
    assert campaign.name == "UI campaign"

    app.radio(key=f"campaign_workspace_section_{workspace_id}").set_value(
        "Campaign detail"
    ).run(timeout=10)
    assert any(element.label == "Campaign" for element in app.selectbox)
    assert not app.exception


def test_analytics_and_deferred_deliverability_navigation(
    monkeypatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "signaldesk.sqlite3"
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(database_path),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run(timeout=10)

    app.sidebar.radio[0].set_value("Analytics").run(timeout=10)

    assert app.title[0].value == "Analytics"
    assert any("No leads, saved drafts, or outreach events" in item.value for item in app.info)
    assert not app.exception

    workspace_id = WorkspaceService(database_path).get_workspace("silicon-bricks").id
    app.radio(key=f"analytics_date_mode_{workspace_id}").set_value(
        "Custom range"
    ).run(timeout=10)
    assert any(element.label == "From" for element in app.date_input)
    assert any(element.label == "Through" for element in app.date_input)
    assert not app.exception

    app.sidebar.radio[0].set_value("Deliverability").run(timeout=10)

    assert app.title[0].value == "Deliverability"
    assert any("not included in this release" in item.value for item in app.info)
    assert not app.exception


def test_scored_leads_can_be_filtered_and_sorted_by_fit(
    monkeypatch,
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "signaldesk.sqlite3"
    monkeypatch.setenv("SIGNALDESK_DB_PATH", str(database_path))
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id
    leads = LeadService(database_path)

    qualified_company = leads.create_company(
        workspace_id,
        CompanyInput(
            name="A Qualified Property Developer",
            industry="Property developer",
            country="India",
        ),
    )
    not_qualified_company = leads.create_company(
        workspace_id,
        CompanyInput(
            name="B Unqualified Software Vendor",
            industry="Software services",
            country="France",
        ),
    )
    leads.create_lead(
        workspace_id,
        LeadInput(company_id=qualified_company.id),
    )
    leads.create_lead(
        workspace_id,
        LeadInput(company_id=not_qualified_company.id),
    )

    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run(timeout=10)
    app.sidebar.radio[0].set_value("ICP & Scoring").run(timeout=10)

    app.selectbox(key=f"scoring_qualification_filter_{workspace_id}").set_value(
        "Qualified"
    ).run(timeout=10)
    score_rows = app.dataframe[1].value
    assert len(score_rows) == 1
    assert score_rows.iloc[0]["Company"] == qualified_company.name

    app.selectbox(key=f"scoring_qualification_filter_{workspace_id}").set_value(
        "All statuses"
    )
    app.checkbox(key=f"scoring_descending_{workspace_id}").set_value(False).run(
        timeout=10
    )
    rows = app.dataframe[1].value
    assert list(rows["Company"]) == [
        not_qualified_company.name,
        qualified_company.name,
    ]
    assert list(rows["ICP Fit"]) == [0, 100]
    assert not app.exception


def test_workspace_selector_switches_active_workspace(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(tmp_path / "signaldesk.sqlite3"),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()

    assert "Active workspace: Silicon Bricks" in app.caption[0].value

    app.sidebar.selectbox[0].set_value("general-machines").run()

    assert "Active workspace: General Machines - StoreScore" in app.caption[0].value


def test_workspace_profile_page_shows_editable_company_information(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(tmp_path / "signaldesk.sqlite3"),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()

    app.sidebar.radio[0].set_value("Workspaces").run()

    assert app.title[0].value == "Workspaces"
    assert any(element.label == "Company name" for element in app.text_input)
    assert any(
        element.label == "Target customer summary" for element in app.text_area
    )


def test_workspace_profile_can_be_saved_from_the_ui(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(tmp_path / "signaldesk.sqlite3"),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()
    app.sidebar.radio[0].set_value("Workspaces").run()

    app.text_input(key="profile_silicon-bricks_name").set_value(
        "Silicon Bricks Updated"
    )
    app.button[0].click().run()

    assert "Workspace profile saved." in app.success[0].value
    assert (
        app.text_input(key="profile_silicon-bricks_name").value
        == "Silicon Bricks Updated"
    )
