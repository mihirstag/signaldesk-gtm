"""Workspace-scoped company, contact, lead, and CSV import interface."""

from __future__ import annotations

import hashlib
import logging
from typing import Callable, TypeVar

import streamlit as st
from pydantic import ValidationError

from signaldesk.db.errors import DatabaseError
from signaldesk.domain.errors import (
    CompanyNotFoundError,
    ContactCompanyConflictError,
    ContactNotFoundError,
    DuplicateCompanyDomainError,
    DuplicateContactEmailError,
    DuplicateLeadError,
    ImportConfirmationRequiredError,
    ImportConflictError,
    ImportFileError,
    LeadNotFoundError,
    SimilarCompanyNameWarning,
)
from signaldesk.domain.leads import (
    Company,
    CompanyInput,
    Contact,
    ContactInput,
    ImportPreview,
    ImportSummary,
    Lead,
    LeadInput,
)
from signaldesk.domain.scoring import ScoringReport
from signaldesk.services.imports import (
    CSV_COLUMN_FIELDS,
    ImportService,
    infer_header_mapping,
)
from signaldesk.services.leads import LeadService
from signaldesk.services.scoring import ScoringService
from signaldesk.ui.scoring_components import (
    render_scoring_breakdown,
    scoring_table_row,
)

logger = logging.getLogger("signaldesk.ui.leads")
RecordT = TypeVar("RecordT", Company, Contact, Lead)

def render_lead_management(
    lead_service: LeadService,
    import_service: ImportService,
    scoring_service: ScoringService,
    workspace_id: int,
) -> None:
    """Render the four Phase 2 prospect-management areas."""
    notice = st.session_state.pop("lead_management_notice", None)
    if isinstance(notice, str):
        st.success(notice)

    section = st.radio(
        "Lead management",
        options=("Companies", "Contacts", "Leads", "CSV Import"),
        horizontal=True,
        key="lead_management_section",
    )
    try:
        if section == "Companies":
            _render_companies(lead_service, scoring_service, workspace_id)
        elif section == "Contacts":
            _render_contacts(lead_service, workspace_id)
        elif section == "Leads":
            _render_leads(lead_service, scoring_service, workspace_id)
        else:
            _render_csv_import(import_service, workspace_id)
    except DatabaseError as exc:
        logger.exception("Unable to load lead-management data.")
        st.error(f"Lead-management data could not be loaded: {exc}")


