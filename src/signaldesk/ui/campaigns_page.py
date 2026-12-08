"""Workspace-isolated campaign, sequence, and manual outreach interface."""

from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime, time, timezone

import streamlit as st
from pydantic import ValidationError

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.campaigns import (
    Campaign,
    CampaignInput,
    SequenceConfiguration,
    SequenceStepInput,
)
from signaldesk.domain.email import EmailDraft
from signaldesk.domain.errors import (
    CampaignConflictError,
    CampaignDraftNotFoundError,
    CampaignNotFoundError,
    CampaignProspectNotFoundError,
    CampaignSequenceError,
    EmailDraftNotFoundError,
    EmailSuppressedError,
    LeadNotFoundError,
    OutreachEventDuplicateError,
    QualificationOverrideRequiredError,
)
from signaldesk.domain.outreach import OutreachEventInput, OutreachImportPreview
from signaldesk.services.campaigns import CampaignService
from signaldesk.services.email import EmailService
from signaldesk.services.leads import LeadService
from signaldesk.services.outreach import OutreachService
from signaldesk.services.scoring import ScoringService

logger = logging.getLogger("signaldesk.ui.campaigns")


def render_campaigns_page(
    campaign_service: CampaignService,
    outreach_service: OutreachService,
    lead_service: LeadService,
    scoring_service: ScoringService,
    email_service: EmailService,
    workspace_id: int,
    workspace_name: str,
) -> None:
    """Render campaign workflows; all actions remain local and manual."""
    notice = st.session_state.pop("campaigns_notice", None)
    if isinstance(notice, str):
        st.success(notice)
    st.caption(f"Workspace: {workspace_name}")
    st.info(
        "Campaigns organize approved drafts and manually recorded events. "
        "Nothing is sent automatically."
    )

    try:
        campaigns = campaign_service.list_campaigns(workspace_id)
    except DatabaseError as exc:
        logger.exception("Unable to load campaigns.")
        st.error(f"Campaigns could not be loaded: {exc}")
        return

    section = st.radio(
        "Campaign workspace",
        options=("Campaigns", "Campaign detail"),
        horizontal=True,
        key=f"campaign_workspace_section_{workspace_id}",
    )
    if section == "Campaigns":
        _render_campaign_list(campaign_service, campaigns, workspace_id)
        return
    if not campaigns:
        st.info("Create a campaign before opening its detail.")
        return

    campaign_id = st.selectbox(
        "Campaign",
        options=[campaign.id for campaign in campaigns],
        format_func=lambda value: next(
            campaign.name for campaign in campaigns if campaign.id == value
        ),
        key=f"campaign_detail_id_{workspace_id}",
    )
    try:
        overview = campaign_service.get_overview(workspace_id, campaign_id)
        prospects = campaign_service.list_prospects(workspace_id, campaign_id)
        sequence = campaign_service.get_sequence(workspace_id, campaign_id)
    except (DatabaseError, CampaignNotFoundError) as exc:
        logger.exception("Unable to load campaign detail.")
        st.error(f"Campaign detail could not be loaded: {exc}")
        return

    detail_section = st.radio(
        "Campaign detail",
        options=(
            "Overview",
            "Prospects",
            "Sequence & drafts",
            "Activity",
            "CSV import/export",
        ),
        horizontal=True,
        key=f"campaign_detail_section_{workspace_id}_{campaign_id}",
    )
    if detail_section == "Overview":
        _render_campaign_overview(overview)
    elif detail_section == "Prospects":
        _render_prospects(
            campaign_service,
            lead_service,
            scoring_service,
            workspace_id,
            campaign_id,
            prospects,
        )
    elif detail_section == "Sequence & drafts":
        _render_sequence_and_drafts(
            campaign_service,
            email_service,
            workspace_id,
            overview.campaign,
            prospects,
            sequence,
        )
    elif detail_section == "Activity":
        _render_activity(
            campaign_service,
            workspace_id,
            campaign_id,
            prospects,
        )
    else:
        _render_csv(
            outreach_service,
            workspace_id,
            campaign_id,
        )


