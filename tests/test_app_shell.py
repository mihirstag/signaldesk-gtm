from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_sidebar_navigation_shows_page_specific_empty_states(
    monkeypatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv(
        "SIGNALDESK_DB_PATH",
        str(tmp_path / "signaldesk.sqlite3"),
    )
    app_path = Path(__file__).resolve().parents[1] / "app.py"
    app = AppTest.from_file(str(app_path)).run()

    assert app.title[0].value == "Dashboard"
    assert "no example performance data" in app.info[0].value
    assert app.sidebar.selectbox[0].value == "silicon-bricks"

    app.sidebar.radio[0].set_value("Research").run()

    assert app.title[0].value == "Research"
    assert "planned for a later implementation phase" in app.info[0].value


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
