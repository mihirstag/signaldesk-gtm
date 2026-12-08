import csv
import io
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

from signaldesk.db.connection import database_connection
from signaldesk.db.migration_runner import initialize_database
from signaldesk.domain.campaigns import (
    CampaignInput,
    SequenceConfiguration,
    SequenceStepInput,
)
from signaldesk.domain.email import EmailDraftEdit
from signaldesk.domain.errors import (
    CampaignConflictError,
    CampaignSequenceError,
    EmailSuppressedError,
    LeadNotFoundError,
    OutreachEventDuplicateError,
    OutreachImportConflictError,
    QualificationOverrideRequiredError,
)
from signaldesk.domain.leads import CompanyInput, ContactInput, LeadInput
from signaldesk.domain.outreach import OutreachEventInput
from signaldesk.services.campaigns import CampaignService
from signaldesk.services.email import EmailService
from signaldesk.services.outreach import OutreachService
from signaldesk.services.scoring import ScoringService
from signaldesk.services.leads import LeadService
from signaldesk.services.workspaces import WorkspaceService


@pytest.fixture
def campaign_context(database_path: Path):
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    scoring = ScoringService(database_path)
    scoring.ensure_initial_configurations(workspaces.list_workspaces())
    return {
        "database_path": database_path,
        "workspaces": workspaces,
        "leads": LeadService(database_path),
        "scoring": scoring,
        "campaigns": CampaignService(database_path, scoring_service=scoring),
        "outreach": OutreachService(database_path),
        "email": EmailService(database_path),
        "silicon_id": workspaces.get_workspace("silicon-bricks").id,
        "general_id": workspaces.get_workspace("general-machines").id,
    }


def _create_lead(
    context,
    workspace_id: int,
    name: str,
    *,
    industry: str | None = None,
    email: str | None = None,
):
    company = context["leads"].create_company(
        workspace_id,
        CompanyInput(
            name=name,
            industry=industry,
            website_url=f"https://{name.casefold().replace(' ', '-')}.example",
        ),
    )
    contact_id = None
    if email:
        contact = context["leads"].create_contact(
            workspace_id,
            company.id,
            ContactInput(
                first_name="Jordan",
                last_name="Lee",
                email=email,
                job_title="Store owner",
            ),
        )
        contact_id = contact.id
    lead = context["leads"].create_lead(
        workspace_id,
        LeadInput(company_id=company.id, contact_id=contact_id),
    )
    return company, lead


def _create_saved_draft(context, workspace_id: int, lead_id: int):
    generated = context["email"].generate(
        workspace_id,
        lead_id,
        (),
        mode="template",
    )
    return context["email"].save_draft(workspace_id, lead_id, generated, ())


def _make_campaign(context, workspace_id: int, name: str = "Test campaign"):
    return context["campaigns"].create_campaign(
        workspace_id,
        CampaignInput(
            name=name,
            description="A bounded test campaign",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
        ),
    )


