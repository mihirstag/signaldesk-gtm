import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from signaldesk.db.connection import database_connection
from signaldesk.db.errors import MigrationError
from signaldesk.db.migration_runner import get_schema_version, initialize_database
from signaldesk.domain.errors import LeadNotFoundError
from signaldesk.domain.leads import CompanyInput, ContactInput, LeadInput
from signaldesk.domain.scoring import ICPConfigurationInput, ICPRuleInput
from signaldesk.research.fetcher import FetchResult
from signaldesk.services.leads import LeadService
from signaldesk.services.research import ResearchService
from signaldesk.services.scoring import ScoringService
from signaldesk.services.workspaces import WorkspaceService


@pytest.fixture
def scoring_context(database_path: Path):
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    scoring = ScoringService(database_path)
    scoring.ensure_initial_configurations(workspaces.list_workspaces())
    return {
        "database_path": database_path,
        "workspaces": workspaces,
        "leads": LeadService(database_path),
        "scoring": scoring,
        "general_machines_id": workspaces.get_workspace("general-machines").id,
        "silicon_bricks_id": workspaces.get_workspace("silicon-bricks").id,
    }


def _rule(
    criterion: str,
    label: str,
    match_value: str,
    weight: int,
    *,
    operator: str = "contains_any",
    enabled: bool = True,
    sort_order: int = 0,
) -> ICPRuleInput:
    return ICPRuleInput(
        criterion=criterion,
        label=label,
        operator=operator,
        match_value=match_value,
        weight=weight,
        is_enabled=enabled,
        sort_order=sort_order,
    )


def _configuration(
    *rules: ICPRuleInput,
    threshold: int = 70,
    name: str = "Test ICP",
) -> ICPConfigurationInput:
    return ICPConfigurationInput(
        name=name,
        qualification_threshold=threshold,
        rules=tuple(rules),
    )


def _create_lead(
    context,
    workspace_id: int,
    *,
    industry: str | None = None,
    country: str | None = None,
    description: str | None = None,
    website_url: str | None = None,
):
    company = context["leads"].create_company(
        workspace_id,
        CompanyInput(
            name=f"Scoring company {workspace_id}",
            industry=industry,
            country=country,
            description=description,
            website_url=website_url,
        ),
    )
    lead = context["leads"].create_lead(
        workspace_id,
        LeadInput(company_id=company.id),
    )
    return company, lead


def _create_research(
    database_path: Path,
    leads: LeadService,
    workspace_id: int,
    company_id: int,
    url: str,
    *,
    html: str,
    fetched_at: datetime | None = None,
):
    result = FetchResult(
        url=url,
        final_url=url,
        fetch_status="fetched",
        http_status=200,
        content_type="text/html",
        fetched_at=fetched_at or datetime.now(timezone.utc),
        content_hash="a" * 64,
        page_title=None,
        error_message=None,
        html=html,
    )
    fetcher = Mock()
    fetcher.fetch_website.return_value = (result,)
    service = ResearchService(
        database_path,
        lead_service=leads,
        fetcher=fetcher,
    )
    return service.research_company(workspace_id, company_id)


def test_default_configurations_are_workspace_specific_and_persistent(
    scoring_context,
) -> None:
    scoring = scoring_context["scoring"]
    general_id = scoring_context["general_machines_id"]
    silicon_id = scoring_context["silicon_bricks_id"]

    general = scoring.get_configuration(general_id)
    silicon = scoring.get_configuration(silicon_id)
    assert [rule.weight for rule in general.rules] == [45, 35, 20]
    assert all(rule.criterion != "geography_fit" for rule in general.rules)
    assert [rule.weight for rule in silicon.rules] == [40, 25, 25, 10]
    assert general.rule_set.id != silicon.rule_set.id

    edited = _configuration(
        _rule("business_segment", "Sector", "online store", 100),
        threshold=82,
        name="Edited StoreScore",
    )
    saved = scoring.save_configuration(general_id, edited)
    restarted_service = ScoringService(scoring_context["database_path"])
    restarted_service.ensure_initial_configurations(
        scoring_context["workspaces"].list_workspaces()
    )
    persisted = restarted_service.get_configuration(general_id)

    assert saved.rule_set.version == 2
    assert persisted == saved
    assert scoring.get_configuration(silicon_id) == silicon