def _render_campaign_list(
    service: CampaignService,
    campaigns: tuple[Campaign, ...],
    workspace_id: int,
) -> None:
    st.subheader("Campaigns")
    if campaigns:
        st.dataframe(
            [
                {
                    "Campaign": campaign.name,
                    "Status": campaign.status.replace("_", " ").title(),
                    "Start": campaign.start_date.isoformat() if campaign.start_date else "—",
                    "End": campaign.end_date.isoformat() if campaign.end_date else "—",
                    "Description": campaign.description or "—",
                }
                for campaign in campaigns
            ],
            width="stretch",
            hide_index=True,
        )
    else:
        st.info("No campaigns exist in this workspace yet.")

    action = st.radio(
        "Campaign action",
        options=("Create", "Edit"),
        horizontal=True,
        key=f"campaign_action_{workspace_id}",
    )
    editing = None
    if action == "Edit" and campaigns:
        editing = st.selectbox(
            "Campaign to edit",
            options=campaigns,
            format_func=lambda item: f"{item.name} · {item.status.title()}",
            key=f"campaign_edit_id_{workspace_id}",
        )
    elif action == "Edit":
        st.info("Create a campaign before editing one.")
        return

    record_key = "new" if editing is None else str(editing.id)
    with st.form(f"campaign_form_{workspace_id}_{record_key}"):
        name = st.text_input("Campaign name", value=editing.name if editing else "")
        description = st.text_area(
            "Description",
            value=editing.description or "" if editing else "",
        )
        current_status = editing.status if editing else "draft"
        status = st.selectbox(
            "Campaign status",
            options=("draft", "active", "paused", "completed"),
            index=("draft", "active", "paused", "completed").index(current_status),
        )
        start_enabled = st.checkbox(
            "Set a start date",
            value=bool(editing and editing.start_date),
        )
        start_date = st.date_input(
            "Start date",
            value=editing.start_date or date.today() if editing else date.today(),
            disabled=not start_enabled,
        )
        end_enabled = st.checkbox(
            "Set an end date",
            value=bool(editing and editing.end_date),
        )
        end_date = st.date_input(
            "End date",
            value=editing.end_date or date.today() if editing else date.today(),
            disabled=not end_enabled,
        )
        submitted = st.form_submit_button(
            "Create campaign" if editing is None else "Save campaign"
        )
    if not submitted:
        return
    try:
        value = CampaignInput(
            name=name,
            description=description or None,
            status=status,
            start_date=start_date if start_enabled else None,
            end_date=end_date if end_enabled else None,
        )
        if editing is None:
            created = service.create_campaign(workspace_id, value)
            _notice_and_rerun(f"Created campaign {created.name}.")
        else:
            service.update_campaign(workspace_id, editing.id, value)
            _notice_and_rerun("Campaign updated.")
    except ValidationError as exc:
        st.error(_validation_message(exc))
    except (DatabaseError, CampaignNotFoundError) as exc:
        logger.exception("Unable to save campaign.")
        st.error(f"Campaign could not be saved: {exc}")


def _render_campaign_overview(overview) -> None:
    campaign = overview.campaign
    st.subheader(campaign.name)
    st.caption(
        f"Status: {campaign.status.replace('_', ' ').title()} · "
        f"Dates: {_date_range(campaign.start_date, campaign.end_date)}"
    )
    if campaign.description:
        st.write(campaign.description)
    columns = st.columns(7)
    columns[0].metric("Active prospects", overview.active_prospects)
    columns[1].metric("Qualified", overview.qualified_prospects)
    columns[2].metric("Overrides", overview.overridden_prospects)
    columns[3].metric("Approved drafts", overview.approved_drafts)
    columns[4].metric("Manually sent", overview.sent_events)
    columns[5].metric("Replies", overview.replies)
    columns[6].metric("Meetings", overview.meetings)
    st.caption(
        "Operational counts only; no response-rate or predictive analytics are calculated."
    )


