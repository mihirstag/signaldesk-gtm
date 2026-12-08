"""Validated filters and results for persisted-record analytics."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field, model_validator


class AnalyticsFilters(BaseModel):
    """Workspace, campaign, and optional inclusive date-range filters."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: int = Field(gt=0)
    campaign_id: int | None = Field(default=None, gt=0)
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def validate_date_range(self) -> AnalyticsFilters:
        if (self.start_date is None) != (self.end_date is None):
            raise ValueError("Both analytics dates must be supplied together.")
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("Analytics end date must not be before its start date.")
        return self


class AnalyticsMetrics(BaseModel):
    """Counts from the selected persisted dataset; rates are percentages."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_leads: int = Field(ge=0)
    qualified_leads: int = Field(ge=0)
    saved_email_drafts: int = Field(ge=0)
    manually_sent_events: int = Field(ge=0)
    reply_events: int = Field(ge=0)
    positive_reply_events: int = Field(ge=0)
    meetings_booked: int = Field(ge=0)
    bounce_events: int = Field(ge=0)
    qualification_threshold: int | None = Field(default=None, ge=0, le=100)
    contains_synthetic_records: bool

    @property
    def bounce_rate(self) -> float | None:
        return _percentage(self.bounce_events, self.manually_sent_events)

    @property
    def reply_rate(self) -> float | None:
        return _percentage(self.reply_events, self.manually_sent_events)

    @property
    def positive_reply_rate(self) -> float | None:
        return _percentage(self.positive_reply_events, self.manually_sent_events)


def _percentage(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator * 100
