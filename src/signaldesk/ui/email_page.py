"""Email Studio for evidence selection, draft generation, and review."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Sequence

import streamlit as st
from pydantic import ValidationError

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.email import (
    DraftStatus,
    EmailDraft,
    EmailDraftEdit,
    EmailEvidence,
    GeneratedEmailDraft,
    GenerationMethod,
)
from signaldesk.domain.errors import (
    EmailDraftNotEditableError,
    EmailDraftNotFoundError,
    EmailEvidenceError,
    EmailSuppressedError,
    EmailProviderError,
    EmailProviderUnavailableError,
    LeadNotFoundError,
)
from signaldesk.services.email import EmailService
from signaldesk.services.leads import LeadService

logger = logging.getLogger("signaldesk.ui.email")


@dataclass(frozen=True, slots=True)
class _DraftEditorState:
    draft_id: int | None
    subject_a: str
    subject_b: str
    body: str
    generation_method: GenerationMethod
    model: str | None
    evidence_ids: tuple[int, ...]
    supplied_evidence_ids: tuple[int, ...]
    status: DraftStatus
    created_at: datetime | None


def render_email_page(
    email_service: EmailService,
    lead_service: LeadService,
    workspace_id: int,
    workspace_name: str,
) -> None:
    """Render the active workspace's email draft workflow; never send email."""
    notice = st.session_state.pop("email_studio_notice", None)
    if isinstance(notice, str):
        st.success(notice)
    st.caption(f"Workspace: {workspace_name}")
    st.info("Email Studio creates and saves drafts only. It never sends email.")

    try:
        companies = lead_service.list_companies(workspace_id)
    except DatabaseError as exc:
        logger.exception("Unable to load Email Studio companies.")
        st.error(f"Companies could not be loaded: {exc}")
        return
    if not companies:
        st.info("Create a company and lead in the Leads section to draft an email.")
        return

    company_id = st.selectbox(
        "Company",
        options=[company.id for company in companies],
        format_func=lambda value: next(
            company.name for company in companies if company.id == value
        ),
        key=f"email_company_{workspace_id}",
    )
    try:
        leads = lead_service.list_leads(workspace_id, company_id=company_id)
    except DatabaseError as exc:
        logger.exception("Unable to load Email Studio leads.")
        st.error(f"Leads could not be loaded: {exc}")
        return
    if not leads:
        st.info("This company has no leads yet. Add a lead in the Leads section.")
        return

    lead_id = st.selectbox(
        "Lead or contact",
        options=[lead.id for lead in leads],
        format_func=lambda value: next(
            f"{lead.contact_name or 'Company-only lead'} · {lead.company_name}"
            for lead in leads
            if lead.id == value
        ),
        key=f"email_lead_{workspace_id}_{company_id}",
    )
    try:
        context = email_service.get_generation_context(workspace_id, lead_id)
        saved_drafts = email_service.list_drafts(workspace_id, lead_id=lead_id)
    except (DatabaseError, LeadNotFoundError) as exc:
        logger.exception("Unable to load Email Studio lead details.")
        st.error(f"Lead details could not be loaded: {exc}")
        return

    editor_key = f"email_editor_{workspace_id}_{lead_id}"
    st.subheader("Research evidence")
    if context.evidence:
        evidence_options = [evidence.id for evidence in context.evidence]
        selected_ids = st.multiselect(
            "Select source-backed facts for this draft",
            options=evidence_options,
            format_func=lambda value: next(
                f"#{evidence.id} · {evidence.claim}"
                for evidence in context.evidence
                if evidence.id == value
            ),
            key=f"email_evidence_{workspace_id}_{lead_id}",
        )
        for evidence in context.evidence:
            with st.expander(f"Evidence #{evidence.id} · {evidence.claim}"):
                st.text(evidence.supporting_excerpt)
                st.link_button(
                    "Open source",
                    evidence.source_url,
                    key=f"email_evidence_source_{workspace_id}_{lead_id}_{evidence.id}",
                )
                st.caption(
                    f"Retrieved {evidence.retrieved_at.strftime('%Y-%m-%d %H:%M UTC')}"
                )
    else:
        selected_ids = []
        st.info(
            "No eligible source-backed findings are available. A generic "
            "non-personalized draft is still available."
        )

    st.subheader("Generate a draft")
    if email_service.openai_unavailable_reason:
        st.info(
            "OpenAI mode is unavailable: "
            f"{email_service.openai_unavailable_reason} Template mode remains available."
        )
    mode = st.radio(
        "Generation mode",
        options=("Template", "OpenAI API"),
        horizontal=True,
        key=f"email_generation_mode_{workspace_id}_{lead_id}",
    )
    if st.button(
        "Generate email",
        type="primary",
        key=f"generate_email_{workspace_id}_{lead_id}",
    ):
        try:
            generated = email_service.generate(
                workspace_id,
                lead_id,
                selected_ids,
                mode="template" if mode == "Template" else "openai",
            )
        except EmailProviderUnavailableError as exc:
            st.error(str(exc))
        except (EmailProviderError, EmailEvidenceError, EmailSuppressedError) as exc:
            st.error(str(exc))
        except (DatabaseError, LeadNotFoundError) as exc:
            logger.exception("Unable to generate an email draft.")
            st.error(f"Draft generation could not load its inputs: {exc}")
        except ValidationError as exc:
            st.error(_validation_message(exc))
        else:
            _set_editor_state(
                editor_key,
                _DraftEditorState(
                    draft_id=None,
                    subject_a=generated.subject_a,
                    subject_b=generated.subject_b,
                    body=generated.body,
                    generation_method=generated.generation_method,
                    model=generated.model,
                    evidence_ids=generated.evidence_ids,
                    supplied_evidence_ids=tuple(selected_ids),
                    status="draft",
                    created_at=None,
                ),
            )

    if saved_drafts:
        st.subheader("Saved drafts")
        selected_draft_id = st.selectbox(
            "Open saved draft",
            options=[draft.id for draft in saved_drafts],
            format_func=lambda value: next(
                _draft_label(draft)
                for draft in saved_drafts
                if draft.id == value
            ),
            key=f"saved_email_draft_{workspace_id}_{lead_id}",
        )
        if st.button(
            "Load selected draft",
            key=f"load_email_draft_{workspace_id}_{lead_id}",
        ):
            try:
                draft = email_service.get_draft(workspace_id, selected_draft_id)
            except (DatabaseError, EmailDraftNotFoundError) as exc:
                logger.exception("Unable to load the selected email draft.")
                st.error(f"Draft could not be loaded: {exc}")
            else:
                _set_editor_state(editor_key, _editor_state_from_draft(draft))

    editor = st.session_state.get(editor_key)
    if not isinstance(editor, _DraftEditorState):
        return

    st.divider()
    st.subheader("Preview and edit")
    st.caption(
        f"Generation method: {editor.generation_method}"
        + (f" · Model: {editor.model}" if editor.model else "")
        + f" · Status: {editor.status}"
    )
    if editor.created_at is not None:
        st.caption(
            "Created "
            + editor.created_at.strftime("%Y-%m-%d %H:%M UTC")
        )
    st.markdown("**Subject A — copy**")
    st.code(editor.subject_a, language=None)
    st.markdown("**Subject B — copy**")
    st.code(editor.subject_b, language=None)
    st.markdown("**Email body — copy**")
    st.code(editor.body, language=None)

    subject_a = st.text_input(
        "Subject A",
        value=editor.subject_a,
        max_chars=200,
        key=f"{editor_key}_subject_a",
    )
    subject_b = st.text_input(
        "Subject B",
        value=editor.subject_b,
        max_chars=200,
        key=f"{editor_key}_subject_b",
    )
    body = st.text_area(
        "Email body",
        value=editor.body,
        max_chars=8000,
        height=260,
        key=f"{editor_key}_body",
    )
    editor = replace(
        editor,
        subject_a=subject_a,
        subject_b=subject_b,
        body=body,
    )
    st.session_state[editor_key] = editor
    save_label = "Save draft edits" if editor.draft_id is not None else "Save as draft"
    submitted = st.button(save_label, key=f"save_email_{workspace_id}_{lead_id}")
    if not submitted:
        _render_editor_evidence(context.evidence, editor.evidence_ids, editor_key)
        return

    try:
        content = EmailDraftEdit(
            subject_a=subject_a,
            subject_b=subject_b,
            body=body,
        )
        if editor.draft_id is not None:
            saved = email_service.edit_draft(
                workspace_id,
                editor.draft_id,
                content,
            )
            notice_text = "Email draft updated."
        else:
            generated_draft = GeneratedEmailDraft(
                **content.model_dump(),
                generation_method=editor.generation_method,
                model=editor.model,
                evidence_ids=editor.evidence_ids,
            )
            saved = email_service.save_draft(
                workspace_id,
                lead_id,
                generated_draft,
                editor.supplied_evidence_ids,
            )
            notice_text = "Email draft saved."
    except ValidationError as exc:
        st.error(_validation_message(exc))
    except EmailDraftNotEditableError as exc:
        st.error(str(exc))
    except (
        DatabaseError,
        EmailDraftNotFoundError,
        EmailEvidenceError,
        EmailSuppressedError,
    ) as exc:
        logger.exception("Unable to save the email draft.")
        st.error(f"Email draft could not be saved: {exc}")
    else:
        st.session_state[editor_key] = _editor_state_from_draft(saved)
        st.session_state["email_studio_notice"] = notice_text
        st.rerun()
    _render_editor_evidence(context.evidence, editor.evidence_ids, editor_key)