def test_fit_normalizes_evaluated_weights_and_excludes_unknown_rules(
    scoring_context,
) -> None:
    workspace_id = scoring_context["silicon_bricks_id"]
    _, lead = _create_lead(
        scoring_context,
        workspace_id,
        industry="Property Developer",
    )
    configuration = _configuration(
        _rule("business_segment", "Segment", "property developer", 30),
        _rule("geography_fit", "Geography", "India", 70, sort_order=1),
        threshold=80,
    )
    scoring_context["scoring"].save_configuration(workspace_id, configuration)

    report = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)

    assert report.fit.fit_score == 100
    assert report.fit.evaluated_weight == 30
    assert report.fit.total_weight == 100
    assert report.fit.coverage_percent == 30
    assert report.fit.qualification_status == "qualified"
    assert [detail.evaluation_status for detail in report.fit.details] == [
        "match",
        "unknown",
    ]
    assert report.fit.details[0].fit_points_awarded == 100
    assert report.fit.details[1].fit_points_awarded is None
    assert report.evidence.confidence_score == 0
    assert "No source-backed research" in report.evidence.summary


def test_explicit_structured_non_match_gets_zero_fit_and_threshold_status(
    scoring_context,
) -> None:
    workspace_id = scoring_context["silicon_bricks_id"]
    _, lead = _create_lead(
        scoring_context,
        workspace_id,
        industry="Retail",
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule("business_segment", "Target segment", "property developer", 100),
            threshold=60,
        ),
    )

    report = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)

    assert report.fit.fit_score == 0
    assert report.fit.evaluated_weight == 100
    assert report.fit.qualification_status == "not_qualified"
    assert report.fit.details[0].evaluation_status == "non_match"
    assert report.fit.details[0].observed_value == "Retail"


def test_missing_information_is_not_scored_and_does_not_become_a_miss(
    scoring_context,
) -> None:
    workspace_id = scoring_context["general_machines_id"]
    _, lead = _create_lead(scoring_context, workspace_id)

    report = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)

    assert report.fit.fit_score is None
    assert report.fit.qualification_status == "not_scored"
    assert report.fit.evaluated_weight == 0
    assert report.fit.coverage_percent == 0
    assert all(detail.evaluation_status == "unknown" for detail in report.fit.details)
    assert report.evidence.confidence_score == 0


def test_contact_relevance_requires_an_explicit_configured_signal(
    scoring_context,
) -> None:
    workspace_id = scoring_context["general_machines_id"]
    company, lead = _create_lead(scoring_context, workspace_id)
    contact = scoring_context["leads"].create_contact(
        workspace_id,
        company.id,
        ContactInput(
            first_name="Alex",
            job_title="Retail Director",
        ),
    )
    lead = scoring_context["leads"].create_lead(
        workspace_id,
        LeadInput(company_id=company.id, contact_id=contact.id),
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule(
                "decision_maker_relevance",
                "Relevant contact",
                "store owner",
                100,
            ),
        ),
    )

    report = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)
    assert report.fit.fit_score is None
    assert report.fit.details[0].evaluation_status == "unknown"

    scoring_context["leads"].update_contact(
        workspace_id,
        contact.id,
        company.id,
        ContactInput(
            first_name="Alex",
            job_title="Store Owner",
        ),
    )
    updated = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)
    assert updated.fit.fit_score == 100
    assert updated.fit.details[0].evaluation_status == "match"


def test_changing_a_leads_contact_recalculates_its_snapshot(
    scoring_context,
) -> None:
    workspace_id = scoring_context["general_machines_id"]
    company, lead = _create_lead(scoring_context, workspace_id)
    owner = scoring_context["leads"].create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="Alex", job_title="Store Owner"),
    )
    unrelated = scoring_context["leads"].create_contact(
        workspace_id,
        company.id,
        ContactInput(first_name="Rae", job_title="Retail Director"),
    )
    lead = scoring_context["leads"].update_lead(
        workspace_id,
        lead.id,
        LeadInput(company_id=company.id, contact_id=owner.id),
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule(
                "decision_maker_relevance",
                "Relevant contact",
                "store owner",
                100,
            ),
        ),
    )
    first = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)
    assert first.fit.fit_score == 100

    scoring_context["leads"].update_lead(
        workspace_id,
        lead.id,
        LeadInput(company_id=company.id, contact_id=unrelated.id),
    )
    changed = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)

    assert changed.fit.id != first.fit.id
    assert changed.fit.fit_score is None
    assert changed.fit.details[0].evaluation_status == "unknown"


