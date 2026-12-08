"""Workspace-scoped website research and source-backed evidence persistence."""

from __future__ import annotations

import logging
from pathlib import Path

from signaldesk.db.repositories.research import ResearchRepository
from signaldesk.domain.errors import CompanyWebsiteMissingError
from signaldesk.domain.research import (
    CompanyResearchSummary,
    ResearchReport,
    ResearchRun,
)
from signaldesk.research.extractors import HTMLExtractionError, PageExtraction, extract_page
from signaldesk.research.fetcher import WebsiteFetcher
from signaldesk.services.leads import LeadService

logger = logging.getLogger("signaldesk.research")


class ResearchService:
    """Run bounded public-page research and retain only source-backed evidence."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        lead_service: LeadService | None = None,
        fetcher: WebsiteFetcher | None = None,
    ) -> None:
        self._repository = ResearchRepository(database_path)
        self._lead_service = lead_service or LeadService(database_path)
        self._fetcher = fetcher or WebsiteFetcher()

    def research_company(self, workspace_id: int, company_id: int) -> ResearchReport:
        """Research a company only after resolving it in the active workspace."""
        company = self._lead_service.get_company(workspace_id, company_id)
        if not company.website_url:
            raise CompanyWebsiteMissingError(
                "Add a website URL to the company before starting research."
            )

        run = self._repository.create_run(workspace_id, company_id)
        results = self._fetcher.fetch_website(company.website_url)
        pages_researched = 0
        failures: list[str] = []

        for index, result in enumerate(results, start=1):
            extraction: PageExtraction | None = None
            facts = ()
            if result.fetch_status == "fetched":
                try:
                    extraction = extract_page(result.html or "")
                    facts = extraction.facts
                    pages_researched += 1
                    result = result.model_copy(
                        update={"page_title": extraction.title}
                    )
                except HTMLExtractionError as exc:
                    result = result.model_copy(
                        update={
                            "fetch_status": "parse_error",
                            "html": None,
                            "error_message": str(exc),
                        }
                    )
            if result.fetch_status != "fetched":
                detail = result.error_message or result.fetch_status
                failures.append(f"Page {index}: {result.fetch_status} ({detail})")
            self._repository.record_page(
                workspace_id,
                run.id,
                result,
                facts,
            )

        if pages_researched == len(results) and results:
            status = "completed"
        elif pages_researched:
            status = "partial"
        else:
            status = "failed"
        error_summary = "; ".join(failures)[:1000] or None
        self._repository.complete_run(
            workspace_id,
            run.id,
            status=status,
            pages_attempted=len(results),
            pages_researched=pages_researched,
            error_summary=error_summary,
        )
        logger.info(
            "Website research completed for company_id=%s run_id=%s status=%s",
            company_id,
            run.id,
            status,
        )
        return self._repository.get_report(workspace_id, run.id)

    def list_company_summaries(
        self,
        workspace_id: int,
    ) -> tuple[CompanyResearchSummary, ...]:
        return self._repository.list_company_summaries(workspace_id)

    def list_runs(
        self,
        workspace_id: int,
        company_id: int,
    ) -> tuple[ResearchRun, ...]:
        return self._repository.list_runs(workspace_id, company_id)

    def get_report(self, workspace_id: int, run_id: int) -> ResearchReport:
        return self._repository.get_report(workspace_id, run_id)