def test_campaign_crud_is_workspace_scoped_and_assignment_requires_qualification_or_reason(
    campaign_context,
) -> None:
    context = campaign_context
    silicon_id = context["silicon_id"]
    general_id = context["general_id"]
    campaign = _make_campaign(context, silicon_id)
    _, qualified_lead = _create_lead(
        context,
        silicon_id,
        "Qualified property developer",
        industry="property developer",
    )
    _, unscored_lead = _create_lead(
        context,
        silicon_id,
        "Unscored prospect",
    )
    _, other_workspace_lead = _create_lead(
        context,
        general_id,
        "Other workspace prospect",
        industry="online store",
    )

    assigned = context["campaigns"].assign_prospect(
        silicon_id,
        campaign.id,
        qualified_lead.id,
    )
    assert assigned.qualification_status == "qualified"
    assert assigned.fit_score == 100
    assert assigned.override_reason is None

    with pytest.raises(QualificationOverrideRequiredError):
        context["campaigns"].assign_prospect(
            silicon_id,
            campaign.id,
            unscored_lead.id,
        )
    overridden = context["campaigns"].assign_prospect(
        silicon_id,
        campaign.id,
        unscored_lead.id,
        override_reason="Reviewed manually; include for evaluation.",
    )
    assert overridden.qualification_status == "not_scored"
    assert overridden.override_reason == "Reviewed manually; include for evaluation."
    assert overridden.evidence_confidence == 0

    with pytest.raises(LeadNotFoundError):
        context["campaigns"].assign_prospect(
            silicon_id,
            campaign.id,
            other_workspace_lead.id,
            override_reason="Cross-workspace must still fail.",
        )
    with pytest.raises(CampaignConflictError, match="already assigned"):
        context["campaigns"].assign_prospect(
            silicon_id,
            campaign.id,
            qualified_lead.id,
        )

    updated = context["campaigns"].update_campaign(
        silicon_id,
        campaign.id,
        CampaignInput(
            name="Renamed campaign",
            status="active",
            start_date=date(2026, 1, 1),
            end_date=date(2026, 12, 31),
        ),
    )
    assert updated.name == "Renamed campaign"
    assert updated.status == "active"
    assert context["campaigns"].list_campaigns(general_id) == ()
    overview = context["campaigns"].get_overview(silicon_id, campaign.id)
    assert overview.active_prospects == 2
    assert overview.qualified_prospects == 1
    assert overview.overridden_prospects == 1


def test_sequence_delays_order_and_pause_resume_are_explicit(campaign_context) -> None:
    context = campaign_context
    workspace_id = context["silicon_id"]
    campaign = _make_campaign(context, workspace_id)
    with pytest.raises(ValidationError, match="Sequence steps"):
        SequenceConfiguration(
            steps=(
                SequenceStepInput(
                    step_number=1,
                    step_type="follow_up_1",
                    delay_days=0,
                ),
                SequenceStepInput(
                    step_number=2,
                    step_type="initial",
                    delay_days=3,
                ),
                SequenceStepInput(
                    step_number=3,
                    step_type="follow_up_2",
                    delay_days=7,
                ),
            )
        )

    campaign = context["campaigns"].update_campaign(
        workspace_id,
        campaign.id,
        CampaignInput(name=campaign.name, status="active"),
    )
    sequence = context["campaigns"].get_sequence(workspace_id, campaign.id)
    assert [step.delay_days for step in sequence.steps] == [0, 3, 7]
    with pytest.raises(CampaignSequenceError, match="Activate the campaign"):
        paused_campaign = context["campaigns"].update_campaign(
            workspace_id,
            campaign.id,
            CampaignInput(name=campaign.name, status="paused"),
        )
        context["campaigns"].set_sequence_status(
            workspace_id,
            paused_campaign.id,
            "active",
        )
    context["campaigns"].update_campaign(
        workspace_id,
        campaign.id,
        CampaignInput(name=campaign.name, status="active"),
    )
    saved = context["campaigns"].save_sequence(
        workspace_id,
        campaign.id,
        SequenceConfiguration(
            steps=(
                SequenceStepInput(step_number=1, step_type="initial", delay_days=0),
                SequenceStepInput(step_number=2, step_type="follow_up_1", delay_days=5),
                SequenceStepInput(step_number=3, step_type="follow_up_2", delay_days=14),
            )
        ),
    )
    assert [step.delay_days for step in saved.steps] == [0, 5, 14]
    active = context["campaigns"].set_sequence_status(
        workspace_id,
        campaign.id,
        "active",
    )
    assert active.status == "active"
    paused = context["campaigns"].set_sequence_status(
        workspace_id,
        campaign.id,
        "paused",
    )
    assert paused.status == "paused"
    resumed = context["campaigns"].set_sequence_status(
        workspace_id,
        campaign.id,
        "active",
    )
    assert resumed.status == "active"


