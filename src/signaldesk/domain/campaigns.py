"""Typed campaign, prospect, sequence, and campaign-draft records."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CampaignStatus = Literal["draft", "active", "paused", "completed"]
QualificationStatus = Literal["qualified", "not_qualified", "not_scored"]
SequenceStatus = Literal["draft", "active", "paused", "completed"]
SequenceStepType = Literal["initial", "follow_up_1", "follow_up_2"]
CampaignDraftStatus = Literal["pending", "approved", "rejected"]
OutreachStatus = Literal[
    "draft",
    "approved",
    "sent",
    "replied",
    "positive_reply",
    "negative_reply",
    "bounced",
    "meeting_booked",
    "unsubscribed",
]


class _CampaignModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class CampaignInput(_CampaignModel):
    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    status: CampaignStatus = "draft"
    start_date: date | None = None
    end_date: date | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = " ".join(value.split())
        if not normalized:
            raise ValueError("Campaign name must not be blank.")
        return normalized

    @field_validator("description")
    @classmethod
    def normalize_description(cls, value: str | None) -> str | None:
        normalized = " ".join(value.split()) if value is not None else None
        return normalized or None

    @model_validator(mode="after")
    def validate_dates(self) -> CampaignInput:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Campaign end date must not be before its start date.")
        return self


class Campaign(_CampaignModel):
    id: int
    workspace_id: int
    name: str
    description: str | None
    status: CampaignStatus
    start_date: date | None
    end_date: date | None
    created_at: datetime
    updated_at: datetime


class CampaignProspect(_CampaignModel):
    id: int
    workspace_id: int
    campaign_id: int
    lead_id: int
    company_id: int
    contact_id: int | None
    company_name: str
    contact_name: str | None
    qualification_status: QualificationStatus
    outreach_status: OutreachStatus
    fit_score: int | None
    evidence_confidence: int
    override_reason: str | None
    assigned_at: datetime
    removed_at: datetime | None


class SequenceStepInput(_CampaignModel):
    step_type: SequenceStepType
    step_number: int = Field(ge=1, le=3)
    delay_days: int = Field(ge=0, le=365)


class SequenceConfiguration(_CampaignModel):
    steps: tuple[SequenceStepInput, ...] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def validate_order(self) -> SequenceConfiguration:
        expected = ("initial", "follow_up_1", "follow_up_2")
        for index, (step, step_type) in enumerate(zip(self.steps, expected)):
            if step.step_number != index + 1 or step.step_type != step_type:
                raise ValueError("Sequence steps must be initial, follow-up 1, follow-up 2.")
            if index == 0 and step.delay_days != 0:
                raise ValueError("The initial outreach delay must be zero days.")
            if index > 0 and step.delay_days < 1:
                raise ValueError("Follow-up delays must be at least one day.")
        return self


class SequenceStep(_CampaignModel):
    id: int
    sequence_id: int
    workspace_id: int
    campaign_id: int
    step_number: int
    step_type: SequenceStepType
    delay_days: int
    updated_at: datetime


class CampaignSequence(_CampaignModel):
    id: int
    workspace_id: int
    campaign_id: int
    status: SequenceStatus
    updated_at: datetime
    steps: tuple[SequenceStep, ...]


class CampaignDraftAssociation(_CampaignModel):
    id: int
    workspace_id: int
    campaign_id: int
    campaign_prospect_id: int
    lead_id: int
    sequence_step_id: int
    email_draft_id: int
    approval_status: CampaignDraftStatus
    subject_a: str
    subject_b: str
    body: str
    associated_at: datetime
    approved_at: datetime | None
    rejected_at: datetime | None
    rejection_reason: str | None


class CampaignOverview(_CampaignModel):
    campaign: Campaign
    active_prospects: int
    qualified_prospects: int
    overridden_prospects: int
    approved_drafts: int
    sent_events: int
    replies: int
    meetings: int


class SuppressionRecord(_CampaignModel):
    id: int
    normalized_email: str
    reason: Literal["bounce", "unsubscribe"]
    source_workspace_id: int | None
    source_event_id: int | None
    created_at: datetime
    reactivated_at: datetime | None
    reactivation_reason: str | None

    @property
    def is_active(self) -> bool:
        return self.reactivated_at is None
