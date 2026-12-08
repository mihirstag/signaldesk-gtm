"""Workspace-scoped persistence for campaigns and manual outreach activity."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.campaigns import (
    Campaign,
    CampaignDraftAssociation,
    CampaignInput,
    CampaignOverview,
    CampaignProspect,
    CampaignSequence,
    SequenceConfiguration,
    SequenceStep,
    SuppressionRecord,
)
from signaldesk.domain.errors import (
    CampaignConflictError,
    CampaignDraftNotFoundError,
    CampaignNotFoundError,
    CampaignProspectNotFoundError,
    CampaignSequenceError,
    EmailSuppressedError,
    LeadNotFoundError,
    OutreachEventDuplicateError,
    OutreachImportConflictError,
)
from signaldesk.domain.outreach import (
    ApprovedOutreachRow,
    OutreachEvent,
    OutreachEventInput,
    OutreachEventType,
    OutreachImportPreview,
    OutreachImportSummary,
)

_OUTBOUND_TYPES = {"email_prepared", "email_approved", "email_exported", "email_sent"}
_APPROVED_TYPES = {"email_approved", "email_exported", "email_sent"}
_SINGLE_OUTBOUND_TYPES = {"email_prepared", "email_approved", "email_sent"}
_PROSPECT_STATUS_SQL = """
    CASE
        WHEN EXISTS (
            SELECT 1
            FROM contacts AS suppressed_contact
            JOIN suppression_records AS sr
              ON sr.normalized_email = suppressed_contact.normalized_email
             AND sr.reactivated_at IS NULL
            WHERE suppressed_contact.id = cp.contact_id
              AND suppressed_contact.company_id = cp.company_id
              AND sr.reason = 'unsubscribe'
        ) THEN 'unsubscribed'
        WHEN EXISTS (
            SELECT 1
            FROM contacts AS suppressed_contact
            JOIN suppression_records AS sr
              ON sr.normalized_email = suppressed_contact.normalized_email
             AND sr.reactivated_at IS NULL
            WHERE suppressed_contact.id = cp.contact_id
              AND suppressed_contact.company_id = cp.company_id
              AND sr.reason = 'bounce'
        ) THEN 'bounced'
        ELSE COALESCE((
            SELECT CASE oe.event_type
                WHEN 'email_prepared' THEN 'draft'
                WHEN 'email_approved' THEN 'approved'
                WHEN 'email_sent' THEN 'sent'
                WHEN 'reply_received' THEN 'replied'
                WHEN 'positive_reply' THEN 'positive_reply'
                WHEN 'negative_reply' THEN 'negative_reply'
                WHEN 'meeting_booked' THEN 'meeting_booked'
            END
            FROM outreach_events AS oe
            WHERE oe.workspace_id = cp.workspace_id
              AND oe.campaign_id = cp.campaign_id
              AND oe.campaign_prospect_id = cp.id
              AND oe.event_type != 'email_exported'
            ORDER BY oe.occurred_at DESC, oe.id DESC
            LIMIT 1
        ), 'draft')
    END
