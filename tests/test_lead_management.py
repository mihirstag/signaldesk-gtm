import shutil
import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError

from signaldesk.db.connection import database_connection
from signaldesk.db.migration_runner import initialize_database
from signaldesk.domain.errors import (
    CompanyNotFoundError,
    ContactNotFoundError,
    DuplicateCompanyDomainError,
    DuplicateContactEmailError,
    DuplicateLeadError,
    LeadNotFoundError,
    SimilarCompanyNameWarning,
)
from signaldesk.domain.leads import CompanyInput, ContactInput, LeadInput
from signaldesk.services.leads import LeadService
from signaldesk.services.workspaces import WorkspaceService


def test_contact_input_derives_full_name_from_first_and_last_name() -> None:
    contact = ContactInput(first_name="Ada", last_name="Lovelace")

    assert contact.full_name == "Ada Lovelace"


def test_contact_input_preserves_and_normalizes_explicit_full_name() -> None:
    contact = ContactInput(
        first_name="Ada",
        last_name="Lovelace",
        full_name="  Countess   Ada Lovelace  ",
    )

    assert contact.full_name == "Countess Ada Lovelace"


def test_contact_input_derives_full_name_from_first_name_only() -> None:
    contact = ContactInput(first_name="Ada")

    assert contact.full_name == "Ada"


def test_contact_input_derives_full_name_from_last_name_only() -> None:
    contact = ContactInput(last_name="Lovelace")

    assert contact.full_name == "Lovelace"


def test_contact_input_removes_surrounding_name_whitespace() -> None:
    contact = ContactInput(first_name="  Ada  ", last_name="  Lovelace  ")

    assert contact.full_name == "Ada Lovelace"


def test_partial_contact_name_migration_preserves_existing_relationships(
    database_path: Path,
    tmp_path: Path,
) -> None:
    migration_directory = tmp_path / "migrations_v2"
    migration_directory.mkdir()
    source_directory = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "signaldesk"
        / "db"
        / "migrations"
    )
    for migration_name in (
        "001_create_workspaces.sql",
        "002_create_lead_management.sql",
    ):
        shutil.copy2(source_directory / migration_name, migration_directory)

    initialize_database(database_path, migration_directory)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id
    service = LeadService(database_path)
    company = service.create_company(
        workspace_id,
        CompanyInput(name="Name Migration Co"),
    )
    contact = service.create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="Ada", last_name="Lovelace"),
    )
    lead = service.create_lead(
        workspace_id,
        LeadInput(company_id=company.id, contact_id=contact.id),
    )

    initialize_database(database_path)

    migrated_contact = service.get_contact(workspace_id, contact.id)
    migrated_lead = service.get_lead(workspace_id, lead.id)
    last_name_only = service.create_contact(
        workspace_id,
        company.id,
        ContactInput(last_name="Byron"),
    )
    with database_connection(database_path) as connection:
        foreign_key_violations = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

    assert migrated_contact.full_name == "Ada Lovelace"
    assert migrated_lead.contact_id == contact.id
    assert last_name_only.first_name == ""
    assert last_name_only.full_name == "Byron"
    assert foreign_key_violations == []


@pytest.fixture
def prospect_context(database_path: Path) -> tuple[LeadService, int, int]:
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    general_machines = workspaces.get_workspace("general-machines")
    silicon_bricks = workspaces.get_workspace("silicon-bricks")
    return LeadService(database_path), general_machines.id, silicon_bricks.id