def _render_prospects(
    campaign_service: CampaignService,
    lead_service: LeadService,
    scoring_service: ScoringService,
    workspace_id: int,
    campaign_id: int,
    prospects,
) -> None:
    st.subheader("Campaign prospects")
    if prospects:
        st.dataframe(
            [
                {
                    "Company": item.company_name,
                    "Contact": item.contact_name or "Company only",
                    "Qualification": item.qualification_status.replace("_", " ").title(),
                    "Outreach status": item.outreach_status.replace("_", " ").title(),
                    "ICP Fit": item.fit_score if item.fit_score is not None else "Not scored",
                    "Evidence Confidence": item.evidence_confidence,
                    "Override reason": item.override_reason or "—",
                    "Assigned": item.assigned_at.strftime("%Y-%m-%d"),
                }
                for item in prospects
            ],
            width="stretch",
            hide_index=True,
        )
        for prospect in prospects:
            if st.button(
                f"Remove {prospect.company_name} · {prospect.contact_name or 'company lead'}",
                key=f"remove_campaign_prospect_{workspace_id}_{campaign_id}_{prospect.id}",
            ):
                try:
                    campaign_service.remove_prospect(
                        workspace_id,
                        campaign_id,
                        prospect.id,
                    )
                    _notice_and_rerun("Prospect removed. Its activity history was preserved.")
                except (DatabaseError, CampaignProspectNotFoundError) as exc:
                    logger.exception("Unable to remove campaign prospect.")
                    st.error(f"Prospect could not be removed: {exc}")
    else:
        st.info("No prospects are assigned. Leads are never added automatically.")

    try:
        all_leads = lead_service.list_leads(workspace_id, descending=False)
        reports = {
            lead.id: scoring_service.get_scoring_report(workspace_id, lead.id)
            for lead in all_leads
        }
    except (DatabaseError, LeadNotFoundError) as exc:
        logger.exception("Unable to load qualification data for assignment.")
        st.error(f"Qualified leads could not be loaded: {exc}")
        return

    assigned_leads = {item.lead_id for item in prospects}
    available = [lead for lead in all_leads if lead.id not in assigned_leads]
    qualified = [
        lead for lead in available
        if reports[lead.id].fit.qualification_status == "qualified"
    ]
    st.markdown("#### Add a qualified lead")
    if qualified:
        selected_lead_id = st.selectbox(
            "Qualified lead",
            options=[lead.id for lead in qualified],
            format_func=lambda lead_id: _lead_label(qualified, reports, lead_id),
            key=f"qualified_assignment_{workspace_id}_{campaign_id}",
        )
        selected_report = reports[selected_lead_id]
        st.caption(
            f"ICP Fit Score: {selected_report.fit.fit_score} · "
            f"Evidence Confidence: {selected_report.evidence.confidence_score}"
        )
        if st.button(
            "Assign qualified lead",
            key=f"assign_qualified_{workspace_id}_{campaign_id}",
        ):
            try:
                campaign_service.assign_prospect(
                    workspace_id,
                    campaign_id,
                    selected_lead_id,
                )
                _notice_and_rerun("Qualified lead assigned.")
            except (
                DatabaseError,
                CampaignNotFoundError,
                CampaignConflictError,
                LeadNotFoundError,
            ) as exc:
                st.error(f"Lead could not be assigned: {exc}")
    else:
        st.info("No unassigned Qualified leads are available.")

    nonqualified = [
        lead for lead in available
        if reports[lead.id].fit.qualification_status != "qualified"
    ]
    with st.expander("Explicitly override Not Qualified or Not Scored status"):
        if not nonqualified:
            st.info("No unassigned leads need an override.")
        else:
            lead_id = st.selectbox(
                "Lead requiring an override",
                options=[lead.id for lead in nonqualified],
                format_func=lambda value: _lead_label(nonqualified, reports, value),
                key=f"override_lead_{workspace_id}_{campaign_id}",
            )
            reason = st.text_area(
                "Reason for including this lead",
                max_chars=1000,
                key=f"override_reason_{workspace_id}_{campaign_id}",
            )
            if st.button(
                "Assign with recorded override",
                key=f"assign_override_{workspace_id}_{campaign_id}",
            ):
                try:
                    campaign_service.assign_prospect(
                        workspace_id,
                        campaign_id,
                        lead_id,
                        override_reason=reason,
                    )
                    _notice_and_rerun("Lead assigned with the recorded override.")
                except QualificationOverrideRequiredError as exc:
                    st.warning(str(exc))
                except (
                    DatabaseError,
                    CampaignNotFoundError,
                    CampaignConflictError,
                    LeadNotFoundError,
                ) as exc:
                    st.error(f"Lead could not be assigned: {exc}")


