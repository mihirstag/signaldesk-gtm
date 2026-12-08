"""Workspace ICP editor and explainable lead-scoring interface."""

from __future__ import annotations

import logging
from collections.abc import Sequence

import pandas as pd
import streamlit as st
from pydantic import ValidationError

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import (
    ICPConfigurationNotFoundError,
    LeadNotFoundError,
    WorkspaceNotFoundError,
)
from signaldesk.domain.leads import Lead
from signaldesk.domain.scoring import (
    ICPConfiguration,
    ICPConfigurationInput,
    ICPRuleInput,
    ScoringReport,
)
from signaldesk.services.leads import LeadService
from signaldesk.services.scoring import ScoringService
from signaldesk.ui.scoring_components import (
    render_scoring_breakdown,
    scoring_table_row,
)

logger = logging.getLogger("signaldesk.ui.scoring")

_CRITERIA = (
    "business_segment",
    "geography_fit",
    "business_activity",
    "project_activity",
    "decision_maker_relevance",
)
_OPERATORS = ("contains_any", "contains_all", "equals")
_RULE_COLUMNS = (
    "label",
    "criterion",
    "operator",
    "match_value",
    "weight",
    "is_enabled",
)


def render_scoring_page(
    scoring_service: ScoringService,
    lead_service: LeadService,
    workspace_id: int,
) -> None:
    """Render the active workspace's editable ICP and scored leads."""
    notice = st.session_state.pop("scoring_notice", None)
    if isinstance(notice, str):
        st.success(notice)

    try:
        configuration = scoring_service.get_configuration(workspace_id)
    except (DatabaseError, ICPConfigurationNotFoundError, WorkspaceNotFoundError) as exc:
        logger.exception("Unable to load the active ICP configuration.")
        st.error(f"ICP configuration could not be loaded: {exc}")
        return

    st.subheader("ICP configuration")
    st.caption(
        "Defaults are editable hypotheses based on the approved project context. "
        "A qualification threshold is a fit-score threshold, not an evidence-confidence threshold."
    )
    st.metric("Active rule-set version", configuration.rule_set.version)
    _render_configuration_editor(scoring_service, workspace_id, configuration)

    st.divider()
    st.subheader("Lead qualification and scoring")
    st.caption(
        "Scores refresh when the active ICP version, lead/company/contact data, "
        "or research evidence changes. Previous score and evidence snapshots remain stored."
    )
    try:
        leads = lead_service.list_leads(workspace_id, descending=False)
        reports = {
            lead.id: scoring_service.get_scoring_report(workspace_id, lead.id)
            for lead in leads
        }
    except (DatabaseError, LeadNotFoundError) as exc:
        logger.exception("Unable to calculate workspace lead scores.")
        st.error(f"Lead scores could not be loaded: {exc}")
        return

    if not leads:
        st.info("No leads are available to score. Add a lead in the Leads section.")
        return

    controls = st.columns((2, 1, 1))
    qualification_filter = controls[0].selectbox(
        "Qualification filter",
        options=("All statuses", "Qualified", "Not Qualified", "Not Scored"),
        key=f"scoring_qualification_filter_{workspace_id}",
    )
    sort_by = controls[1].selectbox(
        "Sort scored leads",
        options=("ICP Fit Score", "Evidence Confidence", "Company name"),
        key=f"scoring_sort_{workspace_id}",
    )
    descending = controls[2].checkbox(
        "Descending",
        value=True,
        key=f"scoring_descending_{workspace_id}",
    )

    selected = [
        lead
        for lead in leads
        if qualification_filter == "All statuses"
        or _qualification_label(reports[lead.id])
        == qualification_filter
    ]
    selected = _sort_leads(selected, reports, sort_by, descending)
    if selected:
        st.dataframe(
            [
                scoring_table_row(
                    lead.company_name,
                    lead.contact_name,
                    reports[lead.id],
                )
                for lead in selected
            ],
            width="stretch",
            hide_index=True,
        )
        for lead in selected:
            report = reports[lead.id]
            with st.expander(
                f"{lead.company_name} — {lead.contact_name or 'Company only'}"
            ):
                render_scoring_breakdown(report, key=f"scoring_lead_{lead.id}")
    else:
        st.info("No leads match this qualification filter.")


