"""Validated company, contact, lead, and CSV-import domain models."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from signaldesk.domain.lead_validation import (
    normalize_company_name,
    normalize_email,
    normalize_linkedin_url,
    normalize_website_url,
)


class _InputModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )


class CompanyInput(_InputModel):
    name: str = Field(min_length=1, max_length=200)
    website_url: str | None = Field(default=None, max_length=2048)
    industry: str | None = Field(default=None, max_length=120)
    country: str | None = Field(default=None, max_length=120)
    city: str | None = Field(default=None, max_length=120)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("website_url")
    @classmethod
    def validate_website_url(cls, value: str | None) -> str | None:
        return normalize_website_url(value)[0]

    @field_validator("industry", "country", "city", "description")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return value or None

    @property
    def normalized_name(self) -> str:
        return normalize_company_name(self.name)

    @property
    def normalized_domain(self) -> str | None:
        return normalize_website_url(self.website_url)[1]


class ContactInput(_InputModel):
    first_name: str = Field(default="", max_length=100)
    last_name: str = Field(default="", max_length=100)
    full_name: str = Field(default="", min_length=1, max_length=200)
    job_title: str | None = Field(default=None, max_length=160)
    department: str | None = Field(default=None, max_length=120)
    email: str | None = Field(default=None, max_length=254)
    phone: str | None = Field(default=None, max_length=80)
    linkedin_url: str | None = Field(default=None, max_length=2048)

    @field_validator("job_title", "department", "phone")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str | None) -> str | None:
        return normalize_email(value)[0]

    @field_validator("linkedin_url")
    @classmethod
    def validate_linkedin_url(cls, value: str | None) -> str | None:
        return normalize_linkedin_url(value)

    @model_validator(mode="before")
    @classmethod
    def normalize_full_name(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value

        normalized = value.copy()
        explicit_name = normalized.get("full_name")
        if isinstance(explicit_name, str) and explicit_name.strip():
            normalized["full_name"] = " ".join(explicit_name.split())
            return normalized

        name_parts = (
            normalized.get("first_name"),
            normalized.get("last_name"),
        )
        normalized["full_name"] = " ".join(
            part.strip()
            for part in name_parts
            if isinstance(part, str) and part.strip()
        )
        return normalized

    @property
    def email_key(self) -> str | None:
        return normalize_email(self.email)[1]


class LeadInput(_InputModel):
    company_id: int = Field(gt=0)
    contact_id: int | None = Field(default=None, gt=0)
    source: Literal["manual", "csv", "synthetic_demo"] = "manual"
    source_detail: str | None = Field(default=None, max_length=4096)

    @field_validator("source_detail")
    @classmethod
    def normalize_source_detail(cls, value: str | None) -> str | None:
        return value or None


class Company(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    workspace_id: int
    name: str
    normalized_name: str
    website_url: str | None
    normalized_domain: str | None
    industry: str | None
    country: str | None
    city: str | None
    description: str | None
    is_synthetic: bool
    created_at: datetime
    updated_at: datetime


class Contact(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    company_id: int
    company_name: str
    first_name: str
    last_name: str
    full_name: str
    job_title: str | None
    department: str | None
    email: str | None
    normalized_email: str | None
    phone: str | None
    linkedin_url: str | None
    created_at: datetime
    updated_at: datetime


class Lead(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    workspace_id: int
    company_id: int
    contact_id: int | None
    source: Literal["manual", "csv", "synthetic_demo"]
    source_detail: str | None
    company_name: str
    contact_name: str | None
    company_domain: str | None
    created_at: datetime
    updated_at: datetime


class CompanyNameMatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    company_id: int
    name: str
    normalized_domain: str | None
    similarity: float = Field(ge=0, le=1)


class ImportCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    row_number: int = Field(ge=2)
    company: CompanyInput
    contact: ContactInput | None
    source_url: str | None
    notes: str | None
    warnings: tuple[str, ...] = ()


class ImportRowResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    row_number: int = Field(ge=2)
    state: Literal["valid", "warning", "duplicate", "rejected"]
    company_name: str | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class ImportPreview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    workspace_id: int
    filename: str
    total_rows: int = Field(ge=0)
    valid_rows: int = Field(ge=0)
    duplicate_rows: int = Field(ge=0)
    rejected_rows: int = Field(ge=0)
    candidates: tuple[ImportCandidate, ...]
    row_results: tuple[ImportRowResult, ...]


class ImportSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    batch_id: int
    filename: str
    total_rows: int
    valid_rows: int
    created_companies: int
    created_contacts: int
    created_leads: int
    duplicate_rows: int
    rejected_rows: int


class ImportBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: int
    workspace_id: int
    filename: str
    total_rows: int
    valid_rows: int
    created_rows: int
    duplicate_rows: int
    rejected_rows: int
    created_at: datetime
