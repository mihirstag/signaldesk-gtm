import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from signaldesk.db.connection import connect_database
from signaldesk.db.migration_runner import get_schema_version, initialize_database
from signaldesk.domain.errors import (
    CompanyNotFoundError,
    CompanyWebsiteMissingError,
    ResearchRunNotFoundError,
)
from signaldesk.domain.leads import CompanyInput
from signaldesk.research.extractors import HTMLExtractionError
from signaldesk.research.fetcher import FetchResult
from signaldesk.services.leads import LeadService
from signaldesk.services.research import ResearchService
from signaldesk.services.workspaces import WorkspaceService


@pytest.fixture
def research_database(database_path: Path) -> tuple[Path, dict[str, int], LeadService]:
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_ids = {
        workspace.slug: workspace.id for workspace in workspaces.list_workspaces()
    }
    return database_path, workspace_ids, LeadService(database_path)


def _create_company(
    leads: LeadService,
    workspace_id: int,
    *,
    name: str = "Evidence Company",
    website_url: str | None = "https://8.8.8.8/",
):
    return leads.create_company(
        workspace_id,
        CompanyInput(name=name, website_url=website_url),
    )


def _fetch_result(
    url: str,
    *,
    status: str = "fetched",
    html: str | None = None,
    error: str | None = None,
) -> FetchResult:
    return FetchResult(
        url=url,
        final_url=url if status != "rejected_url" else None,
        fetch_status=status,
        http_status=200 if status == "fetched" else None,
        content_type="text/html" if status == "fetched" else None,
        fetched_at=datetime.now(timezone.utc),
        content_hash=(
            hashlib.sha256(html.encode("utf-8")).hexdigest()
            if status == "fetched" and html is not None
            else None
        ),
        error_message=error,
        html=html,
    )


def test_research_migration_is_versioned_and_idempotent(
    research_database,
) -> None:
    database_path, _, _ = research_database

    assert get_schema_version(database_path) == 8
    initialize_database(database_path)
    assert get_schema_version(database_path) == 8


def test_persists_run_pages_and_source_backed_findings(research_database) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])
    url = company.website_url or ""
    fetcher = Mock()
    fetcher.fetch_website.return_value = (
        _fetch_result(
            url,
            html=(
                "<html><title>Evidence Company</title><main>"
                "<h1>Industrial software</h1>"
                "<p>Evidence Company provides industrial software to "
                "manufacturers in Pune, India.</p>"
                "</main></html>"
            ),
        ),
    )
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)

    report = service.research_company(workspace_ids["silicon-bricks"], company.id)

    assert report.run.status == "completed"
    assert report.run.pages_attempted == report.run.pages_researched == 1
    assert report.pages[0].page_title == "Evidence Company"
    assert report.pages[0].fetch_status == "fetched"
    assert report.pages[0].content_hash is not None
    assert report.findings
    assert all(finding.finding_type == "extracted_fact" for finding in report.findings)
    assert all(finding.generator == "parser" for finding in report.findings)
    assert all(finding.source_url == url for finding in report.findings)
    assert all(finding.supporting_excerpt for finding in report.findings)
    assert all(finding.retrieved_at == report.pages[0].fetched_at for finding in report.findings)
    assert all(finding.fetch_status == "fetched" for finding in report.findings)
    assert service.list_company_summaries(workspace_ids["silicon-bricks"])[0].findings_count == len(
        report.findings
    )


@pytest.mark.parametrize(
    ("fetch_result", "expected_status"),
    [
        (
            _fetch_result(
                "https://8.8.8.8/",
                status="http_error",
                error="The page returned HTTP 503.",
            ),
            "failed",
        ),
        (
            _fetch_result("https://8.8.8.8/", html=""),
            "completed",
        ),
    ],
)
def test_failed_or_empty_pages_never_create_findings(
    research_database,
    fetch_result,
    expected_status,
) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])
    fetch_result = fetch_result.model_copy(update={"url": company.website_url})
    fetcher = Mock()
    fetcher.fetch_website.return_value = (fetch_result,)
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)

    report = service.research_company(workspace_ids["silicon-bricks"], company.id)

    assert report.run.status == expected_status
    assert report.findings == ()
    if expected_status == "failed":
        assert report.run.error_summary


