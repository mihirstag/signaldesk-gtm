"""Typed research persistence and report models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

ResearchStatus = Literal["running", "completed", "partial", "failed"]
FetchStatus = Literal[
    "fetched",
    "blocked_by_robots",
    "rejected_url",
    "too_large",
    "timeout",
    "http_error",
    "parse_error",
]
FindingType = Literal["extracted_fact", "ai_summary"]
CompanyResearchStatus = Literal[
    "not_researched",
    "in_progress",
    "completed",
    "partially_completed",
    "failed",
    "blocked_by_robots",
]


class _ResearchModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ResearchRun(_ResearchModel):
    id: int
    company_id: int
    company_name: str
    status: ResearchStatus
    started_at: datetime
    completed_at: datetime | None
    pages_attempted: int
    pages_researched: int
    error_summary: str | None


class ResearchPage(_ResearchModel):
    id: int
    research_run_id: int
    url: str
    final_url: str | None
    http_status: int | None
    content_type: str | None
    fetched_at: datetime
    page_title: str | None
    fetch_status: FetchStatus
    content_hash: str | None


class ResearchFinding(_ResearchModel):
    id: int
    company_id: int
    research_run_id: int
    research_page_id: int | None
    finding_type: FindingType
    claim: str
    supporting_excerpt: str | None
    source_url: str | None
    generator: str
    model: str | None
    created_at: datetime
    retrieved_at: datetime | None = None
    fetch_status: FetchStatus | None = None


class ResearchReport(_ResearchModel):
    run: ResearchRun
    pages: tuple[ResearchPage, ...]
    findings: tuple[ResearchFinding, ...]


class CompanyResearchSummary(_ResearchModel):
    company_id: int
    company_name: str
    website_url: str | None
    status: CompanyResearchStatus
    last_researched_at: datetime | None
    pages_attempted: int
    pages_researched: int
    findings_count: int
