"""Email generation, evidence validation, and draft persistence use cases."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Sequence

from signaldesk.db.repositories.email_drafts import EmailDraftRepository
from signaldesk.domain.email import (
    EmailDraft,
    EmailDraftEdit,
    EmailEvidence,
    EmailGenerationContext,
    GeneratedEmailDraft,
    OpenAIEmailContent,
    OpenAIEmailEvidence,
    OpenAIEmailPrompt,
)
from signaldesk.domain.errors import (
    EmailEvidenceError,
    EmailProviderUnavailableError,
)
from signaldesk.email.providers import EmailProvider
from signaldesk.email.templates import (
    compose_email_body,
    compose_subject_lines,
    generate_template_draft,
)

GenerationMode = Literal["template", "openai"]


class EmailService:
    """Generate evidence-grounded drafts without sending or storing secrets."""

    def __init__(
        self,
        database_path: Path | str,
        *,
        openai_api_key: str | None = None,
        openai_model: str | None = None,
        provider: EmailProvider | None = None,
    ) -> None:
        self._repository = EmailDraftRepository(database_path)
        self._openai_api_key_configured = bool(openai_api_key and openai_api_key.strip())
        self._openai_model = openai_model.strip() if openai_model else None
        self._provider = provider
        if self._provider is None and self._openai_api_key_configured and self._openai_model:
            from signaldesk.email.providers import OpenAIResponsesAdapter

            self._provider = OpenAIResponsesAdapter(
                openai_api_key or "",
                self._openai_model,
            )

    @property
    def openai_unavailable_reason(self) -> str | None:
        if not self._openai_api_key_configured:
            return "Set OPENAI_API_KEY to enable OpenAI mode."
        if not self._openai_model:
            return "Set OPENAI_MODEL to enable OpenAI mode."
        if self._provider is None:
            return "The OpenAI provider is not available."
        return None

    def generate(
        self,
        workspace_id: int,
        lead_id: int,
        selected_evidence_ids: Sequence[int],
        *,
        mode: GenerationMode,
    ) -> GeneratedEmailDraft:
        """Generate with an explicitly chosen mode and validate all evidence links."""
        self._repository.ensure_lead_not_suppressed(workspace_id, lead_id)
        context = self._repository.get_generation_context(workspace_id, lead_id)
        selected_ids = tuple(selected_evidence_ids)
        if len(selected_ids) != len(set(selected_ids)):
            raise EmailEvidenceError("Selected evidence IDs must not contain duplicates.")
        if mode == "openai" and len(selected_ids) > 5:
            raise EmailEvidenceError(
                "OpenAI mode accepts at most five selected findings per request."
            )
        available = {evidence.id: evidence for evidence in context.evidence}
        if not set(selected_ids).issubset(available):
            raise EmailEvidenceError(
                "Only fetched, source-backed findings for this lead's company can be selected."
            )

        if mode == "template":
            return generate_template_draft(context, selected_ids)
        if mode != "openai":
            raise ValueError(f"Unsupported email generation mode: {mode}")

        if self._provider is None:
            raise EmailProviderUnavailableError(
                self.openai_unavailable_reason
                or "Configure OPENAI_API_KEY and OPENAI_MODEL to enable OpenAI mode."
            )

        prompt = OpenAIEmailPrompt(
            product_name=context.product_name,
            value_proposition=context.value_proposition,
            evidence=tuple(
                OpenAIEmailEvidence(
                    id=evidence.id,
                    claim=evidence.claim,
                )
                for evidence in context.evidence
                if evidence.id in selected_ids
            ),
        )
        generated = self._provider.generate(prompt)
        self._validate_provider_evidence(generated, available, selected_ids)
        observation = (
            available[generated.evidence_ids[0]].claim
            if generated.evidence_ids
            else ""
        )
        subject_a, subject_b = compose_subject_lines(
            context,
            personalized=bool(generated.evidence_ids),
        )
        return GeneratedEmailDraft(
            subject_a=subject_a,
            subject_b=subject_b,
            body=compose_email_body(
                context,
                observation=observation,
                generic_opening=f"I wanted to introduce {context.product_name}.",
            ),
            generation_method="openai",
            model=self._openai_model,
            evidence_ids=generated.evidence_ids,
        )

    def save_draft(
        self,
        workspace_id: int,
        lead_id: int,
        draft: GeneratedEmailDraft,
        supplied_evidence_ids: Sequence[int],
    ) -> EmailDraft:
        """Persist a generated preview and only its exact validated evidence links."""
        return self._repository.create_draft(
            workspace_id,
            lead_id,
            draft,
            supplied_evidence_ids,
        )

    def get_generation_context(
        self,
        workspace_id: int,
        lead_id: int,
    ) -> EmailGenerationContext:
        """Return workspace-safe company context and eligible source-backed evidence."""
        return self._repository.get_generation_context(workspace_id, lead_id)

    def edit_draft(
        self,
        workspace_id: int,
        draft_id: int,
        content: EmailDraftEdit,
    ) -> EmailDraft:
        """Save user edits while preserving method and evidence provenance."""
        return self._repository.update_draft(workspace_id, draft_id, content)

    def get_draft(self, workspace_id: int, draft_id: int) -> EmailDraft:
        return self._repository.get_draft(workspace_id, draft_id)

    def list_drafts(
        self,
        workspace_id: int,
        *,
        lead_id: int | None = None,
    ) -> tuple[EmailDraft, ...]:
        return self._repository.list_drafts(workspace_id, lead_id=lead_id)

    @staticmethod
    def _validate_provider_evidence(
        generated: OpenAIEmailContent,
        available: dict[int, EmailEvidence],
        selected_ids: tuple[int, ...],
    ) -> None:
        referenced = set(generated.evidence_ids)
        if not referenced.issubset(set(selected_ids)):
            raise EmailEvidenceError(
                "The provider referenced evidence that was not supplied to it."
            )
        if len(referenced) > 1:
            raise EmailEvidenceError(
                "The provider may support an observation with only one selected finding."
            )
        if referenced:
            expected_claim = available[next(iter(referenced))].claim
            if generated.observation != expected_claim:
                raise EmailEvidenceError(
                    "The provider observation must exactly match its selected source-backed finding."
                )
        elif generated.observation:
            raise EmailEvidenceError(
                "A company-specific provider observation requires a selected evidence ID."
            )