def _render_editor_evidence(
    evidence: Sequence[EmailEvidence],
    evidence_ids: Sequence[int],
    key: str,
) -> None:
    if not evidence_ids:
        st.caption("This draft has no company-specific research evidence.")
        return
    selected = set(evidence_ids)
    st.markdown("**Evidence linked to this draft**")
    for item in evidence:
        if item.id not in selected:
            continue
        st.markdown(f"- **{item.claim}**")
        st.caption(item.supporting_excerpt)
        st.link_button(
            "Open supporting source",
            item.source_url,
            key=f"{key}_saved_evidence_{item.id}",
        )


def _draft_label(draft: EmailDraft) -> str:
    timestamp = draft.created_at.strftime("%Y-%m-%d %H:%M UTC")
    model = f" · {draft.model}" if draft.model else ""
    return (
        f"#{draft.id} · {draft.status.title()} · {timestamp} · "
        f"{draft.generation_method}{model}"
    )


def _editor_state_from_draft(draft: EmailDraft) -> _DraftEditorState:
    evidence_ids = tuple(item.id for item in draft.evidence)
    return _DraftEditorState(
        draft_id=draft.id,
        subject_a=draft.subject_a,
        subject_b=draft.subject_b,
        body=draft.body,
        generation_method=draft.generation_method,
        model=draft.model,
        evidence_ids=evidence_ids,
        supplied_evidence_ids=evidence_ids,
        status=draft.status,
        created_at=draft.created_at,
    )


def _set_editor_state(key: str, state: _DraftEditorState) -> None:
    st.session_state[key] = state
    st.session_state[f"{key}_subject_a"] = state.subject_a
    st.session_state[f"{key}_subject_b"] = state.subject_b
    st.session_state[f"{key}_body"] = state.body


def _validation_message(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors()
    )