def test_draft_association_snapshots_approval_and_sent_history(campaign_context) -> None:
    context = campaign_context
    workspace_id = context["silicon_id"]
    _, lead = _create_lead(
        context,
        workspace_id,
        "Draft snapshot company",
    )
    campaign = _make_campaign(context, workspace_id)
    prospect = context["campaigns"].assign_prospect(
        workspace_id,
        campaign.id,
        lead.id,
        override_reason="Research not yet sufficient; review manually.",
    )
    saved_draft = _create_saved_draft(context, workspace_id, lead.id)
    sequence = context["campaigns"].get_sequence(workspace_id, campaign.id)
    association = context["campaigns"].associate_draft(
        workspace_id,
        campaign.id,
        prospect.id,
        sequence.steps[0].id,
        saved_draft.id,
    )
    original_subject = association.subject_a
    context["email"].edit_draft(
        workspace_id,
        saved_draft.id,
        EmailDraftEdit(
            subject_a="Later edit of saved draft",
            subject_b="Later alternative",
            body="The original campaign snapshot must not change.",
        ),
    )
    assert (
        context["campaigns"]
        .list_draft_associations(workspace_id, campaign.id)[0]
        .subject_a
        == original_subject
    )
    approved = context["campaigns"].approve_draft(
        workspace_id,
        campaign.id,
        prospect.id,
        association.id,
    )
    assert approved.approval_status == "approved"
    assert approved.subject_a == original_subject
    base_draft = context["email"].get_draft(workspace_id, saved_draft.id)
    assert base_draft.subject_a == "Later edit of saved draft"
    assert base_draft.status == "draft"

    event = context["campaigns"].record_manual_event(
        workspace_id,
        campaign.id,
        prospect.id,
        OutreachEventInput(
            event_type="email_sent",
            email_draft_id=saved_draft.id,
            occurred_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
        ),
    )
    assert event.event_type == "email_sent"
    with pytest.raises(OutreachEventDuplicateError):
        context["campaigns"].record_manual_event(
            workspace_id,
            campaign.id,
            prospect.id,
            OutreachEventInput(
                event_type="email_sent",
                email_draft_id=saved_draft.id,
                occurred_at=datetime(2026, 2, 2, tzinfo=timezone.utc),
            ),
        )
    assert {
        item.event_type
        for item in context["campaigns"].list_events(workspace_id, campaign.id)
    } == {"email_prepared", "email_approved", "email_sent"}

    with database_connection(context["database_path"]) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE outreach_events SET note = 'mutated' WHERE id = ?",
                (event.id,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "DELETE FROM outreach_events WHERE id = ?",
                (event.id,),
            )