def _render_companies(
    lead_service: LeadService,
    scoring_service: ScoringService,
    workspace_id: int,
) -> None:
    st.subheader("Companies")
    all_companies = lead_service.list_companies(workspace_id)
    filters = st.columns((2, 1, 1, 1))
    search = filters[0].text_input("Search companies", key="companies_search")
    industries = sorted(
        {company.industry for company in all_companies if company.industry}
    )
    countries = sorted(
        {company.country for company in all_companies if company.country}
    )
    industry = filters[1].selectbox(
        "Industry",
        options=["All industries", *industries],
        key="companies_industry_filter",
    )
    country = filters[2].selectbox(
        "Country",
        options=["All countries", *countries],
        key="companies_country_filter",
    )
    sort_label = filters[3].selectbox(
        "Sort companies",
        options=("Name", "Industry", "Country", "Created"),
        key="companies_sort",
    )
    descending = st.checkbox("Reverse sort order", key="companies_descending")
    sort_by = {
        "Name": "name",
        "Industry": "industry",
        "Country": "country",
        "Created": "created_at",
    }[sort_label]
    companies = lead_service.list_companies(
        workspace_id,
        search=search,
        industry=None if industry == "All industries" else industry,
        country=None if country == "All countries" else country,
        sort_by=sort_by,  # type: ignore[arg-type]
        descending=descending,
    )
    _show_empty_or_table(
        companies,
        empty_text="No companies match these filters. Create a company below.",
        rows=[
            {
                "Company": company.name,
                "Website": company.website_url or "—",
                "Industry": company.industry or "—",
                "Country": company.country or "—",
                "City": company.city or "—",
            }
            for company in companies
        ],
    )

    if all_companies:
        details_company_id = st.selectbox(
            "Company details",
            options=[company.id for company in all_companies],
            format_func=lambda company_id: _company_name(all_companies, company_id),
            key="company_details_id",
        )
        selected = next(c for c in all_companies if c.id == details_company_id)
        with st.container(border=True):
            st.markdown(f"**{selected.name}**")
            st.write(f"Website: {selected.website_url or 'Not provided'}")
            st.write(f"Industry: {selected.industry or 'Not provided'}")
            st.write(
                f"Location: {', '.join(part for part in (selected.city, selected.country) if part) or 'Not provided'}"
            )
            st.write(selected.description or "No company description provided.")
            company_leads = lead_service.list_leads(
                workspace_id,
                company_id=selected.id,
                descending=False,
            )
            st.markdown("**Lead qualification and evidence**")
            if not company_leads:
                st.caption("No leads are associated with this company yet.")
            for lead in company_leads:
                report = scoring_service.get_scoring_report(workspace_id, lead.id)
                with st.expander(
                    f"{lead.contact_name or 'Company-only lead'} · "
                    f"{report.fit.fit_score if report.fit.fit_score is not None else 'Not scored'}"
                ):
                    render_scoring_breakdown(
                        report,
                        key=f"company_{selected.id}_lead_{lead.id}",
                    )

    st.divider()
    st.markdown("#### Create or edit company")
    action = st.radio(
        "Company action",
        options=("Create", "Edit"),
        horizontal=True,
        key="company_action",
    )
    editing = _select_record(
        all_companies,
        action,
        label="Company to edit",
        key="company_edit_id",
        display=lambda company: company.name,
    )
    record_key = "new" if editing is None else str(editing.id)
    with st.form(f"company_form_{workspace_id}_{record_key}"):
        name = st.text_input("Company name", value=editing.name if editing else "")
        website = st.text_input(
            "Website URL",
            value=editing.website_url if editing and editing.website_url else "",
        )
        industry_value = st.text_input(
            "Industry", value=editing.industry if editing and editing.industry else ""
        )
        country_value = st.text_input(
            "Country", value=editing.country if editing and editing.country else ""
        )
        city = st.text_input(
            "City", value=editing.city if editing and editing.city else ""
        )
        description = st.text_area(
            "Company description",
            value=editing.description if editing and editing.description else "",
        )
        allow_similar = st.checkbox(
            "I reviewed the warning and want to keep this as a separate company",
            value=False,
            help="Similar names are never merged. This confirmation only allows a separate company record.",
        )
        submitted = st.form_submit_button(
            "Create company" if editing is None else "Save company"
        )
    if not submitted:
        return
    try:
        company_input = CompanyInput(
            name=name,
            website_url=website or None,
            industry=industry_value or None,
            country=country_value or None,
            city=city or None,
            description=description or None,
        )
        if editing is None:
            lead_service.create_company(
                workspace_id,
                company_input,
                allow_similar_name=allow_similar,
            )
            _success_and_rerun("Company created.")
        else:
            lead_service.update_company(
                workspace_id,
                editing.id,
                company_input,
                allow_similar_name=allow_similar,
            )
            _success_and_rerun("Company updated.")
    except ValidationError as exc:
        st.error(_validation_message(exc))
    except SimilarCompanyNameWarning as exc:
        st.warning(
            f"Similar company names already exist: {', '.join(exc.names)}. "
            "Review the separate-company confirmation before saving."
        )
    except DuplicateCompanyDomainError as exc:
        st.error(str(exc))
    except (DatabaseError, CompanyNotFoundError) as exc:
        logger.exception("Unable to save company.")
        st.error(f"Company could not be saved: {exc}")


