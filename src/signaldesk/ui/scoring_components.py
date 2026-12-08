"""Shared presentation for independent ICP fit and evidence confidence results."""

from __future__ import annotations

from datetime import datetime, timezone

import streamlit as st

from signaldesk.domain.scoring import ScoringReport


def scoring_table_row(
    company_name: str,
    contact_name: str | None,
    report: ScoringReport,
) -> dict[str, str | int | float]:
    """Return a display-only row for workspace-scoped lead scoring tables."""
    fit = report.fit
    return {
        "Company": company_name,
        "Contact": contact_name or "Company only",
        "ICP Fit": fit.fit_score if fit.fit_score is not None else "Not scored",
        "Qualification": _qualification_label(fit.qualification_status),
        "Evaluated weight": f"{fit.evaluated_weight}/{fit.total_weight}",
        "Coverage": fit.coverage_percent,
        "Evidence confidence": report.evidence.confidence_score,
    }


def render_scoring_breakdown(report: ScoringReport, *, key: str) -> None:
    """Display fit and evidence as separate, independently explained measures."""
    fit = report.fit
    evidence = report.evidence
    columns = st.columns(4)
    columns[0].metric(
        "ICP Fit Score",
        str(fit.fit_score) if fit.fit_score is not None else "Not scored",
    )
    columns[1].metric(
        "Qualification",
        _qualification_label(fit.qualification_status),
    )
    columns[2].metric("Evaluated weight", f"{fit.evaluated_weight}/{fit.total_weight}")
    columns[3].metric("Evidence Confidence", evidence.confidence_score)
    st.caption(
        f"Rule set v{fit.rule_set_version}; qualification threshold "
        f"{fit.qualification_threshold}. Fit coverage is not evidence confidence."
    )

    if fit.fit_score is None:
        st.info("Not scored — insufficient prospect data to evaluate a weighted rule.")
    if fit.details:
        st.markdown("**ICP criterion breakdown**")
        for index, detail in enumerate(fit.details):
            with st.expander(
                f"{detail.rule_label}: {detail.evaluation_status.replace('_', ' ').title()}"
            ):
                points = (
                    "excluded from scoring (unknown)"
                    if detail.fit_points_awarded is None
                    else f"{detail.fit_points_awarded:.1f}"
                )
                st.write(f"Weight: {detail.weight}; fit points awarded: {points}")
                st.write(f"Observed value: {detail.observed_value}")
                st.write(detail.rationale)
                _render_evidence_link(
                    detail.source_url,
                    detail.supporting_excerpt,
                    detail.retrieved_at,
                    prefix=f"{key}_fit_source_{index}",
                    stale_after_days=180,
                )

    st.markdown("**Evidence Confidence breakdown**")
    st.caption(evidence.summary)
    for index, detail in enumerate(evidence.details):
        with st.expander(
            f"{detail.component.replace('_', ' ').title()}: "
            f"{detail.points_awarded}/{detail.points_possible}"
        ):
            st.write(detail.rationale)
            _render_evidence_link(
                detail.source_url,
                detail.supporting_excerpt,
                detail.retrieved_at,
                prefix=f"{key}_evidence_source_{index}",
                stale_after_days=90,
            )


def _render_evidence_link(
    source_url: str | None,
    excerpt: str | None,
    retrieved_at: datetime | None,
    *,
    prefix: str,
    stale_after_days: int,
) -> None:
    if source_url:
        st.link_button("Open source", source_url, key=f"{prefix}_link")
    if excerpt:
        st.markdown("**Supporting excerpt**")
        st.text(excerpt)
    if retrieved_at:
        timestamp = retrieved_at.astimezone(timezone.utc)
        age_days = max(
            0,
            (datetime.now(timezone.utc) - timestamp).days,
        )
        st.caption(
            f"Retrieved {timestamp.strftime('%Y-%m-%d %H:%M UTC')}"
            + (
                f" · beyond the {stale_after_days}-day freshness window"
                if age_days > stale_after_days
                else ""
            )
        )


def _qualification_label(status: str) -> str:
    return {
        "qualified": "Qualified",
        "not_qualified": "Not Qualified",
        "not_scored": "Not Scored",
    }.get(status, status)