def test_parse_error_is_persisted_without_creating_findings(
    research_database,
    monkeypatch,
) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])
    fetcher = Mock()
    fetcher.fetch_website.return_value = (
        _fetch_result(company.website_url or "", html="<html>content</html>"),
    )
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)
    monkeypatch.setattr(
        "signaldesk.services.research.extract_page",
        Mock(side_effect=HTMLExtractionError("invalid test document")),
    )

    report = service.research_company(workspace_ids["silicon-bricks"], company.id)

    assert report.run.status == "failed"
    assert report.pages[0].fetch_status == "parse_error"
    assert report.run.error_summary
    assert report.findings == ()


def test_partial_and_robots_blocked_results_are_inspectable(research_database) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])
    url = company.website_url or ""
    fetcher = Mock()
    fetcher.fetch_website.return_value = (
        _fetch_result(url, html="<p>Company details are available on this public page.</p>"),
        _fetch_result(
            "https://8.8.8.8/about",
            status="blocked_by_robots",
            error="The page is disallowed by robots.txt.",
        ),
    )
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)

    report = service.research_company(workspace_ids["silicon-bricks"], company.id)
    blocked_fetcher = Mock()
    blocked_fetcher.fetch_website.return_value = (
        _fetch_result(
            url,
            status="blocked_by_robots",
            error="The homepage is disallowed by robots.txt.",
        ),
    )
    blocked_service = ResearchService(
        database_path,
        lead_service=leads,
        fetcher=blocked_fetcher,
    )
    blocked_report = blocked_service.research_company(
        workspace_ids["silicon-bricks"],
        company.id,
    )

    assert report.run.status == "partial"
    assert "blocked_by_robots" in (report.run.error_summary or "")
    assert report.pages[1].fetch_status == "blocked_by_robots"
    summary = blocked_service.list_company_summaries(workspace_ids["silicon-bricks"])
    assert summary[0].status == "blocked_by_robots"
    assert blocked_report.run.status == "failed"
    assert blocked_report.findings == ()


def test_company_and_run_access_are_workspace_scoped(research_database) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])
    fetcher = Mock()
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)

    with pytest.raises(CompanyNotFoundError):
        service.research_company(workspace_ids["general-machines"], company.id)
    fetcher.fetch_website.assert_not_called()
    assert service.list_runs(workspace_ids["silicon-bricks"], company.id) == ()


def test_report_cannot_be_read_from_another_workspace(research_database) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])
    fetcher = Mock()
    fetcher.fetch_website.return_value = (
        _fetch_result(company.website_url or "", html="<p>Verified website text.</p>"),
    )
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)
    report = service.research_company(workspace_ids["silicon-bricks"], company.id)

    with pytest.raises(ResearchRunNotFoundError):
        service.get_report(workspace_ids["general-machines"], report.run.id)


def test_company_without_website_does_not_start_a_research_run(research_database) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(
        leads,
        workspace_ids["silicon-bricks"],
        name="No Website Company",
        website_url=None,
    )
    fetcher = Mock()
    service = ResearchService(database_path, lead_service=leads, fetcher=fetcher)

    with pytest.raises(CompanyWebsiteMissingError):
        service.research_company(workspace_ids["silicon-bricks"], company.id)
    fetcher.fetch_website.assert_not_called()
    assert service.list_runs(workspace_ids["silicon-bricks"], company.id) == ()


def test_research_constraints_and_foreign_keys_are_enabled(research_database) -> None:
    database_path, workspace_ids, leads = research_database
    company = _create_company(leads, workspace_ids["silicon-bricks"])

    connection = connect_database(database_path)
    try:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO research_runs (
                    company_id, status, started_at, pages_attempted, pages_researched
                )
                VALUES (?, 'running', ?, 1, 2)
                """,
                (company.id, datetime.now(timezone.utc).isoformat()),
            )
    finally:
        connection.close()