def _render_contacts(lead_service: LeadService, workspace_id: int) -> None:
    st.subheader("Contacts")
    companies = lead_service.list_companies(workspace_id)
    contacts = lead_service.list_contacts(workspace_id)
    controls = st.columns((2, 1, 1))
    search = controls[0].text_input("Search contacts", key="contacts_search")
    company_filter = controls[1].selectbox(
        "Company filter",
        options=[None, *[company.id for company in companies]],
        format_func=lambda company_id: (
            "All companies"
            if company_id is None
            else _company_name(companies, company_id)
        ),
        key="contacts_company_filter",
    )
    sort_label = controls[2].selectbox(
        "Sort contacts",
        options=("Name", "Job title", "Created"),
        key="contacts_sort",
    )
    contacts = lead_service.list_contacts(
        workspace_id,
        search=search,
        company_id=company_filter,
        sort_by={
            "Name": "full_name",
            "Job title": "job_title",
            "Created": "created_at",
        }[sort_label],  # type: ignore[arg-type]
    )
    _show_empty_or_table(
        contacts,
        empty_text="No contacts match these filters. Add a company first, then create a contact.",
        rows=[
            {
                "Name": contact.full_name,
                "Company": contact.company_name,
                "Job title": contact.job_title or "—",
                "Department": contact.department or "—",
                "Email": contact.email or "—",
                "Phone": contact.phone or "—",
            }
            for contact in contacts
        ],
    )
    if not companies:
        st.info("Create a company before adding contacts.")
        return

    st.caption(
        "Email format is validated, but a syntactically valid address is not proof "
        "that the mailbox exists."
    )
    st.divider()
    st.markdown("#### Create or edit contact")
    action = st.radio(
        "Contact action",
        options=("Create", "Edit"),
        horizontal=True,
        key="contact_action",
    )
    all_contacts = lead_service.list_contacts(workspace_id)
    editing = _select_record(
        all_contacts,
        action,
        label="Contact to edit",
        key="contact_edit_id",
        display=lambda contact: f"{contact.full_name} — {contact.company_name}",
    )
    company_default = (
        editing.company_id if editing is not None else companies[0].id
    )
    company_id = st.selectbox(
        "Associated company",
        options=[company.id for company in companies],
        index=next(
            index
            for index, company in enumerate(companies)
            if company.id == company_default
        ),
        format_func=lambda selected_id: _company_name(companies, selected_id),
        key=f"contact_company_{workspace_id}_{'new' if editing is None else editing.id}",
    )
    record_key = "new" if editing is None else str(editing.id)
    with st.form(f"contact_form_{workspace_id}_{record_key}"):
        first_name = st.text_input(
            "First name", value=editing.first_name if editing else ""
        )
        last_name = st.text_input(
            "Last name", value=editing.last_name if editing else ""
        )
        full_name = st.text_input(
            "Full name (optional override)",
            value="",
            help="Leave blank to derive the full name from first and last name.",
        )
        job_title = st.text_input(
            "Job title", value=editing.job_title if editing and editing.job_title else ""
        )
        department = st.text_input(
            "Department",
            value=editing.department if editing and editing.department else "",
        )
        email = st.text_input(
            "Work email", value=editing.email if editing and editing.email else ""
        )
        phone = st.text_input(
            "Phone", value=editing.phone if editing and editing.phone else ""
        )
        linkedin_url = st.text_input(
            "LinkedIn URL",
            value=editing.linkedin_url if editing and editing.linkedin_url else "",
        )
        submitted = st.form_submit_button(
            "Create contact" if editing is None else "Save contact"
        )
    if not submitted:
        return
    try:
        contact_input = ContactInput(
            first_name=first_name,
            last_name=last_name,
            full_name=full_name or None,
            job_title=job_title or None,
            department=department or None,
            email=email or None,
            phone=phone or None,
            linkedin_url=linkedin_url or None,
        )
        if editing is None:
            lead_service.create_contact(workspace_id, company_id, contact_input)
            _success_and_rerun("Contact created.")
        else:
            lead_service.update_contact(
                workspace_id,
                editing.id,
                company_id,
                contact_input,
            )
            _success_and_rerun("Contact updated.")
    except ValidationError as exc:
        st.error(_validation_message(exc))
    except DuplicateContactEmailError as exc:
        st.warning(str(exc))
    except ContactCompanyConflictError as exc:
        st.error(str(exc))
    except (DatabaseError, ContactNotFoundError, CompanyNotFoundError) as exc:
        logger.exception("Unable to save contact.")
        st.error(f"Contact could not be saved: {exc}")