def _render_sequence_and_drafts(
    campaign_service: CampaignService,
    email_service: EmailService,
    workspace_id: int,
    campaign: Campaign,
    prospects,
    sequence,
) -> None:
    st.subheader("Outreach sequence")
    st.caption("Each sequence step requires a saved draft and explicit manual approval. No steps are sent automatically.")
    _render_sequence_controls(campaign_service, workspace_id, campaign, sequence)
    st.markdown("#### Configure step delays")
    with st.form(f"sequence_form_{workspace_id}_{campaign.id}_{sequence.id}"):
        delays = []
        for step in sequence.steps:
            if step.step_number == 1:
                st.number_input(
                    "Initial outreach delay (days)",
                    min_value=0,
                    max_value=0,
                    value=0,
                    disabled=True,
                    key=f"sequence_delay_{sequence.id}_{step.step_number}",
                )
                delays.append(0)
            else:
                delays.append(
                    st.number_input(
                        f"Delay before {step.step_type.replace('_', ' ').title()} (days)",
                        min_value=1,
                        max_value=365,
                        value=step.delay_days,
                        key=f"sequence_delay_{sequence.id}_{step.step_number}",
                    )
                )
        save_delays = st.form_submit_button("Save sequence delays")
    if save_delays:
        try:
            configuration = SequenceConfiguration(
                steps=tuple(
                    SequenceStepInput(
                        step_number=step.step_number,
                        step_type=step.step_type,
                        delay_days=int(delay),
                    )
                    for step, delay in zip(sequence.steps, delays)
                )
            )
            campaign_service.save_sequence(workspace_id, campaign.id, configuration)
            _notice_and_rerun("Sequence delays saved.")
        except ValidationError as exc:
            st.error(_validation_message(exc))
        except (DatabaseError, CampaignNotFoundError, CampaignSequenceError) as exc:
            st.error(f"Sequence could not be saved: {exc}")

    st.markdown("#### Associate drafts with prospects")
    if not prospects:
        st.info("Assign a prospect before associating an email draft.")
    for prospect in prospects:
        with st.expander(
            f"{prospect.company_name} · {prospect.contact_name or 'Company only'}"
        ):
            drafts = email_service.list_drafts(
                workspace_id,
                lead_id=prospect.lead_id,
            )
            if not drafts:
                st.info("No saved Email Studio drafts exist for this lead.")
                continue
            step = st.selectbox(
                "Sequence step",
                options=sequence.steps,
                format_func=lambda item: (
                    f"{item.step_number}. {item.step_type.replace('_', ' ').title()}"
                ),
                key=f"campaign_step_{campaign.id}_{prospect.id}",
            )
            draft = st.selectbox(
                "Saved email draft",
                options=drafts,
                format_func=lambda item: (
                    f"Draft #{item.id} · {item.subject_a[:70]}"
                ),
                key=f"campaign_draft_{campaign.id}_{prospect.id}",
            )
            st.markdown(f"**Subject A:** {draft.subject_a}")
            st.markdown(f"**Subject B:** {draft.subject_b}")
            if st.button(
                "Associate draft for review",
                key=f"associate_campaign_draft_{campaign.id}_{prospect.id}",
            ):
                try:
                    campaign_service.associate_draft(
                        workspace_id,
                        campaign.id,
                        prospect.id,
                        step.id,
                        draft.id,
                    )
                    _notice_and_rerun("Draft associated as pending approval.")
                except (
                    DatabaseError,
                    CampaignConflictError,
                    CampaignProspectNotFoundError,
                    EmailSuppressedError,
                ) as exc:
                    st.error(f"Draft could not be associated: {exc}")

    try:
        associations = campaign_service.list_draft_associations(
            workspace_id,
            campaign.id,
        )
    except DatabaseError as exc:
        logger.exception("Unable to load campaign draft approvals.")
        st.error(f"Draft approvals could not be loaded: {exc}")
        return
    st.markdown("#### Approval review and saved snapshots")
    if not associations:
        st.info("No email drafts have been associated with this campaign.")
    for association in associations:
        prospect = next(
            (item for item in prospects if item.id == association.campaign_prospect_id),
            None,
        )
        prospect_label = (
            f"{prospect.company_name} · {prospect.contact_name or 'Company only'}"
            if prospect
            else f"Lead #{association.lead_id} (removed)"
        )
        with st.expander(
            f"{prospect_label} · Draft #{association.email_draft_id} · "
            f"{association.approval_status.title()}"
        ):
            st.markdown(f"**Subject A:** {association.subject_a}")
            st.markdown(f"**Subject B:** {association.subject_b}")
            st.text(association.body)
            st.caption(
                f"Associated {association.associated_at.strftime('%Y-%m-%d %H:%M UTC')} · "
                f"Step #{association.sequence_step_id}"
            )
            try:
                saved_draft = email_service.get_draft(
                    workspace_id,
                    association.email_draft_id,
                )
                _render_draft_sources(saved_draft)
            except (DatabaseError, EmailDraftNotFoundError) as exc:
                st.warning(f"Draft evidence details are unavailable: {exc}")
            if association.approval_status == "pending" and prospect is not None:
                if st.button(
                    "Approve for outreach",
                    key=f"approve_campaign_draft_{association.id}",
                ):
                    try:
                        campaign_service.approve_draft(
                            workspace_id,
                            campaign.id,
                            prospect.id,
                            association.id,
                        )
                        _notice_and_rerun("Draft approved for this campaign only.")
                    except (
                        DatabaseError,
                        CampaignConflictError,
                        CampaignDraftNotFoundError,
                        CampaignProspectNotFoundError,
                        EmailSuppressedError,
                    ) as exc:
                        st.error(f"Draft could not be approved: {exc}")
                reason = st.text_input(
                    "Rejection reason",
                    key=f"reject_reason_{association.id}",
                )
                if st.button(
                    "Reject draft",
                    key=f"reject_campaign_draft_{association.id}",
                ):
                    try:
                        campaign_service.reject_draft(
                            workspace_id,
                            campaign.id,
                            prospect.id,
                            association.id,
                            reason,
                        )
                        _notice_and_rerun("Draft rejected; its saved snapshot was preserved.")
                    except (
                        DatabaseError,
                        CampaignConflictError,
                        CampaignDraftNotFoundError,
                        ValueError,
                    ) as exc:
                        st.error(f"Draft could not be rejected: {exc}")
            elif association.approval_status == "rejected":
                st.caption(f"Rejection reason: {association.rejection_reason}")