def test_weight_threshold_and_rule_validation() -> None:
    with pytest.raises(ValidationError):
        ICPConfigurationInput(
            name="Invalid",
            qualification_threshold=101,
            rules=(),
        )
    with pytest.raises(ValidationError):
        _rule("business_segment", "Too heavy", "retail", 1001)
    with pytest.raises(ValidationError):
        _rule("business_segment", "Empty signal", "retail||online", 10)
    with pytest.raises(ValidationError):
        _rule(
            "business_segment",
            "Ambiguous equality",
            "retail|online",
            10,
            operator="equals",
        )
    with pytest.raises(ValidationError):
        _configuration(
            _rule("business_segment", "Same", "retail", 10),
            _rule("geography_fit", "same", "India", 10, sort_order=1),
        )


def test_research_evidence_is_linked_and_confidence_is_separate(
    scoring_context,
) -> None:
    workspace_id = scoring_context["silicon_bricks_id"]
    company, lead = _create_lead(
        scoring_context,
        workspace_id,
        website_url="https://scoring-evidence.example",
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule("project_activity", "Project signal", "property project", 100),
        ),
    )
    html = (
        "<main><p>Our property project includes commercial buildings and "
        "planned construction work for regional retail centers.</p></main>"
    )
    report_before = scoring_context["scoring"].get_scoring_report(
        workspace_id,
        lead.id,
    )
    assert report_before.fit.fit_score is None
    assert report_before.evidence.confidence_score == 0

    _create_research(
        scoring_context["database_path"],
        scoring_context["leads"],
        workspace_id,
        company.id,
        company.website_url or "",
        html=html,
    )
    report_after = scoring_context["scoring"].get_scoring_report(
        workspace_id,
        lead.id,
    )

    detail = report_after.fit.details[0]
    assert report_after.fit.fit_score == 100
    assert detail.evaluation_status == "match"
    assert detail.research_finding_id is not None
    assert detail.source_url == company.website_url
    assert "property project" in (detail.supporting_excerpt or "").casefold()
    assert report_after.evidence.confidence_score > report_before.evidence.confidence_score
    assert report_after.evidence.id != report_before.evidence.id
    assert report_after.fit.id != report_before.fit.id
    assert all(item.research_finding_id is not None for item in report_after.evidence.details)


def test_unrelated_research_changes_confidence_not_fit_value(
    scoring_context,
) -> None:
    workspace_id = scoring_context["general_machines_id"]
    company, lead = _create_lead(
        scoring_context,
        workspace_id,
        industry="Online store",
        website_url="https://confidence-only.example",
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule("business_segment", "Segment", "online store", 100),
        ),
    )
    before = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)
    _create_research(
        scoring_context["database_path"],
        scoring_context["leads"],
        workspace_id,
        company.id,
        company.website_url or "",
        html=(
            "<main><p>Our office has a useful visitor information desk and "
            "administrative services for current guests.</p></main>"
        ),
    )
    after = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)

    assert before.fit.fit_score == after.fit.fit_score == 100
    assert after.fit.id != before.fit.id
    assert before.evidence.confidence_score == 0
    assert after.evidence.confidence_score > 0


def test_outdated_research_is_excluded_from_fit_and_flagged(
    scoring_context,
) -> None:
    workspace_id = scoring_context["silicon_bricks_id"]
    company, lead = _create_lead(
        scoring_context,
        workspace_id,
        website_url="https://outdated-evidence.example",
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule("project_activity", "Project signal", "property project", 100),
        ),
    )
    old_date = datetime.now(timezone.utc) - timedelta(days=200)
    _create_research(
        scoring_context["database_path"],
        scoring_context["leads"],
        workspace_id,
        company.id,
        company.website_url or "",
        html=(
            "<main><p>Our property project includes commercial buildings and "
            "planned construction work for regional retail centers.</p></main>"
        ),
        fetched_at=old_date,
    )

    report = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)

    assert report.fit.fit_score is None
    assert report.fit.details[0].evaluation_status == "unknown"
    assert report.fit.details[0].research_finding_id is not None
    assert "outdated" in report.fit.details[0].rationale
    assert "Evidence is outdated" in report.evidence.summary
    assert report.evidence.confidence_score == 40


