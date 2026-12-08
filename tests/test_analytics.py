from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from signaldesk.db.connection import database_connection
from signaldesk.db.migration_runner import initialize_database
from signaldesk.db.repositories.campaigns import CampaignRepository
from signaldesk.domain.analytics import AnalyticsFilters
from signaldesk.domain.campaigns import CampaignInput
from signaldesk.domain.errors import CampaignNotFoundError
from signaldesk.domain.leads import CompanyInput, ContactInput, LeadInput
from signaldesk.domain.outreach import OutreachEventInput
from signaldesk.services.analytics import AnalyticsService
from signaldesk.services.campaigns import CampaignService
from signaldesk.services.email import EmailService
from signaldesk.services.leads import LeadService
from signaldesk.services.scoring import ScoringService
from signaldesk.services.workspaces import WorkspaceService


@pytest.fixture
def analytics_context(database_path: Path):
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_list = workspaces.list_workspaces()
    scoring = ScoringService(database_path)
    scoring.ensure_initial_configurations(workspace_list)
    silicon_id = workspaces.get_workspace("silicon-bricks").id
    general_id = workspaces.get_workspace("general-machines").id
    campaigns = CampaignService(database_path, scoring_service=scoring)
    campaign = campaigns.create_campaign(
        silicon_id,
        CampaignInput(name="Analytics campaign"),
    )
    second_campaign = campaigns.create_campaign(
        silicon_id,
        CampaignInput(name="Other campaign"),
    )
    context = {
        "database_path": database_path,
        "workspaces": workspaces,
        "leads": LeadService(database_path),
        "scoring": scoring,
        "campaigns": campaigns,
        "emails": EmailService(database_path),
        "analytics": AnalyticsService(database_path),
        "silicon_id": silicon_id,
        "general_id": general_id,
        "campaign": campaign,
        "second_campaign": second_campaign,
        "repository": CampaignRepository(database_path),
    }
    qualified = _create_campaign_lead(
        context,
        silicon_id,
        campaign.id,
        "Property developer",
        qualified=True,
        is_synthetic=True,
    )
    not_qualified = _create_campaign_lead(
        context,
        silicon_id,
        campaign.id,
        "Demo-named but real company",
        qualified=False,
    )
    second_campaign_prospect = campaigns.assign_prospect(
        silicon_id,
        second_campaign.id,
        qualified["lead"].id,
    )
    qualified["second_campaign_prospect"] = second_campaign_prospect
    _create_approved_draft(context, qualified, campaign.id, step_number=1)
    _create_approved_draft(context, not_qualified, campaign.id, step_number=1)
    _create_approved_draft(context, qualified, campaign.id, step_number=2)

    _record_event(
        context,
        qualified,
        campaign.id,
        "email_sent",
        "2026-03-01T00:00:00+00:00",
        email_draft_id=qualified["drafts"][0].id,
    )
    _record_event(
        context,
        not_qualified,
        campaign.id,
        "email_sent",
        "2026-03-02T23:59:59+00:00",
        email_draft_id=not_qualified["drafts"][0].id,
    )
    imported_sent_draft = qualified["drafts"][1]
    context["repository"].record_event(
        silicon_id,
        campaign.id,
        qualified["prospect"].id,
        OutreachEventInput(
            event_type="email_sent",
            email_draft_id=imported_sent_draft.id,
            occurred_at=_timestamp("2026-03-03T00:00:00+00:00"),
        ),
        origin="import",
    )
    _record_event(
        context,
        qualified,
        campaign.id,
        "reply_received",
        "2026-03-01T00:00:00+00:00",
    )
    _record_event(
        context,
        not_qualified,
        campaign.id,
        "positive_reply",
        "2026-03-02T23:59:59+00:00",
    )
    _record_event(
        context,
        qualified,
        campaign.id,
        "negative_reply",
        "2026-03-02T12:00:00+00:00",
    )
    _record_event(
        context,
        qualified,
        campaign.id,
        "meeting_booked",
        "2026-03-01T00:00:00+00:00",
    )
    _record_event(
        context,
        not_qualified,
        campaign.id,
        "meeting_booked",
        "2026-03-02T23:59:59+00:00",
    )
    _record_event(
        context,
        not_qualified,
        campaign.id,
        "bounce",
        "2026-03-02T23:59:59+00:00",
    )
    context["qualified"] = qualified
    context["not_qualified"] = not_qualified
    return context