def _render_leads(
    lead_service: LeadService,
    scoring_service: ScoringService,
    workspace_id: int,
) -> None:
    st.subheader("Leads")
    companies = lead_service.list_companies(workspace_id)
    controls = st.columns((2, 1, 1, 1, 1))
    search = controls[0].text_input("Search leads", key="leads_search")
    source_filter = controls[1].selectbox(
        "Source filter",
        options=("All sources", "manual", "csv", "synthetic_demo"),
        key="leads_source_filter",
    )
    company_filter = controls[2].selectbox(
        "Company filter",
        options=[None, *[company.id for company in companies]],
        format_func=lambda company_id: (
            "All companies"
            if company_id is None
            else _company_name(companies, company_id)
        ),
        key="leads_company_filter",
    )
    sort_label = controls[3].selectbox(
        "Sort leads",
        options=(
            "Newest",
            "Company",
            "Contact",
            "Source",
            "ICP Fit Score",
            "Qualification",
        ),
        key="leads_sort",
    )
    qualification_filter = controls[4].selectbox(
        "Qualification",
        options=("All statuses", "Qualified", "Not Qualified", "Not Scored"),
        key="leads_qualification_filter",
    )
    descending = st.checkbox("Reverse sort order", key="leads_descending", value=True)
    server_sort = {
        "Newest": "created_at",
        "Company": "company_name",
        "Contact": "contact_name",
        "Source": "source",
        "ICP Fit Score": "created_at",
        "Qualification": "created_at",
    }[sort_label]
    all_leads = lead_service.list_leads(
        workspace_id,
        search=search,
        source=None if source_filter == "All sources" else source_filter,
        company_id=company_filter,
        sort_by=server_sort,  # type: ignore[arg-type]
        descending=descending,
    )
    score_reports = {
        lead.id: scoring_service.get_scoring_report(workspace_id, lead.id)
        for lead in all_leads
    }
    leads = tuple(
        lead
        for lead in all_leads
        if qualification_filter == "All statuses"
        or _qualification_label(score_reports[lead.id])
        == qualification_filter
    )
    if sort_label == "ICP Fit Score":
        scored = [lead for lead in leads if score_reports[lead.id].fit.fit_score is not None]
        unscored = [lead for lead in leads if score_reports[lead.id].fit.fit_score is None]
        scored.sort(
            key=lambda lead: score_reports[lead.id].fit.fit_score or 0,
            reverse=descending,
        )
        leads = tuple([*scored, *unscored])
    elif sort_label == "Qualification":
        order = {"Not Scored": 0, "Not Qualified": 1, "Qualified": 2}
        leads = tuple(
            sorted(
                leads,
                key=lambda lead: order[_qualification_label(score_reports[lead.id])],
                reverse=descending,
            )
        )
    _show_empty_or_table(
        leads,
        empty_text="No leads match these filters. Create a company before adding a lead.",
        rows=[
            {
                "Source": lead.source,
                "Created": lead.created_at,
                **scoring_table_row(
                    lead.company_name,
                    lead.contact_name,
                    score_reports[lead.id],
                ),
            }
            for lead in leads
        ],
    )
    for lead in leads:
        report = score_reports[lead.id]
        with st.expander(
            f"Scoring breakdown · {lead.company_name} · "
            f"{lead.contact_name or 'Company only'}"
        ):
            render_scoring_breakdown(report, key=f"lead_{lead.id}")
    if not companies:
        st.info("Create a company before adding leads.")
        return

    st.divider()
    st.markdown("#### Create or edit lead")
    action = st.radio(
        "Lead action",
        options=("Create", "Edit"),
        horizontal=True,
        key="lead_action",
    )
    all_leads = lead_service.list_leads(workspace_id, descending=False)
    editing = _select_record(
        all_leads,
        action,
        label="Lead to edit",
        key="lead_edit_id",
        display=lambda lead: (
            f"{lead.company_name} — {lead.contact_name or 'Company only'}"
        ),
    )
    company_default = editing.company_id if editing is not None else companies[0].id
    company_id = st.selectbox(
        "Lead company",
        options=[company.id for company in companies],
        index=next(
            index
            for index, company in enumerate(companies)
            if company.id == company_default
        ),
        format_func=lambda selected_id: _company_name(companies, selected_id),
        key=f"lead_company_{workspace_id}_{'new' if editing is None else editing.id}",
    )
    contacts = lead_service.list_contacts(workspace_id, company_id=company_id)
    record_key = "new" if editing is None else str(editing.id)
    contact_options = [None, *[contact.id for contact in contacts]]
    with st.form(f"lead_form_{workspace_id}_{record_key}"):
        contact_id = st.selectbox(
            "Lead contact (optional)",
            options=contact_options,
            index=(
                contact_options.index(editing.contact_id)
                if editing is not None and editing.contact_id in contact_options
                else 0
            ),
            format_func=lambda selected_id: (
                "Company-only lead"
                if selected_id is None
                else next(
                    contact.full_name
                    for contact in contacts
                    if contact.id == selected_id
                )
            ),
            key=f"lead_contact_{workspace_id}_{record_key}_{company_id}",
        )
        source_options = ("manual", "csv", "synthetic_demo")
        source = st.selectbox(
            "Source",
            options=source_options,
            index=(
                source_options.index(editing.source)
                if editing is not None and editing.source in source_options
                else 0
            ),
        )
        source_detail = st.text_area(
            "Source details or notes",
            value=editing.source_detail or "" if editing else "",
        )
        submitted = st.form_submit_button(
            "Create lead" if editing is None else "Save lead"
        )
    if not submitted:
        return
    try:
        lead_input = LeadInput(
            company_id=company_id,
            contact_id=contact_id,
            source=source,
            source_detail=source_detail or None,
        )
        if editing is None:
            lead_service.create_lead(workspace_id, lead_input)
            _success_and_rerun("Lead created.")
        else:
            lead_service.update_lead(workspace_id, editing.id, lead_input)
            _success_and_rerun("Lead updated.")
    except ValidationError as exc:
        st.error(_validation_message(exc))
    except DuplicateLeadError as exc:
        st.warning(str(exc))
    except (DatabaseError, CompanyNotFoundError, ContactNotFoundError, LeadNotFoundError) as exc:
        logger.exception("Unable to save lead.")
        st.error(f"Lead could not be saved: {exc}")


