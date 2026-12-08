from pathlib import Path

from streamlit.testing.v1 import AppTest

from signaldesk.domain.leads import CompanyInput, LeadInput
from signaldesk.services.leads import LeadService
from signaldesk.services.workspaces import WorkspaceService


def _app_for_temp_database(monkeypatch, tmp_path: Path) -> AppTest:
    monkeypatch.setenv("SIGNALDESK_DB_PATH", str(tmp_path / "signaldesk.sqlite3"))
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    return AppTest.from_file(str(app_path)).run()


def _set_text_input(app: AppTest, label: str, value: str) -> None:
    next(element for element in app.text_input if element.label == label).set_value(value)


def _click_button(app: AppTest, label: str) -> None:
    next(element for element in app.button if element.label == label).click()


def _set_radio(app: AppTest, label: str, value: str) -> None:
    next(element for element in app.radio if element.label == label).set_value(value).run()


def test_ui_creates_and_edits_company_contact_and_lead(
    monkeypatch,
    tmp_path: Path,
) -> None:
    app = _app_for_temp_database(monkeypatch, tmp_path)
    app.sidebar.radio[0].set_value("Leads").run()
    _set_radio(app, "Lead management", "Companies")
    _set_text_input(app, "Company name", "UI Commerce")
    _set_text_input(app, "Website URL", "ui-commerce.example")
    _set_text_input(app, "Industry", "E-commerce")
    _click_button(app, "Create company")
    app.run()
    assert not app.exception

    database_path = tmp_path / "signaldesk.sqlite3"
    workspace_id = WorkspaceService(database_path).get_workspace("silicon-bricks").id
    lead_service = LeadService(database_path)
    company = lead_service.list_companies(workspace_id)[0]
    assert company.name == "UI Commerce"

    _set_radio(app, "Company action", "Edit")
    _set_text_input(app, "Company name", "UI Commerce Updated")
    _click_button(app, "Save company")
    app.run()
    assert lead_service.get_company(workspace_id, company.id).name == "UI Commerce Updated"

    _set_radio(app, "Lead management", "Contacts")
    _set_text_input(app, "First name", "Ada")
    _set_text_input(app, "Last name", "Lovelace")
    _set_text_input(app, "Work email", "ada@example.com")
    _click_button(app, "Create contact")
    app.run()
    assert not app.exception
    contact = lead_service.list_contacts(workspace_id)[0]
    assert contact.full_name == "Ada Lovelace"

    contact_action = next(element for element in app.radio if element.label == "Contact action")
    contact_action.set_value("Edit").run()
    _set_text_input(app, "Job title", "Project Director")
    _click_button(app, "Save contact")
    app.run()
    assert lead_service.get_contact(workspace_id, contact.id).job_title == "Project Director"

    _set_radio(app, "Lead management", "Leads")
    next(
        element for element in app.selectbox
        if element.label == "Lead contact (optional)"
    ).set_value(contact.id)
    _click_button(app, "Create lead")
    app.run()
    lead = lead_service.list_leads(workspace_id)[0]
    assert lead.company_id == company.id
    assert lead.contact_id == contact.id

    _set_radio(app, "Lead action", "Edit")
    next(element for element in app.selectbox if element.label == "Source").set_value(
        "synthetic_demo"
    )
    _click_button(app, "Save lead")
    app.run()
    assert lead_service.get_lead(workspace_id, lead.id).source == "synthetic_demo"


def test_ui_shows_duplicate_contact_email_warning(
    monkeypatch,
    tmp_path: Path,
) -> None:
    app = _app_for_temp_database(monkeypatch, tmp_path)
    app.sidebar.radio[0].set_value("Leads").run()
    _set_text_input(app, "Company name", "Duplicate Contact Co")
    _click_button(app, "Create company")
    app.run()

    _set_radio(app, "Lead management", "Contacts")
    _set_text_input(app, "First name", "First")
    _set_text_input(app, "Work email", "same@example.com")
    _click_button(app, "Create contact")
    app.run()

    contact_action = next(element for element in app.radio if element.label == "Contact action")
    contact_action.set_value("Create").run()
    _set_text_input(app, "First name", "Second")
    _set_text_input(app, "Work email", "SAME@example.com")
    _click_button(app, "Create contact")
    app.run()

    assert any("already exists" in alert.value for alert in app.warning)


def test_lead_ui_is_workspace_scoped(
    monkeypatch,
    tmp_path: Path,
) -> None:
    app = _app_for_temp_database(monkeypatch, tmp_path)
    app.sidebar.selectbox[0].set_value("general-machines").run()
    app.sidebar.radio[0].set_value("Leads").run()
    _set_radio(app, "Lead management", "Leads")

    assert "No leads match these filters." in app.info[0].value
    assert any(
        "Create a company before adding a lead." in message.value
        or "Create a company before adding leads." in message.value
        for message in app.info
    )


def test_lead_list_exposes_fit_score_and_qualification_controls(
    monkeypatch,
    tmp_path: Path,
) -> None:
    app = _app_for_temp_database(monkeypatch, tmp_path)
    database_path = tmp_path / "signaldesk.sqlite3"
    workspace_id = WorkspaceService(database_path).get_workspace("silicon-bricks").id
    leads = LeadService(database_path)
    company = leads.create_company(
        workspace_id,
        CompanyInput(name="Scored UI Company", industry="Property Developer"),
    )
    leads.create_lead(workspace_id, LeadInput(company_id=company.id))

    app.sidebar.radio[0].set_value("Leads").run()
    _set_radio(app, "Lead management", "Leads")

    assert any(element.label == "Qualification" for element in app.selectbox)
    assert any(element.label == "Sort leads" for element in app.selectbox)
    assert any(
        element.label.startswith("Scoring breakdown · Scored UI Company")
        for element in app.expander
    )
    assert not app.exception