def test_company_creation_normalizes_domain_and_editing_is_workspace_scoped(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, other_workspace_id = prospect_context
    company = service.create_company(
        workspace_id,
        CompanyInput(
            name="Example Commerce",
            website_url="HTTPS://WWW.Example.COM:443/shop",
            industry="Retail",
            country="India",
            city="Mumbai",
            description="Online store",
        ),
    )

    assert company.website_url == "https://example.com/shop"
    assert company.normalized_domain == "example.com"
    assert company.normalized_name == "example commerce"
    updated = service.update_company(
        workspace_id,
        company.id,
        CompanyInput(name="Example Commerce Updated", website_url="example.com"),
    )
    assert updated.name == "Example Commerce Updated"
    with pytest.raises(CompanyNotFoundError):
        service.get_company(other_workspace_id, company.id)


def test_company_url_validation_and_domain_duplicate_rules(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, _ = prospect_context
    with pytest.raises(ValidationError):
        CompanyInput(name="Invalid", website_url="javascript:alert(1)")

    service.create_company(
        workspace_id,
        CompanyInput(name="Retail One", website_url="https://shop.example.com"),
    )
    with pytest.raises(DuplicateCompanyDomainError):
        service.create_company(
            workspace_id,
            CompanyInput(name="Retail Two", website_url="http://www.shop.example.com"),
        )
    with pytest.raises(SimilarCompanyNameWarning) as warning:
        service.create_company(
            workspace_id,
            CompanyInput(name="Retail One", website_url="https://another.example.com"),
        )
    assert warning.value.names == ("Retail One",)
    separate = service.create_company(
        workspace_id,
        CompanyInput(name="Retail One", website_url="https://another.example.com"),
        allow_similar_name=True,
    )
    assert separate.id != 0


def test_contact_email_validation_normalization_and_editing(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, _ = prospect_context
    company = service.create_company(workspace_id, CompanyInput(name="Contact Co"))
    contact = service.create_contact(
        workspace_id,
        company.id,
        ContactInput(
            first_name="Ada",
            last_name="Lovelace",
            email="  ADA@Example.com ",
            job_title="Founder",
            linkedin_url="https://www.linkedin.com/in/ada",
        ),
    )

    assert contact.full_name == "Ada Lovelace"
    assert contact.email == "ADA@Example.com"
    assert contact.normalized_email == "ada@example.com"
    updated = service.update_contact(
        workspace_id,
        contact.id,
        company.id,
        ContactInput(first_name="Ada", last_name="Byron", email=None),
    )
    assert updated.full_name == "Ada Byron"
    assert updated.email is None

    with pytest.raises(ValidationError):
        ContactInput(first_name="Invalid", email="not-an-email")


def test_contact_email_is_unique_per_company(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, _ = prospect_context
    company = service.create_company(workspace_id, CompanyInput(name="Email Co"))
    service.create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="First", email="person@example.com"),
    )

    with pytest.raises(DuplicateContactEmailError):
        service.create_contact(
            workspace_id,
            company.id,
            ContactInput(first_name="Second", email="PERSON@EXAMPLE.COM"),
        )


def test_lead_creation_editing_duplicates_and_workspace_isolation(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, other_workspace_id = prospect_context
    company = service.create_company(workspace_id, CompanyInput(name="Lead Co"))
    contact = service.create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="Rae", last_name="Prospect"),
    )
    lead = service.create_lead(
        workspace_id,
        LeadInput(company_id=company.id, contact_id=contact.id, source="manual"),
    )

    assert service.list_leads(workspace_id)[0].id == lead.id
    assert service.list_leads(other_workspace_id) == ()
    with pytest.raises(DuplicateLeadError):
        service.create_lead(
            workspace_id,
            LeadInput(company_id=company.id, contact_id=contact.id),
        )
    edited = service.update_lead(
        workspace_id,
        lead.id,
        LeadInput(company_id=company.id, source="synthetic_demo"),
    )
    assert edited.source == "synthetic_demo"
    with pytest.raises(LeadNotFoundError):
        service.get_lead(other_workspace_id, lead.id)

    with pytest.raises(DuplicateLeadError):
        service.create_lead(workspace_id, LeadInput(company_id=company.id))


def test_cross_workspace_and_cross_company_relationships_are_rejected(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, other_workspace_id = prospect_context
    company = service.create_company(workspace_id, CompanyInput(name="First Co"))
    different_company = service.create_company(
        workspace_id,
        CompanyInput(name="Different Co"),
    )
    contact = service.create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="A"),
    )

    with pytest.raises(CompanyNotFoundError):
        service.create_lead(
            other_workspace_id,
            LeadInput(company_id=company.id),
        )
    with pytest.raises(ContactNotFoundError):
        service.create_lead(
            workspace_id,
            LeadInput(company_id=different_company.id, contact_id=contact.id),
        )


def test_database_constraints_reject_cross_workspace_company_and_contact_links(
    prospect_context: tuple[LeadService, int, int],
    database_path: Path,
) -> None:
    service, workspace_id, other_workspace_id = prospect_context
    company = service.create_company(workspace_id, CompanyInput(name="First Company"))
    other_company = service.create_company(
        other_workspace_id,
        CompanyInput(name="Other Company"),
    )
    contact = service.create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="A"),
    )

    with database_connection(database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO leads (
                    workspace_id, company_id, source, created_at, updated_at
                )
                VALUES (?, ?, 'manual', '2026-01-01T00:00:00+00:00',
                        '2026-01-01T00:00:00+00:00')
                """,
                (other_workspace_id, company.id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO leads (
                    workspace_id, company_id, contact_id, source,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, 'manual', '2026-01-01T00:00:00+00:00',
                        '2026-01-01T00:00:00+00:00')
                """,
                (other_workspace_id, other_company.id, contact.id),
            )


def test_company_search_filter_and_sort_are_workspace_scoped(
    prospect_context: tuple[LeadService, int, int],
) -> None:
    service, workspace_id, other_workspace_id = prospect_context
    service.create_company(
        workspace_id,
        CompanyInput(name="Zeta Shop", industry="Retail", country="India"),
    )
    service.create_company(
        workspace_id,
        CompanyInput(name="Alpha Shop", industry="Retail", country="Thailand"),
    )
    service.create_company(
        other_workspace_id,
        CompanyInput(name="Alpha Shop", industry="Retail", country="India"),
    )

    results = service.list_companies(
        workspace_id,
        search="shop",
        industry="Retail",
        country="India",
        sort_by="name",
    )
    assert [company.name for company in results] == ["Zeta Shop"]
