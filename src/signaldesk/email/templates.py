"""Deterministic email generation from workspace context and selected evidence."""

from __future__ import annotations

from signaldesk.domain.email import EmailGenerationContext, GeneratedEmailDraft


def generate_template_draft(
    context: EmailGenerationContext,
    selected_evidence_ids: tuple[int, ...],
) -> GeneratedEmailDraft:
    """Create a concise, source-grounded draft without external services."""
    selected = tuple(
        evidence
        for evidence in context.evidence
        if evidence.id in selected_evidence_ids
    )
    if len(selected) != len(set(selected_evidence_ids)):
        raise ValueError("Selected evidence is not available for this lead.")

    if selected:
        observation = selected[0].claim
        evidence_ids = (selected[0].id,)
    else:
        observation = ""
        evidence_ids = ()
    subject_a, subject_b = compose_subject_lines(context, personalized=bool(selected))

    body = compose_email_body(
        context,
        observation=observation,
        generic_opening=f"I wanted to introduce {context.product_name}.",
    )
    return GeneratedEmailDraft(
        subject_a=subject_a,
        subject_b=subject_b,
        body=body,
        generation_method="template",
        model=None,
        evidence_ids=evidence_ids,
    )


def compose_subject_lines(
    context: EmailGenerationContext,
    *,
    personalized: bool,
) -> tuple[str, str]:
    """Create distinct factual subjects from local workspace and company data."""
    if personalized:
        return (
            f"{context.product_name} and {context.company_name}",
            f"A question for {context.company_name}",
        )
    return (
        f"A quick note about {context.product_name}",
        f"An introduction to {context.product_name}",
    )


def compose_email_body(
    context: EmailGenerationContext,
    *,
    observation: str,
    generic_opening: str,
) -> str:
    """Assemble verified and workspace-owned copy around a safe opening."""
    opening = (
        f"I noticed this information on your website: {observation}"
        if observation
        else generic_opening
    )
    return (
        f"Hi {context.contact_name if observation and context.contact_name else 'there'},\n\n"
        f"{opening}\n\n"
        f"{context.value_proposition}\n\n"
        "Would you be open to a brief conversation next week?\n\n"
        f"Best,\n{context.workspace_name}"
    )
