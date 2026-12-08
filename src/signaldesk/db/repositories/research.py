"""Workspace-scoped persistence for website research runs and evidence."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from signaldesk.db.connection import database_connection, transaction
from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import (
    CompanyNotFoundError,
    ResearchRunNotFoundError,
)
from signaldesk.domain.research import (
    CompanyResearchSummary,
    ResearchStatus,
    ResearchFinding,
    ResearchPage,
    ResearchReport,
    ResearchRun,
)
from signaldesk.research.extractors import ExtractedFact
from signaldesk.research.fetcher import FetchResult


class ResearchRepository:
    """Persist research outcomes while enforcing active-workspace access."""

    def __init__(self, database_path: Path | str) -> None:
        self._database_path = Path(database_path)

    def create_run(self, workspace_id: int, company_id: int) -> ResearchRun:
        now = _timestamp()
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    company = connection.execute(
                        """
                        SELECT id, name
                        FROM companies
                        WHERE id = ? AND workspace_id = ?
                        """,
                        (company_id, workspace_id),
                    ).fetchone()
                    if company is None:
                        raise CompanyNotFoundError(
                            "The company is not available in the active workspace."
                        )
                    cursor = connection.execute(
                        """
                        INSERT INTO research_runs (
                            company_id, status, started_at, completed_at,
                            pages_attempted, pages_researched, error_summary
                        )
                        VALUES (?, 'running', ?, NULL, 0, 0, NULL)
                        """,
                        (company_id, now),
                    )
                    run_id = int(cursor.lastrowid)
            return ResearchRun(
                id=run_id,
                company_id=company_id,
                company_name=str(company["name"]),
                status="running",
                started_at=_parse_datetime(now),
                completed_at=None,
                pages_attempted=0,
                pages_researched=0,
                error_summary=None,
            )
        except (DatabaseError, CompanyNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to create the website research run.") from exc

    def record_page(
        self,
        workspace_id: int,
        run_id: int,
        result: FetchResult,
        facts: Sequence[ExtractedFact] = (),
    ) -> int:
        if facts and result.fetch_status != "fetched":
            raise ValueError("Findings can only be recorded for fetched pages.")
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    run = connection.execute(
                        """
                        SELECT rr.company_id
                        FROM research_runs AS rr
                        JOIN companies AS c ON c.id = rr.company_id
                        WHERE rr.id = ? AND c.workspace_id = ?
                        """,
                        (run_id, workspace_id),
                    ).fetchone()
                    if run is None:
                        raise ResearchRunNotFoundError(
                            "The research run is not available in the active workspace."
                        )
                    company_id = int(run["company_id"])
                    cursor = connection.execute(
                        """
                        INSERT INTO research_pages (
                            research_run_id, url, final_url, http_status,
                            content_type, fetched_at, page_title, fetch_status,
                            content_hash
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            result.url,
                            result.final_url,
                            result.http_status,
                            result.content_type,
                            result.fetched_at.astimezone(timezone.utc).isoformat(
                                timespec="seconds"
                            ),
                            result.page_title,
                            result.fetch_status,
                            result.content_hash,
                        ),
                    )
                    page_id = int(cursor.lastrowid)
                    for fact in facts:
                        claim = f"{fact.category.replace('_', ' ').title()}: {fact.text}"
                        connection.execute(
                            """
                            INSERT INTO research_findings (
                                company_id, research_run_id, research_page_id,
                                finding_type, claim, supporting_excerpt, source_url,
                                generator, model, created_at
                            )
                            VALUES (?, ?, ?, 'extracted_fact', ?, ?, ?, 'parser', NULL, ?)
                            """,
                            (
                                company_id,
                                run_id,
                                page_id,
                                claim,
                                fact.text,
                                result.url,
                                _timestamp(),
                            ),
                        )
            return page_id
        except (DatabaseError, ResearchRunNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to persist the research page and findings.") from exc

    def complete_run(
        self,
        workspace_id: int,
        run_id: int,
        *,
        status: ResearchStatus,
        pages_attempted: int,
        pages_researched: int,
        error_summary: str | None,
    ) -> None:
        if status not in {"completed", "partial", "failed"}:
            raise ValueError("A completed research run must have a terminal status.")
        if pages_attempted < 0 or pages_researched < 0 or pages_researched > pages_attempted:
            raise ValueError("Research page counts are inconsistent.")
        try:
            with database_connection(self._database_path) as connection:
                with transaction(connection):
                    cursor = connection.execute(
                        """
                        UPDATE research_runs
                        SET status = ?, completed_at = ?, pages_attempted = ?,
                            pages_researched = ?, error_summary = ?
                        WHERE id = ? AND company_id IN (
                            SELECT id FROM companies WHERE workspace_id = ?
                        ) AND status = 'running'
                        """,
                        (
                            status,
                            _timestamp(),
                            pages_attempted,
                            pages_researched,
                            error_summary[:1000] if error_summary else None,
                            run_id,
                            workspace_id,
                        ),
                    )
                    if cursor.rowcount != 1:
                        raise ResearchRunNotFoundError(
                            "The active research run is unavailable or already finished."
                        )
        except (DatabaseError, ResearchRunNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to complete the website research run.") from exc

    def list_company_summaries(
        self,
        workspace_id: int,
    ) -> tuple[CompanyResearchSummary, ...]:
        try:
            with database_connection(self._database_path) as connection:
                rows = connection.execute(
                    """
                    WITH latest_run AS (
                        SELECT rr.*
                        FROM research_runs AS rr
                        JOIN companies AS owner ON owner.id = rr.company_id
                        WHERE owner.workspace_id = ?
                          AND rr.id = (
                              SELECT MAX(candidate.id)
                              FROM research_runs AS candidate
                              WHERE candidate.company_id = rr.company_id
                          )
                    )
                    SELECT
                        c.id AS company_id,
                        c.name AS company_name,
                        c.website_url,
                        r.id AS run_id,
                        r.status AS run_status,
                        r.started_at,
                        r.completed_at,
                        COUNT(DISTINCT p.id) AS pages_attempted,
                        COUNT(DISTINCT CASE
                            WHEN p.fetch_status = 'fetched' THEN p.id
                        END) AS pages_researched,
                        COUNT(DISTINCT CASE
                            WHEN p.fetch_status = 'blocked_by_robots' THEN p.id
                        END) AS blocked_pages,
                        COUNT(DISTINCT f.id) AS findings_count
                    FROM companies AS c
                    LEFT JOIN latest_run AS r ON r.company_id = c.id
                    LEFT JOIN research_pages AS p ON p.research_run_id = r.id
                    LEFT JOIN research_findings AS f ON f.research_run_id = r.id
                    WHERE c.workspace_id = ?
                    GROUP BY c.id, c.name, c.website_url, r.id, r.status,
                             r.started_at, r.completed_at
                    ORDER BY c.normalized_name, c.id
                    """,
                    (workspace_id, workspace_id),
                ).fetchall()
            summaries: list[CompanyResearchSummary] = []
            for row in rows:
                run_status = row["run_status"]
                if run_status is None:
                    status = "not_researched"
                elif run_status == "running":
                    status = "in_progress"
                elif run_status == "completed":
                    status = "completed"
                elif run_status == "partial":
                    status = "partially_completed"
                elif (
                    int(row["pages_attempted"]) > 0
                    and int(row["blocked_pages"]) == int(row["pages_attempted"])
                ):
                    status = "blocked_by_robots"
                else:
                    status = "failed"
                last_at = row["completed_at"] or row["started_at"]
                summaries.append(
                    CompanyResearchSummary(
                        company_id=int(row["company_id"]),
                        company_name=str(row["company_name"]),
                        website_url=row["website_url"],
                        status=status,
                        last_researched_at=(
                            _parse_datetime(str(last_at)) if last_at else None
                        ),
                        pages_attempted=int(row["pages_attempted"]),
                        pages_researched=int(row["pages_researched"]),
                        findings_count=int(row["findings_count"]),
                    )
                )
            return tuple(summaries)
        except DatabaseError:
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list website research summaries.") from exc

    def list_runs(
        self,
        workspace_id: int,
        company_id: int,
    ) -> tuple[ResearchRun, ...]:
        try:
            with database_connection(self._database_path) as connection:
                company = connection.execute(
                    "SELECT id FROM companies WHERE id = ? AND workspace_id = ?",
                    (company_id, workspace_id),
                ).fetchone()
                if company is None:
                    raise CompanyNotFoundError(
                        "The company is not available in the active workspace."
                    )
                rows = connection.execute(
                    """
                    SELECT rr.*, c.name AS company_name
                    FROM research_runs AS rr
                    JOIN companies AS c ON c.id = rr.company_id
                    WHERE rr.company_id = ? AND c.workspace_id = ?
                    ORDER BY rr.started_at DESC, rr.id DESC
                    """,
                    (company_id, workspace_id),
                ).fetchall()
            return tuple(_run_from_row(row) for row in rows)
        except (DatabaseError, CompanyNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to list website research runs.") from exc

    def get_report(self, workspace_id: int, run_id: int) -> ResearchReport:
        try:
            with database_connection(self._database_path) as connection:
                run_row = connection.execute(
                    """
                    SELECT rr.*, c.name AS company_name
                    FROM research_runs AS rr
                    JOIN companies AS c ON c.id = rr.company_id
                    WHERE rr.id = ? AND c.workspace_id = ?
                    """,
                    (run_id, workspace_id),
                ).fetchone()
                if run_row is None:
                    raise ResearchRunNotFoundError(
                        "The research run is not available in the active workspace."
                    )
                page_rows = connection.execute(
                    """
                    SELECT *
                    FROM research_pages
                    WHERE research_run_id = ?
                    ORDER BY id
                    """,
                    (run_id,),
                ).fetchall()
                finding_rows = connection.execute(
                    """
                    SELECT rf.*, rp.fetch_status, rp.fetched_at AS retrieved_at
                    FROM research_findings AS rf
                    LEFT JOIN research_pages AS rp
                      ON rp.id = rf.research_page_id
                     AND rp.research_run_id = rf.research_run_id
                    WHERE rf.research_run_id = ?
                    ORDER BY rf.id
                    """,
                    (run_id,),
                ).fetchall()
            return ResearchReport(
                run=_run_from_row(run_row),
                pages=tuple(_page_from_row(row) for row in page_rows),
                findings=tuple(_finding_from_row(row) for row in finding_rows),
            )
        except (DatabaseError, ResearchRunNotFoundError):
            raise
        except sqlite3.Error as exc:
            raise DatabaseError("Unable to load the website research report.") from exc


def _run_from_row(row: sqlite3.Row) -> ResearchRun:
    return ResearchRun(
        id=int(row["id"]),
        company_id=int(row["company_id"]),
        company_name=str(row["company_name"]),
        status=row["status"],
        started_at=_parse_datetime(str(row["started_at"])),
        completed_at=(
            _parse_datetime(str(row["completed_at"]))
            if row["completed_at"]
            else None
        ),
        pages_attempted=int(row["pages_attempted"]),
        pages_researched=int(row["pages_researched"]),
        error_summary=row["error_summary"],
    )


def _page_from_row(row: sqlite3.Row) -> ResearchPage:
    return ResearchPage(
        id=int(row["id"]),
        research_run_id=int(row["research_run_id"]),
        url=str(row["url"]),
        final_url=row["final_url"],
        http_status=row["http_status"],
        content_type=row["content_type"],
        fetched_at=_parse_datetime(str(row["fetched_at"])),
        page_title=row["page_title"],
        fetch_status=row["fetch_status"],
        content_hash=row["content_hash"],
    )


def _finding_from_row(row: sqlite3.Row) -> ResearchFinding:
    return ResearchFinding(
        id=int(row["id"]),
        company_id=int(row["company_id"]),
        research_run_id=int(row["research_run_id"]),
        research_page_id=row["research_page_id"],
        finding_type=row["finding_type"],
        claim=str(row["claim"]),
        supporting_excerpt=row["supporting_excerpt"],
        source_url=row["source_url"],
        generator=str(row["generator"]),
        model=row["model"],
        created_at=_parse_datetime(str(row["created_at"])),
        retrieved_at=(
            _parse_datetime(str(row["retrieved_at"]))
            if row["retrieved_at"]
            else None
        ),
        fetch_status=row["fetch_status"],
    )


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
