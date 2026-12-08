"""Typed manual outreach event and CSV import records."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

OutreachEventType = Literal[
    "email_prepared",
    "email_approved",
    "email_exported",
    "email_sent",
    "reply_received",
    "positive_reply",
    "negative_reply",
    "bounce",
    "unsubscribe",
    "meeting_booked",
]


class _OutreachModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class OutreachEventInput(_OutreachModel):
    event_type: OutreachEventType
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    note: str | None = Field(default=None, max_length=2000)
    email_draft_id: int | None = Field(default=None, gt=0)

    @field_validator("occurred_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Event timestamps must include a timezone.")
        return value.astimezone(timezone.utc)

    @field_validator("note")
    @classmethod
    def normalize_note(cls, value: str | None) -> str | None:
        normalized = " ".join(value.split()) if value is not None else None
        return normalized or None


class OutreachEvent(_OutreachModel):
    id: int
    workspace_id: int
    campaign_id: int
    campaign_prospect_id: int
    lead_id: int
    contact_id: int | None
    email_draft_id: int | None
    event_type: OutreachEventType
    occurred_at: datetime
    recorded_at: datetime
    note: str | None
    origin: Literal["manual", "import"]


class OutreachImportRow(_OutreachModel):
    row_number: int = Field(ge=1)
    campaign_id: int = Field(gt=0)
    lead_id: int = Field(gt=0)
    event_type: OutreachEventType
    occurred_at: datetime
    email_draft_id: int | None = Field(default=None, gt=0)
    note: str | None = Field(default=None, max_length=2000)


class OutreachImportRowResult(_OutreachModel):
    row_number: int
    state: Literal["ready", "duplicate", "rejected"]
    campaign_id: int | None
    lead_id: int | None
    event_type: str | None
    errors: tuple[str, ...] = ()


class OutreachImportCandidate(_OutreachModel):
    campaign_prospect_id: int
    row: OutreachImportRow
    event_fingerprint: str


class OutreachImportPreview(_OutreachModel):
    workspace_id: int
    filename: str
    fingerprint: str
    total_rows: int
    valid_rows: int
    duplicate_rows: int
    rejected_rows: int
    candidates: tuple[OutreachImportCandidate, ...]
    row_results: tuple[OutreachImportRowResult, ...]


class OutreachImportSummary(_OutreachModel):
    batch_id: int
    filename: str
    total_rows: int
    valid_rows: int
    created_rows: int
    duplicate_rows: int
    rejected_rows: int


class ApprovedOutreachRow(_OutreachModel):
    campaign_name: str
    company_name: str
    campaign_id: int
    campaign_prospect_id: int
    lead_id: int
    email_draft_id: int
    subject_a: str
    subject_b: str
    body: str
    approved_at: datetime
