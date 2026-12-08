"""Campaign operations with workspace and ICP qualification enforcement."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from signaldesk.db.repositories.campaigns import CampaignRepository
from signaldesk.domain.campaigns import (
    Campaign,
    CampaignDraftAssociation,
    CampaignInput,
    CampaignOverview,
    CampaignProspect,
    CampaignSequence,
    SequenceConfiguration,
    SuppressionRecord,
)
from signaldesk.domain.errors import (
    CampaignConflictError,
    QualificationOverrideRequiredError,
)
from signaldesk.domain.outreach import OutreachEvent, OutreachEventInput
from signaldesk.services.scoring import ScoringService


class CampaignService:
    """Enforce campaign rules before delegating workspace-scoped persistence."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        scoring_service: ScoringService | None = None,
    ) -> None:
        self._repository = CampaignRepository(database_path)
        self._scoring = scoring_service or ScoringService(database_path)

    def create_campaign(self, workspace_id: int, campaign: CampaignInput) -> Campaign:
        return self._repository.create_campaign(workspace_id, campaign)

    def update_campaign(
        self,
        workspace_id: int,
        campaign_id: int,
        campaign: CampaignInput,
    ) -> Campaign:
        return self._repository.update_campaign(workspace_id, campaign_id, campaign)

    def get_campaign(self, workspace_id: int, campaign_id: int) -> Campaign:
        return self._repository.get_campaign(workspace_id, campaign_id)

    def list_campaigns(self, workspace_id: int) -> tuple[Campaign, ...]:
        return self._repository.list_campaigns(workspace_id)

    def get_overview(self, workspace_id: int, campaign_id: int) -> CampaignOverview:
        return self._repository.get_overview(workspace_id, campaign_id)

    def assign_prospect(
        self,
        workspace_id: int,
        campaign_id: int,
        lead_id: int,
        *,
        override_reason: str | None = None,
    ) -> CampaignProspect:
        report = self._scoring.get_scoring_report(workspace_id, lead_id)
        qualification = report.fit.qualification_status
        reason = " ".join(override_reason.split()) if override_reason else None
        if qualification != "qualified" and not reason:
            raise QualificationOverrideRequiredError(
                "A recorded reason is required to include a lead that is not qualified."
            )
        return self._repository.assign_prospect(
            workspace_id,
            campaign_id,
            lead_id,
            qualification_status=qualification,
            fit_score=report.fit.fit_score,
            evidence_confidence=report.evidence.confidence_score,
            override_reason=reason,
        )

    def remove_prospect(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
    ) -> CampaignProspect:
        return self._repository.remove_prospect(
            workspace_id,
            campaign_id,
            prospect_id,
        )

    def list_prospects(
        self,
        workspace_id: int,
        campaign_id: int,
        *,
        include_removed: bool = False,
    ) -> tuple[CampaignProspect, ...]:
        self._repository.get_campaign(workspace_id, campaign_id)
        return self._repository.list_prospects(
            workspace_id,
            campaign_id,
            include_removed=include_removed,
        )

    def get_sequence(self, workspace_id: int, campaign_id: int) -> CampaignSequence:
        return self._repository.get_sequence(workspace_id, campaign_id)

    def save_sequence(
        self,
        workspace_id: int,
        campaign_id: int,
        configuration: SequenceConfiguration,
    ) -> CampaignSequence:
        return self._repository.save_sequence(
            workspace_id,
            campaign_id,
            configuration,
        )

    def set_sequence_status(
        self,
        workspace_id: int,
        campaign_id: int,
        status: Literal["active", "paused", "completed"],
    ) -> CampaignSequence:
        return self._repository.set_sequence_status(
            workspace_id,
            campaign_id,
            status,
        )

    def associate_draft(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        sequence_step_id: int,
        email_draft_id: int,
    ) -> CampaignDraftAssociation:
        return self._repository.associate_draft(
            workspace_id,
            campaign_id,
            prospect_id,
            sequence_step_id,
            email_draft_id,
        )

    def approve_draft(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        association_id: int,
    ) -> CampaignDraftAssociation:
        return self._repository.approve_draft(
            workspace_id,
            campaign_id,
            prospect_id,
            association_id,
        )

    def reject_draft(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        association_id: int,
        reason: str,
    ) -> CampaignDraftAssociation:
        normalized_reason = " ".join(reason.split())
        if not normalized_reason:
            raise ValueError("A rejection reason is required.")
        if len(normalized_reason) > 1000:
            raise ValueError("Rejection reason must be 1,000 characters or fewer.")
        return self._repository.reject_draft(
            workspace_id,
            campaign_id,
            prospect_id,
            association_id,
            normalized_reason,
        )

    def list_draft_associations(
        self,
        workspace_id: int,
        campaign_id: int,
        *,
        prospect_id: int | None = None,
    ) -> tuple[CampaignDraftAssociation, ...]:
        self._repository.get_campaign(workspace_id, campaign_id)
        return self._repository.list_draft_associations(
            workspace_id,
            campaign_id,
            prospect_id=prospect_id,
        )

    def list_events(
        self,
        workspace_id: int,
        campaign_id: int,
        *,
        prospect_id: int | None = None,
    ) -> tuple[OutreachEvent, ...]:
        self._repository.get_campaign(workspace_id, campaign_id)
        return self._repository.get_events(
            workspace_id,
            campaign_id,
            prospect_id=prospect_id,
        )

    def list_suppressions(
        self,
        workspace_id: int,
        *,
        include_reactivated: bool = True,
    ) -> tuple[SuppressionRecord, ...]:
        return self._repository.list_suppressions(
            workspace_id,
            include_reactivated=include_reactivated,
        )

    def reactivate_suppression(
        self,
        workspace_id: int,
        suppression_id: int,
        reason: str,
    ) -> SuppressionRecord:
        normalized_reason = " ".join(reason.split())
        if not normalized_reason:
            raise ValueError("A reason is required to reactivate suppression.")
        if len(normalized_reason) > 1000:
            raise ValueError("Reactivation reason must be 1,000 characters or fewer.")
        return self._repository.reactivate_suppression(
            workspace_id,
            suppression_id,
            normalized_reason,
        )

    def record_manual_event(
        self,
        workspace_id: int,
        campaign_id: int,
        prospect_id: int,
        event: OutreachEventInput,
    ) -> OutreachEvent:
        if event.event_type in {
            "email_prepared",
            "email_approved",
            "email_exported",
        }:
            raise CampaignConflictError(
                "Preparation, approval, and export events are recorded by their explicit workflow actions."
            )
        return self._repository.record_event(
            workspace_id,
            campaign_id,
            prospect_id,
            event,
        )
