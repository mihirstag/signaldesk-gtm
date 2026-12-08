"""Research controls and source-evidence display for the active workspace."""

from __future__ import annotations

import logging
from inspect import signature

import streamlit as st

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import (
    CompanyNotFoundError,
    CompanyWebsiteMissingError,
    ResearchRunNotFoundError,
)
from signaldesk.domain.research import ResearchReport, ResearchRun
from signaldesk.services.leads import LeadService
from signaldesk.services.research import ResearchService

logger = logging.getLogger("signaldesk.ui")

_DNS_LIMITATION = (
    "Safety note: URLs and all observed DNS addresses are validated before each "
    "request, redirects are disabled, and environment proxies are not used. "
    "Requests does not pin the validated address to its socket connection, so a "
    "DNS change between validation and connection remains possible; this is not "
    "complete SSRF protection."
)


def render_research_page(
    research_service: ResearchService,
    lead_service: LeadService,
    workspace_id: int,
) -> None:
    """Render company research actions, run history, and provenance."""
    st.warning(_DNS_LIMITATION)
    try:
        companies = lead_service.list_companies(workspace_id, sort_by="name")
        summaries = research_service.list_company_summaries(workspace_id)
    except DatabaseError as exc:
        logger.exception("Unable to load research data.")
        st.error(f"Research data could not be loaded: {exc}")
        return

    if not companies:
        st.info("Add a company in Leads before starting website research.")
        return

    summary_by_id = {summary.company_id: summary for summary in summaries}
    st.subheader("Company research status")
    _render_dataframe(
        [
            {
                "Company": summary.company_name,
                "Website": summary.website_url or "Not provided",
                "Status": _status_label(summary.status),
                "Last researched (UTC)": (
                    summary.last_researched_at.strftime("%Y-%m-%d %H:%M UTC")
                    if summary.last_researched_at
                    else "—"
                ),
                "Pages attempted": summary.pages_attempted,
                "Pages processed": summary.pages_researched,
                "Extracted findings": summary.findings_count,
            }
            for summary in summaries
        ]
    )

    company_names = {company.id: company.name for company in companies}
    selected_company_id = st.selectbox(
        "Company to research",
        options=list(company_names),
        format_func=company_names.__getitem__,
        key=f"research_company_{workspace_id}",
    )
    selected_company = next(
        company for company in companies if company.id == selected_company_id
    )
    summary = summary_by_id[selected_company_id]
    st.text(f"Website: {selected_company.website_url or 'Not provided'}")
    st.caption(f"Research status: {_status_label(summary.status)}")

    if st.button(
        "Research Website",
        disabled=not selected_company.website_url,
        key=f"research_run_{workspace_id}_{selected_company_id}",
    ):
        try:
            with st.spinner("Checking robots.txt and researching approved pages..."):
                report = research_service.research_company(
                    workspace_id,
                    selected_company_id,
                )
        except (
            CompanyNotFoundError,
            CompanyWebsiteMissingError,
            DatabaseError,
        ) as exc:
            logger.exception(
                "Website research could not be completed for company_id=%s.",
                selected_company_id,
            )
            st.error(f"Website research could not be completed: {exc}")
        else:
            st.session_state["research_last_run_id"] = report.run.id
            st.session_state["research_last_run_company_id"] = selected_company_id
            st.success(
                f"Research finished with status: {_status_label_from_run(report.run.status)}."
            )

    try:
        runs = research_service.list_runs(workspace_id, selected_company_id)
    except (CompanyNotFoundError, DatabaseError) as exc:
        logger.exception("Unable to list research runs.")
        st.error(f"Research history could not be loaded: {exc}")
        return
    if not runs:
        st.info("This company has not been researched yet.")
        return

    session_run_id = st.session_state.get("research_last_run_id")
    if st.session_state.get("research_last_run_company_id") != selected_company_id:
        session_run_id = None
    run_ids = [run.id for run in runs]
    default_run_id = session_run_id if session_run_id in run_ids else run_ids[0]
    selected_run_id = st.selectbox(
        "Research run",
        options=run_ids,
        index=run_ids.index(default_run_id),
        format_func=lambda run_id: _run_label(
            next(run for run in runs if run.id == run_id)
        ),
        key=f"research_history_{workspace_id}_{selected_company_id}",
    )
    try:
        report = research_service.get_report(workspace_id, selected_run_id)
    except (ResearchRunNotFoundError, DatabaseError) as exc:
        logger.exception("Unable to load research report.")
        st.error(f"Research report could not be loaded: {exc}")
        return
    _render_report(report)


def _render_report(report: ResearchReport) -> None:
    st.subheader(f"Research run #{report.run.id}")
    st.caption(f"Status: {_status_label_from_run(report.run.status)}")
    metrics = st.columns(3)
    metrics[0].metric("Pages attempted", report.run.pages_attempted)
    metrics[1].metric("Pages processed", report.run.pages_researched)
    metrics[2].metric("Extracted findings", len(report.findings))
    if report.run.error_summary:
        st.warning(f"Run details: {report.run.error_summary}")

    if report.pages:
        st.markdown("**Page outcomes**")
        _render_dataframe(
            [
                {
                    "URL": page.url,
                    "Title": page.page_title or "—",
                    "HTTP": page.http_status or "—",
                    "Fetch status": page.fetch_status,
                    "Retrieved (UTC)": page.fetched_at.strftime(
                        "%Y-%m-%d %H:%M UTC"
                    ),
                }
                for page in report.pages
            ]
        )

    st.markdown("**Source-backed findings**")
    if not report.findings:
        st.info("No extractable evidence was found in the processed pages.")
        return

    for finding in report.findings:
        with st.expander(f"Finding {finding.id}"):
            st.text(finding.claim)
            st.write(f"Finding type: {finding.finding_type}")
            st.write(f"Fetch status: {finding.fetch_status or 'unknown'}")
            retrieved_at = finding.retrieved_at or finding.created_at
            st.write(f"Retrieved: {retrieved_at.strftime('%Y-%m-%d %H:%M UTC')}")
            if finding.source_url:
                st.link_button(
                    "Open source page",
                    finding.source_url,
                    key=f"research_source_{finding.id}",
                )
            if finding.supporting_excerpt:
                st.markdown("**Supporting excerpt**")
                st.text(finding.supporting_excerpt)


def _status_label(status: str) -> str:
    return {
        "not_researched": "Not researched",
        "in_progress": "Research in progress",
        "completed": "Completed",
        "partially_completed": "Partially completed",
        "failed": "Failed",
        "blocked_by_robots": "Blocked by robots.txt",
    }.get(status, status)


def _status_label_from_run(status: str) -> str:
    return {
        "running": "Research in progress",
        "completed": "Completed",
        "partial": "Partially completed",
        "failed": "Failed",
    }.get(status, status)


def _run_label(run: ResearchRun) -> str:
    return (
        f"#{run.id} · {_status_label_from_run(run.status)} · "
        f"{run.started_at.strftime('%Y-%m-%d %H:%M UTC')}"
    )


def _render_dataframe(data: list[dict[str, str | int]]) -> None:
    parameters = signature(st.dataframe).parameters
    if "width" in parameters:
        st.dataframe(data, hide_index=True, width="stretch")
    else:
        st.dataframe(data, hide_index=True, use_container_width=True)