def _render_csv_import(import_service: ImportService, workspace_id: int) -> None:
    st.subheader("CSV import")
    st.caption(
        "Upload UTF-8 CSV files up to 5 MB and 1,000 data rows. Uploaded bytes "
        "are processed in memory only; rejected row contents are not saved."
    )
    uploaded_file = st.file_uploader(
        "Choose a CSV file",
        type=("csv",),
        accept_multiple_files=False,
        key="lead_csv_upload",
    )
    fingerprint: str | None = None
    headers: tuple[str, ...] = ()
    mappings: dict[str, str | None] = {}
    if uploaded_file is not None:
        file_bytes = uploaded_file.getvalue()
        fingerprint = hashlib.sha256(file_bytes).hexdigest()
        try:
            headers = import_service.read_csv_headers(uploaded_file.name, file_bytes)
        except ImportFileError as exc:
            st.error(str(exc))
            file_bytes = b""

        if headers:
            st.markdown("#### Column mapping")
            st.caption(
                "Known headers are mapped automatically. Select a destination for "
                "custom headers or choose Skip column."
            )
            for index, raw_header in enumerate(headers):
                inferred = infer_header_mapping(raw_header)
                choices = ("Skip column", *CSV_COLUMN_FIELDS)
                default_index = (
                    choices.index(inferred) if inferred in choices else 0
                )
                selected = st.selectbox(
                    f"CSV column: {raw_header or '(blank header)'}",
                    options=choices,
                    index=default_index,
                    key=f"csv_mapping_{fingerprint}_{index}",
                )
                mappings[raw_header] = None if selected == "Skip column" else selected

            if st.button("Validate and preview", key="csv_preview_button"):
                try:
                    preview = import_service.preview_csv(
                        workspace_id,
                        uploaded_file.name,
                        file_bytes,
                        column_mapping=mappings,
                    )
                    st.session_state["csv_import_preview"] = preview
                    st.session_state["csv_import_context"] = (
                        workspace_id,
                        fingerprint,
                    )
                    st.session_state.pop("csv_import_summary", None)
                except ImportFileError as exc:
                    st.error(str(exc))

    current_context = st.session_state.get("csv_import_context")
    if (
        uploaded_file is None
        or current_context != (workspace_id, fingerprint)
    ):
        st.session_state.pop("csv_import_preview", None)
        st.session_state.pop("csv_import_context", None)
        if uploaded_file is None:
            summary = st.session_state.get("csv_import_summary")
            summary_workspace = st.session_state.get(
                "csv_import_summary_workspace"
            )
            if summary is not None and summary_workspace == workspace_id:
                _show_import_summary(summary)
            return

    active_preview = st.session_state.get("csv_import_preview")
    if not isinstance(active_preview, ImportPreview):
        summary = st.session_state.get("csv_import_summary")
        if (
            isinstance(summary, ImportSummary)
            and st.session_state.get("csv_import_summary_workspace") == workspace_id
        ):
            _show_import_summary(summary)
        st.info("Upload a CSV and validate it to review rows before importing.")
        return

    st.divider()
    st.markdown("#### Validation preview")
    metrics = st.columns(4)
    metrics[0].metric("Total rows", active_preview.total_rows)
    metrics[1].metric("Valid rows", active_preview.valid_rows)
    metrics[2].metric("Duplicate rows", active_preview.duplicate_rows)
    metrics[3].metric("Rejected rows", active_preview.rejected_rows)

    _show_empty_or_table(
        active_preview.row_results,
        empty_text="The CSV has no data rows.",
        rows=[
            {
                "Row": result.row_number,
                "Company": result.company_name or "—",
                "Status": result.state.title(),
                "Errors": " | ".join(result.errors) or "—",
                "Warnings": " | ".join(result.warnings) or "—",
            }
            for result in active_preview.row_results
        ],
    )
    if active_preview.candidates:
        st.markdown("#### Rows eligible for import")
        st.dataframe(
            [
                {
                    "Company": candidate.company.name,
                    "Website": candidate.company.website_url or "—",
                    "Contact": (
                        candidate.contact.full_name
                        if candidate.contact is not None
                        else "—"
                    ),
                    "Email": (
                        candidate.contact.email
                        if candidate.contact is not None and candidate.contact.email
                        else "—"
                    ),
                    "Warnings": " | ".join(candidate.warnings) or "—",
                }
                for candidate in active_preview.candidates
            ],
            width="stretch",
            hide_index=True,
        )

    warning_confirmation = True
    if any(candidate.warnings for candidate in active_preview.candidates):
        warning_confirmation = st.checkbox(
            "I reviewed the similar-company warnings and approve creating separate records.",
            key=f"csv_similar_confirm_{fingerprint}",
        )
    review_confirmation = st.checkbox(
        "I reviewed this preview and want to import the valid rows.",
        key=f"csv_import_confirm_{fingerprint}",
    )
    if st.button(
        "Import valid rows",
        disabled=not review_confirmation or not warning_confirmation,
        key=f"csv_import_commit_{fingerprint}",
    ):
        try:
            summary = import_service.commit_import(
                active_preview,
                confirm_similar_name_warnings=warning_confirmation,
            )
            st.session_state["csv_import_summary"] = summary
            st.session_state["csv_import_summary_workspace"] = workspace_id
            st.session_state.pop("csv_import_preview", None)
            st.session_state.pop("csv_import_context", None)
            _show_import_summary(summary)
        except ImportConfirmationRequiredError as exc:
            st.warning(str(exc))
        except ImportConflictError as exc:
            st.error(f"{exc} Please validate the upload again.")
        except (DatabaseError, ImportFileError) as exc:
            logger.exception("CSV import failed.")
            st.error(f"CSV import failed; no rows were committed: {exc}")