def test_analytics_counts_and_rates_use_persisted_event_semantics(
    analytics_context,
) -> None:
    context = analytics_context
    metrics = context["analytics"].get_metrics(
        AnalyticsFilters(workspace_id=context["silicon_id"])
    )

    assert metrics.total_leads == 2
    assert metrics.qualified_leads == 1
    assert metrics.qualification_threshold == 70
    assert metrics.saved_email_drafts == 3
    assert metrics.manually_sent_events == 2
    assert metrics.reply_events == 3
    assert metrics.positive_reply_events == 1
    assert metrics.meetings_booked == 2
    assert metrics.bounce_events == 1
    assert metrics.bounce_rate == 50
    assert metrics.reply_rate == 150
    assert metrics.positive_reply_rate == 50
    assert metrics.contains_synthetic_records is True


def test_analytics_workspace_and_campaign_filters_do_not_leak_records(
    analytics_context,
) -> None:
    context = analytics_context
    general_company = context["leads"].create_company(
        context["general_id"],
        CompanyInput(name="General Machines lead"),
    )
    context["leads"].create_lead(
        context["general_id"],
        LeadInput(company_id=general_company.id),
    )

    general_metrics = context["analytics"].get_metrics(
        AnalyticsFilters(workspace_id=context["general_id"])
    )
    campaign_metrics = context["analytics"].get_metrics(
        AnalyticsFilters(
            workspace_id=context["silicon_id"],
            campaign_id=context["second_campaign"].id,
        )
    )

    assert general_metrics.total_leads == 1
    assert general_metrics.saved_email_drafts == 0
    assert general_metrics.manually_sent_events == 0
    assert general_metrics.contains_synthetic_records is False
    assert campaign_metrics.total_leads == 1
    assert campaign_metrics.qualified_leads == 1
    assert campaign_metrics.saved_email_drafts == 0
    assert campaign_metrics.manually_sent_events == 0
    assert campaign_metrics.contains_synthetic_records is True

    with pytest.raises(CampaignNotFoundError):
        context["analytics"].get_metrics(
            AnalyticsFilters(
                workspace_id=context["general_id"],
                campaign_id=context["campaign"].id,
            )
        )


def test_custom_date_range_includes_both_boundary_dates(
    analytics_context,
) -> None:
    context = analytics_context
    before_range = _create_campaign_lead(
        context,
        context["silicon_id"],
        context["campaign"].id,
        "Lead created before the selected range",
        qualified=False,
    )
    _record_event(
        context,
        before_range,
        context["campaign"].id,
        "reply_received",
        "2026-02-28T23:59:59+00:00",
    )
    _record_event(
        context,
        before_range,
        context["campaign"].id,
        "meeting_booked",
        "2026-03-03T00:00:00+00:00",
    )
    with database_connection(context["database_path"]) as connection:
        connection.execute(
            "UPDATE leads SET created_at = ? WHERE id = ?",
            ("2026-03-01T00:00:00+00:00", context["qualified"]["lead"].id),
        )
        connection.execute(
            "UPDATE leads SET created_at = ? WHERE id = ?",
            ("2026-03-02T23:59:59+00:00", context["not_qualified"]["lead"].id),
        )
        connection.execute(
            "UPDATE leads SET created_at = ? WHERE id = ?",
            ("2026-02-28T23:59:59+00:00", before_range["lead"].id),
        )
        draft_dates = (
            "2026-03-01T00:00:00+00:00",
            "2026-03-02T23:59:59+00:00",
            "2026-03-03T00:00:00+00:00",
        )
        for draft, created_at in zip(
            context["qualified"]["drafts"] + context["not_qualified"]["drafts"],
            draft_dates,
        ):
            connection.execute(
                "UPDATE email_drafts SET created_at = ? WHERE id = ?",
                (created_at, draft.id),
            )

    metrics = context["analytics"].get_metrics(
        AnalyticsFilters(
            workspace_id=context["silicon_id"],
            campaign_id=context["campaign"].id,
            start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 2),
        )
    )

    assert metrics.total_leads == 2
    assert metrics.qualified_leads == 1
    assert metrics.saved_email_drafts == 2
    assert metrics.manually_sent_events == 2
    assert metrics.reply_events == 3
    assert metrics.positive_reply_events == 1
    assert metrics.meetings_booked == 2
    assert metrics.bounce_events == 1
    assert metrics.bounce_rate == 50
    assert metrics.reply_rate == 150
    assert metrics.positive_reply_rate == 50