def test_score_snapshots_reject_unrelated_and_non_extracted_research_sources(
    scoring_context,
) -> None:
    workspace_id = scoring_context["silicon_bricks_id"]
    company, lead = _create_lead(
        scoring_context,
        workspace_id,
        website_url="https://first-score-source.example",
    )
    other_company = scoring_context["leads"].create_company(
        workspace_id,
        CompanyInput(
            name="Other score source",
            website_url="https://other-score-source.example",
        ),
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule("project_activity", "Project signal", "property project", 100),
        ),
    )
    source_html = (
        "<main><p>Our property project includes commercial buildings and "
        "planned construction work for regional retail centers.</p></main>"
    )
    own_report = _create_research(
        scoring_context["database_path"],
        scoring_context["leads"],
        workspace_id,
        company.id,
        company.website_url or "",
        html=source_html,
    )
    other_report = _create_research(
        scoring_context["database_path"],
        scoring_context["leads"],
        workspace_id,
        other_company.id,
        other_company.website_url or "",
        html=source_html,
    )
    score = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id).fit
    own_page_id = own_report.pages[0].id
    other_finding_id = other_report.findings[0].id
    with database_connection(scoring_context["database_path"]) as connection:
        summary_cursor = connection.execute(
            """
            INSERT INTO research_findings (
                company_id, research_run_id, research_page_id, finding_type,
                claim, supporting_excerpt, source_url, generator, model, created_at
            )
            VALUES (?, ?, ?, 'ai_summary', ?, NULL, NULL, 'test', NULL, ?)
            """,
            (
                company.id,
                own_report.run.id,
                own_page_id,
                "Unlinked summary",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        summary_id = int(summary_cursor.lastrowid)

        for finding_id in (other_finding_id, summary_id):
            with pytest.raises(
                sqlite3.IntegrityError,
                match="score evidence must belong to the lead company",
            ):
                connection.execute(
                    """
                    INSERT INTO lead_score_details (
                        lead_score_id, criterion, rule_label, evaluation_status,
                        weight, fit_points_awarded, observed_value, rationale,
                        research_finding_id
                    )
                    VALUES (?, 'project_activity', 'Test', 'match', 100, 100,
                            'Observed', 'Test rationale', ?)
                    """,
                    (score.id, finding_id),
                )


def test_configuration_and_lead_isolation_are_enforced(
    scoring_context,
) -> None:
    general_id = scoring_context["general_machines_id"]
    silicon_id = scoring_context["silicon_bricks_id"]
    _, lead = _create_lead(scoring_context, silicon_id, industry="Retail")
    general_config = scoring_context["scoring"].get_configuration(general_id)
    scoring_context["scoring"].save_configuration(
        general_id,
        _configuration(
            _rule("business_segment", "General Machines only", "online store", 100),
        ),
    )

    assert (
        scoring_context["scoring"].get_configuration(general_id).rule_set.id
        != general_config.rule_set.id
    )
    with pytest.raises(LeadNotFoundError):
        scoring_context["scoring"].get_scoring_report(general_id, lead.id)

    with database_connection(scoring_context["database_path"]) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="same workspace"):
            connection.execute(
                """
                INSERT INTO lead_scores (
                    lead_id, rule_set_id, fit_score, evaluated_weight,
                    input_fingerprint, scored_at
                )
                VALUES (?, ?, NULL, 0, ?, ?)
                """,
                (
                    lead.id,
                    general_config.rule_set.id,
                    "0" * 64,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )


def test_scores_persist_recalculate_on_changes_and_keep_history(
    scoring_context,
) -> None:
    workspace_id = scoring_context["silicon_bricks_id"]
    company, lead = _create_lead(
        scoring_context,
        workspace_id,
        industry="Property Developer",
    )
    scoring_context["scoring"].save_configuration(
        workspace_id,
        _configuration(
            _rule("business_segment", "Segment", "property developer", 100),
            threshold=80,
            name="Versioned test",
        ),
    )
    first = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)
    repeated = scoring_context["scoring"].get_scoring_report(workspace_id, lead.id)
    assert first.fit.id == repeated.fit.id
    assert first.fit.fit_score == 100

    scoring_context["leads"].update_company(
        workspace_id,
        company.id,
        CompanyInput(name=company.name, industry="Retail"),
    )
    changed_input = scoring_context["scoring"].get_scoring_report(
        workspace_id,
        lead.id,
    )
    assert changed_input.fit.id != first.fit.id
    assert changed_input.fit.fit_score == 0

    updated_configuration = _configuration(
        _rule("business_segment", "Segment", "retail", 100),
        threshold=90,
        name="Versioned test",
    )
    saved = scoring_context["scoring"].save_configuration(
        workspace_id,
        updated_configuration,
    )
    changed_rules = scoring_context["scoring"].get_scoring_report(
        workspace_id,
        lead.id,
    )
    assert saved.rule_set.version == 3
    assert changed_rules.fit.rule_set_version == 3
    assert changed_rules.fit.fit_score == 100

    with database_connection(scoring_context["database_path"]) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM lead_scores WHERE lead_id = ?",
            (lead.id,),
        ).fetchone()[0]
    assert count == 3
    assert scoring_context["scoring"].get_latest_score(workspace_id, lead.id) == (
        changed_rules.fit
    )