def _render_sequence_controls(
    service: CampaignService,
    workspace_id: int,
    campaign: Campaign,
    sequence,
) -> None:
    st.caption(f"Sequence status: {sequence.status.title()}")
    next_action = {
        "draft": "Start sequence",
        "active": "Pause sequence",
        "paused": "Resume sequence",
        "completed": None,
    }[sequence.status]
    if next_action:
        if st.button(
            next_action,
            key=f"sequence_action_{campaign.id}_{sequence.status}",
            disabled=(
                sequence.status in {"draft", "paused"}
                and campaign.status != "active"
            ),
        ):
            next_status = {
                "draft": "active",
                "active": "paused",
                "paused": "active",
            }[sequence.status]
            try:
                service.set_sequence_status(
                    workspace_id,
                    campaign.id,
                    next_status,
                )
                _notice_and_rerun(f"Sequence {next_status}.")
            except (DatabaseError, CampaignNotFoundError, CampaignSequenceError) as exc:
                st.error(f"Sequence could not be changed: {exc}")
    if sequence.status in {"active", "paused"} and st.button(
        "Complete sequence",
        key=f"complete_sequence_{campaign.id}",
    ):
        try:
            service.set_sequence_status(workspace_id, campaign.id, "completed")
            _notice_and_rerun("Sequence completed.")
        except (DatabaseError, CampaignNotFoundError, CampaignSequenceError) as exc:
            st.error(f"Sequence could not be completed: {exc}")
    if sequence.status in {"draft", "paused"} and campaign.status != "active":
        st.caption("Set the campaign status to Active before starting or resuming this sequence.")


