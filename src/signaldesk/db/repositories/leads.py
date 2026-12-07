"""Parameterized persistence for companies, contacts, leads, and imports."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import (
    CompanyNotFoundError,
    ContactCompanyConflictError,
    ContactNotFoundError,
    DuplicateCompanyDomainError,
    DuplicateContactEmailError,
    DuplicateLeadError,
    ImportConflictError,
    LeadNotFoundError,
    WorkspaceNotFoundError,
)
from signaldesk.domain.lead_validation import company_name_similarity
from signaldesk.domain.leads import (
    Company,
    CompanyInput,
    CompanyNameMatch,
    Contact,
    ContactInput,
    ImportBatch,
    ImportCandidate,
    ImportPreview,
    ImportSummary,
    Lead,
    LeadInput,
)

CompanySort = Literal["name", "industry", "country", "created_at"]
ContactSort = Literal["full_name", "job_title", "created_at"]
LeadSort = Literal["company_name", "contact_name", "source", "created_at"]

_COMPANY_COLUMNS = """
    id, workspace_id, name, normalized_name, website_url, normalized_domain,
    industry, country, city, description, is_synthetic, created_at, updated_at
"""
_CONTACT_COLUMNS = """
    contacts.id, contacts.company_id, companies.name AS company_name,
    contacts.first_name, contacts.last_name, contacts.full_name,
    contacts.job_title, contacts.department, contacts.email,
    contacts.normalized_email, contacts.phone, contacts.linkedin_url,
    contacts.created_at, contacts.updated_at
"""
_LEAD_COLUMNS = """
    leads.id, leads.workspace_id, leads.company_id, leads.contact_id,
    leads.source, leads.source_detail, companies.name AS company_name,
    contacts.full_name AS contact_name, companies.normalized_domain AS company_domain,
    leads.created_at, leads.updated_at