def _show_import_summary(summary: ImportSummary) -> None:
    st.success(f"Import completed for {summary.filename}.")
    cols = st.columns(7)
    cols[0].metric("Total", summary.total_rows)
    cols[1].metric("Valid", summary.valid_rows)
    cols[2].metric("Companies", summary.created_companies)
    cols[3].metric("Contacts", summary.created_contacts)
    cols[4].metric("Leads", summary.created_leads)
    cols[5].metric("Duplicates", summary.duplicate_rows)
    cols[6].metric("Rejected", summary.rejected_rows)


def _select_record(
    records: tuple[RecordT, ...],
    action: str,
    *,
    label: str,
    key: str,
    display: Callable[[RecordT], str],
) -> RecordT | None:
    if action != "Edit":
        return None
    if not records:
        st.info(f"No records are available to edit.")
        return None
    return st.selectbox(
        label,
        options=records,
        format_func=display,
        key=key,
    )


def _show_empty_or_table(
    records: tuple,
    *,
    empty_text: str,
    rows: list[dict[str, object]],
) -> None:
    if not records:
        st.info(empty_text)
        return
    st.dataframe(rows, width="stretch", hide_index=True)


def _company_name(companies: tuple[Company, ...], company_id: int) -> str:
    return next(company.name for company in companies if company.id == company_id)


def _validation_message(exc: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        for error in exc.errors()
    )


def _qualification_label(report: ScoringReport) -> str:
    return {
        "qualified": "Qualified",
        "not_qualified": "Not Qualified",
        "not_scored": "Not Scored",
    }[report.fit.qualification_status]


def _success_and_rerun(message: str) -> None:
    st.session_state["lead_management_notice"] = message
    st.rerun()