def _render_activity(
    service: CampaignService,
    workspace_id: int,
    campaign_id: int,
    prospects,
) -> None:
    st.subheader("Outreach activity")
    if prospects:
        selected_prospect_id = st.selectbox(
            "Prospect",
            options=[item.id for item in prospects],
            format_func=lambda value: next(
                f"{item.company_name} · {item.contact_name or 'Company only'}"
                for item in prospects
                if item.id == value
            ),
            key=f"activity_prospect_{campaign_id}",
        )
        selected = next(item for item in prospects if item.id == selected_prospect_id)
        approved = [
            item
            for item in service.list_draft_associations(
                workspace_id,
                campaign_id,
                prospect_id=selected.id,
            )
            if item.approval_status == "approved"
        ]
        event_type = st.selectbox(
            "Event type",
            options=(
                "email_sent",
                "reply_received",
                "positive_reply",
                "negative_reply",
                "bounce",
                "unsubscribe",
                "meeting_booked",
            ),
            format_func=lambda value: {
                "email_sent": "Email sent (manually recorded)",
                "reply_received": "Reply received",
                "positive_reply": "Positive reply",
                "negative_reply": "Negative reply",
                "bounce": "Bounce",
                "unsubscribe": "Unsubscribe",
                "meeting_booked": "Meeting booked",
            }[value],
            key=f"activity_type_{campaign_id}_{selected.id}",
        )
        selected_draft_id = None
        if event_type == "email_sent" or approved:
            if approved:
                selected_draft_id = st.selectbox(
                    "Associated approved draft",
                    options=[item.email_draft_id for item in approved],
                    format_func=lambda value: next(
                        f"Draft #{item.email_draft_id} · {item.subject_a[:70]}"
                        for item in approved
                        if item.email_draft_id == value
                    ),
                    key=f"activity_draft_{campaign_id}_{selected.id}",
                )
            elif event_type == "email_sent":
                st.info("Approve a campaign draft before recording it as sent.")
        occurred_date = st.date_input(
            "Event date (UTC)",
            value=date.today(),
            key=f"activity_date_{campaign_id}_{selected.id}",
        )
        occurred_time = st.time_input(
            "Event time (UTC)",
            value=time(hour=12),
            key=f"activity_time_{campaign_id}_{selected.id}",
        )
        note = st.text_area(
            "Optional notes",
            max_chars=2000,
            key=f"activity_note_{campaign_id}_{selected.id}",
        )
        if st.button(
            "Record event",
            disabled=(event_type == "email_sent" and selected_draft_id is None),
            key=f"record_event_{campaign_id}_{selected.id}",
        ):
            try:
                service.record_manual_event(
                    workspace_id,
                    campaign_id,
                    selected.id,
                    OutreachEventInput(
                        event_type=event_type,
                        occurred_at=datetime.combine(
                            occurred_date,
                            occurred_time,
                            tzinfo=timezone.utc,
                        ),
                        note=note or None,
                        email_draft_id=selected_draft_id,
                    ),
                )
                _notice_and_rerun("Outreach event recorded.")
            except (
                DatabaseError,
                CampaignConflictError,
                CampaignProspectNotFoundError,
                EmailSuppressedError,
                OutreachEventDuplicateError,
                ValidationError,
            ) as exc:
                st.error(f"Outreach event was not recorded: {exc}")
    else:
        st.info("Assign a prospect before recording campaign activity.")

    try:
        events = service.list_events(workspace_id, campaign_id)
    except DatabaseError as exc:
        logger.exception("Unable to load outreach timeline.")
        st.error(f"Outreach timeline could not be loaded: {exc}")
        return
    st.markdown("#### Activity timeline")
    if not events:
        st.info("No outreach activity has been recorded.")
    else:
        st.dataframe(
            [
                {
                    "Occurred (UTC)": event.occurred_at.strftime("%Y-%m-%d %H:%M"),
                    "Lead": next(
                        (
                            f"{item.company_name} · {item.contact_name or 'Company only'}"
                            for item in prospects
                            if item.id == event.campaign_prospect_id
                        ),
                        f"Lead #{event.lead_id} (removed)",
                    ),
                    "Event": event.event_type.replace("_", " ").title(),
                    "Draft": f"#{event.email_draft_id}" if event.email_draft_id else "—",
                    "Notes": event.note or "—",
                    "Recorded via": event.origin.title(),
                }
                for event in events
            ],
            width="stretch",
            hide_index=True,
        )
    _render_suppressions(service, workspace_id)


