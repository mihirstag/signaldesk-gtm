"""Workspace-scoped persistence for ICP configurations and score snapshots."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import (
    ICPConfigurationNotFoundError,
    LeadNotFoundError,
    WorkspaceNotFoundError,
)
from signaldesk.domain.scoring import (
    EvidenceAssessmentDetail,
    EvidenceConfidenceAssessment,
    ICPConfiguration,
    ICPConfigurationInput,
    ICPRule,
    ICPRuleSet,
    LeadScoreDetail,
    LeadScoreSnapshot,
    LeadScoringContext,
    ResearchEvidence,
)


class ScoringRepository:
    """Persist editable ICP versions and immutable, workspace-scoped snapshots."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def ensure_initial_configuration(
        self,
        workspace_id: int,
        configuration: ICPConfigurationInput,
    ) -> ICPConfiguration:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._require_workspace(connection, workspace_id)
                    existing = connection.execute(
                        """
                        SELECT id
                        FROM icp_rule_sets
                        WHERE workspace_id = ?
                        LIMIT 1
                        """,
                        (workspace_id,),
                    ).fetchone()
                    if existing is None:
                        self._insert_configuration(
                            connection,
                            workspace_id,
                            configuration,
                            version=1,
                        )
                    else:
                        active = connection.execute(
                            """
                            SELECT id
                            FROM icp_rule_sets
                            WHERE workspace_id = ? AND is_active = 1
                            """,
                            (workspace_id,),
                        ).fetchone()
                        if active is None:
                            raise DatabaseError(
                                "The workspace has ICP history but no active configuration."
                            )
            return self.get_active_configuration(workspace_id)
        except (
            DatabaseError,
            ICPConfigurationNotFoundError,
            WorkspaceNotFoundError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to initialize the workspace ICP configuration.") from exc

    def get_active_configuration(self, workspace_id: int) -> ICPConfiguration:
        try:
            with database_connection(self._database_path) as connection:
                rule_set_row = connection.execute(
                    """
                    SELECT *
                    FROM icp_rule_sets
                    WHERE workspace_id = ? AND is_active = 1
                    """,
                    (workspace_id,),
                ).fetchone()
                if rule_set_row is None:
                    workspace = connection.execute(
                        "SELECT id FROM workspaces WHERE id = ?",
                        (workspace_id,),
                    ).fetchone()
                    if workspace is None:
                        raise WorkspaceNotFoundError(
                            f"Workspace {workspace_id} does not exist."
                        )
                    raise ICPConfigurationNotFoundError(
                        f"Workspace {workspace_id} has no active ICP configuration."
                    )
                rule_rows = connection.execute(
                    """
                    SELECT *
                    FROM icp_rules
                    WHERE rule_set_id = ?
                    ORDER BY sort_order, id
                    """,
                    (rule_set_row["id"],),
                ).fetchall()
            return ICPConfiguration(
                rule_set=_rule_set_from_row(rule_set_row),
                rules=tuple(_rule_from_row(row) for row in rule_rows),
            )
        except (
            DatabaseError,
            ICPConfigurationNotFoundError,
            WorkspaceNotFoundError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load the active ICP configuration.") from exc

    def save_configuration(
        self,
        workspace_id: int,
        configuration: ICPConfigurationInput,
    ) -> ICPConfiguration:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._require_workspace(connection, workspace_id)
                    latest = connection.execute(
                        """
                        SELECT MAX(version) AS version
                        FROM icp_rule_sets
                        WHERE workspace_id = ?
                        """,
                        (workspace_id,),
                    ).fetchone()
                    version = 1 if latest["version"] is None else int(latest["version"]) + 1
                    connection.execute(
                        """
                        UPDATE icp_rule_sets
                        SET is_active = 0
                        WHERE workspace_id = ? AND is_active = 1
                        """,
                        (workspace_id,),
                    )
                    self._insert_configuration(
                        connection,
                        workspace_id,
                        configuration,
                        version=version,
                    )
            return self.get_active_configuration(workspace_id)
        except (DatabaseError, WorkspaceNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to save the workspace ICP configuration.") from exc

    def get_scoring_context(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> LeadScoringContext:
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    """
                    SELECT
                        l.id AS lead_id,
                        l.workspace_id,
                        l.contact_id,
                        l.updated_at AS lead_updated_at,
                        c.id AS company_id,
                        c.name AS company_name,
                        c.website_url AS company_website_url,
                        c.industry AS company_industry,
                        c.country AS company_country,
                        c.city AS company_city,
                        c.description AS company_description,
                        c.updated_at AS company_updated_at,
                        ct.job_title AS contact_job_title,
                        ct.department AS contact_department,
                        ct.updated_at AS contact_updated_at
                    FROM leads AS l
                    JOIN companies AS c ON c.id = l.company_id
                    LEFT JOIN contacts AS ct
                      ON ct.id = l.contact_id AND ct.company_id = l.company_id
                    WHERE l.id = ? AND l.workspace_id = ?
                    """,
                    (lead_id, workspace_id),
                ).fetchone()
                if row is None:
                    raise LeadNotFoundError(
                        f"Lead {lead_id} is not available in this workspace."
                    )
                latest_run = connection.execute(
                    """
                    SELECT status, started_at, completed_at, error_summary
                    FROM research_runs
                    WHERE company_id = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (row["company_id"],),
                ).fetchone()
                successful_run = connection.execute(
                    """
                    SELECT id, status, started_at, completed_at
                    FROM research_runs
                    WHERE company_id = ? AND status IN ('completed', 'partial')
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (row["company_id"],),
                ).fetchone()
                findings: tuple[ResearchEvidence, ...] = ()
                successful_pages = 0
                if successful_run is not None:
                    successful_pages = int(
                        connection.execute(
                            """
                            SELECT COUNT(*)
                            FROM research_pages
                            WHERE research_run_id = ? AND fetch_status = 'fetched'
                            """,
                            (successful_run["id"],),
                        ).fetchone()[0]
                    )
                    finding_rows = connection.execute(
                        """
                        SELECT
                            rf.id,
                            rf.research_run_id,
                            rf.claim,
                            rf.supporting_excerpt,
                            rf.source_url,
                            rp.fetched_at AS retrieved_at
                        FROM research_findings AS rf
                        JOIN research_pages AS rp
                          ON rp.id = rf.research_page_id
                         AND rp.research_run_id = rf.research_run_id
                        WHERE rf.company_id = ?
                          AND rf.research_run_id = ?
                          AND rf.finding_type = 'extracted_fact'
                          AND rp.fetch_status = 'fetched'
                          AND rf.source_url IS NOT NULL
                          AND rf.supporting_excerpt IS NOT NULL
                        ORDER BY rf.id
                        """,
                        (row["company_id"], successful_run["id"]),
                    ).fetchall()
                    findings = tuple(
                        _research_evidence_from_row(finding)
                        for finding in finding_rows
                    )

            latest_status = latest_run["status"] if latest_run is not None else None
            latest_at_value = (
                latest_run["completed_at"] or latest_run["started_at"]
                if latest_run is not None
                else None
            )
            successful_at_value = (
                successful_run["completed_at"] or successful_run["started_at"]
                if successful_run is not None
                else None
            )
            return LeadScoringContext(
                lead_id=int(row["lead_id"]),
                workspace_id=int(row["workspace_id"]),
                company_id=int(row["company_id"]),
                contact_id=(
                    int(row["contact_id"]) if row["contact_id"] is not None else None
                ),
                company_name=str(row["company_name"]),
                company_website_url=row["company_website_url"],
                company_industry=row["company_industry"],
                company_country=row["company_country"],
                company_city=row["company_city"],
                company_description=row["company_description"],
                company_updated_at=_parse_datetime(str(row["company_updated_at"])),
                lead_updated_at=_parse_datetime(str(row["lead_updated_at"])),
                contact_job_title=row["contact_job_title"],
                contact_department=row["contact_department"],
                contact_updated_at=(
                    _parse_datetime(str(row["contact_updated_at"]))
                    if row["contact_updated_at"]
                    else None
                ),
                latest_research_status=latest_status,
                latest_research_at=(
                    _parse_datetime(str(latest_at_value))
                    if latest_at_value
                    else None
                ),
                latest_research_error=(
                    latest_run["error_summary"] if latest_run is not None else None
                ),
                successful_research_status=(
                    successful_run["status"] if successful_run is not None else None
                ),
                successful_research_at=(
                    _parse_datetime(str(successful_at_value))
                    if successful_at_value
                    else None
                ),
                successful_research_pages=successful_pages,
                findings=findings,
            )
        except (DatabaseError, LeadNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load lead scoring inputs.") from exc

    def get_latest_score(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> LeadScoreSnapshot | None:
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    """
                    SELECT
                        ls.*,
                        rs.version AS rule_set_version,
                        rs.qualification_threshold
                    FROM lead_scores AS ls
                    JOIN leads AS l ON l.id = ls.lead_id
                    JOIN icp_rule_sets AS rs ON rs.id = ls.rule_set_id
                    WHERE ls.lead_id = ? AND l.workspace_id = ?
                    ORDER BY ls.scored_at DESC, ls.id DESC
                    LIMIT 1
                    """,
                    (lead_id, workspace_id),
                ).fetchone()
                if row is None:
                    lead = connection.execute(
                        "SELECT id FROM leads WHERE id = ? AND workspace_id = ?",
                        (lead_id, workspace_id),
                    ).fetchone()
                    if lead is None:
                        raise LeadNotFoundError(
                            f"Lead {lead_id} is not available in this workspace."
                        )
                    return None
                details = self._score_detail_rows(connection, int(row["id"]))
            return _score_from_rows(row, details)
        except (DatabaseError, LeadNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load the latest ICP score.") from exc

    def create_score_snapshot(
        self,
        workspace_id: int,
        lead_id: int,
        configuration: ICPConfiguration,
        *,
        fit_score: int | None,
        evaluated_weight: int,
        input_fingerprint: str,
        details: Sequence[LeadScoreDetail],
    ) -> LeadScoreSnapshot:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._require_lead(connection, workspace_id, lead_id)
                    active = connection.execute(
                        """
                        SELECT id
                        FROM icp_rule_sets
                        WHERE id = ? AND workspace_id = ? AND is_active = 1
                        """,
                        (configuration.rule_set.id, workspace_id),
                    ).fetchone()
                    if active is None:
                        raise ICPConfigurationNotFoundError(
                            "The active ICP configuration changed during scoring."
                        )
                    cursor = connection.execute(
                        """
                        INSERT INTO lead_scores (
                            lead_id, rule_set_id, fit_score, evaluated_weight,
                            input_fingerprint, scored_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            lead_id,
                            configuration.rule_set.id,
                            fit_score,
                            evaluated_weight,
                            input_fingerprint,
                            _timestamp(),
                        ),
                    )
                    score_id = int(cursor.lastrowid)
                    for detail in details:
                        connection.execute(
                            """
                            INSERT INTO lead_score_details (
                                lead_score_id, criterion, rule_label,
                                evaluation_status, weight, fit_points_awarded,
                                observed_value, rationale, research_finding_id
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                score_id,
                                detail.criterion,
                                detail.rule_label,
                                detail.evaluation_status,
                                detail.weight,
                                detail.fit_points_awarded,
                                detail.observed_value,
                                detail.rationale,
                                detail.research_finding_id,
                            ),
                        )
            return self._get_score_by_id(workspace_id, score_id)
        except (
            DatabaseError,
            ICPConfigurationNotFoundError,
            LeadNotFoundError,
        ):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to persist the ICP score snapshot.") from exc

    def get_latest_evidence_assessment(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> EvidenceConfidenceAssessment | None:
        try:
            with database_connection(self._database_path) as connection:
                row = connection.execute(
                    """
                    SELECT ea.*
                    FROM lead_evidence_assessments AS ea
                    JOIN leads AS l ON l.id = ea.lead_id
                    WHERE ea.lead_id = ? AND l.workspace_id = ?
                    ORDER BY ea.assessed_at DESC, ea.id DESC
                    LIMIT 1
                    """,
                    (lead_id, workspace_id),
                ).fetchone()
                if row is None:
                    lead = connection.execute(
                        "SELECT id FROM leads WHERE id = ? AND workspace_id = ?",
                        (lead_id, workspace_id),
                    ).fetchone()
                    if lead is None:
                        raise LeadNotFoundError(
                            f"Lead {lead_id} is not available in this workspace."
                        )
                    return None
                details = self._assessment_detail_rows(connection, int(row["id"]))
            return _assessment_from_rows(row, details)
        except (DatabaseError, LeadNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load evidence confidence.") from exc

    def create_evidence_assessment(
        self,
        workspace_id: int,
        lead_id: int,
        *,
        confidence_score: int,
        summary: str,
        input_fingerprint: str,
        details: Sequence[EvidenceAssessmentDetail],
    ) -> EvidenceConfidenceAssessment:
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    self._require_lead(connection, workspace_id, lead_id)
                    cursor = connection.execute(
                        """
                        INSERT INTO lead_evidence_assessments (
                            lead_id, confidence_score, method_version, assessed_at,
                            summary, input_fingerprint
                        )
                        VALUES (?, ?, '1', ?, ?, ?)
                        """,
                        (
                            lead_id,
                            confidence_score,
                            _timestamp(),
                            summary,
                            input_fingerprint,
                        ),
                    )
                    assessment_id = int(cursor.lastrowid)
                    for detail in details:
                        connection.execute(
                            """
                            INSERT INTO lead_evidence_assessment_details (
                                assessment_id, component, points_awarded,
                                points_possible, rationale, research_finding_id
                            )
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                assessment_id,
                                detail.component,
                                detail.points_awarded,
                                detail.points_possible,
                                detail.rationale,
                                detail.research_finding_id,
                            ),
                        )
            return self._get_assessment_by_id(workspace_id, assessment_id)
        except (DatabaseError, LeadNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to persist evidence confidence.") from exc

    @staticmethod
    def _require_workspace(
        connection: sqlite3.Connection,
        workspace_id: int,
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT id FROM workspaces WHERE id = ?",
            (workspace_id,),
        ).fetchone()
        if row is None:
            raise WorkspaceNotFoundError(f"Workspace {workspace_id} does not exist.")
        return row

    @staticmethod
    def _require_lead(
        connection: sqlite3.Connection,
        workspace_id: int,
        lead_id: int,
    ) -> sqlite3.Row:
        row = connection.execute(
            "SELECT id FROM leads WHERE id = ? AND workspace_id = ?",
            (lead_id, workspace_id),
        ).fetchone()
        if row is None:
            raise LeadNotFoundError(
                f"Lead {lead_id} is not available in this workspace."
            )
        return row

    @staticmethod
    def _insert_configuration(
        connection: sqlite3.Connection,
        workspace_id: int,
        configuration: ICPConfigurationInput,
        *,
        version: int,
    ) -> int:
        now = _timestamp()
        cursor = connection.execute(
            """
            INSERT INTO icp_rule_sets (
                workspace_id, name, version, is_active, qualification_threshold,
                created_at, updated_at
            )
            VALUES (?, ?, ?, 1, ?, ?, ?)
            """,
            (
                workspace_id,
                configuration.name,
                version,
                configuration.qualification_threshold,
                now,
                now,
            ),
        )
        rule_set_id = int(cursor.lastrowid)
        for rule in configuration.rules:
            connection.execute(
                """
                INSERT INTO icp_rules (
                    rule_set_id, criterion, label, operator, match_value,
                    weight, is_enabled, sort_order
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule_set_id,
                    rule.criterion,
                    rule.label,
                    rule.operator,
                    rule.match_value,
                    rule.weight,
                    int(rule.is_enabled),
                    rule.sort_order,
                ),
            )
        return rule_set_id

    def _get_score_by_id(
        self,
        workspace_id: int,
        score_id: int,
    ) -> LeadScoreSnapshot:
        with database_connection(self._database_path) as connection:
            row = connection.execute(
                """
                SELECT ls.*, rs.version AS rule_set_version,
                       rs.qualification_threshold
                FROM lead_scores AS ls
                JOIN leads AS l ON l.id = ls.lead_id
                JOIN icp_rule_sets AS rs ON rs.id = ls.rule_set_id
                WHERE ls.id = ? AND l.workspace_id = ?
                """,
                (score_id, workspace_id),
            ).fetchone()
            if row is None:
                raise DatabaseError("Created ICP score snapshot could not be retrieved.")
            details = self._score_detail_rows(connection, score_id)
        return _score_from_rows(row, details)

    def _get_assessment_by_id(
        self,
        workspace_id: int,
        assessment_id: int,
    ) -> EvidenceConfidenceAssessment:
        with database_connection(self._database_path) as connection:
            row = connection.execute(
                """
                SELECT ea.*
                FROM lead_evidence_assessments AS ea
                JOIN leads AS l ON l.id = ea.lead_id
                WHERE ea.id = ? AND l.workspace_id = ?
                """,
                (assessment_id, workspace_id),
            ).fetchone()
            if row is None:
                raise DatabaseError(
                    "Created evidence assessment could not be retrieved."
                )
            details = self._assessment_detail_rows(connection, assessment_id)
        return _assessment_from_rows(row, details)

    @staticmethod
    def _score_detail_rows(
        connection: sqlite3.Connection,
        score_id: int,
    ) -> list[sqlite3.Row]:
        return connection.execute(
            """
            SELECT
                d.*,
                f.source_url,
                f.supporting_excerpt,
                p.fetched_at AS retrieved_at
            FROM lead_score_details AS d
            LEFT JOIN research_findings AS f ON f.id = d.research_finding_id
            LEFT JOIN research_pages AS p ON p.id = f.research_page_id
            WHERE d.lead_score_id = ?
            ORDER BY d.id
            """,
            (score_id,),
        ).fetchall()

    @staticmethod
    def _assessment_detail_rows(
        connection: sqlite3.Connection,
        assessment_id: int,
    ) -> list[sqlite3.Row]:
        return connection.execute(
            """
            SELECT
                d.*,
                f.source_url,
                f.supporting_excerpt,
                p.fetched_at AS retrieved_at
            FROM lead_evidence_assessment_details AS d
            LEFT JOIN research_findings AS f ON f.id = d.research_finding_id
            LEFT JOIN research_pages AS p ON p.id = f.research_page_id
            WHERE d.assessment_id = ?
            ORDER BY d.id
            """,
            (assessment_id,),
        ).fetchall()


def _rule_set_from_row(row: sqlite3.Row) -> ICPRuleSet:
    return ICPRuleSet(
        id=int(row["id"]),
        workspace_id=int(row["workspace_id"]),
        name=str(row["name"]),
        version=int(row["version"]),
        is_active=bool(row["is_active"]),
        qualification_threshold=int(row["qualification_threshold"]),
        created_at=_parse_datetime(str(row["created_at"])),
        updated_at=_parse_datetime(str(row["updated_at"])),
    )


def _rule_from_row(row: sqlite3.Row) -> ICPRule:
    return ICPRule(
        id=int(row["id"]),
        rule_set_id=int(row["rule_set_id"]),
        criterion=row["criterion"],
        label=str(row["label"]),
        operator=row["operator"],
        match_value=str(row["match_value"]),
        weight=int(row["weight"]),
        is_enabled=bool(row["is_enabled"]),
        sort_order=int(row["sort_order"]),
    )


def _research_evidence_from_row(row: sqlite3.Row) -> ResearchEvidence:
    claim = str(row["claim"])
    category = claim.split(":", maxsplit=1)[0].strip().casefold().replace(" ", "_")
    return ResearchEvidence(
        id=int(row["id"]),
        research_run_id=int(row["research_run_id"]),
        claim=claim,
        category=category,
        supporting_excerpt=str(row["supporting_excerpt"]),
        source_url=str(row["source_url"]),
        retrieved_at=_parse_datetime(str(row["retrieved_at"])),
    )


def _score_from_rows(
    row: sqlite3.Row,
    detail_rows: Sequence[sqlite3.Row],
) -> LeadScoreSnapshot:
    details = tuple(
        LeadScoreDetail(
            id=int(detail["id"]),
            criterion=detail["criterion"],
            rule_label=str(detail["rule_label"]),
            evaluation_status=detail["evaluation_status"],
            weight=int(detail["weight"]),
            fit_points_awarded=(
                float(detail["fit_points_awarded"])
                if detail["fit_points_awarded"] is not None
                else None
            ),
            observed_value=str(detail["observed_value"]),
            rationale=str(detail["rationale"]),
            research_finding_id=detail["research_finding_id"],
            source_url=detail["source_url"],
            supporting_excerpt=detail["supporting_excerpt"],
            retrieved_at=(
                _parse_datetime(str(detail["retrieved_at"]))
                if detail["retrieved_at"]
                else None
            ),
        )
        for detail in detail_rows
    )
    evaluated_weight = int(row["evaluated_weight"])
    total_weight = sum(detail.weight for detail in details)
    fit_score = row["fit_score"]
    threshold = int(row["qualification_threshold"])
    qualification_status = (
        "not_scored"
        if fit_score is None
        else "qualified"
        if int(fit_score) >= threshold
        else "not_qualified"
    )
    return LeadScoreSnapshot(
        id=int(row["id"]),
        lead_id=int(row["lead_id"]),
        rule_set_id=int(row["rule_set_id"]),
        rule_set_version=int(row["rule_set_version"]),
        qualification_threshold=threshold,
        input_fingerprint=str(row["input_fingerprint"]),
        fit_score=int(fit_score) if fit_score is not None else None,
        evaluated_weight=evaluated_weight,
        total_weight=total_weight,
        coverage_percent=(
            round(evaluated_weight * 100 / total_weight, 1)
            if total_weight > 0
            else 0.0
        ),
        qualification_status=qualification_status,
        scored_at=_parse_datetime(str(row["scored_at"])),
        details=details,
    )


def _assessment_from_rows(
    row: sqlite3.Row,
    detail_rows: Sequence[sqlite3.Row],
) -> EvidenceConfidenceAssessment:
    return EvidenceConfidenceAssessment(
        id=int(row["id"]),
        lead_id=int(row["lead_id"]),
        confidence_score=int(row["confidence_score"]),
        method_version=str(row["method_version"]),
        assessed_at=_parse_datetime(str(row["assessed_at"])),
        summary=str(row["summary"]),
        input_fingerprint=str(row["input_fingerprint"]),
        details=tuple(
            EvidenceAssessmentDetail(
                id=int(detail["id"]),
                component=detail["component"],
                points_awarded=int(detail["points_awarded"]),
                points_possible=int(detail["points_possible"]),
                rationale=str(detail["rationale"]),
                research_finding_id=detail["research_finding_id"],
                source_url=detail["source_url"],
                supporting_excerpt=detail["supporting_excerpt"],
                retrieved_at=(
                    _parse_datetime(str(detail["retrieved_at"]))
                    if detail["retrieved_at"]
                    else None
                ),
            )
            for detail in detail_rows
        ),
    )


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