"""


class LeadRepository:
    """Workspace-scoped company, contact, and lead persistence."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def create_company(
        self,
        workspace_id: int,
        company: CompanyInput,
        *,
        is_synthetic: bool = False,
    ) -> Company:
        now = _utc_timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    cursor = connection.execute(
                        """
                        INSERT INTO companies (
                            workspace_id, name, normalized_name, website_url,
                            normalized_domain, industry, country, city,
                            description, is_synthetic, created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            workspace_id,
                            company.name,
                            company.normalized_name,
                            company.website_url,
                            company.normalized_domain,
                            company.industry,
                            company.country,
                            company.city,
                            company.description,
                            int(is_synthetic),
                            now,
                            now,
                        ),
                    )
                    row = connection.execute(
                        f"SELECT {_COMPANY_COLUMNS} FROM companies WHERE id = ?",
                        (cursor.lastrowid,),
                    ).fetchone()
        except DatabaseError as exc:
            _raise_integrity_conflict(exc, workspace_id=workspace_id)
            raise
        if row is None:
            raise DatabaseError("Created company could not be retrieved.")
        return _company_from_row(row)

    def update_company(
        self,
        workspace_id: int,
        company_id: int,
        company: CompanyInput,
    ) -> Company:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    result = connection.execute(
                        """
                        UPDATE companies
                        SET name = ?, normalized_name = ?, website_url = ?,
                            normalized_domain = ?, industry = ?, country = ?,
                            city = ?, description = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ?
                        """,
                        (
                            company.name,
                            company.normalized_name,
                            company.website_url,
                            company.normalized_domain,
                            company.industry,
                            company.country,
                            company.city,
                            company.description,
                            _utc_timestamp(),
                            company_id,
                            workspace_id,
                        ),
                    )
                    if result.rowcount == 0:
                        raise CompanyNotFoundError(
                            f"Company {company_id} is not available in this workspace."
                        )
                    row = connection.execute(
                        f"""
                        SELECT {_COMPANY_COLUMNS} FROM companies
                        WHERE id = ? AND workspace_id = ?
                        """,
                        (company_id, workspace_id),
                    ).fetchone()
        except (DatabaseError, CompanyNotFoundError) as exc:
            if isinstance(exc, DatabaseError):
                _raise_integrity_conflict(exc, workspace_id=workspace_id)
            raise
        if row is None:
            raise DatabaseError("Updated company could not be retrieved.")
        return _company_from_row(row)

    def get_company(self, workspace_id: int, company_id: int) -> Company:
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    f"""
                    SELECT {_COMPANY_COLUMNS} FROM companies
                    WHERE id = ? AND workspace_id = ?
                    """,
                    (company_id, workspace_id),
                ).fetchone()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to retrieve the company.") from exc
        if row is None:
            raise CompanyNotFoundError(
                f"Company {company_id} is not available in this workspace."
            )
        return _company_from_row(row)

    def get_company_by_domain(
        self,
        workspace_id: int,
        normalized_domain: str,
    ) -> Company | None:
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    f"""
                    SELECT {_COMPANY_COLUMNS} FROM companies
                    WHERE workspace_id = ? AND normalized_domain = ?
                    """,
                    (workspace_id, normalized_domain),
                ).fetchone()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to check the company domain.") from exc
        return None if row is None else _company_from_row(row)

    def find_company_name_matches(
        self,
        workspace_id: int,
        name: str,
        *,
        exclude_company_id: int | None = None,
        minimum_similarity: float = 0.88,
    ) -> tuple[CompanyNameMatch, ...]:
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    """
                    SELECT id, name, normalized_domain, normalized_name
                    FROM companies
                    WHERE workspace_id = ?
                    """,
                    (workspace_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to check similar company names.") from exc

        matches: list[CompanyNameMatch] = []
        for row in rows:
            if exclude_company_id is not None and row["id"] == exclude_company_id:
                continue
            similarity = company_name_similarity(name, str(row["name"]))
            if similarity >= minimum_similarity:
                matches.append(
                    CompanyNameMatch(
                        company_id=int(row["id"]),
                        name=str(row["name"]),
                        normalized_domain=row["normalized_domain"],
                        similarity=similarity,
                    )
                )
        return tuple(sorted(matches, key=lambda match: match.similarity, reverse=True))

    def list_companies(
        self,
        workspace_id: int,
        *,
        search: str = "",
        industry: str | None = None,
        country: str | None = None,
        sort_by: CompanySort = "name",
        descending: bool = False,
    ) -> tuple[Company, ...]:
        sort_columns: dict[CompanySort, str] = {
            "name": "name COLLATE NOCASE",
            "industry": "industry COLLATE NOCASE",
            "country": "country COLLATE NOCASE",
            "created_at": "created_at",
        }
        clauses = ["workspace_id = ?"]
        parameters: list[object] = [workspace_id]
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append(
                "(name LIKE ? OR normalized_domain LIKE ? OR industry LIKE ? "
                "OR city LIKE ? OR country LIKE ?)"
            )
            parameters.extend([like] * 5)
        if industry:
            clauses.append("industry = ?")
            parameters.append(industry)
        if country:
            clauses.append("country = ?")
            parameters.append(country)
        direction = "DESC" if descending else "ASC"
        sql = (
            f"SELECT {_COMPANY_COLUMNS} FROM companies WHERE "
            + " AND ".join(clauses)
            + f" ORDER BY {sort_columns[sort_by]} {direction}, id"
        )
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(sql, parameters).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list companies.") from exc
        return tuple(_company_from_row(row) for row in rows)

    def create_contact(
        self,
        workspace_id: int,
        company_id: int,
        contact: ContactInput,
    ) -> Contact:
        now = _utc_timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._require_company(connection, workspace_id, company_id)
                    cursor = connection.execute(
                        """
                        INSERT INTO contacts (
                            company_id, first_name, last_name, full_name, job_title,
                            department, email, normalized_email, phone, linkedin_url,
                            created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            company_id,
                            contact.first_name,
                            contact.last_name,
                            contact.full_name,
                            contact.job_title,
                            contact.department,
                            contact.email,
                            contact.email_key,
                            contact.phone,
                            contact.linkedin_url,
                            now,
                            now,
                        ),
                    )
                    row = self._get_contact_row(connection, cursor.lastrowid)
        except DatabaseError as exc:
            _raise_integrity_conflict(exc, workspace_id=workspace_id)
            raise
        if row is None:
            raise DatabaseError("Created contact could not be retrieved.")
        return _contact_from_row(row)

    def update_contact(
        self,
        workspace_id: int,
        contact_id: int,
        company_id: int,
        contact: ContactInput,
    ) -> Contact:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    current = connection.execute(
                        """
                        SELECT contacts.company_id
                        FROM contacts
                        JOIN companies ON companies.id = contacts.company_id
                        WHERE contacts.id = ? AND companies.workspace_id = ?
                        """,
                        (contact_id, workspace_id),
                    ).fetchone()
                    if current is None:
                        raise ContactNotFoundError(
                            f"Contact {contact_id} is not available in this workspace."
                        )
                    previous_company_id = int(current["company_id"])
                    self._require_company(connection, workspace_id, company_id)
                    if previous_company_id != company_id:
                        lead_reference = connection.execute(
                            """
                            SELECT 1 FROM leads
                            WHERE contact_id = ? AND company_id = ?
                            LIMIT 1
                            """,
                            (contact_id, previous_company_id),
                        ).fetchone()
                        if lead_reference is not None:
                            raise ContactCompanyConflictError(
                                "A contact attached to a lead cannot be moved "
                                "to another company."
                            )
                    connection.execute(
                        """
                        UPDATE contacts
                        SET company_id = ?, first_name = ?, last_name = ?,
                            full_name = ?, job_title = ?, department = ?, email = ?,
                            normalized_email = ?, phone = ?, linkedin_url = ?,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            company_id,
                            contact.first_name,
                            contact.last_name,
                            contact.full_name,
                            contact.job_title,
                            contact.department,
                            contact.email,
                            contact.email_key,
                            contact.phone,
                            contact.linkedin_url,
                            _utc_timestamp(),
                            contact_id,
                        ),
                    )
                    row = self._get_contact_row(connection, contact_id)
        except (DatabaseError, ContactNotFoundError, ContactCompanyConflictError) as exc:
            if isinstance(exc, DatabaseError):
                _raise_integrity_conflict(exc, workspace_id=workspace_id)
            raise
        if row is None:
            raise DatabaseError("Updated contact could not be retrieved.")
        return _contact_from_row(row)

    def get_contact(self, workspace_id: int, contact_id: int) -> Contact:
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    f"""
                    SELECT {_CONTACT_COLUMNS}
                    FROM contacts
                    JOIN companies ON companies.id = contacts.company_id
                    WHERE contacts.id = ? AND companies.workspace_id = ?
                    """,
                    (contact_id, workspace_id),
                ).fetchone()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to retrieve the contact.") from exc
        if row is None:
            raise ContactNotFoundError(
                f"Contact {contact_id} is not available in this workspace."
            )
        return _contact_from_row(row)

    def list_contacts(
        self,
        workspace_id: int,
        *,
        search: str = "",
        company_id: int | None = None,
        sort_by: ContactSort = "full_name",
        descending: bool = False,
    ) -> tuple[Contact, ...]:
        sort_columns: dict[ContactSort, str] = {
            "full_name": "contacts.full_name COLLATE NOCASE",
            "job_title": "contacts.job_title COLLATE NOCASE",
            "created_at": "contacts.created_at",
        }
        clauses = ["companies.workspace_id = ?"]
        parameters: list[object] = [workspace_id]
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append(
                "(contacts.full_name LIKE ? OR contacts.email LIKE ? "
                "OR contacts.job_title LIKE ? OR companies.name LIKE ?)"
            )
            parameters.extend([like] * 4)
        if company_id is not None:
            clauses.append("contacts.company_id = ?")
            parameters.append(company_id)
        direction = "DESC" if descending else "ASC"
        sql = (
            f"SELECT {_CONTACT_COLUMNS} FROM contacts "
            "JOIN companies ON companies.id = contacts.company_id WHERE "
            + " AND ".join(clauses)
            + f" ORDER BY {sort_columns[sort_by]} {direction}, contacts.id"
        )
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(sql, parameters).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list contacts.") from exc
        return tuple(_contact_from_row(row) for row in rows)

    def create_lead(self, workspace_id: int, lead: LeadInput) -> Lead:
        now = _utc_timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._require_company(connection, workspace_id, lead.company_id)
                    self._require_contact(
                        connection,
                        lead.contact_id,
                        lead.company_id,
                    )
                    cursor = connection.execute(
                        """
                        INSERT INTO leads (
                            workspace_id, company_id, contact_id, source,
                            source_detail, created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            workspace_id,
                            lead.company_id,
                            lead.contact_id,
                            lead.source,
                            lead.source_detail,
                            now,
                            now,
                        ),
                    )
                    row = self._get_lead_row(
                        connection,
                        cursor.lastrowid,
                        workspace_id,
                    )
        except (DatabaseError, CompanyNotFoundError, ContactNotFoundError) as exc:
            if isinstance(exc, DatabaseError):
                _raise_integrity_conflict(exc, workspace_id=workspace_id)
            raise
        if row is None:
            raise DatabaseError("Created lead could not be retrieved.")
        return _lead_from_row(row)

    def update_lead(
        self,
        workspace_id: int,
        lead_id: int,
        lead: LeadInput,
    ) -> Lead:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._get_lead_row(connection, lead_id, workspace_id, required=True)
                    self._require_company(connection, workspace_id, lead.company_id)
                    self._require_contact(
                        connection,
                        lead.contact_id,
                        lead.company_id,
                    )
                    connection.execute(
                        """
                        UPDATE leads
                        SET company_id = ?, contact_id = ?, source = ?,
                            source_detail = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ?
                        """,
                        (
                            lead.company_id,
                            lead.contact_id,
                            lead.source,
                            lead.source_detail,
                            _utc_timestamp(),
                            lead_id,
                            workspace_id,
                        ),
                    )
                    row = self._get_lead_row(connection, lead_id, workspace_id)
        except (
            DatabaseError,
            CompanyNotFoundError,
            ContactNotFoundError,
            LeadNotFoundError,
        ) as exc:
            if isinstance(exc, DatabaseError):
                _raise_integrity_conflict(exc, workspace_id=workspace_id)
            raise
        if row is None:
            raise DatabaseError("Updated lead could not be retrieved.")
        return _lead_from_row(row)

    def get_lead(self, workspace_id: int, lead_id: int) -> Lead:
        try:
            with database_connection(self._database_path) as connection:
                row = self._get_lead_row(connection, lead_id, workspace_id)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to retrieve the lead.") from exc
        if row is None:
            raise LeadNotFoundError(
                f"Lead {lead_id} is not available in this workspace."
            )
        return _lead_from_row(row)

    def list_leads(
        self,
        workspace_id: int,
        *,
        search: str = "",
        source: str | None = None,
        company_id: int | None = None,
        sort_by: LeadSort = "created_at",
        descending: bool = True,
    ) -> tuple[Lead, ...]:
        sort_columns: dict[LeadSort, str] = {
            "company_name": "companies.name COLLATE NOCASE",
            "contact_name": "contacts.full_name COLLATE NOCASE",
            "source": "leads.source",
            "created_at": "leads.created_at",
        }
        clauses = ["leads.workspace_id = ?"]
        parameters: list[object] = [workspace_id]
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append(
                "(companies.name LIKE ? OR companies.normalized_domain LIKE ? "
                "OR contacts.full_name LIKE ? OR contacts.email LIKE ?)"
            )
            parameters.extend([like] * 4)
        if source:
            clauses.append("leads.source = ?")
            parameters.append(source)
        if company_id is not None:
            clauses.append("leads.company_id = ?")
            parameters.append(company_id)
        direction = "DESC" if descending else "ASC"
        sql = (
            f"SELECT {_LEAD_COLUMNS} FROM leads "
            "JOIN companies ON companies.id = leads.company_id "
            "LEFT JOIN contacts ON contacts.id = leads.contact_id "
            "AND contacts.company_id = leads.company_id WHERE "
            + " AND ".join(clauses)
            + f" ORDER BY {sort_columns[sort_by]} {direction}, leads.id"
        )
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(sql, parameters).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list leads.") from exc
        return tuple(_lead_from_row(row) for row in rows)

    def commit_import(self, preview: ImportPreview) -> ImportSummary:
        now = _utc_timestamp()
        created_companies = 0
        created_contacts = 0
        created_leads = 0
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    batch_cursor = connection.execute(
                        """
                        INSERT INTO import_batches (
                            workspace_id, filename, total_rows, valid_rows,
                            created_rows, duplicate_rows, rejected_rows, created_at
                        )
                        VALUES (?, ?, ?, ?, 0, ?, ?, ?)
                        """,
                        (
                            preview.workspace_id,
                            preview.filename,
                            preview.total_rows,
                            preview.valid_rows,
                            preview.duplicate_rows,
                            preview.rejected_rows,
                            now,
                        ),
                    )
                    batch_id = int(batch_cursor.lastrowid)
                    for candidate in preview.candidates:
                        created_company = self._create_company_in_transaction(
                            connection,
                            preview.workspace_id,
                            candidate.company,
                        )
                        created_companies += 1

                        contact_id: int | None = None
                        if candidate.contact is not None:
                            contact_id = self._create_contact_in_transaction(
                                connection,
                                created_company.id,
                                candidate.contact,
                            )
                            created_contacts += 1

                        source_detail = json.dumps(
                            {
                                "import_batch_id": batch_id,
                                "source_url": candidate.source_url,
                                "notes": candidate.notes,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        )
                        connection.execute(
                            """
                            INSERT INTO leads (
                                workspace_id, company_id, contact_id, source,
                                source_detail, created_at, updated_at
                            )
                            VALUES (?, ?, ?, 'csv', ?, ?, ?)
                            """,
                            (
                                preview.workspace_id,
                                created_company.id,
                                contact_id,
                                source_detail,
                                now,
                                now,
                            ),
                        )
                        created_leads += 1

                    connection.execute(
                        """
                        UPDATE import_batches
                        SET created_rows = ?
                        WHERE id = ?
                        """,
                        (created_leads, batch_id),
                    )
        except ImportConflictError:
            raise
        except DatabaseError as exc:
            _raise_integrity_conflict(exc, workspace_id=preview.workspace_id)
            raise

        return ImportSummary(
            batch_id=batch_id,
            filename=preview.filename,
            total_rows=preview.total_rows,
            valid_rows=preview.valid_rows,
            created_companies=created_companies,
            created_contacts=created_contacts,
            created_leads=created_leads,
            duplicate_rows=preview.duplicate_rows,
            rejected_rows=preview.rejected_rows,
        )

    def list_import_batches(self, workspace_id: int) -> tuple[ImportBatch, ...]:
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    """
                    SELECT id, workspace_id, filename, total_rows, valid_rows,
                           created_rows, duplicate_rows, rejected_rows, created_at
                    FROM import_batches
                    WHERE workspace_id = ?
                    ORDER BY created_at DESC, id DESC
                    """,
                    (workspace_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list import history.") from exc
        return tuple(ImportBatch.model_validate(dict(row)) for row in rows)

    @staticmethod
    def _require_company(
        connection: sqlite3.Connection,
        workspace_id: int,
        company_id: int,
    ) -> sqlite3.Row:
        row = connection.execute(
            """
            SELECT id FROM companies
            WHERE id = ? AND workspace_id = ?
            """,
            (company_id, workspace_id),
        ).fetchone()
        if row is None:
            raise CompanyNotFoundError(
                f"Company {company_id} is not available in this workspace."
            )
        return row

    @staticmethod
    def _require_contact(
        connection: sqlite3.Connection,
        contact_id: int | None,
        company_id: int,
    ) -> sqlite3.Row | None:
        if contact_id is None:
            return None
        row = connection.execute(
            """
            SELECT id FROM contacts
            WHERE id = ? AND company_id = ?
            """,
            (contact_id, company_id),
        ).fetchone()
        if row is None:
            raise ContactNotFoundError(
                f"Contact {contact_id} does not belong to company {company_id}."
            )
        return row

    @staticmethod
    def _get_contact_row(
        connection: sqlite3.Connection,
        contact_id: int,
    ) -> sqlite3.Row | None:
        return connection.execute(
            f"""
            SELECT {_CONTACT_COLUMNS}
            FROM contacts
            JOIN companies ON companies.id = contacts.company_id
            WHERE contacts.id = ?
            """,
            (contact_id,),
        ).fetchone()

    @staticmethod
    def _get_lead_row(
        connection: sqlite3.Connection,
        lead_id: int,
        workspace_id: int,
        *,
        required: bool = False,
    ) -> sqlite3.Row | None:
        row = connection.execute(
            f"""
            SELECT {_LEAD_COLUMNS} FROM leads
            JOIN companies ON companies.id = leads.company_id
            LEFT JOIN contacts ON contacts.id = leads.contact_id
                AND contacts.company_id = leads.company_id
            WHERE leads.id = ? AND leads.workspace_id = ?
            """,
            (lead_id, workspace_id),
        ).fetchone()
        if row is None and required:
            raise LeadNotFoundError(
                f"Lead {lead_id} is not available in this workspace."
            )
        return row

    @staticmethod
    def _create_company_in_transaction(
        connection: sqlite3.Connection,
        workspace_id: int,
        company: CompanyInput,
    ) -> Company:
        cursor = connection.execute(
            """
            INSERT INTO companies (
                workspace_id, name, normalized_name, website_url,
                normalized_domain, industry, country, city, description,
                is_synthetic, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
            """,
            (
                workspace_id,
                company.name,
                company.normalized_name,
                company.website_url,
                company.normalized_domain,
                company.industry,
                company.country,
                company.city,
                company.description,
                _utc_timestamp(),
                _utc_timestamp(),
            ),
        )
        row = connection.execute(
            f"SELECT {_COMPANY_COLUMNS} FROM companies WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
        if row is None:
            raise DatabaseError("Imported company could not be retrieved.")
        return _company_from_row(row)

    @staticmethod
    def _create_contact_in_transaction(
        connection: sqlite3.Connection,
        company_id: int,
        contact: ContactInput,
    ) -> int:
        cursor = connection.execute(
            """
            INSERT INTO contacts (
                company_id, first_name, last_name, full_name, job_title,
                department, email, normalized_email, phone, linkedin_url,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                company_id,
                contact.first_name,
                contact.last_name,
                contact.full_name,
                contact.job_title,
                contact.department,
                contact.email,
                contact.email_key,
                contact.phone,
                contact.linkedin_url,
                _utc_timestamp(),
                _utc_timestamp(),
            ),
        )
        return int(cursor.lastrowid)


def _company_from_row(row: sqlite3.Row) -> Company:
    values = dict(row)
    values["is_synthetic"] = bool(values["is_synthetic"])
    return Company.model_validate(values)


def _contact_from_row(row: sqlite3.Row) -> Contact:
    return Contact.model_validate(dict(row))


def _lead_from_row(row: sqlite3.Row) -> Lead:
    return Lead.model_validate(dict(row))


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _raise_integrity_conflict(
    error: DatabaseError,
    *,
    workspace_id: int,
) -> None:
    cause: BaseException | None = error
    while cause is not None and not isinstance(cause, sqlite3.IntegrityError):
        cause = cause.__cause__
    if not isinstance(cause, sqlite3.IntegrityError):
        return

    message = str(cause)
    if "companies.workspace_id, companies.normalized_domain" in message:
        raise DuplicateCompanyDomainError(
            f"A company with this domain already exists in workspace {workspace_id}."
        ) from error
    if "contacts.company_id, contacts.normalized_email" in message:
        raise DuplicateContactEmailError(
            "A contact with this email already exists for the company."
        ) from error
    if "uq_leads_workspace" in message or message.startswith(
        "UNIQUE constraint failed: leads."
    ):
        raise DuplicateLeadError(
            "A lead for this company and contact already exists in this workspace."
        ) from error
    if "FOREIGN KEY constraint failed" in message:
        raise WorkspaceNotFoundError(
            "The requested workspace, company, or contact is not available."
        ) from error