def _render_suppressions(
    service: CampaignService,
    workspace_id: int,
) -> None:
    st.markdown("#### Global email suppression")
    st.caption(
        "Bounces and unsubscribes block new drafts and outreach in both workspaces. "
        "Reactivation is explicit and requires an audit reason."
    )
    try:
        records = service.list_suppressions(workspace_id)
    except DatabaseError as exc:
        logger.exception("Unable to load suppression records.")
        st.error(f"Suppression records could not be loaded: {exc}")
        return
    if not records:
        st.info("No suppression records were created in this workspace.")
        return
    for record in records:
        state = "Active" if record.is_active else "Reactivated"
        with st.expander(
            f"{_mask_email(record.normalized_email)} · {record.reason.title()} · {state}"
        ):
            st.caption(
                f"Recorded {record.created_at.strftime('%Y-%m-%d %H:%M UTC')} "
                f"from event #{record.source_event_id}."
            )
            if record.is_active:
                reason = st.text_input(
                    "Reason for reactivation",
                    max_chars=1000,
                    key=f"suppression_reason_{workspace_id}_{record.id}",
                )
                if st.button(
                    "Reactivate address",
                    key=f"reactivate_suppression_{workspace_id}_{record.id}",
                ):
                    try:
                        service.reactivate_suppression(
                            workspace_id,
                            record.id,
                            reason,
                        )
                        _notice_and_rerun(
                            "Suppression reactivated across workspaces; the reason was recorded."
                        )
                    except (DatabaseError, CampaignConflictError, ValueError) as exc:
                        st.error(f"Suppression could not be reactivated: {exc}")
            else:
                st.caption(
                    f"Reactivated {record.reactivated_at.strftime('%Y-%m-%d %H:%M UTC')}; "
                    f"reason: {record.reactivation_reason}"
                )