def test_rejection_and_suppression_block_approval_and_draft_generation(
    campaign_context,
) -> None:
    context = campaign_context
    silicon_id = context["silicon_id"]
    general_id = context["general_id"]
    _, first_lead = _create_lead(
        context,
        silicon_id,
        "Suppression source company",
        email="shared@example.test",
    )
    _, second_lead = _create_lead(
        context,
        general_id,
        "Suppression target company",
        email="SHARED@example.test",
    )
    campaign = _make_campaign(context, silicon_id)
    prospect = context["campaigns"].assign_prospect(
        silicon_id,
        campaign.id,
        first_lead.id,
        override_reason="Reviewed manually.",
    )
    draft = _create_saved_draft(context, silicon_id, first_lead.id)
    step = context["campaigns"].get_sequence(silicon_id, campaign.id).steps[0]
    association = context["campaigns"].associate_draft(
        silicon_id,
        campaign.id,
        prospect.id,
        step.id,
        draft.id,
    )
    rejected = context["campaigns"].reject_draft(
        silicon_id,
        campaign.id,
        prospect.id,
        association.id,
        "Needs a more specific value proposition.",
    )
    assert rejected.approval_status == "rejected"

    replacement = _create_saved_draft(context, silicon_id, first_lead.id)
    replacement_association = context["campaigns"].associate_draft(
        silicon_id,
        campaign.id,
        prospect.id,
        step.id,
        replacement.id,
    )
    context["campaigns"].record_manual_event(
        silicon_id,
        campaign.id,
        prospect.id,
        OutreachEventInput(event_type="unsubscribe"),
    )
    general_campaign = _make_campaign(
        context,
        general_id,
        "Second suppression reason",
    )
    general_prospect = context["campaigns"].assign_prospect(
        general_id,
        general_campaign.id,
        second_lead.id,
    )
    context["campaigns"].record_manual_event(
        general_id,
        general_campaign.id,
        general_prospect.id,
        OutreachEventInput(event_type="bounce"),
    )
    assert (
        context["campaigns"].list_prospects(silicon_id, campaign.id)[0].outreach_status
        == "unsubscribed"
    )
    with pytest.raises(EmailSuppressedError):
        context["campaigns"].record_manual_event(
            silicon_id,
            campaign.id,
            prospect.id,
            OutreachEventInput(
                event_type="email_sent",
                email_draft_id=replacement.id,
            ),
        )
    with pytest.raises(EmailSuppressedError):
        context["campaigns"].approve_draft(
            silicon_id,
            campaign.id,
            prospect.id,
            replacement_association.id,
        )
    suppression = context["campaigns"].list_suppressions(silicon_id)[0]
    with pytest.raises(CampaignConflictError):
        context["campaigns"].reactivate_suppression(
            general_id,
            suppression.id,
            "Wrong workspace",
        )
    reactivated = context["campaigns"].reactivate_suppression(
        silicon_id,
        suppression.id,
        "Confirmed the unsubscribe was recorded in error.",
    )
    assert not reactivated.is_active
    assert reactivated.reactivation_reason == (
        "Confirmed the unsubscribe was recorded in error."
    )
    assert len(context["campaigns"].list_suppressions(silicon_id)) == 1
    assert len(context["campaigns"].list_suppressions(general_id)) == 1
    assert (
        context["campaigns"].list_prospects(silicon_id, campaign.id)[0].outreach_status
        == "bounced"
    )
    with pytest.raises(EmailSuppressedError):
        context["email"].generate(general_id, second_lead.id, (), mode="template")
    with pytest.raises(EmailSuppressedError):
        context["campaigns"].approve_draft(
            silicon_id,
            campaign.id,
            prospect.id,
            replacement_association.id,
        )
    general_suppression = context["campaigns"].list_suppressions(general_id)[0]
    assert general_suppression.reason == "bounce"
    context["campaigns"].reactivate_suppression(
        general_id,
        general_suppression.id,
        "Confirmed the address can receive email.",
    )
    context["campaigns"].approve_draft(
        silicon_id,
        campaign.id,
        prospect.id,
        replacement_association.id,
    )
    _, exported_count = context["outreach"].export_approved_outreach(
        silicon_id,
        campaign.id,
    )
    assert exported_count == 1
    assert context["email"].generate(
        general_id,
        second_lead.id,
        (),
        mode="template",
    ).generation_method == "template"


