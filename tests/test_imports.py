import sqlite3
from pathlib import Path

import pytest

from signaldesk.db.connection import database_connection
from signaldesk.db.errors import DatabaseError
from signaldesk.db.migration_runner import initialize_database
from signaldesk.domain.errors import (
    ImportConfirmationRequiredError,
    ImportFileError,
)
from signaldesk.domain.leads import CompanyInput
from signaldesk.services.imports import (
    MAX_CSV_BYTES,
    MAX_CSV_ROWS,
    ImportService,
)
from signaldesk.services.leads import LeadService
from signaldesk.services.workspaces import WorkspaceService


@pytest.fixture
def import_context(database_path: Path) -> tuple[ImportService, LeadService, int, int]:
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    general_machines = workspaces.get_workspace("general-machines")
    silicon_bricks = workspaces.get_workspace("silicon-bricks")
    return (
        ImportService(database_path),
        LeadService(database_path),
        general_machines.id,
        silicon_bricks.id,
    )


def test_csv_upload_validates_extension_encoding_size_and_empty_content(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, _, workspace_id, _ = import_context
    with pytest.raises(ImportFileError, match="\\.csv"):
        imports.preview_csv(workspace_id, "leads.txt", b"company_name\nExample")
    with pytest.raises(ImportFileError, match="UTF-8"):
        imports.preview_csv(workspace_id, "leads.csv", b"\xff\xfe")
    with pytest.raises(ImportFileError, match="5 MB"):
        imports.preview_csv(
            workspace_id,
            "leads.csv",
            b"x" * (MAX_CSV_BYTES + 1),
        )
    with pytest.raises(ImportFileError, match="empty"):
        imports.preview_csv(workspace_id, "leads.csv", b"")


def test_csv_header_validation_and_custom_column_mapping(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, _, workspace_id, _ = import_context
    with pytest.raises(ImportFileError, match="company_name"):
        imports.preview_csv(
            workspace_id,
            "leads.csv",
            b"website,industry\nshop.test,Retail",
        )
    with pytest.raises(ImportFileError, match="Unsupported CSV column"):
        imports.preview_csv(
            workspace_id,
            "leads.csv",
            b"company_name,unknown_field\nExample,value",
        )
    with pytest.raises(ImportFileError, match="multiple columns"):
        imports.preview_csv(
            workspace_id,
            "leads.csv",
            b"company_name,company\nExample,Example",
        )

    content = b"Organization,Home Page\nExample Commerce,shop.example.com\n"
    headers = imports.read_csv_headers("leads.csv", content)
    preview = imports.preview_csv(
        workspace_id,
        "leads.csv",
        content,
        column_mapping={
            "Organization": "company_name",
            "Home Page": "website",
        },
    )

    assert headers == ("Organization", "Home Page")
    assert preview.valid_rows == 1
    assert preview.candidates[0].company.normalized_domain == "shop.example.com"


def test_csv_malformed_quoting_is_rejected(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, _, workspace_id, _ = import_context

    with pytest.raises(ImportFileError, match="malformed"):
        imports.preview_csv(
            workspace_id,
            "leads.csv",
            b'company_name,description\nExample,"unclosed field',
        )


def test_csv_row_limit_is_enforced(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, _, workspace_id, _ = import_context
    rows = ["company_name"] + [f"Company {index}" for index in range(MAX_CSV_ROWS + 1)]

    with pytest.raises(ImportFileError, match="1000 data-row"):
        imports.preview_csv(workspace_id, "leads.csv", "\n".join(rows).encode("utf-8"))


def test_csv_invalid_email_and_url_rows_are_rejected_without_raw_values(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, _, workspace_id, _ = import_context
    content = (
        b"company_name,website,contact_name,work_email\n"
        b"Bad Email,shop.example.com,Ada,not-an-email\n"
        b"Bad URL,javascript:alert(1),,\n"
    )

    preview = imports.preview_csv(workspace_id, "upload.csv", content)

    assert preview.total_rows == 2
    assert preview.valid_rows == 0
    assert preview.rejected_rows == 2
    assert all(result.state == "rejected" for result in preview.row_results)
    assert "not-an-email" not in repr(preview)


def test_csv_duplicate_domains_are_reviewed_and_similar_names_warn(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, leads, workspace_id, _ = import_context
    leads.create_company(
        workspace_id,
        CompanyInput(name="Acme Retail", website_url="existing.example"),
    )
    content = (
        b"company_name,website\n"
        b"Existing domain,existing.example\n"
        b"Acme Retail,another.example\n"
        b"Duplicate domain,another.example\n"
    )

    preview = imports.preview_csv(workspace_id, "leads.csv", content)

    assert preview.total_rows == 3
    assert preview.valid_rows == 1
    assert preview.duplicate_rows == 2
    assert preview.rejected_rows == 0
    assert preview.candidates[0].warnings
    with pytest.raises(ImportConfirmationRequiredError):
        imports.commit_import(
            preview,
            confirm_similar_name_warnings=False,
        )


def test_csv_import_preview_commit_summary_and_workspace_isolation(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, leads, workspace_id, other_workspace_id = import_context
    content = (
        b"company_name,website,country,contact_name,work_email,source_url,notes\n"
        b"Example Shop,shop.example.com,India,Ada Lovelace,ada@example.com,"
        b"https://source.example/about,Reviewed prospect\n"
        b"Another Shop,another.example.com,Thailand,,,\n"
    )
    preview = imports.preview_csv(workspace_id, "folder/leads.csv", content)

    assert preview.filename == "leads.csv"
    assert preview.valid_rows == 2
    assert preview.rejected_rows == 0
    summary = imports.commit_import(
        preview,
        confirm_similar_name_warnings=True,
    )

    assert summary.total_rows == 2
    assert summary.valid_rows == 2
    assert summary.created_companies == 2
    assert summary.created_contacts == 1
    assert summary.created_leads == 2
    assert summary.duplicate_rows == 0
    assert summary.rejected_rows == 0
    assert len(leads.list_companies(workspace_id)) == 2
    assert len(leads.list_contacts(workspace_id)) == 1
    assert len(leads.list_leads(workspace_id)) == 2
    assert leads.list_companies(other_workspace_id) == ()
    assert imports.list_import_batches(other_workspace_id) == ()
    batch = imports.list_import_batches(workspace_id)[0]
    assert batch.filename == "leads.csv"
    assert batch.created_rows == 2


def test_csv_import_transaction_rolls_back_all_rows_on_failure(
    import_context: tuple[ImportService, LeadService, int, int],
    database_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    imports, _, workspace_id, _ = import_context
    content = (
        b"company_name,website,contact_name,work_email\n"
        b"First Shop,first.example,Ada,ada@example.com\n"
        b"Second Shop,second.example,Rae,rae@example.com\n"
    )
    preview = imports.preview_csv(workspace_id, "leads.csv", content)

    def fail_contact_insert(connection, company_id, contact):
        raise DatabaseError("injected contact persistence failure")

    monkeypatch.setattr(
        imports._repository,
        "_create_contact_in_transaction",
        fail_contact_insert,
    )
    with pytest.raises(DatabaseError, match="injected"):
        imports.commit_import(
            preview,
            confirm_similar_name_warnings=True,
        )

    with database_connection(database_path) as connection:
        counts = {
            table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("companies", "contacts", "leads", "import_batches")
        }
    assert counts == {
        "companies": 0,
        "contacts": 0,
        "leads": 0,
        "import_batches": 0,
    }


def test_csv_empty_and_missing_header_rows_are_rejected(
    import_context: tuple[ImportService, LeadService, int, int],
) -> None:
    imports, _, workspace_id, _ = import_context

    with pytest.raises(ImportFileError, match="empty"):
        imports.preview_csv(workspace_id, "leads.csv", b"")
    with pytest.raises(ImportFileError, match="header row"):
        imports.preview_csv(workspace_id, "leads.csv", b"\n")
