"""Domain errors surfaced by application services."""


class WorkspaceNotFoundError(LookupError):
    """Raised when a requested workspace does not exist."""


class WorkspaceContextError(ValueError):
    """Raised when the active workspace cannot be resolved or selected."""


class CompanyNotFoundError(LookupError):
    """Raised when a company is not available in the requested workspace."""


class CompanyWebsiteMissingError(ValueError):
    """Raised when a company has no website to research."""


class ResearchRunNotFoundError(LookupError):
    """Raised when a research run is unavailable in the requested workspace."""


class ContactNotFoundError(LookupError):
    """Raised when a contact does not exist for the requested company."""


class ContactCompanyConflictError(ValueError):
    """Raised when changing a contact's company would invalidate lead links."""


class LeadNotFoundError(LookupError):
    """Raised when a lead is not available in the requested workspace."""


class ICPConfigurationNotFoundError(LookupError):
    """Raised when a workspace has no active ICP configuration."""


class EmailDraftNotFoundError(LookupError):
    """Raised when an email draft is unavailable in the requested workspace."""


class EmailDraftNotEditableError(ValueError):
    """Raised when a non-draft email cannot be edited."""


class EmailEvidenceError(ValueError):
    """Raised when selected email evidence is not eligible for the lead."""


class EmailProviderUnavailableError(RuntimeError):
    """Raised when optional provider settings are not configured."""


class EmailProviderError(RuntimeError):
    """Raised when an optional provider fails or returns invalid content."""


class EmailSuppressedError(ValueError):
    """Raised when an email operation targets a suppressed address."""


class CampaignNotFoundError(LookupError):
    """Raised when a campaign is unavailable in the requested workspace."""


class CampaignProspectNotFoundError(LookupError):
    """Raised when a campaign prospect is unavailable in the requested workspace."""


class CampaignDraftNotFoundError(LookupError):
    """Raised when a campaign draft association is unavailable."""


class CampaignConflictError(ValueError):
    """Raised when a campaign operation conflicts with current state."""


class QualificationOverrideRequiredError(ValueError):
    """Raised when including an unqualified prospect requires a reason."""


class CampaignSequenceError(ValueError):
    """Raised when a sequence cannot make the requested state transition."""


class OutreachEventDuplicateError(ValueError):
    """Raised when an outreach event would duplicate an existing action."""


class OutreachImportError(ValueError):
    """Raised when an outreach CSV cannot be safely parsed or validated."""


class OutreachImportConflictError(ValueError):
    """Raised when outreach data changed after CSV validation."""


class DuplicateCompanyDomainError(ValueError):
    """Raised when a workspace already contains the normalized company domain."""


class DuplicateContactEmailError(ValueError):
    """Raised when a company already contains the normalized contact email."""


class DuplicateLeadError(ValueError):
    """Raised when the company/contact lead already exists in the workspace."""


class SimilarCompanyNameWarning(ValueError):
    """Raised when a similar company name needs explicit human review."""

    def __init__(self, names: tuple[str, ...]) -> None:
        self.names = names
        super().__init__("Similar company names already exist in this workspace.")


class ImportFileError(ValueError):
    """Raised when an uploaded CSV cannot be safely parsed or validated."""


class ImportConfirmationRequiredError(ValueError):
    """Raised when similar-company warnings have not been explicitly reviewed."""


class ImportConflictError(ValueError):
    """Raised when the database changed after an import preview was created."""
