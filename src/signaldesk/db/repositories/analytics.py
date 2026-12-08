"""Read-only workspace-scoped analytics queries over persisted SignalDesk records."""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from signaldesk.db.connection import database_connection
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.analytics import AnalyticsFilters, AnalyticsMetrics
from signaldesk.domain.errors import CampaignNotFoundError, WorkspaceNotFoundError


class AnalyticsRepository:
    """Aggregate leads, drafts, and outreach events without mutating the database."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def get_metrics(self, filters: AnalyticsFilters) -> AnalyticsMetrics:
        lead_date_sql, lead_date_params = _date_predicate(
            "l.created_at",
            filters.start_date,
            filters.end_date,
        )
        draft_date_sql, draft_date_params = _date_predicate(
            "d.created_at",
            filters.start_date,
            filters.end_date,
        )
        event_date_sql, event_date_params = _date_predicate(
            "e.occurred_at",
            filters.start_date,
            filters.end_date,
        )
        campaign_membership_sql = ""
        campaign_membership_params: tuple[int, ...] = ()
        campaign_draft_sql = ""
        campaign_event_sql = ""
        if filters.campaign_id is not None:
            campaign_membership_sql = """
                AND EXISTS (
                    SELECT 1 FROM campaign_prospects AS cp
                    WHERE cp.workspace_id = l.workspace_id
                      AND cp.campaign_id = ?
                      AND cp.lead_id = l.id
                )
            """
            campaign_membership_params = (filters.campaign_id,)
            campaign_draft_sql = """
                AND EXISTS (
                    SELECT 1
                    FROM campaign_prospect_drafts AS cpd
                    WHERE cpd.workspace_id = d.workspace_id
                      AND cpd.campaign_id = ?
                      AND cpd.lead_id = d.lead_id
                      AND cpd.email_draft_id = d.id
                )
            """
            campaign_event_sql = "AND e.campaign_id = ?"

        query = f"""
            WITH base_leads AS (
                SELECT l.id, l.workspace_id, l.source, l.created_at,
                       c.is_synthetic
                FROM leads AS l
                JOIN companies AS c
                  ON c.id = l.company_id
                 AND c.workspace_id = l.workspace_id
                WHERE l.workspace_id = ?
                {campaign_membership_sql}
            ),
            lead_period AS (
                SELECT * FROM base_leads AS l
                WHERE 1 = 1 {lead_date_sql}
            ),
            active_rule_set AS (
                SELECT id, qualification_threshold
                FROM icp_rule_sets
                WHERE workspace_id = ? AND is_active = 1
            ),
            qualified_leads AS (
                SELECT lp.id
                FROM lead_period AS lp
                JOIN active_rule_set AS ars
                JOIN lead_scores AS ls
                  ON ls.lead_id = lp.id
                 AND ls.rule_set_id = ars.id
                 AND ls.id = (
                     SELECT latest.id
                     FROM lead_scores AS latest
                     WHERE latest.lead_id = lp.id
                       AND latest.rule_set_id = ars.id
                     ORDER BY latest.scored_at DESC, latest.id DESC
                     LIMIT 1
                 )
                WHERE ls.fit_score IS NOT NULL
                  AND ls.fit_score >= ars.qualification_threshold
            ),
            draft_period AS (
                SELECT DISTINCT d.id, d.lead_id
                FROM email_drafts AS d
                JOIN base_leads AS bl ON bl.id = d.lead_id
                WHERE d.workspace_id = ? {draft_date_sql}
                {campaign_draft_sql}
            ),
            event_period AS (
                SELECT e.id, e.lead_id, e.event_type, e.origin
                FROM outreach_events AS e
                JOIN base_leads AS bl
                  ON bl.id = e.lead_id
                 AND bl.workspace_id = e.workspace_id
                WHERE e.workspace_id = ? {campaign_event_sql}
                {event_date_sql}
            ),
            synthetic_records AS (
                SELECT 1
                FROM lead_period
                WHERE source = 'synthetic_demo' OR is_synthetic = 1
                UNION ALL
                SELECT 1
                FROM draft_period AS dp
                JOIN base_leads AS bl ON bl.id = dp.lead_id
                WHERE bl.source = 'synthetic_demo' OR bl.is_synthetic = 1
                UNION ALL
                SELECT 1
                FROM event_period AS ep
                JOIN base_leads AS bl ON bl.id = ep.lead_id
                WHERE bl.source = 'synthetic_demo' OR bl.is_synthetic = 1
            )
            SELECT
                (SELECT COUNT(*) FROM lead_period) AS total_leads,
                (SELECT COUNT(*) FROM qualified_leads) AS qualified_leads,
                (SELECT COUNT(*) FROM draft_period) AS saved_email_drafts,
                (SELECT COUNT(*) FROM event_period
                 WHERE event_type = 'email_sent' AND origin = 'manual')
                    AS manually_sent_events,
                (SELECT COUNT(*) FROM event_period
                 WHERE event_type IN (
                     'reply_received', 'positive_reply', 'negative_reply'
                 )) AS reply_events,
                (SELECT COUNT(*) FROM event_period
                 WHERE event_type = 'positive_reply') AS positive_reply_events,
                (SELECT COUNT(*) FROM event_period
                 WHERE event_type = 'meeting_booked') AS meetings_booked,
                (SELECT COUNT(*) FROM event_period
                 WHERE event_type = 'bounce') AS bounce_events,
                (SELECT qualification_threshold
                 FROM active_rule_set LIMIT 1) AS qualification_threshold,
                EXISTS (SELECT 1 FROM synthetic_records)
                    AS contains_synthetic_records
        """
        params: list[object] = [filters.workspace_id]
        params.extend(campaign_membership_params)
        params.extend(lead_date_params)
        params.append(filters.workspace_id)
        params.append(filters.workspace_id)
        params.extend(draft_date_params)
        if filters.campaign_id is not None:
            params.append(filters.campaign_id)
        params.append(filters.workspace_id)
        if filters.campaign_id is not None:
            params.append(filters.campaign_id)
        params.extend(event_date_params)

        try:
            with database_connection(self._database_path) as connection:
                connection.execute("BEGIN")
                workspace = connection.execute(
                    "SELECT 1 FROM workspaces WHERE id = ?",
                    (filters.workspace_id,),
                ).fetchone()
                if workspace is None:
                    raise WorkspaceNotFoundError(
                        f"Workspace {filters.workspace_id} does not exist."
                    )
                if filters.campaign_id is not None:
                    campaign = connection.execute(
                        "SELECT 1 FROM campaigns WHERE id = ? AND workspace_id = ?",
                        (filters.campaign_id, filters.workspace_id),
                    ).fetchone()
                    if campaign is None:
                        raise CampaignNotFoundError(
                            f"Campaign {filters.campaign_id} is not available in this workspace."
                        )
                row = connection.execute(query, params).fetchone()
                connection.rollback()
        except (CampaignNotFoundError, WorkspaceNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load analytics for this workspace.") from exc

        if row is None:
            raise DatabaseError("Analytics query returned no result.")
        return AnalyticsMetrics(
            total_leads=int(row["total_leads"]),
            qualified_leads=int(row["qualified_leads"]),
            saved_email_drafts=int(row["saved_email_drafts"]),
            manually_sent_events=int(row["manually_sent_events"]),
            reply_events=int(row["reply_events"]),
            positive_reply_events=int(row["positive_reply_events"]),
            meetings_booked=int(row["meetings_booked"]),
            bounce_events=int(row["bounce_events"]),
            qualification_threshold=(
                int(row["qualification_threshold"])
                if row["qualification_threshold"] is not None
                else None
            ),
            contains_synthetic_records=bool(row["contains_synthetic_records"]),
        )


def _date_predicate(
    column: str,
    start_date: date | None,
    end_date: date | None,
) -> tuple[str, tuple[str, ...]]:
    if start_date is None or end_date is None:
        return "", ()
    start = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    exclusive_end = datetime.combine(
        end_date + timedelta(days=1),
        time.min,
        tzinfo=timezone.utc,
    )
    return (
        f"AND {column} >= ? AND {column} < ?",
        (start.isoformat(), exclusive_end.isoformat()),
    )
