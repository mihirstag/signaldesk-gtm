"""Typed email generation inputs, outputs, and persisted drafts."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

GenerationMethod = Literal["template", "openai"]
DraftStatus = Literal["draft", "approved"]


class _EmailModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class EmailEvidence(_EmailModel):
    id: int = Field(gt=0)
    claim: str = Field(min_length=1, max_length=1000)
    supporting_excerpt: str = Field(min_length=1, max_length=2000)
    source_url: str = Field(min_length=1, max_length=2048)
    retrieved_at: datetime


class EmailGenerationContext(_EmailModel):
    workspace_id: int = Field(gt=0)
    workspace_slug: str = Field(min_length=1, max_length=80)
    workspace_name: str = Field(min_length=1, max_length=120)
    company_name: str = Field(min_length=1, max_length=200)
    contact_name: str | None = Field(default=None, max_length=200)
    product_name: str = Field(min_length=1, max_length=160)
    value_proposition: str = Field(min_length=1, max_length=2000)
    evidence: tuple[EmailEvidence, ...]


class OpenAIEmailEvidence(_EmailModel):
    id: int = Field(gt=0)
    claim: str = Field(min_length=1, max_length=1000)


class OpenAIEmailPrompt(_EmailModel):
    product_name: str = Field(min_length=1, max_length=160)
    value_proposition: str = Field(min_length=1, max_length=2000)
    evidence: tuple[OpenAIEmailEvidence, ...] = Field(max_length=5)


class OpenAIEmailContent(_EmailModel):
    observation: str = Field(max_length=1000)
    evidence_ids: tuple[int, ...] = Field(max_length=1)

    @field_validator("observation")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        return " ".join(value.split())

    @model_validator(mode="after")
    def validate_evidence_ids(self) -> OpenAIEmailContent:
        if any(evidence_id <= 0 for evidence_id in self.evidence_ids):
            raise ValueError("Evidence IDs must be positive integers.")
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("Evidence IDs must not contain duplicates.")
        return self


class GeneratedEmailDraft(_EmailModel):
    subject_a: str = Field(min_length=1, max_length=200)
    subject_b: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=8000)
    generation_method: GenerationMethod
    model: str | None = Field(default=None, max_length=120)
    evidence_ids: tuple[int, ...] = Field(max_length=50)

    @field_validator("subject_a", "subject_b", "body")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Generated email content must not be blank.")
        return normalized

    @field_validator("evidence_ids")
    @classmethod
    def validate_evidence_ids(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if any(evidence_id <= 0 for evidence_id in value):
            raise ValueError("Evidence IDs must be positive integers.")
        if len(value) != len(set(value)):
            raise ValueError("Evidence IDs must not contain duplicates.")
        return value

    @model_validator(mode="after")
    def validate_generation_metadata(self) -> GeneratedEmailDraft:
        if self.subject_a.casefold() == self.subject_b.casefold():
            raise ValueError("Subject alternatives must be different.")
        if self.generation_method == "template" and self.model is not None:
            raise ValueError("Template drafts must not identify an LLM model.")
        if self.generation_method == "openai" and not self.model:
            raise ValueError("OpenAI drafts must identify the configured model.")
        return self


class EmailDraftEdit(_EmailModel):
    subject_a: str = Field(min_length=1, max_length=200)
    subject_b: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=8000)

    @field_validator("subject_a", "subject_b", "body")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Email content must not be blank.")
        return normalized

    @model_validator(mode="after")
    def validate_subject_alternatives(self) -> EmailDraftEdit:
        if self.subject_a.casefold() == self.subject_b.casefold():
            raise ValueError("Subject alternatives must be different.")
        return self


class EmailDraft(_EmailModel):
    id: int
    workspace_id: int
    lead_id: int
    company_name: str
    contact_name: str | None
    subject_a: str
    subject_b: str
    body: str
    generation_method: GenerationMethod
    model: str | None
    status: DraftStatus
    created_at: datetime
    updated_at: datetime
    approved_at: datetime | None
    evidence: tuple[EmailEvidence, ...]