def test_empty_analytics_has_zero_counts_and_undefined_rates(database_path: Path) -> None:
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id

    metrics = AnalyticsService(database_path).get_metrics(
        AnalyticsFilters(workspace_id=workspace_id)
    )

    assert metrics.total_leads == 0
    assert metrics.qualified_leads == 0
    assert metrics.saved_email_drafts == 0
    assert metrics.manually_sent_events == 0
    assert metrics.reply_events == 0
    assert metrics.positive_reply_events == 0
    assert metrics.meetings_booked == 0
    assert metrics.bounce_events == 0
    assert metrics.qualification_threshold is None
    assert metrics.bounce_rate is None
    assert metrics.reply_rate is None
    assert metrics.positive_reply_rate is None
    assert metrics.contains_synthetic_records is False


def test_synthetic_disclosure_uses_only_explicit_database_markers(
    database_path: Path,
) -> None:
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id
    leads = LeadService(database_path)
    company = leads.create_company(
        workspace_id,
        CompanyInput(name="Synthetic Demo Company"),
    )
    leads.create_lead(workspace_id, LeadInput(company_id=company.id))

    metrics = AnalyticsService(database_path).get_metrics(
        AnalyticsFilters(workspace_id=workspace_id)
    )

    assert metrics.total_leads == 1
    assert metrics.contains_synthetic_records is False

    explicitly_synthetic_company = leads.create_company(
        workspace_id,
        CompanyInput(name="Marked demonstration record"),
    )
    leads.create_lead(
        workspace_id,
        LeadInput(company_id=explicitly_synthetic_company.id, source="synthetic_demo"),
    )
    marked_metrics = AnalyticsService(database_path).get_metrics(
        AnalyticsFilters(workspace_id=workspace_id)
    )
    assert marked_metrics.total_leads == 2
    assert marked_metrics.contains_synthetic_records is True


def test_filter_and_date_range_validation() -> None:
    with pytest.raises(ValueError, match="Both analytics dates"):
        AnalyticsFilters(
            workspace_id=1,
            start_date=date(2026, 3, 1),
        )
    with pytest.raises(ValueError, match="must not be before"):
        AnalyticsFilters(
            workspace_id=1,
            start_date=date(2026, 3, 2),
            end_date=date(2026, 3, 1),
        )


def _create_campaign_lead(
    context,
    workspace_id: int,
    campaign_id: int,
    company_name: str,
    *,
    qualified: bool,
    is_synthetic: bool = False,
) -> dict:
    company = context["leads"].create_company(
        workspace_id,
        CompanyInput(
            name=company_name,
            industry="Property developer" if qualified else "Unrelated sector",
            country="India" if qualified else "Canada",
        ),
        is_synthetic=is_synthetic,
    )
    contact = context["leads"].create_contact(
        workspace_id,
        company.id,
        ContactInput(
            first_name="Casey",
            last_name="Example",
            email=f"{company.id}@example.test",
        ),
    )
    lead = context["leads"].create_lead(
        workspace_id,
        LeadInput(company_id=company.id, contact_id=contact.id),
    )
    report = context["scoring"].get_scoring_report(workspace_id, lead.id)
    assert (report.fit.qualification_status == "qualified") is qualified
    prospect = context["campaigns"].assign_prospect(
        workspace_id,
        campaign_id,
        lead.id,
        override_reason=None if qualified else "Included for controlled analytics test.",
    )
    return {"lead": lead, "prospect": prospect, "drafts": []}


def _create_approved_draft(
    context,
    lead_context: dict,
    campaign_id: int,
    *,
    step_number: int,
) -> None:
    workspace_id = context["silicon_id"]
    generated = context["emails"].generate(
        workspace_id,
        lead_context["lead"].id,
        (),
        mode="template",
    )
    draft = context["emails"].save_draft(
        workspace_id,
        lead_context["lead"].id,
        generated,
        (),
    )
    sequence = context["campaigns"].get_sequence(workspace_id, campaign_id)
    step = sequence.steps[step_number - 1]
    association = context["campaigns"].associate_draft(
        workspace_id,
        campaign_id,
        lead_context["prospect"].id,
        step.id,
        draft.id,
    )
    context["campaigns"].approve_draft(
        workspace_id,
        campaign_id,
        lead_context["prospect"].id,
        association.id,
    )
    lead_context["drafts"].append(draft)


def _record_event(
    context,
    lead_context: dict,
    campaign_id: int,
    event_type: str,
    occurred_at: str,
    *,
    email_draft_id: int | None = None,
) -> None:
    context["campaigns"].record_manual_event(
        context["silicon_id"],
        campaign_id,
        lead_context["prospect"].id,
        OutreachEventInput(
            event_type=event_type,
            occurred_at=_timestamp(occurred_at),
            email_draft_id=email_draft_id,
        ),
    )


def _timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(timezone.utc)
