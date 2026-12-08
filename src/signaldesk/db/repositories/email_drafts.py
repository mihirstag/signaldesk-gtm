"""Workspace-scoped persistence for email drafts and research evidence links."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.email import (
    EmailDraft,
    EmailDraftEdit,
    EmailEvidence,
    EmailGenerationContext,
    GeneratedEmailDraft,
)
from signaldesk.domain.errors import (
    EmailDraftNotEditableError,
    EmailDraftNotFoundError,
    EmailEvidenceError,
    EmailSuppressedError,
    LeadNotFoundError,
)


class EmailDraftRepository:
    """Persist drafts with evidence and lead ownership enforced at every boundary."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def get_generation_context(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> EmailGenerationContext:
        try:
            with database_connection(self._database_path) as connection:
                context_row = connection.execute(
                    """
                    SELECT
                        w.id AS workspace_id,
                        w.slug AS workspace_slug,
                        w.name AS workspace_name,
                        w.product_name,
                        w.value_proposition,
                        l.id AS lead_id,
                        c.id AS company_id,
                        c.name AS company_name,
                        ct.full_name AS contact_name
                    FROM leads AS l
                    JOIN workspaces AS w ON w.id = l.workspace_id
                    JOIN companies AS c
                      ON c.id = l.company_id
                     AND c.workspace_id = l.workspace_id
                    LEFT JOIN contacts AS ct
                      ON ct.id = l.contact_id
                     AND ct.company_id = l.company_id
                    WHERE l.id = ? AND l.workspace_id = ?
                    """,
                    (lead_id, workspace_id),
                ).fetchone()
                if context_row is None:
                    raise LeadNotFoundError(
                        f"Lead {lead_id} is not available in this workspace."
                    )
                evidence_rows = _available_evidence_rows(
                    connection,
                    workspace_id,
                    lead_id,
                )
            return EmailGenerationContext(
                workspace_id=int(context_row["workspace_id"]),
                workspace_slug=str(context_row["workspace_slug"]),
                workspace_name=str(context_row["workspace_name"]),
                company_name=str(context_row["company_name"]),
                contact_name=context_row["contact_name"],
                product_name=str(context_row["product_name"]),
                value_proposition=str(context_row["value_proposition"]),
                evidence=tuple(_evidence_from_row(row) for row in evidence_rows),
            )
        except (DatabaseError, LeadNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load email generation context.") from exc

    def ensure_lead_not_suppressed(self, workspace_id: int, lead_id: int) -> None:
        try:
            with database_connection(self._database_path) as connection:
                lead = connection.execute(
                    """
                    SELECT l.id
                    FROM leads AS l
                    WHERE l.id = ? AND l.workspace_id = ?
                    """,
                    (lead_id, workspace_id),
                ).fetchone()
                if lead is None:
                    raise LeadNotFoundError(
                        f"Lead {lead_id} is not available in this workspace."
                    )
                suppressed = connection.execute(
                    """
                    SELECT 1
                    FROM leads AS l
                    JOIN contacts AS ct
                      ON ct.id = l.contact_id AND ct.company_id = l.company_id
                    JOIN suppression_records AS sr
                      ON sr.normalized_email = ct.normalized_email
                     AND sr.reactivated_at IS NULL
                    WHERE l.id = ? AND l.workspace_id = ?
                    """,
                    (lead_id, workspace_id),
                ).fetchone()
            if suppressed is not None:
                raise EmailSuppressedError(
                    "This contact is suppressed and cannot receive new email drafts."
                )
        except (DatabaseError, EmailSuppressedError, LeadNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to check contact suppression status.") from exc

    def list_drafts(
        self,
        workspace_id: int,
        *,
        lead_id: int | None = None,
    ) -> tuple[EmailDraft, ...]:
        try:
            with database_connection(self._database_path) as connection:
                parameters: tuple[int, ...]
                where = "WHERE d.workspace_id = ?"
                parameters = (workspace_id,)
                if lead_id is not None:
                    where += " AND d.lead_id = ?"
                    parameters = (workspace_id, lead_id)
                rows = connection.execute(
                    f"""
                    SELECT
                        d.*,
                        l.id AS selected_lead_id,
                        c.name AS company_name,
                        ct.full_name AS contact_name
                    FROM email_drafts AS d
                    JOIN leads AS l
                      ON l.id = d.lead_id
                     AND l.workspace_id = d.workspace_id
                    JOIN companies AS c ON c.id = l.company_id
                    LEFT JOIN contacts AS ct
                      ON ct.id = l.contact_id AND ct.company_id = l.company_id
                    {where}
                    ORDER BY d.updated_at DESC, d.id DESC
                    """,
                    parameters,
                ).fetchall()
                drafts = tuple(
                    _draft_from_row(
                        row,
                        _draft_evidence_rows(connection, int(row["id"])),
                    )
                    for row in rows
                )
            return drafts
        except (DatabaseError, EmailDraftNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list email drafts.") from exc

    def get_draft(self, workspace_id: int, draft_id: int) -> EmailDraft:
        try:
            with database_connection(self._database_path) as connection:
                row = _draft_row(connection, workspace_id, draft_id)
                if row is None:
                    raise EmailDraftNotFoundError(
                        f"Email draft {draft_id} is not available in this workspace."
                    )
                evidence_rows = _draft_evidence_rows(connection, draft_id)
            return _draft_from_row(row, evidence_rows)
        except (DatabaseError, EmailDraftNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to retrieve the email draft.") from exc

    def create_draft(
        self,
        workspace_id: int,
        lead_id: int,
        draft: GeneratedEmailDraft,
        supplied_evidence_ids: Sequence[int],
    ) -> EmailDraft:
        timestamp = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    lead = connection.execute(
                        """
                        SELECT l.id
                        FROM leads AS l
                        JOIN companies AS c
                          ON c.id = l.company_id
                         AND c.workspace_id = l.workspace_id
                        WHERE l.id = ? AND l.workspace_id = ?
                        """,
                        (lead_id, workspace_id),
                    ).fetchone()
                    if lead is None:
                        raise LeadNotFoundError(
                            f"Lead {lead_id} is not available in this workspace."
                        )
                    suppressed = connection.execute(
                        """
                        SELECT 1
                        FROM leads AS l
                        JOIN contacts AS ct
                          ON ct.id = l.contact_id AND ct.company_id = l.company_id
                        JOIN suppression_records AS sr
                          ON sr.normalized_email = ct.normalized_email
                         AND sr.reactivated_at IS NULL
                        WHERE l.id = ? AND l.workspace_id = ?
                        """,
                        (lead_id, workspace_id),
                    ).fetchone()
                    if suppressed is not None:
                        raise EmailSuppressedError(
                            "This contact is suppressed and cannot receive new email drafts."
                        )
                    self._validate_evidence_ids(
                        connection,
                        workspace_id,
                        lead_id,
                        draft.evidence_ids,
                        supplied_evidence_ids,
                    )
                    cursor = connection.execute(
                        """
                        INSERT INTO email_drafts (
                            workspace_id, lead_id, status, subject_a, subject_b,
                            body, generation_method, model, created_at, updated_at,
                            approved_at
                        )
                        VALUES (?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            workspace_id,
                            lead_id,
                            draft.subject_a,
                            draft.subject_b,
                            draft.body,
                            draft.generation_method,
                            draft.model,
                            timestamp,
                            timestamp,
                        ),
                    )
                    draft_id = int(cursor.lastrowid)
                    for evidence_id in draft.evidence_ids:
                        connection.execute(
                            """
                            INSERT INTO email_draft_evidence (
                                email_draft_id, research_finding_id
                            )
                            VALUES (?, ?)
                            """,
                            (draft_id, evidence_id),
                        )
            return self.get_draft(workspace_id, draft_id)
        except (
            DatabaseError,
            EmailDraftNotFoundError,
            EmailEvidenceError,
            EmailSuppressedError,
            LeadNotFoundError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to save the email draft.") from exc

    def update_draft(
        self,
        workspace_id: int,
        draft_id: int,
        content: EmailDraftEdit,
    ) -> EmailDraft:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    existing = _draft_row(connection, workspace_id, draft_id)
                    if existing is None:
                        raise EmailDraftNotFoundError(
                            f"Email draft {draft_id} is not available in this workspace."
                        )
                    if existing["status"] != "draft":
                        raise EmailDraftNotEditableError(
                            "Only drafts in Draft status can be edited."
                        )
                    connection.execute(
                        """
                        UPDATE email_drafts
                        SET subject_a = ?, subject_b = ?, body = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ? AND status = 'draft'
                        """,
                        (
                            content.subject_a,
                            content.subject_b,
                            content.body,
                            _timestamp(),
                            draft_id,
                            workspace_id,
                        ),
                    )
            return self.get_draft(workspace_id, draft_id)
        except (
            DatabaseError,
            EmailDraftNotEditableError,
            EmailDraftNotFoundError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to update the email draft.") from exc

    @staticmethod
    def _validate_evidence_ids(
        connection: sqlite3.Connection,
        workspace_id: int,
        lead_id: int,
        evidence_ids: Sequence[int],
        supplied_evidence_ids: Sequence[int],
    ) -> None:
        supplied = set(supplied_evidence_ids)
        if not set(evidence_ids).issubset(supplied):
            raise EmailEvidenceError(
                "A draft cannot reference evidence that was not supplied to its generator."
            )
        available = {
            int(row["id"])
            for row in _available_evidence_rows(connection, workspace_id, lead_id)
        }
        if not set(evidence_ids).issubset(available):
            raise EmailEvidenceError(
                "Selected evidence is no longer an eligible source-backed fact for this lead."
            )


def _available_evidence_rows(
    connection: sqlite3.Connection,
    workspace_id: int,
    lead_id: int,
) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT
            f.id,
            f.claim,
            f.supporting_excerpt,
            f.source_url,
            p.fetched_at AS retrieved_at
        FROM leads AS l
        JOIN companies AS c
          ON c.id = l.company_id
         AND c.workspace_id = l.workspace_id
        JOIN research_findings AS f ON f.company_id = c.id
        JOIN research_pages AS p
          ON p.id = f.research_page_id
         AND p.research_run_id = f.research_run_id
        WHERE l.id = ?
          AND l.workspace_id = ?
          AND f.finding_type = 'extracted_fact'
          AND f.source_url IS NOT NULL
          AND length(trim(f.source_url)) > 0
          AND f.supporting_excerpt IS NOT NULL
          AND length(trim(f.supporting_excerpt)) > 0
          AND p.fetch_status = 'fetched'
        ORDER BY p.fetched_at DESC, f.id
        """,
        (lead_id, workspace_id),
    ).fetchall()


def _draft_row(
    connection: sqlite3.Connection,
    workspace_id: int,
    draft_id: int,
) -> sqlite3.Row | None:
    return connection.execute(
        """
        SELECT
            d.*,
            l.id AS selected_lead_id,
            c.name AS company_name,
            ct.full_name AS contact_name
        FROM email_drafts AS d
        JOIN leads AS l
          ON l.id = d.lead_id
         AND l.workspace_id = d.workspace_id
        JOIN companies AS c ON c.id = l.company_id
        LEFT JOIN contacts AS ct
          ON ct.id = l.contact_id AND ct.company_id = l.company_id
        WHERE d.id = ? AND d.workspace_id = ?
        """,
        (draft_id, workspace_id),
    ).fetchone()


def _draft_evidence_rows(
    connection: sqlite3.Connection,
    draft_id: int,
) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT
            f.id,
            f.claim,
            f.supporting_excerpt,
            f.source_url,
            p.fetched_at AS retrieved_at
        FROM email_draft_evidence AS de
        JOIN research_findings AS f ON f.id = de.research_finding_id
        JOIN research_pages AS p
          ON p.id = f.research_page_id
         AND p.research_run_id = f.research_run_id
        WHERE de.email_draft_id = ?
        ORDER BY f.id
        """,
        (draft_id,),
    ).fetchall()


def _evidence_from_row(row: sqlite3.Row) -> EmailEvidence:
    return EmailEvidence(
        id=int(row["id"]),
        claim=str(row["claim"]),
        supporting_excerpt=str(row["supporting_excerpt"]),
        source_url=str(row["source_url"]),
        retrieved_at=_parse_datetime(str(row["retrieved_at"])),
    )


def _draft_from_row(
    row: sqlite3.Row,
    evidence_rows: Sequence[sqlite3.Row],
) -> EmailDraft:
    return EmailDraft(
        id=int(row["id"]),
        workspace_id=int(row["workspace_id"]),
        lead_id=int(row["selected_lead_id"]),
        company_name=str(row["company_name"]),
        contact_name=row["contact_name"],
        subject_a=str(row["subject_a"]),
        subject_b=str(row["subject_b"]),
        body=str(row["body"]),
        generation_method=row["generation_method"],
        model=row["model"],
        status=row["status"],
        created_at=_parse_datetime(str(row["created_at"])),
        updated_at=_parse_datetime(str(row["updated_at"])),
        approved_at=(
            _parse_datetime(str(row["approved_at"]))
            if row["approved_at"]
            else None
        ),
        evidence=tuple(_evidence_from_row(item) for item in evidence_rows),
    )


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
