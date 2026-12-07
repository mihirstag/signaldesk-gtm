"""Use cases and workspace-scoped validation for company/contact/lead records."""

from pathlib import Path
from typing import Literal

from signaldesk.db.repositories.leads import LeadRepository
from signaldesk.domain.errors import (
    DuplicateCompanyDomainError,
    SimilarCompanyNameWarning,
)
from signaldesk.domain.leads import (
    Company,
    CompanyInput,
    Contact,
    ContactInput,
    Lead,
    LeadInput,
)


class LeadService:
    """Validate prospect-management operations before repository persistence."""

    def __init__(self, database_path: Path | str) -> None:
        self._repository = LeadRepository(database_path)

    def create_company(
        self,
        workspace_id: int,
        company: CompanyInput,
        *,
        allow_similar_name: bool = False,
        is_synthetic: bool = False,
    ) -> Company:
        self._check_company_duplicates(
            workspace_id,
            company,
            allow_similar_name=allow_similar_name,
        )
        return self._repository.create_company(
            workspace_id,
            company,
            is_synthetic=is_synthetic,
        )

    def update_company(
        self,
        workspace_id: int,
        company_id: int,
        company: CompanyInput,
        *,
        allow_similar_name: bool = False,
    ) -> Company:
        self._repository.get_company(workspace_id, company_id)
        self._check_company_duplicates(
            workspace_id,
            company,
            exclude_company_id=company_id,
            allow_similar_name=allow_similar_name,
        )
        return self._repository.update_company(workspace_id, company_id, company)

    def get_company(self, workspace_id: int, company_id: int) -> Company:
        return self._repository.get_company(workspace_id, company_id)

    def list_companies(
        self,
        workspace_id: int,
        *,
        search: str = "",
        industry: str | None = None,
        country: str | None = None,
        sort_by: Literal["name", "industry", "country", "created_at"] = "name",
        descending: bool = False,
    ) -> tuple[Company, ...]:
        return self._repository.list_companies(
            workspace_id,
            search=search,
            industry=industry,
            country=country,
            sort_by=sort_by,
            descending=descending,
        )

    def create_contact(
        self,
        workspace_id: int,
        company_id: int,
        contact: ContactInput,
    ) -> Contact:
        return self._repository.create_contact(workspace_id, company_id, contact)

    def update_contact(
        self,
        workspace_id: int,
        contact_id: int,
        company_id: int,
        contact: ContactInput,
    ) -> Contact:
        return self._repository.update_contact(
            workspace_id,
            contact_id,
            company_id,
            contact,
        )

    def get_contact(self, workspace_id: int, contact_id: int) -> Contact:
        return self._repository.get_contact(workspace_id, contact_id)

    def list_contacts(
        self,
        workspace_id: int,
        *,
        search: str = "",
        company_id: int | None = None,
        sort_by: Literal["full_name", "job_title", "created_at"] = "full_name",
        descending: bool = False,
    ) -> tuple[Contact, ...]:
        return self._repository.list_contacts(
            workspace_id,
            search=search,
            company_id=company_id,
            sort_by=sort_by,
            descending=descending,
        )

    def create_lead(self, workspace_id: int, lead: LeadInput) -> Lead:
        return self._repository.create_lead(workspace_id, lead)

    def update_lead(
        self,
        workspace_id: int,
        lead_id: int,
        lead: LeadInput,
    ) -> Lead:
        return self._repository.update_lead(workspace_id, lead_id, lead)

    def get_lead(self, workspace_id: int, lead_id: int) -> Lead:
        return self._repository.get_lead(workspace_id, lead_id)

    def list_leads(
        self,
        workspace_id: int,
        *,
        search: str = "",
        source: Literal["manual", "csv", "synthetic_demo"] | None = None,
        company_id: int | None = None,
        sort_by: Literal[
            "company_name", "contact_name", "source", "created_at"
        ] = "created_at",
        descending: bool = True,
    ) -> tuple[Lead, ...]:
        return self._repository.list_leads(
            workspace_id,
            search=search,
            source=source,
            company_id=company_id,
            sort_by=sort_by,
            descending=descending,
        )

    def _check_company_duplicates(
        self,
        workspace_id: int,
        company: CompanyInput,
        *,
        exclude_company_id: int | None = None,
        allow_similar_name: bool,
    ) -> None:
        if company.normalized_domain is not None:
            existing = self._repository.get_company_by_domain(
                workspace_id,
                company.normalized_domain,
            )
            if existing is not None and existing.id != exclude_company_id:
                raise DuplicateCompanyDomainError(
                    f"A company with domain {company.normalized_domain} already "
                    "exists in this workspace."
                )

        matches = self._repository.find_company_name_matches(
            workspace_id,
            company.name,
            exclude_company_id=exclude_company_id,
        )
        if matches and not allow_similar_name:
            raise SimilarCompanyNameWarning(tuple(match.name for match in matches))
