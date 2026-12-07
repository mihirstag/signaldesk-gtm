"""Validated workspace models and initial editable profile defaults."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class WorkspaceProfile(BaseModel):
    """Editable business and product profile fields for a workspace."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        str_strip_whitespace=True,
    )

    name: str = Field(min_length=1, max_length=120)
    company_name: str = Field(min_length=1, max_length=160)
    product_name: str = Field(min_length=1, max_length=160)
    target_customer_summary: str = Field(min_length=1, max_length=1000)
    value_proposition: str = Field(min_length=1, max_length=2000)
    geography_summary: str = Field(min_length=1, max_length=500)


class WorkspaceSeed(WorkspaceProfile):
    """Stable slug plus a default editable profile used for idempotent seeding."""

    slug: Literal["general-machines", "silicon-bricks"]


class Workspace(WorkspaceProfile):
    """Persisted workspace with stable identity and timestamps."""

    id: int
    slug: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


INITIAL_WORKSPACE_PROFILES: tuple[WorkspaceSeed, ...] = (
    WorkspaceSeed(
        slug="general-machines",
        name="General Machines - StoreScore",
        company_name="General Machines",
        product_name="StoreScore",
        target_customer_summary=(
            "Online store owners, e-commerce businesses, and AI teams working on "
            "shopping agents and commerce."
        ),
        value_proposition=(
            "StoreScore shows store owners what an AI agent sees when attempting "
            "to purchase from their store."
        ),
        geography_summary="Not specified in the supplied product context.",
    ),
    WorkspaceSeed(
        slug="silicon-bricks",
        name="Silicon Bricks",
        company_name="Silicon Bricks",
        product_name="3D models from building drawings",
        target_customer_summary=(
            "Property developers, mall operators, and contractors."
        ),
        value_proposition=(
            "A first 3D render of the customer's project in 24 hours, free."
        ),
        geography_summary="India and Thailand.",
    ),
)