def test_migration_upgrade_preserves_lead_and_research_records(
    database_path: Path,
    tmp_path: Path,
) -> None:
    migration_directory = tmp_path / "migrations_v4"
    migration_directory.mkdir()
    source_directory = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "signaldesk"
        / "db"
        / "migrations"
    )
    for path in sorted(source_directory.glob("00[1-4]_*.sql")):
        shutil.copy2(path, migration_directory / path.name)

    initialize_database(database_path, migration_directory)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id
    leads = LeadService(database_path)
    company = leads.create_company(
        workspace_id,
        CompanyInput(
            name="Pre-Phase Four Company",
            website_url="https://preserved-evidence.example",
        ),
    )
    lead = leads.create_lead(workspace_id, LeadInput(company_id=company.id))
    report = _create_research(
        database_path,
        leads,
        workspace_id,
        company.id,
        company.website_url or "",
        html="<main><p>Existing company research remains in the earlier schema.</p></main>",
    )
    assert report.findings

    initialize_database(database_path)

    assert get_schema_version(database_path) == 6
    assert leads.get_lead(workspace_id, lead.id).company_id == company.id
    assert (
        ResearchService(database_path, lead_service=leads)
        .get_report(workspace_id, report.run.id)
        .findings
        == report.findings
    )
    with database_connection(database_path) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_failed_phase_four_migration_rolls_back_without_losing_existing_rows(
    database_path: Path,
    tmp_path: Path,
) -> None:
    source_directory = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "signaldesk"
        / "db"
        / "migrations"
    )
    version_four_directory = tmp_path / "migrations_v4"
    version_four_directory.mkdir()
    for path in sorted(source_directory.glob("00[1-4]_*.sql")):
        shutil.copy2(path, version_four_directory / path.name)
    initialize_database(database_path, version_four_directory)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_id = workspaces.get_workspace("silicon-bricks").id
    leads = LeadService(database_path)
    company = leads.create_company(
        workspace_id,
        CompanyInput(name="Survives failed migration"),
    )
    lead = leads.create_lead(workspace_id, LeadInput(company_id=company.id))

    broken_directory = tmp_path / "broken_migrations"
    broken_directory.mkdir()
    for path in version_four_directory.glob("*.sql"):
        shutil.copy2(path, broken_directory / path.name)
    (broken_directory / "005_create_icp_scoring.sql").write_text(
        "CREATE TABLE phase_four_rollback_probe (id INTEGER PRIMARY KEY);\n"
        "THIS IS NOT VALID SQL;\n",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="Migration 005_create_icp_scoring failed"):
        initialize_database(database_path, broken_directory)

    assert get_schema_version(database_path) == 4
    assert leads.get_lead(workspace_id, lead.id).company_id == company.id
    with database_connection(database_path) as connection:
        table = connection.execute(
            """
            SELECT name FROM sqlite_master
            WHERE type = 'table' AND name = 'phase_four_rollback_probe'
            """
        ).fetchone()
        assert table is None
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