def _render_csv(
    outreach_service: OutreachService,
    workspace_id: int,
    campaign_id: int,
) -> None:
    st.subheader("Approved outreach export")
    st.caption(
        "Export contains approved subject/body content and company identifiers only; "
        "contact email, phone, and LinkedIn data are excluded."
    )
    if st.button(
        "Prepare approved outreach CSV",
        key=f"prepare_outreach_export_{workspace_id}_{campaign_id}",
    ):
        try:
            csv_data, row_count = outreach_service.export_approved_outreach(
                workspace_id,
                campaign_id,
            )
            st.session_state["campaign_export"] = (
                workspace_id,
                campaign_id,
                csv_data,
                row_count,
            )
        except (DatabaseError, CampaignNotFoundError, CampaignConflictError) as exc:
            logger.exception("Unable to prepare approved outreach export.")
            st.error(f"Export could not be prepared: {exc}")
    export = st.session_state.get("campaign_export")
    if (
        isinstance(export, tuple)
        and len(export) == 4
        and export[:2] == (workspace_id, campaign_id)
    ):
        st.download_button(
            "Download approved outreach CSV",
            data=export[2],
            file_name=f"campaign-{campaign_id}-approved-outreach.csv",
            mime="text/csv",
            key=f"download_outreach_{workspace_id}_{campaign_id}",
        )
        st.caption(f"{export[3]} approved row(s) included.")
        if not export[3]:
            st.info("No active, unsuppressed approved drafts are available to export.")

    st.divider()
    st.subheader("Import outreach outcomes")
    st.caption(
        "Expected columns: campaign_id, lead_id, event_type, occurred_at; "
        "optional columns: email_draft_id, note. Only manual outcome events are imported."
    )
    uploaded = st.file_uploader(
        "Choose an outcome CSV",
        type=("csv",),
        key=f"outreach_upload_{workspace_id}_{campaign_id}",
    )
    fingerprint = None
    if uploaded is not None:
        contents = uploaded.getvalue()
        fingerprint = hashlib.sha256(contents).hexdigest()
        if st.button(
            "Validate and preview outcomes",
            key=f"outreach_preview_{workspace_id}_{campaign_id}",
        ):
            try:
                preview = outreach_service.preview_outcome_csv(
                    workspace_id,
                    uploaded.name,
                    contents,
                )
                st.session_state["outreach_import_preview"] = preview
                st.session_state["outreach_import_context"] = (
                    workspace_id,
                    campaign_id,
                    fingerprint,
                )
            except ValueError as exc:
                st.error(str(exc))
    active_context = st.session_state.get("outreach_import_context")
    if uploaded is None or active_context != (workspace_id, campaign_id, fingerprint):
        st.session_state.pop("outreach_import_preview", None)
        st.session_state.pop("outreach_import_context", None)
        return
    preview = st.session_state.get("outreach_import_preview")
    if not isinstance(preview, OutreachImportPreview):
        st.info("Validate an outcome CSV to see its preview.")
        return
    st.markdown("#### Validation preview")
    metrics = st.columns(4)
    metrics[0].metric("Rows", preview.total_rows)
    metrics[1].metric("Ready", len(preview.candidates))
    metrics[2].metric("Duplicates", preview.duplicate_rows)
    metrics[3].metric("Rejected", preview.rejected_rows)
    st.dataframe(
        [
            {
                "Row": row.row_number,
                "Campaign": row.campaign_id or "—",
                "Lead": row.lead_id or "—",
                "Event": (row.event_type or "—").replace("_", " ").title(),
                "State": row.state.title(),
                "Errors": " | ".join(row.errors) or "—",
            }
            for row in preview.row_results
        ],
        width="stretch",
        hide_index=True,
    )
    confirm = st.checkbox(
        "I reviewed this preview and want to import the ready outcome rows.",
        key=f"outreach_import_confirm_{workspace_id}_{campaign_id}_{fingerprint}",
    )
    if st.button(
        "Import ready outcomes",
        disabled=not confirm or not preview.candidates,
        key=f"outreach_import_commit_{workspace_id}_{campaign_id}_{fingerprint}",
    ):
        try:
            summary = outreach_service.commit_outcome_csv(workspace_id, preview)
            st.success(
                f"Imported {summary.created_rows} event(s); "
                f"{summary.duplicate_rows} duplicate(s), "
                f"{summary.rejected_rows} rejected row(s)."
            )
            st.session_state.pop("outreach_import_preview", None)
            st.session_state.pop("outreach_import_context", None)
        except (DatabaseError, OutreachEventDuplicateError, ValueError) as exc:
            logger.exception("Outreach outcome import failed.")
            st.error(f"Outcome import failed; no rows were committed: {exc}")


def _render_draft_sources(draft: EmailDraft) -> None:
    if not draft.evidence:
        st.caption("No research findings were linked to this draft.")
        return
    st.markdown("**Supporting research evidence**")
    for evidence in draft.evidence:
        st.markdown(f"- {evidence.claim}")
        st.text(evidence.supporting_excerpt)
        st.link_button(
            "Open source",
            evidence.source_url,
            key=f"campaign_draft_source_{draft.id}_{evidence.id}",
        )


def _lead_label(leads, reports, lead_id: int) -> str:
    lead = next(item for item in leads if item.id == lead_id)
    report = reports[lead_id]
    score = report.fit.fit_score if report.fit.fit_score is not None else "Not scored"
    return (
        f"{lead.company_name} · {lead.contact_name or 'Company only'} · "
        f"{report.fit.qualification_status.replace('_', ' ').title()} · "
        f"ICP {score} / Evidence {report.evidence.confidence_score}"
    )


def _date_range(start: date | None, end: date | None) -> str:
    start_text = start.isoformat() if start else "Not set"
    end_text = end.isoformat() if end else "Not set"
    return f"{start_text} to {end_text}"


def _mask_email(value: str) -> str:
    local, separator, domain = value.partition("@")
    if not separator or not local:
        return "suppressed address"
    return f"{local[0]}***@{domain}"


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        for error in exc.errors()
    )


def _notice_and_rerun(message: str) -> None:
    st.session_state["campaigns_notice"] = message
    st.rerun()