def test_approved_export_and_outcome_import_are_workspace_scoped_and_transactional(
    campaign_context,
) -> None:
    context = campaign_context
    workspace_id = context["silicon_id"]
    company, lead = _create_lead(
        context,
        workspace_id,
        "CSV outreach company",
        email="private@example.test",
    )
    context["leads"].update_company(
        workspace_id,
        company.id,
        CompanyInput(name="=1+1", website_url=company.website_url),
    )
    campaign = _make_campaign(context, workspace_id, "CSV campaign")
    prospect = context["campaigns"].assign_prospect(
        workspace_id,
        campaign.id,
        lead.id,
        override_reason="Manual review approved for outreach.",
    )
    draft = _create_saved_draft(context, workspace_id, lead.id)
    draft = context["email"].edit_draft(
        workspace_id,
        draft.id,
        EmailDraftEdit(
            subject_a='=HYPERLINK("https://example.test","open")',
            subject_b="+1+1",
            body="@SUM(A1:A2)",
        ),
    )
    step = context["campaigns"].get_sequence(workspace_id, campaign.id).steps[0]
    association = context["campaigns"].associate_draft(
        workspace_id,
        campaign.id,
        prospect.id,
        step.id,
        draft.id,
    )
    context["campaigns"].approve_draft(
        workspace_id,
        campaign.id,
        prospect.id,
        association.id,
    )

    exported, count = context["outreach"].export_approved_outreach(
        workspace_id,
        campaign.id,
    )
    assert count == 1
    assert "private@example.test" not in exported
    assert "email_sent" not in exported
    export_row = next(csv.DictReader(io.StringIO(exported)))
    assert export_row["company_name"] == "'=1+1"
    assert export_row["subject_a"].startswith("'=")
    assert export_row["subject_b"] == "'+1+1"
    assert export_row["body"] == "'@SUM(A1:A2)"
    assert "email_exported" in {
        event.event_type
        for event in context["campaigns"].list_events(workspace_id, campaign.id)
    }

    rows = [
        {
            "campaign_id": str(campaign.id),
            "lead_id": str(lead.id),
            "event_type": "positive_reply",
            "occurred_at": "2026-03-10T12:00:00+00:00",
            "email_draft_id": str(draft.id),
            "note": "Requested a meeting",
        },
        {
            "campaign_id": str(campaign.id),
            "lead_id": str(lead.id),
            "event_type": "positive_reply",
            "occurred_at": "2026-03-11T12:00:00+00:00",
            "email_draft_id": str(draft.id),
            "note": "Requested a meeting",
        },
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    preview = context["outreach"].preview_outcome_csv(
        workspace_id,
        "outcomes.csv",
        output.getvalue().encode("utf-8"),
    )
    assert preview.total_rows == 2
    assert preview.valid_rows == 2
    assert preview.duplicate_rows == 0
    assert len(preview.candidates) == 2
    summary = context["outreach"].commit_outcome_csv(workspace_id, preview)
    assert summary.created_rows == 2
    assert summary.duplicate_rows == 0
    assert summary.rejected_rows == 0

    duplicate_preview = context["outreach"].preview_outcome_csv(
        workspace_id,
        "duplicate.csv",
        output.getvalue().encode("utf-8"),
    )
    assert duplicate_preview.duplicate_rows == 2
    assert not duplicate_preview.candidates
    with pytest.raises(OutreachImportConflictError, match="another workspace"):
        context["outreach"].commit_outcome_csv(
            context["general_id"],
            duplicate_preview,
        )


def test_outcome_import_rolls_back_all_rows_if_preview_becomes_stale(
    campaign_context,
) -> None:
    context = campaign_context
    workspace_id = context["silicon_id"]
    _, first_lead = _create_lead(context, workspace_id, "First import company")
    _, second_lead = _create_lead(context, workspace_id, "Second import company")
    campaign = _make_campaign(context, workspace_id, "Atomic import campaign")
    first = context["campaigns"].assign_prospect(
        workspace_id,
        campaign.id,
        first_lead.id,
        override_reason="Manual review.",
    )
    second = context["campaigns"].assign_prospect(
        workspace_id,
        campaign.id,
        second_lead.id,
        override_reason="Manual review.",
    )
    csv_contents = (
        "campaign_id,lead_id,event_type,occurred_at,note\n"
        f"{campaign.id},{first_lead.id},meeting_booked,2026-03-01T10:00:00+00:00,First\n"
        f"{campaign.id},{second_lead.id},meeting_booked,2026-03-02T10:00:00+00:00,Second\n"
    ).encode("utf-8")
    preview = context["outreach"].preview_outcome_csv(
        workspace_id,
        "atomic.csv",
        csv_contents,
    )
    assert len(preview.candidates) == 2
    context["campaigns"].record_manual_event(
        workspace_id,
        campaign.id,
        second.id,
        OutreachEventInput(
            event_type="meeting_booked",
            occurred_at=datetime(2026, 3, 2, 10, tzinfo=timezone.utc),
            note="Second",
        ),
    )

    with pytest.raises(OutreachImportConflictError, match="became a duplicate"):
        context["outreach"].commit_outcome_csv(workspace_id, preview)
    with database_connection(context["database_path"]) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM outreach_import_batches"
        ).fetchone()[0] == 0
        imported_first = connection.execute(
            """
            SELECT COUNT(*) FROM outreach_events
            WHERE campaign_prospect_id = ? AND event_type = 'meeting_booked'
            """,
            (first.id,),
        ).fetchone()[0]
    assert imported_first == 0
