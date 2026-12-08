"""Minimal workspace- and campaign-filtered analytics view."""

from __future__ import annotations

from datetime import date, timedelta

import streamlit as st
from pydantic import ValidationError

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.analytics import AnalyticsFilters, AnalyticsMetrics
from signaldesk.domain.errors import CampaignNotFoundError, WorkspaceNotFoundError
from signaldesk.services.analytics import AnalyticsService
from signaldesk.services.campaigns import CampaignService


def render_analytics_page(
    analytics_service: AnalyticsService,
    campaign_service: CampaignService,
    workspace_id: int,
) -> None:
    """Render actual persisted counts and rates; no sample data is generated."""
    try:
        campaigns = campaign_service.list_campaigns(workspace_id)
    except DatabaseError as exc:
        st.error(f"Campaigns could not be loaded for analytics: {exc}")
        return

    campaign_options = (None, *campaigns)
    selected_campaign = st.selectbox(
        "Campaign filter",
        options=campaign_options,
        format_func=lambda item: "All campaigns" if item is None else item.name,
        key=f"analytics_campaign_{workspace_id}",
    )
    date_mode = st.radio(
        "Date range",
        options=("All available history", "Custom range"),
        horizontal=True,
        key=f"analytics_date_mode_{workspace_id}",
    )
    start_date = None
    end_date = None
    if date_mode == "Custom range":
        date_columns = st.columns(2)
        start_date = date_columns[0].date_input(
            "From",
            value=date.today() - timedelta(days=30),
            key=f"analytics_start_date_{workspace_id}",
        )
        end_date = date_columns[1].date_input(
            "Through",
            value=date.today(),
            key=f"analytics_end_date_{workspace_id}",
        )

    st.caption(
        "Lead counts use lead creation dates, saved drafts use draft creation dates, "
        "and outreach counts use event occurrence dates. Campaign filtering includes "
        "leads assigned to that campaign and drafts associated with it."
    )
    try:
        filters = AnalyticsFilters(
            workspace_id=workspace_id,
            campaign_id=selected_campaign.id if selected_campaign else None,
            start_date=start_date,
            end_date=end_date,
        )
        metrics = analytics_service.get_metrics(filters)
    except ValidationError as exc:
        message = "; ".join(error["msg"] for error in exc.errors())
        st.warning(f"Choose a valid date range: {message}")
        return
    except (DatabaseError, CampaignNotFoundError, WorkspaceNotFoundError) as exc:
        st.error(f"Analytics could not be loaded: {exc}")
        return

    _render_metrics(metrics)
    if metrics.qualification_threshold is not None:
        st.caption(
            "Qualified leads use the latest saved ICP Fit Score at or above the "
            f"active workspace threshold of {metrics.qualification_threshold}."
        )
    else:
        st.caption("No active ICP qualification threshold is configured.")

    if metrics.contains_synthetic_records:
        st.warning(
            "This filtered dataset includes records explicitly marked as synthetic "
            "demonstration data."
        )
    elif _has_no_activity(metrics):
        st.info(
            "No leads, saved drafts, or outreach events match these filters. "
            "Metrics reflect stored records only."
        )

    with st.expander("Metric definitions"):
        st.markdown(
            "- **Qualified leads:** leads whose latest saved score for the active "
            "workspace ICP meets its displayed threshold; not-scored leads are excluded.\n"
            "- **Sent:** only `email_sent` events with manual origin. Draft creation, "
            "approval, export, and imported sent events are not counted as manually sent.\n"
            "- **Replies:** `reply_received`, `positive_reply`, and `negative_reply` "
            "events; positive replies are included in the reply count.\n"
            "- **Rates:** event counts divided by manually recorded sent events; "
            "rates are N/A when there are no such sent events."
        )


def _render_metrics(metrics: AnalyticsMetrics) -> None:
    metric_values = (
        ("Total leads", metrics.total_leads),
        ("Qualified leads", metrics.qualified_leads),
        ("Saved email drafts", metrics.saved_email_drafts),
        ("Manually recorded sent", metrics.manually_sent_events),
        ("Reply events", metrics.reply_events),
        ("Positive reply events", metrics.positive_reply_events),
        ("Meetings booked", metrics.meetings_booked),
        ("Bounce events", metrics.bounce_events),
    )
    for offset in (0, 4):
        columns = st.columns(4)
        for column, (label, value) in zip(
            columns,
            metric_values[offset : offset + 4],
        ):
            column.metric(label, value)

    st.subheader("Performance rates")
    rate_columns = st.columns(3)
    for column, label, rate in (
        (rate_columns[0], "Bounce rate", metrics.bounce_rate),
        (rate_columns[1], "Reply rate", metrics.reply_rate),
        (rate_columns[2], "Positive reply rate", metrics.positive_reply_rate),
    ):
        column.metric(label, "N/A" if rate is None else f"{rate:.1f}%")


def _has_no_activity(metrics: AnalyticsMetrics) -> bool:
    return not any(
        (
            metrics.total_leads,
            metrics.saved_email_drafts,
            metrics.manually_sent_events,
            metrics.reply_events,
            metrics.positive_reply_events,
            metrics.meetings_booked,
            metrics.bounce_events,
        )
    )