"""


class CampaignRepository:
    """Persist campaigns, approval snapshots, and append-only outreach events."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def create_campaign(self, workspace_id: int, campaign: CampaignInput) -> Campaign:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    cursor = connection.execute(
                        """
                        INSERT INTO campaigns (
                            workspace_id, name, description, status, start_date,
                            end_date, created_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            workspace_id,
                            campaign.name,
                            campaign.description,
                            campaign.status,
                            _date_value(campaign.start_date),
                            _date_value(campaign.end_date),
                            now,
                            now,
                        ),
                    )
                    campaign_id = int(cursor.lastrowid)
                    sequence_cursor = connection.execute(
                        """
                        INSERT INTO campaign_sequences (
                            workspace_id, campaign_id, status, created_at, updated_at
                        )
                        VALUES (?, ?, 'draft', ?, ?)
                        """,
                        (workspace_id, campaign_id, now, now),
                    )
                    sequence_id = int(sequence_cursor.lastrowid)
                    self._insert_default_steps(
                        connection,
                        sequence_id,
                        workspace_id,
                        campaign_id,
                        now,
                    )
                    row = self._campaign_row(connection, workspace_id, campaign_id)
            if row is None:
                raise DatabaseError("Created campaign could not be retrieved.")
            return _campaign_from_row(row)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to create the campaign.") from exc

    def update_campaign(
        self,
        workspace_id: int,
        campaign_id: int,
        campaign: CampaignInput,
    ) -> Campaign:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    if self._campaign_row(connection, workspace_id, campaign_id) is None:
                        raise CampaignNotFoundError(
                            f"Campaign {campaign_id} is not available in this workspace."
                        )
                    connection.execute(
                        """
                        UPDATE campaigns
                        SET name = ?, description = ?, status = ?, start_date = ?,
                            end_date = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ?
                        """,
                        (
                            campaign.name,
                            campaign.description,
                            campaign.status,
                            _date_value(campaign.start_date),
                            _date_value(campaign.end_date),
                            _timestamp(),
                            campaign_id,
                            workspace_id,
                        ),
                    )
                    row = self._campaign_row(connection, workspace_id, campaign_id)
            if row is None:
                raise DatabaseError("Updated campaign could not be retrieved.")
            return _campaign_from_row(row)
        except (CampaignNotFoundError, DatabaseError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to update the campaign.") from exc

    def get_campaign(self, workspace_id: int, campaign_id: int) -> Campaign:
        try:
            with database_connection(self._database_path) as connection:
                row = self._campaign_row(connection, workspace_id, campaign_id)
            if row is None:
                raise CampaignNotFoundError(
                    f"Campaign {campaign_id} is not available in this workspace."
                )
            return _campaign_from_row(row)
        except (CampaignNotFoundError, DatabaseError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to retrieve the campaign.") from exc

    def list_campaigns(self, workspace_id: int) -> tuple[Campaign, ...]:
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    """
                    SELECT * FROM campaigns
                    WHERE workspace_id = ?
                    ORDER BY updated_at DESC, id DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            return tuple(_campaign_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list campaigns.") from exc

    def get_overview(self, workspace_id: int, campaign_id: int) -> CampaignOverview:
        try:
            with database_connection(self._database_path) as connection:
                campaign_row = self._campaign_row(connection, workspace_id, campaign_id)
                if campaign_row is None:
                    raise CampaignNotFoundError(
                        f"Campaign {campaign_id} is not available in this workspace."
                    )
                counts = connection.execute(
                    """
                    SELECT
                        (SELECT COUNT(*) FROM campaign_prospects
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND removed_at IS NULL) AS active_prospects,
                        (SELECT COUNT(*) FROM campaign_prospects
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND removed_at IS NULL
                           AND qualification_status = 'qualified') AS qualified_prospects,
                        (SELECT COUNT(*) FROM campaign_prospects
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND removed_at IS NULL
                           AND qualification_status != 'qualified') AS overridden_prospects,
                        (SELECT COUNT(*) FROM campaign_prospect_drafts
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND approval_status = 'approved') AS approved_drafts,
                        (SELECT COUNT(*) FROM outreach_events
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND event_type = 'email_sent') AS sent_events,
                        (SELECT COUNT(*) FROM outreach_events
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND event_type IN ('reply_received', 'positive_reply',
                                              'negative_reply')) AS replies,
                        (SELECT COUNT(*) FROM outreach_events
                         WHERE workspace_id = ? AND campaign_id = ?
                           AND event_type = 'meeting_booked') AS meetings
                    """,
                    (workspace_id, campaign_id) * 7,
                ).fetchone()
            return CampaignOverview(
                campaign=_campaign_from_row(campaign_row),
                active_prospects=int(counts["active_prospects"]),
                qualified_prospects=int(counts["qualified_prospects"]),
                overridden_prospects=int(counts["overridden_prospects"]),
                approved_drafts=int(counts["approved_drafts"]),
                sent_events=int(counts["sent_events"]),
                replies=int(counts["replies"]),
                meetings=int(counts["meetings"]),
            )
        except (CampaignNotFoundError, DatabaseError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load the campaign overview.") from exc

    def assign_prospect(
        self,
        workspace_id: int,
        campaign_id: int,
        lead_id: int,
        *,
        qualification_status: Literal["qualified", "not_qualified", "not_scored"],
        fit_score: int | None,
        evidence_confidence: int,
        override_reason: str | None,
    ) -> CampaignProspect:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    if self._campaign_row(connection, workspace_id, campaign_id) is None:
                        raise CampaignNotFoundError(
                            f"Campaign {campaign_id} is not available in this workspace."
                        )
                    lead = connection.execute(
                        """
                        SELECT l.id, l.company_id, l.contact_id
                        FROM leads AS l
                        WHERE l.id = ? AND l.workspace_id = ?
                        """,
                        (lead_id, workspace_id),
                    ).fetchone()
                    if lead is None:
                        raise LeadNotFoundError(
                            f"Lead {lead_id} is not available in this workspace."
                        )
                    cursor = connection.execute(
                        """
                        INSERT INTO campaign_prospects (
                            workspace_id, campaign_id, lead_id, company_id, contact_id,
                            qualification_status, fit_score, evidence_confidence,
                            override_reason, assigned_at, removed_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            workspace_id,
                            campaign_id,
                            lead_id,
                            int(lead["company_id"]),
                            lead["contact_id"],
                            qualification_status,
                            fit_score,
                            evidence_confidence,
                            override_reason,
                            now,
                        ),
                    )
                    prospect_id = int(cursor.lastrowid)
                    row = self._prospect_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                    )
            if row is None:
                raise DatabaseError("Assigned campaign prospect could not be retrieved.")
            return _prospect_from_row(row)
        except (CampaignNotFoundError, CampaignConflictError, LeadNotFoundError):
            raise
        except DatabaseError as exc:
            if _is_integrity_error(exc) and "UNIQUE constraint failed" in str(exc.__cause__):
                raise CampaignConflictError(
                    "This lead is already assigned to the campaign."
                ) from exc
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to assign the campaign prospect.") from exc

    def remove_prospect(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
    ) -> CampaignProspect:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    row = self._prospect_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                    )
                    if row is None:
                        raise CampaignProspectNotFoundError(
                            f"Prospect {prospect_id} is not in this campaign."
                        )
                    if row["removed_at"] is None:
                        connection.execute(
                            """
                            UPDATE campaign_prospects SET removed_at = ?
                            WHERE id = ? AND workspace_id = ? AND campaign_id = ?
                            """,
                            (_timestamp(), prospect_id, workspace_id, campaign_id),
                        )
                        row = self._prospect_row(
                            connection,
                            workspace_id,
                            campaign_id,
                            prospect_id,
                        )
            if row is None:
                raise DatabaseError("Removed campaign prospect could not be retrieved.")
            return _prospect_from_row(row)
        except CampaignProspectNotFoundError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to remove the campaign prospect.") from exc

    def list_prospects(
        self,
        workspace_id: int,
        campaign_id: int,
        *,
        include_removed: bool = False,
    ) -> tuple[CampaignProspect, ...]:
        removal_filter = "" if include_removed else "AND cp.removed_at IS NULL"
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    f"""
                    SELECT cp.*, c.name AS company_name, ct.full_name AS contact_name,
                           {_PROSPECT_STATUS_SQL} AS outreach_status
                    FROM campaign_prospects AS cp
                    JOIN companies AS c
                      ON c.id = cp.company_id AND c.workspace_id = cp.workspace_id
                    LEFT JOIN contacts AS ct
                      ON ct.id = cp.contact_id AND ct.company_id = cp.company_id
                    WHERE cp.workspace_id = ? AND cp.campaign_id = ?
                      {removal_filter}
                    ORDER BY c.name COLLATE NOCASE, cp.lead_id
                    """,
                    (workspace_id, campaign_id),
                ).fetchall()
            return tuple(_prospect_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list campaign prospects.") from exc

    def get_sequence(self, workspace_id: int, campaign_id: int) -> CampaignSequence:
        try:
            with database_connection(self._database_path) as connection:
                sequence = connection.execute(
                    """
                    SELECT * FROM campaign_sequences
                    WHERE workspace_id = ? AND campaign_id = ?
                    """,
                    (workspace_id, campaign_id),
                ).fetchone()
                if sequence is None:
                    if self._campaign_row(connection, workspace_id, campaign_id) is None:
                        raise CampaignNotFoundError(
                            f"Campaign {campaign_id} is not available in this workspace."
                        )
                    raise DatabaseError("Campaign sequence is missing.")
                rows = connection.execute(
                    """
                    SELECT * FROM campaign_sequence_steps
                    WHERE sequence_id = ? AND workspace_id = ? AND campaign_id = ?
                    ORDER BY step_number
                    """,
                    (sequence["id"], workspace_id, campaign_id),
                ).fetchall()
            return CampaignSequence(
                id=int(sequence["id"]),
                workspace_id=int(sequence["workspace_id"]),
                campaign_id=int(sequence["campaign_id"]),
                status=sequence["status"],
                updated_at=_parse_datetime(sequence["updated_at"]),
                steps=tuple(_sequence_step_from_row(row) for row in rows),
            )
        except (CampaignNotFoundError, DatabaseError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load the campaign sequence.") from exc

    def save_sequence(
        self,
        workspace_id: int,
        campaign_id: int,
        configuration: SequenceConfiguration,
    ) -> CampaignSequence:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    sequence = connection.execute(
                        """
                        SELECT id, status FROM campaign_sequences
                        WHERE workspace_id = ? AND campaign_id = ?
                        """,
                        (workspace_id, campaign_id),
                    ).fetchone()
                    if sequence is None:
                        if self._campaign_row(connection, workspace_id, campaign_id) is None:
                            raise CampaignNotFoundError(
                                f"Campaign {campaign_id} is not available in this workspace."
                            )
                        raise DatabaseError("Campaign sequence is missing.")
                    if sequence["status"] == "completed":
                        raise CampaignSequenceError(
                            "A completed sequence cannot be changed."
                        )
                    for step in configuration.steps:
                        connection.execute(
                            """
                            UPDATE campaign_sequence_steps
                            SET delay_days = ?, updated_at = ?
                            WHERE sequence_id = ? AND workspace_id = ?
                              AND campaign_id = ? AND step_number = ? AND step_type = ?
                            """,
                            (
                                step.delay_days,
                                now,
                                sequence["id"],
                                workspace_id,
                                campaign_id,
                                step.step_number,
                                step.step_type,
                            ),
                        )
                    connection.execute(
                        """
                        UPDATE campaign_sequences SET updated_at = ?
                        WHERE id = ? AND workspace_id = ? AND campaign_id = ?
                        """,
                        (now, sequence["id"], workspace_id, campaign_id),
                    )
            return self.get_sequence(workspace_id, campaign_id)
        except (CampaignNotFoundError, CampaignSequenceError, DatabaseError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to save the campaign sequence.") from exc

    def set_sequence_status(
        self,
        workspace_id: int,
        campaign_id: int,
        status: Literal["active", "paused", "completed"],
    ) -> CampaignSequence:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    sequence = connection.execute(
                        """
                        SELECT id, status FROM campaign_sequences
                        WHERE workspace_id = ? AND campaign_id = ?
                        """,
                        (workspace_id, campaign_id),
                    ).fetchone()
                    if sequence is None:
                        if self._campaign_row(connection, workspace_id, campaign_id) is None:
                            raise CampaignNotFoundError(
                                f"Campaign {campaign_id} is not available in this workspace."
                            )
                        raise DatabaseError("Campaign sequence is missing.")
                    current = sequence["status"]
                    allowed = {
                        "draft": {"active"},
                        "active": {"paused", "completed"},
                        "paused": {"active", "completed"},
                        "completed": set(),
                    }
                    if status not in allowed[current]:
                        raise CampaignSequenceError(
                            f"A {current} sequence cannot transition to {status}."
                        )
                    if status == "active":
                        campaign = self._campaign_row(
                            connection,
                            workspace_id,
                            campaign_id,
                        )
                        if campaign is None:
                            raise CampaignNotFoundError(
                                f"Campaign {campaign_id} is not available in this workspace."
                            )
                        if campaign["status"] != "active":
                            raise CampaignSequenceError(
                                "Activate the campaign before starting or resuming its sequence."
                            )
                    connection.execute(
                        """
                        UPDATE campaign_sequences SET status = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ? AND campaign_id = ?
                        """,
                        (status, now, sequence["id"], workspace_id, campaign_id),
                    )
            return self.get_sequence(workspace_id, campaign_id)
        except (
            CampaignNotFoundError,
            CampaignSequenceError,
            DatabaseError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to change campaign sequence status.") from exc

    def associate_draft(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        sequence_step_id: int,
        email_draft_id: int,
    ) -> CampaignDraftAssociation:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    prospect = self._prospect_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                    )
                    if prospect is None or prospect["removed_at"] is not None:
                        raise CampaignProspectNotFoundError(
                            f"Prospect {prospect_id} is not active in this campaign."
                        )
                    step = connection.execute(
                        """
                        SELECT id FROM campaign_sequence_steps
                        WHERE id = ? AND workspace_id = ? AND campaign_id = ?
                        """,
                        (sequence_step_id, workspace_id, campaign_id),
                    ).fetchone()
                    if step is None:
                        raise CampaignConflictError(
                            "The sequence step is not available in this campaign."
                        )
                    draft = connection.execute(
                        """
                        SELECT subject_a, subject_b, body, status
                        FROM email_drafts
                        WHERE id = ? AND workspace_id = ? AND lead_id = ?
                        """,
                        (email_draft_id, workspace_id, prospect["lead_id"]),
                    ).fetchone()
                    if draft is None:
                        raise CampaignConflictError(
                            "The selected draft does not belong to this campaign prospect."
                        )
                    if self._prospect_is_suppressed(connection, prospect):
                        raise EmailSuppressedError(
                            "This contact is suppressed and cannot have outreach prepared."
                        )
                    cursor = connection.execute(
                        """
                        INSERT INTO campaign_prospect_drafts (
                            workspace_id, campaign_id, campaign_prospect_id,
                            lead_id, company_id, sequence_step_id, email_draft_id,
                            approval_status, subject_a, subject_b, body,
                            associated_at, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?)
                        """,
                        (
                            workspace_id,
                            campaign_id,
                            prospect_id,
                            prospect["lead_id"],
                            prospect["company_id"],
                            sequence_step_id,
                            email_draft_id,
                            draft["subject_a"],
                            draft["subject_b"],
                            draft["body"],
                            now,
                            now,
                        ),
                    )
                    association_id = int(cursor.lastrowid)
                    self._insert_event(
                        connection,
                        prospect,
                        event_type="email_prepared",
                        occurred_at=now,
                        note=None,
                        email_draft_id=email_draft_id,
                        origin="manual",
                        import_batch_id=None,
                    )
                    row = self._association_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                        association_id,
                    )
            if row is None:
                raise DatabaseError("Campaign draft association could not be retrieved.")
            return _association_from_row(row)
        except (
            CampaignProspectNotFoundError,
            CampaignDraftNotFoundError,
            CampaignConflictError,
            EmailSuppressedError,
        ):
            raise
        except DatabaseError as exc:
            if not _is_integrity_error(exc):
                raise
            raise CampaignConflictError(
                "A draft is already pending or approved for this sequence step, "
                "or the draft was previously used for this prospect."
            ) from exc
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to associate the email draft.") from exc

    def approve_draft(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        association_id: int,
    ) -> CampaignDraftAssociation:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    row = self._association_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                        association_id,
                    )
                    if row is None:
                        raise CampaignDraftNotFoundError(
                            f"Draft association {association_id} is unavailable."
                        )
                    if row["approval_status"] != "pending":
                        raise CampaignConflictError(
                            "Only pending campaign drafts can be approved."
                        )
                    prospect = self._prospect_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                    )
                    if prospect is None or prospect["removed_at"] is not None:
                        raise CampaignProspectNotFoundError(
                            f"Prospect {prospect_id} is not active in this campaign."
                        )
                    if self._prospect_is_suppressed(connection, prospect):
                        raise EmailSuppressedError(
                            "This contact is suppressed; the draft cannot be approved."
                        )
                    connection.execute(
                        """
                        UPDATE campaign_prospect_drafts
                        SET approval_status = 'approved', approved_at = ?,
                            updated_at = ?
                        WHERE id = ? AND workspace_id = ? AND campaign_id = ?
                        """,
                        (now, now, association_id, workspace_id, campaign_id),
                    )
                    self._insert_event(
                        connection,
                        prospect,
                        event_type="email_approved",
                        occurred_at=now,
                        note=None,
                        email_draft_id=int(row["email_draft_id"]),
                        origin="manual",
                        import_batch_id=None,
                    )
                    updated = self._association_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                        association_id,
                    )
            if updated is None:
                raise DatabaseError("Approved campaign draft could not be retrieved.")
            return _association_from_row(updated)
        except (
            CampaignDraftNotFoundError,
            CampaignProspectNotFoundError,
            CampaignConflictError,
            EmailSuppressedError,
            OutreachEventDuplicateError,
        ):
            raise
        except DatabaseError as exc:
            if not _is_integrity_error(exc):
                raise
            raise OutreachEventDuplicateError(
                "This campaign draft has already been approved."
            ) from exc
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to approve the campaign draft.") from exc

    def reject_draft(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        association_id: int,
        reason: str,
    ) -> CampaignDraftAssociation:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    row = self._association_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                        association_id,
                    )
                    if row is None:
                        raise CampaignDraftNotFoundError(
                            f"Draft association {association_id} is unavailable."
                        )
                    if row["approval_status"] != "pending":
                        raise CampaignConflictError(
                            "Only pending campaign drafts can be rejected."
                        )
                    connection.execute(
                        """
                        UPDATE campaign_prospect_drafts
                        SET approval_status = 'rejected', rejected_at = ?,
                            rejection_reason = ?, updated_at = ?
                        WHERE id = ? AND workspace_id = ? AND campaign_id = ?
                        """,
                        (
                            now,
                            reason,
                            now,
                            association_id,
                            workspace_id,
                            campaign_id,
                        ),
                    )
                    updated = self._association_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                        association_id,
                    )
            if updated is None:
                raise DatabaseError("Rejected campaign draft could not be retrieved.")
            return _association_from_row(updated)
        except (
            CampaignDraftNotFoundError,
            CampaignConflictError,
            DatabaseError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to reject the campaign draft.") from exc

    def list_draft_associations(
        self,
        workspace_id: int,
        campaign_id: int,
        *,
        prospect_id: int | None = None,
    ) -> tuple[CampaignDraftAssociation, ...]:
        clauses = ["workspace_id = ?", "campaign_id = ?"]
        params: list[int] = [workspace_id, campaign_id]
        if prospect_id is not None:
            clauses.append("campaign_prospect_id = ?")
            params.append(prospect_id)
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    f"""
                    SELECT * FROM campaign_prospect_drafts
                    WHERE {' AND '.join(clauses)}
                    ORDER BY associated_at, id
                    """,
                    params,
                ).fetchall()
            return tuple(_association_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list campaign draft associations.") from exc

    def get_events(
        self,
        workspace_id: int,
        campaign_id: int,
        *,
        prospect_id: int | None = None,
    ) -> tuple[OutreachEvent, ...]:
        clauses = ["workspace_id = ?", "campaign_id = ?"]
        params: list[int] = [workspace_id, campaign_id]
        if prospect_id is not None:
            clauses.append("campaign_prospect_id = ?")
            params.append(prospect_id)
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    f"""
                    SELECT * FROM outreach_events
                    WHERE {' AND '.join(clauses)}
                    ORDER BY occurred_at DESC, id DESC
                    """,
                    params,
                ).fetchall()
            return tuple(_event_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load campaign outreach history.") from exc

    def list_suppressions(
        self,
        workspace_id: int,
        *,
        include_reactivated: bool = True,
    ) -> tuple[SuppressionRecord, ...]:
        active_filter = "" if include_reactivated else "AND reactivated_at IS NULL"
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    f"""
                    SELECT * FROM suppression_records
                    WHERE source_workspace_id = ? {active_filter}
                    ORDER BY created_at DESC, id DESC
                    """,
                    (workspace_id,),
                ).fetchall()
            return tuple(_suppression_from_row(row) for row in rows)
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list workspace suppression records.") from exc

    def reactivate_suppression(
        self,
        workspace_id: int,
        suppression_id: int,
        reason: str,
    ) -> SuppressionRecord:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    row = connection.execute(
                        """
                        SELECT * FROM suppression_records
                        WHERE id = ? AND source_workspace_id = ?
                        """,
                        (suppression_id, workspace_id),
                    ).fetchone()
                    if row is None:
                        raise CampaignConflictError(
                            "Suppression record is not available in this workspace."
                        )
                    if row["reactivated_at"] is not None:
                        raise CampaignConflictError(
                            "This suppression record was already reactivated."
                        )
                    connection.execute(
                        """
                        UPDATE suppression_records
                        SET reactivated_at = ?, reactivation_reason = ?
                        WHERE id = ? AND source_workspace_id = ?
                          AND reactivated_at IS NULL
                        """,
                        (_timestamp(), reason, suppression_id, workspace_id),
                    )
                    updated = connection.execute(
                        "SELECT * FROM suppression_records WHERE id = ?",
                        (suppression_id,),
                    ).fetchone()
            if updated is None:
                raise DatabaseError("Reactivated suppression could not be retrieved.")
            return _suppression_from_row(updated)
        except (CampaignConflictError, DatabaseError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to reactivate the suppression record.") from exc

    def record_event(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        event: OutreachEventInput,
        *,
        origin: Literal["manual", "import"] = "manual",
        import_batch_id: int | None = None,
    ) -> OutreachEvent:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    prospect = self._prospect_row(
                        connection,
                        workspace_id,
                        campaign_id,
                        prospect_id,
                    )
                    if prospect is None:
                        raise CampaignProspectNotFoundError(
                            f"Prospect {prospect_id} is not in this campaign."
                        )
                    self._validate_event_context(connection, prospect, event)
                    fingerprint = _event_fingerprint(
                        workspace_id,
                        campaign_id,
                        prospect_id,
                        event.event_type,
                        _timestamp(event.occurred_at),
                        event.email_draft_id,
                        event.note,
                    )
                    if self._event_is_duplicate(
                        connection,
                        prospect_id,
                        event.event_type,
                        event.email_draft_id,
                        fingerprint,
                    ):
                        raise OutreachEventDuplicateError(
                            "An equivalent outreach event is already recorded."
                        )
                    event_id = self._insert_event(
                        connection,
                        prospect,
                        event_type=event.event_type,
                        occurred_at=_timestamp(event.occurred_at),
                        note=event.note,
                        email_draft_id=event.email_draft_id,
                        origin=origin,
                        import_batch_id=import_batch_id,
                        fingerprint=fingerprint,
                    )
                    row = connection.execute(
                        "SELECT * FROM outreach_events WHERE id = ? AND workspace_id = ?",
                        (event_id, workspace_id),
                    ).fetchone()
            if row is None:
                raise DatabaseError("Outreach event could not be retrieved.")
            return _event_from_row(row)
        except (
            CampaignProspectNotFoundError,
            CampaignConflictError,
            EmailSuppressedError,
        ):
            raise
        except DatabaseError as exc:
            if not _is_integrity_error(exc):
                raise
            cause_text = str(exc.__cause__)
            if "event_fingerprint" in cause_text or "UNIQUE constraint failed" in cause_text:
                raise OutreachEventDuplicateError(
                    "An equivalent outreach event is already recorded."
                ) from exc
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to record the outreach event.") from exc

    def validate_import_candidate(
        self,
        workspace_id: int,
        campaign_id: int,
        lead_id: int,
        event: OutreachEventInput,
    ) -> tuple[int, bool]:
        """Return the active prospect ID and whether its event already exists."""
        try:
            with database_connection(self._database_path) as connection:
                prospect = connection.execute(
                    """
                    SELECT * FROM campaign_prospects
                    WHERE workspace_id = ? AND campaign_id = ? AND lead_id = ?
                      AND removed_at IS NULL
                    """,
                    (workspace_id, campaign_id, lead_id),
                ).fetchone()
                if prospect is None:
                    raise CampaignProspectNotFoundError(
                        "The lead is not an active prospect in this workspace campaign."
                    )
                self._validate_event_context(connection, prospect, event)
                fingerprint = _event_fingerprint(
                    workspace_id,
                    campaign_id,
                    int(prospect["id"]),
                    event.event_type,
                    _timestamp(event.occurred_at),
                    event.email_draft_id,
                    event.note,
                )
                duplicate = self._event_is_duplicate(
                    connection,
                    int(prospect["id"]),
                    event.event_type,
                    event.email_draft_id,
                    fingerprint,
                )
            return int(prospect["id"]), duplicate
        except (
            CampaignProspectNotFoundError,
            CampaignConflictError,
            EmailSuppressedError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to validate the outreach import row.") from exc

    def commit_import(
        self,
        preview: OutreachImportPreview,
    ) -> OutreachImportSummary:
        now = _timestamp()
        created = 0
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    cursor = connection.execute(
                        """
                        INSERT INTO outreach_import_batches (
                            workspace_id, filename, total_rows, valid_rows,
                            created_rows, duplicate_rows, rejected_rows, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            preview.workspace_id,
                            preview.filename,
                            preview.total_rows,
                            preview.valid_rows,
                            len(preview.candidates),
                            preview.duplicate_rows,
                            preview.rejected_rows,
                            now,
                        ),
                    )
                    batch_id = int(cursor.lastrowid)
                    for candidate in preview.candidates:
                        row = candidate.row
                        prospect = self._prospect_row(
                            connection,
                            preview.workspace_id,
                            row.campaign_id,
                            candidate.campaign_prospect_id,
                        )
                        if (
                            prospect is None
                            or int(prospect["lead_id"]) != row.lead_id
                            or prospect["removed_at"] is not None
                        ):
                            raise OutreachImportConflictError(
                                "A campaign prospect changed after preview; validate the CSV again."
                            )
                        self._validate_event_context(connection, prospect, row)
                        if self._event_is_duplicate(
                            connection,
                            candidate.campaign_prospect_id,
                            row.event_type,
                            row.email_draft_id,
                            candidate.event_fingerprint,
                        ):
                            raise OutreachImportConflictError(
                                "An event became a duplicate after preview; validate the CSV again."
                            )
                        self._insert_event(
                            connection,
                            prospect,
                            event_type=row.event_type,
                            occurred_at=_timestamp(row.occurred_at),
                            note=row.note,
                            email_draft_id=row.email_draft_id,
                            origin="import",
                            import_batch_id=batch_id,
                            fingerprint=candidate.event_fingerprint,
                        )
                        created += 1
                    summary = OutreachImportSummary(
                        batch_id=batch_id,
                        filename=preview.filename,
                        total_rows=preview.total_rows,
                        valid_rows=preview.valid_rows,
                        created_rows=created,
                        duplicate_rows=preview.duplicate_rows,
                        rejected_rows=preview.rejected_rows,
                    )
            return summary
        except OutreachImportConflictError:
            raise
        except DatabaseError as exc:
            if not _is_integrity_error(exc):
                raise
            raise OutreachImportConflictError(
                "The database changed after preview; validate the CSV again."
            ) from exc
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to commit the outreach import.") from exc

    def get_approved_outreach(
        self,
        workspace_id: int,
        campaign_id: int,
    ) -> tuple[ApprovedOutreachRow, ...]:
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    """
                    SELECT c.name AS campaign_name, co.name AS company_name,
                           cpd.campaign_id, cpd.campaign_prospect_id,
                           cpd.lead_id, cpd.email_draft_id, cpd.subject_a,
                           cpd.subject_b, cpd.body, cpd.approved_at
                    FROM campaign_prospect_drafts AS cpd
                    JOIN campaigns AS c
                      ON c.id = cpd.campaign_id AND c.workspace_id = cpd.workspace_id
                    JOIN campaign_prospects AS cp
                      ON cp.id = cpd.campaign_prospect_id
                     AND cp.workspace_id = cpd.workspace_id
                     AND cp.campaign_id = cpd.campaign_id
                     AND cp.lead_id = cpd.lead_id
                    JOIN companies AS co
                      ON co.id = cp.company_id AND co.workspace_id = cp.workspace_id
                    WHERE cpd.workspace_id = ? AND cpd.campaign_id = ?
                      AND cpd.approval_status = 'approved'
                      AND cp.removed_at IS NULL
                      AND NOT EXISTS (
                          SELECT 1
                          FROM contacts AS suppressed_contact
                          JOIN suppression_records AS sr
                            ON sr.normalized_email = suppressed_contact.normalized_email
                          WHERE suppressed_contact.id = cp.contact_id
                            AND suppressed_contact.company_id = cp.company_id
                            AND sr.reactivated_at IS NULL
                      )
                    ORDER BY co.name COLLATE NOCASE, cpd.lead_id, cpd.id
                    """,
                    (workspace_id, campaign_id),
                ).fetchall()
            return tuple(
                ApprovedOutreachRow(
                    campaign_name=str(row["campaign_name"]),
                    company_name=str(row["company_name"]),
                    campaign_id=int(row["campaign_id"]),
                    campaign_prospect_id=int(row["campaign_prospect_id"]),
                    lead_id=int(row["lead_id"]),
                    email_draft_id=int(row["email_draft_id"]),
                    subject_a=str(row["subject_a"]),
                    subject_b=str(row["subject_b"]),
                    body=str(row["body"]),
                    approved_at=_parse_datetime(row["approved_at"]),
                )
                for row in rows
            )
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to prepare approved outreach export.") from exc

    def record_exports(
        self,
        workspace_id: int,
        campaign_id: int,
        rows: tuple[ApprovedOutreachRow, ...],
    ) -> None:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    for row in rows:
                        prospect = self._prospect_row(
                            connection,
                            workspace_id,
                            campaign_id,
                            row.campaign_prospect_id,
                        )
                        if (
                            prospect is None
                            or prospect["removed_at"] is not None
                            or self._prospect_is_suppressed(connection, prospect)
                        ):
                            raise CampaignConflictError(
                                "Approved outreach changed or became suppressed before export."
                            )
                        association = connection.execute(
                            """
                            SELECT 1 FROM campaign_prospect_drafts
                            WHERE workspace_id = ? AND campaign_id = ?
                              AND campaign_prospect_id = ? AND email_draft_id = ?
                              AND approval_status = 'approved'
                            """,
                            (
                                workspace_id,
                                campaign_id,
                                row.campaign_prospect_id,
                                row.email_draft_id,
                            ),
                        ).fetchone()
                        if association is None:
                            raise CampaignConflictError(
                                "A draft is no longer approved for export."
                            )
                        if not self._event_is_duplicate(
                            connection,
                            row.campaign_prospect_id,
                            "email_exported",
                            row.email_draft_id,
                            _event_fingerprint(
                                workspace_id,
                                campaign_id,
                                row.campaign_prospect_id,
                                "email_exported",
                                now,
                                row.email_draft_id,
                                None,
                            ),
                        ):
                            self._insert_event(
                                connection,
                                prospect,
                                event_type="email_exported",
                                occurred_at=now,
                                note=None,
                                email_draft_id=row.email_draft_id,
                                origin="manual",
                                import_batch_id=None,
                            )
        except (CampaignConflictError, EmailSuppressedError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to record outreach export activity.") from exc

    @staticmethod
    def _insert_default_steps(
        connection: sqlite3.Connection,
        sequence_id: int,
        workspace_id: int,
        campaign_id: int,
        now: str,
    ) -> None:
        for step_number, step_type, delay_days in (
            (1, "initial", 0),
            (2, "follow_up_1", 3),
            (3, "follow_up_2", 7),
        ):
            connection.execute(
                """
                INSERT INTO campaign_sequence_steps (
                    sequence_id, workspace_id, campaign_id, step_number, step_type,
                    delay_days, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sequence_id,
                    workspace_id,
                    campaign_id,
                    step_number,
                    step_type,
                    delay_days,
                    now,
                    now,
                ),
            )

    @staticmethod
    def _campaign_row(
        connection: sqlite3.Connection,
        workspace_id: int,
        campaign_id: int,
    ) -> sqlite3.Row | None:
        return connection.execute(
            "SELECT * FROM campaigns WHERE id = ? AND workspace_id = ?",
            (campaign_id, workspace_id),
        ).fetchone()

    @staticmethod
    def _prospect_row(
        connection: sqlite3.Connection,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
    ) -> sqlite3.Row | None:
        return connection.execute(
            f"""
            SELECT cp.*, c.name AS company_name, ct.full_name AS contact_name,
                   {_PROSPECT_STATUS_SQL} AS outreach_status
            FROM campaign_prospects AS cp
            JOIN companies AS c
              ON c.id = cp.company_id AND c.workspace_id = cp.workspace_id
            LEFT JOIN contacts AS ct
              ON ct.id = cp.contact_id AND ct.company_id = cp.company_id
            WHERE cp.id = ? AND cp.workspace_id = ? AND cp.campaign_id = ?
            """,
            (prospect_id, workspace_id, campaign_id),
        ).fetchone()

    @staticmethod
    def _association_row(
        connection: sqlite3.Connection,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        association_id: int,
    ) -> sqlite3.Row | None:
        return connection.execute(
            """
            SELECT * FROM campaign_prospect_drafts
            WHERE id = ? AND workspace_id = ? AND campaign_id = ?
              AND campaign_prospect_id = ?
            """,
            (association_id, workspace_id, campaign_id, prospect_id),
        ).fetchone()

    @staticmethod
    def _prospect_is_suppressed(
        connection: sqlite3.Connection,
        prospect: sqlite3.Row,
    ) -> bool:
        if prospect["contact_id"] is None:
            return False
        return (
            connection.execute(
                """
                SELECT 1
                FROM contacts AS ct
                JOIN suppression_records AS sr
                  ON sr.normalized_email = ct.normalized_email
                WHERE ct.id = ? AND ct.company_id = ?
                  AND sr.reactivated_at IS NULL
                """,
                (prospect["contact_id"], prospect["company_id"]),
            ).fetchone()
            is not None
        )

    @classmethod
    def _validate_event_context(
        cls,
        connection: sqlite3.Connection,
        prospect: sqlite3.Row,
        event: OutreachEventInput,
    ) -> None:
        event_type = event.event_type
        if event_type in _OUTBOUND_TYPES and prospect["removed_at"] is not None:
            raise CampaignConflictError(
                "Outreach cannot be prepared, approved, exported, or sent for a removed prospect."
            )
        if event_type in _OUTBOUND_TYPES and cls._prospect_is_suppressed(connection, prospect):
            raise EmailSuppressedError(
                "This contact is suppressed; outbound activity is blocked."
            )
        if event_type in _OUTBOUND_TYPES and event.email_draft_id is None:
            raise CampaignConflictError(
                "Select the campaign draft associated with this email event."
            )
        if event.email_draft_id is not None:
            association = connection.execute(
                """
                SELECT approval_status FROM campaign_prospect_drafts
                WHERE workspace_id = ? AND campaign_id = ?
                  AND campaign_prospect_id = ? AND lead_id = ?
                  AND email_draft_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (
                    prospect["workspace_id"],
                    prospect["campaign_id"],
                    prospect["id"],
                    prospect["lead_id"],
                    event.email_draft_id,
                ),
            ).fetchone()
            if association is None:
                raise CampaignConflictError(
                    "The selected draft is not associated with this campaign prospect."
                )
            if event_type in _APPROVED_TYPES and association["approval_status"] != "approved":
                raise CampaignConflictError(
                    "Approve the draft for this campaign before exporting or recording it as sent."
                )
        elif event_type in _APPROVED_TYPES:
            raise CampaignConflictError(
                "An approved campaign draft is required for this event."
            )

    @staticmethod
    def _event_is_duplicate(
        connection: sqlite3.Connection,
        prospect_id: int,
        event_type: str,
        email_draft_id: int | None,
        fingerprint: str,
    ) -> bool:
        if connection.execute(
            "SELECT 1 FROM outreach_events WHERE event_fingerprint = ?",
            (fingerprint,),
        ).fetchone():
            return True
        existing_events = connection.execute(
            """
            SELECT workspace_id, campaign_id, event_type, email_draft_id,
                   occurred_at, note
            FROM outreach_events
            WHERE campaign_prospect_id = ? AND event_type = ?
              AND email_draft_id IS ?
            """,
            (prospect_id, event_type, email_draft_id),
        ).fetchall()
        if any(
            _event_fingerprint(
                int(row["workspace_id"]),
                int(row["campaign_id"]),
                prospect_id,
                str(row["event_type"]),
                str(row["occurred_at"]),
                int(row["email_draft_id"])
                if row["email_draft_id"] is not None
                else None,
                row["note"],
            )
            == fingerprint
            for row in existing_events
        ):
            return True
        if event_type in _SINGLE_OUTBOUND_TYPES and email_draft_id is not None:
            return (
                connection.execute(
                    """
                    SELECT 1 FROM outreach_events
                    WHERE campaign_prospect_id = ? AND email_draft_id = ?
                      AND event_type = ?
                    """,
                    (prospect_id, email_draft_id, event_type),
                ).fetchone()
                is not None
            )
        return False

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        prospect: sqlite3.Row,
        *,
        event_type: OutreachEventType | str,
        occurred_at: str,
        note: str | None,
        email_draft_id: int | None,
        origin: Literal["manual", "import"],
        import_batch_id: int | None,
        fingerprint: str | None = None,
    ) -> int:
        workspace_id = int(prospect["workspace_id"])
        campaign_id = int(prospect["campaign_id"])
        prospect_id = int(prospect["id"])
        if fingerprint is None:
            fingerprint = _event_fingerprint(
                workspace_id,
                campaign_id,
                prospect_id,
                str(event_type),
                _timestamp(occurred_at),
                email_draft_id,
                note,
            )
        cursor = connection.execute(
            """
            INSERT INTO outreach_events (
                workspace_id, campaign_id, campaign_prospect_id, lead_id,
                company_id, contact_id, email_draft_id, event_type, occurred_at,
                recorded_at, note, origin, event_fingerprint, import_batch_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                workspace_id,
                campaign_id,
                prospect_id,
                int(prospect["lead_id"]),
                int(prospect["company_id"]),
                prospect["contact_id"],
                email_draft_id,
                event_type,
                occurred_at,
                _timestamp(),
                note,
                origin,
                fingerprint,
                import_batch_id,
            ),
        )
        event_id = int(cursor.lastrowid)
        if event_type in {"bounce", "unsubscribe"} and prospect["contact_id"] is not None:
            contact = connection.execute(
                """
                SELECT normalized_email FROM contacts
                WHERE id = ? AND company_id = ?
                """,
                (prospect["contact_id"], prospect["company_id"]),
            ).fetchone()
            if contact is not None and contact["normalized_email"]:
                connection.execute(
                    """
                    INSERT INTO suppression_records (
                        normalized_email, reason, source_workspace_id,
                        source_event_id, created_at
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        contact["normalized_email"],
                        "bounce" if event_type == "bounce" else "unsubscribe",
                        workspace_id,
                        event_id,
                        _timestamp(),
                    ),
                )
        return event_id

    def close(self) -> None:
        return None


def _event_fingerprint(
    workspace_id: int,
    campaign_id: int,
    prospect_id: int,
    event_type: str,
    occurred_at: str,
    email_draft_id: int | None,
    note: str | None,
) -> str:
    value = json.dumps(
        (
            workspace_id,
            campaign_id,
            prospect_id,
            event_type,
            _timestamp(occurred_at),
            email_draft_id,
            " ".join(note.split()).casefold() if note else None,
        ),
        separators=(",", ":"),
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _is_integrity_error(error: DatabaseError) -> bool:
    return isinstance(error.__cause__, sqlite3.IntegrityError)


def _campaign_from_row(row: sqlite3.Row) -> Campaign:
    return Campaign(
        id=int(row["id"]),
        workspace_id=int(row["workspace_id"]),
        name=str(row["name"]),
        description=row["description"],
        status=row["status"],
        start_date=date.fromisoformat(row["start_date"]) if row["start_date"] else None,
        end_date=date.fromisoformat(row["end_date"]) if row["end_date"] else None,
        created_at=_parse_datetime(row["created_at"]),
        updated_at=_parse_datetime(row["updated_at"]),
    )


def _prospect_from_row(row: sqlite3.Row) -> CampaignProspect:
    return CampaignProspect(
        id=int(row["id"]),
        workspace_id=int(row["workspace_id"]),
        campaign_id=int(row["campaign_id"]),
        lead_id=int(row["lead_id"]),
        company_id=int(row["company_id"]),
        contact_id=int(row["contact_id"]) if row["contact_id"] is not None else None,
        company_name=str(row["company_name"]),
        contact_name=row["contact_name"],
        qualification_status=row["qualification_status"],
        outreach_status=row["outreach_status"],
        fit_score=int(row["fit_score"]) if row["fit_score"] is not None else None,
        evidence_confidence=int(row["evidence_confidence"]),
        override_reason=row["override_reason"],
        assigned_at=_parse_datetime(row["assigned_at"]),
        removed_at=(
            _parse_datetime(row["removed_at"]) if row["removed_at"] else None
        ),
    )


def _suppression_from_row(row: sqlite3.Row) -> SuppressionRecord:
    return SuppressionRecord(
        id=int(row["id"]),
        normalized_email=str(row["normalized_email"]),
        reason=row["reason"],
        source_workspace_id=(
            int(row["source_workspace_id"])
            if row["source_workspace_id"] is not None
            else None
        ),
        source_event_id=(
            int(row["source_event_id"]) if row["source_event_id"] is not None else None
        ),
        created_at=_parse_datetime(row["created_at"]),
        reactivated_at=(
            _parse_datetime(row["reactivated_at"])
            if row["reactivated_at"]
            else None
        ),
        reactivation_reason=row["reactivation_reason"],
    )


def _sequence_step_from_row(row: sqlite3.Row) -> SequenceStep:
    return SequenceStep(
        id=int(row["id"]),
        sequence_id=int(row["sequence_id"]),
        workspace_id=int(row["workspace_id"]),
        campaign_id=int(row["campaign_id"]),
        step_number=int(row["step_number"]),
        step_type=row["step_type"],
        delay_days=int(row["delay_days"]),
        updated_at=_parse_datetime(row["updated_at"]),
    )


def _association_from_row(row: sqlite3.Row) -> CampaignDraftAssociation:
    return CampaignDraftAssociation(
        id=int(row["id"]),
        workspace_id=int(row["workspace_id"]),
        campaign_id=int(row["campaign_id"]),
        campaign_prospect_id=int(row["campaign_prospect_id"]),
        lead_id=int(row["lead_id"]),
        sequence_step_id=int(row["sequence_step_id"]),
        email_draft_id=int(row["email_draft_id"]),
        approval_status=row["approval_status"],
        subject_a=str(row["subject_a"]),
        subject_b=str(row["subject_b"]),
        body=str(row["body"]),
        associated_at=_parse_datetime(row["associated_at"]),
        approved_at=(
            _parse_datetime(row["approved_at"]) if row["approved_at"] else None
        ),
        rejected_at=(
            _parse_datetime(row["rejected_at"]) if row["rejected_at"] else None
        ),
        rejection_reason=row["rejection_reason"],
    )


def _event_from_row(row: sqlite3.Row) -> OutreachEvent:
    return OutreachEvent(
        id=int(row["id"]),
        workspace_id=int(row["workspace_id"]),
        campaign_id=int(row["campaign_id"]),
        campaign_prospect_id=int(row["campaign_prospect_id"]),
        lead_id=int(row["lead_id"]),
        contact_id=int(row["contact_id"]) if row["contact_id"] is not None else None,
        email_draft_id=(
            int(row["email_draft_id"]) if row["email_draft_id"] is not None else None
        ),
        event_type=row["event_type"],
        occurred_at=_parse_datetime(row["occurred_at"]),
        recorded_at=_parse_datetime(row["recorded_at"]),
        note=row["note"],
        origin=row["origin"],
    )


def _timestamp(value: datetime | str | None = None) -> str:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value)
    else:
        parsed = datetime.now(timezone.utc)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timestamps must include a timezone.")
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _date_value(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None