def _render_configuration_editor(
    scoring_service: ScoringService,
    workspace_id: int,
    configuration: ICPConfiguration,
) -> None:
    rule_set = configuration.rule_set
    st.caption(
        f"Configuration: {rule_set.name} · version {rule_set.version} · "
        f"qualification threshold {rule_set.qualification_threshold}/100"
    )
    with st.form(key=f"icp_configuration_{workspace_id}_{rule_set.version}"):
        name = st.text_input(
            "Configuration name",
            value=rule_set.name,
            key=f"icp_name_{workspace_id}_{rule_set.version}",
        )
        threshold = st.slider(
            "Qualification threshold",
            min_value=0,
            max_value=100,
            value=rule_set.qualification_threshold,
            help="A lead is Qualified when its evaluated ICP Fit Score meets this threshold.",
            key=f"icp_threshold_{workspace_id}_{rule_set.version}",
        )
        rows = [
            {
                "label": rule.label,
                "criterion": rule.criterion,
                "operator": rule.operator,
                "match_value": rule.match_value,
                "weight": rule.weight,
                "is_enabled": rule.is_enabled,
            }
            for rule in configuration.rules
        ]
        editor_frame = pd.DataFrame(rows, columns=_RULE_COLUMNS)
        edited = st.data_editor(
            editor_frame,
            key=f"icp_rules_{workspace_id}_{rule_set.version}",
            num_rows="dynamic",
            hide_index=True,
            width="stretch",
            column_config={
                "label": st.column_config.TextColumn(
                    "Rule label",
                    max_chars=160,
                    required=True,
                ),
                "criterion": st.column_config.SelectboxColumn(
                    "Criterion",
                    options=_CRITERIA,
                    required=True,
                ),
                "operator": st.column_config.SelectboxColumn(
                    "Operator",
                    options=_OPERATORS,
                    required=True,
                ),
                "match_value": st.column_config.TextColumn(
                    "Match signals (separate alternatives with |)",
                    max_chars=1000,
                    required=True,
                ),
                "weight": st.column_config.NumberColumn(
                    "Weight",
                    min_value=0,
                    max_value=1000,
                    step=1,
                    required=True,
                ),
                "is_enabled": st.column_config.CheckboxColumn(
                    "Enabled",
                    default=True,
                ),
            },
        )
        saved = st.form_submit_button("Save as a new ICP version")

    if not saved:
        return
    try:
        rule_inputs = tuple(
            ICPRuleInput(
                label=_editor_text(row.get("label")),
                criterion=row.get("criterion"),
                operator=row.get("operator"),
                match_value=_editor_text(row.get("match_value")),
                weight=int(row.get("weight", 0)),
                is_enabled=bool(row.get("is_enabled", True)),
                sort_order=index,
            )
            for index, row in enumerate(edited.to_dict(orient="records"))
        )
        input_config = ICPConfigurationInput(
            name=name,
            qualification_threshold=threshold,
            rules=rule_inputs,
        )
        saved_configuration = scoring_service.save_configuration(
            workspace_id,
            input_config,
        )
    except (ValidationError, TypeError, ValueError) as exc:
        if isinstance(exc, ValidationError):
            message = "; ".join(error["msg"] for error in exc.errors())
        else:
            message = str(exc)
        st.error(f"Please correct the ICP configuration: {message}")
    except (DatabaseError, WorkspaceNotFoundError) as exc:
        logger.exception("Unable to save the workspace ICP configuration.")
        st.error(f"ICP configuration could not be saved: {exc}")
    else:
        st.session_state["scoring_notice"] = (
            f"Saved ICP configuration version {saved_configuration.rule_set.version}."
        )
        st.rerun()


def _sort_leads(
    leads: Sequence[Lead],
    reports: dict[int, ScoringReport],
    sort_by: str,
    descending: bool,
) -> list[Lead]:
    if sort_by == "Company name":
        return sorted(
            leads,
            key=lambda lead: lead.company_name.casefold(),
            reverse=descending,
        )
    if sort_by == "Evidence Confidence":
        return sorted(
            leads,
            key=lambda lead: reports[lead.id].evidence.confidence_score,
            reverse=descending,
        )
    scored = [lead for lead in leads if reports[lead.id].fit.fit_score is not None]
    unscored = [lead for lead in leads if reports[lead.id].fit.fit_score is None]
    scored.sort(
        key=lambda lead: reports[lead.id].fit.fit_score or 0,
        reverse=descending,
    )
    return [*scored, *unscored]


def _qualification_label(report: ScoringReport) -> str:
    return {
        "qualified": "Qualified",
        "not_qualified": "Not Qualified",
        "not_scored": "Not Scored",
    }[report.fit.qualification_status]


def _editor_text(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    return str(value)
