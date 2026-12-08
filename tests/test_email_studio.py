from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests


from signaldesk.config import load_settings
from signaldesk.db.connection import connect_database, database_connection
from signaldesk.db.errors import MigrationError
from signaldesk.db.migration_runner import (
    Migration,
    apply_migrations,
    discover_migrations,
    get_schema_version,
    initialize_database,
)
from signaldesk.domain.email import (
    EmailDraftEdit,
    GeneratedEmailDraft,
    OpenAIEmailContent,
    OpenAIEmailPrompt,
)
from signaldesk.domain.errors import (
    EmailDraftNotFoundError,
    EmailEvidenceError,
    EmailProviderError,
    EmailProviderUnavailableError,
    LeadNotFoundError,
)
from signaldesk.domain.leads import CompanyInput, ContactInput, LeadInput
from signaldesk.email.providers import OpenAIResponsesAdapter
from signaldesk.research.fetcher import FetchResult
from signaldesk.services.email import EmailService
from signaldesk.services.leads import LeadService
from signaldesk.services.research import ResearchService
from signaldesk.services.workspaces import WorkspaceService

TEST_API_KEY = "unit-test-token-not-a-real-key"
_MIGRATIONS = Path(__file__).resolve().parents[1] / "src" / "signaldesk" / "db" / "migrations"


class _FakeProvider:
    def __init__(
        self,
        content: OpenAIEmailContent | None = None,
        error: Exception | None = None,
    ) -> None:
        self.content = content
        self.error = error
        self.prompts: list[OpenAIEmailPrompt] = []

    def generate(self, prompt: OpenAIEmailPrompt) -> OpenAIEmailContent:
        self.prompts.append(prompt)
        if self.error is not None:
            raise self.error
        if self.content is None:
            raise AssertionError("A test provider response must be configured.")
        return self.content


@pytest.fixture
def email_context(database_path: Path):
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace_ids = {
        workspace.slug: workspace.id for workspace in workspaces.list_workspaces()
    }
    leads = LeadService(database_path)
    company = leads.create_company(
        workspace_ids["silicon-bricks"],
        CompanyInput(
            name="Example Property Group",
            website_url="https://example.test",
            industry="Property developer",
            country="India",
        ),
    )
    contact = leads.create_contact(
        workspace_ids["silicon-bricks"],
        company.id,
        ContactInput(
            first_name="Private",
            last_name="Contact",
            email="private-contact@example.test",
            phone="+1 555 0100",
            linkedin_url="https://www.linkedin.com/in/private-contact",
        ),
    )
    lead = leads.create_lead(
        workspace_ids["silicon-bricks"],
        LeadInput(company_id=company.id, contact_id=contact.id),
    )
    fetcher = Mock()
    fetcher.fetch_website.return_value = (
        _fetch_result(
            company.website_url or "",
            """
            <html><title>Example Property Group</title><main>
            <p>Example Property Group is developing a new retail mall in Pune, India.</p>
            </main></html>
            """,
        ),
    )
    ResearchService(
        database_path,
        lead_service=leads,
        fetcher=fetcher,
    ).research_company(workspace_ids["silicon-bricks"], company.id)
    return {
        "database_path": database_path,
        "workspace_ids": workspace_ids,
        "workspace_id": workspace_ids["silicon-bricks"],
        "company": company,
        "contact": contact,
        "lead": lead,
        "leads": leads,
    }


def _fetch_result(url: str, html: str) -> FetchResult:
    import hashlib

    return FetchResult(
        url=url,
        final_url=url,
        fetch_status="fetched",
        http_status=200,
        content_type="text/html",
        fetched_at=datetime.now(timezone.utc),
        content_hash=hashlib.sha256(html.encode("utf-8")).hexdigest(),
        html=html,
    )


def _api_response(
    content: dict[str, object] | str,
    *,
    status_code: int = 200,
    status: str = "completed",
) -> Mock:
    text = content if isinstance(content, str) else json.dumps(content)
    response = Mock()
    response.status_code = status_code
    response.json.return_value = {
        "status": status,
        "output": [
            {
                "type": "message",
                "content": [{"type": "output_text", "text": text}],
            }
        ],
    }
    return response


def _valid_provider_content(evidence_id: int) -> dict[str, object]:
    return {
        "observation": "Project signal",
        "evidence_ids": [evidence_id],
    }


@pytest.mark.parametrize(
    ("slug", "expected_proposition"),
    [
        (
            "silicon-bricks",
            "A first 3D render of the customer's project in 24 hours, free.",
        ),
        (
            "general-machines",
            "StoreScore shows store owners what an AI agent sees when attempting "
            "to purchase from their store.",
        ),
    ],
)
def test_template_works_for_both_workspaces_without_provider_credentials(
    database_path: Path,
    slug: str,
    expected_proposition: str,
) -> None:
    initialize_database(database_path)
    workspaces = WorkspaceService(database_path)
    workspaces.ensure_initial_workspaces()
    workspace = workspaces.get_workspace(slug)
    leads = LeadService(database_path)
    company = leads.create_company(workspace.id, CompanyInput(name="Generic Prospect"))
    lead = leads.create_lead(workspace.id, LeadInput(company_id=company.id))
    service = EmailService(database_path)

    first = service.generate(workspace.id, lead.id, (), mode="template")
    second = service.generate(workspace.id, lead.id, (), mode="template")

    assert first == second
    assert first.generation_method == "template"
    assert first.model is None
    assert first.subject_a != first.subject_b
    assert "Hi there," in first.body
    assert expected_proposition in first.body
    assert "Would you be open to a brief conversation next week?" in first.body
    assert f"Best,\n{workspace.name}" in first.body
    assert "Generic Prospect" not in first.body
    assert first.evidence_ids == ()


def test_template_personalizes_only_from_selected_evidence(email_context) -> None:
    service = EmailService(email_context["database_path"])
    context = service.get_generation_context(
        email_context["workspace_id"],
        email_context["lead"].id,
    )
    finding = context.evidence[0]

    generated = service.generate(
        email_context["workspace_id"],
        email_context["lead"].id,
        (finding.id,),
        mode="template",
    )

    assert f"Hi {email_context['contact'].full_name}," in generated.body
    assert finding.claim in generated.body
    assert generated.evidence_ids == (finding.id,)
    assert generated.subject_a != generated.subject_b


def test_openai_adapter_uses_strict_schema_timeout_and_no_contact_fields(
    email_context,
) -> None:
    context = EmailService(email_context["database_path"]).get_generation_context(
        email_context["workspace_id"],
        email_context["lead"].id,
    )
    finding = context.evidence[0]
    session = Mock()
    session.post.return_value = _api_response(_valid_provider_content(finding.id))
    adapter = OpenAIResponsesAdapter(TEST_API_KEY, "model-configured-by-user", session=session)

    content = adapter.generate(
        OpenAIEmailPrompt(
            product_name=context.product_name,
            value_proposition=context.value_proposition,
            evidence=({"id": finding.id, "claim": finding.claim},),
        )
    )

    assert content.evidence_ids == (finding.id,)
    assert content.observation == "Project signal"
    call = session.post.call_args
    assert call.args[0] == "https://api.openai.com/v1/responses"
    assert call.kwargs["headers"]["Authorization"] == f"Bearer {TEST_API_KEY}"
    assert call.kwargs["timeout"] == (8.0, 30.0)
    assert call.kwargs["allow_redirects"] is False
    assert call.kwargs["json"]["text"]["format"]["strict"] is True
    assert "schema" in call.kwargs["json"]["text"]["format"]
    serialized_prompt = call.kwargs["json"]["input"][1]["content"]
    for private_value in (
        email_context["contact"].full_name,
        email_context["contact"].email,
        email_context["contact"].phone,
        email_context["contact"].linkedin_url,
    ):
        assert private_value not in serialized_prompt
    assert TEST_API_KEY not in serialized_prompt


@pytest.mark.parametrize(
    ("response", "error_message"),
    [
        (_api_response("not json"), "malformed structured content"),
        (
            _api_response({"observation": "A claim without an evidence ID"}),
            "did not contain a usable",
        ),
        (
            _api_response(
                {
                    "observation": "",
                    "evidence_ids": [],
                    "subject_a": "Unsupported model-generated subject",
                }
            ),
            "did not contain a usable",
        ),
        (_api_response({}, status="incomplete"), "incomplete draft"),
    ],
)
def test_openai_adapter_rejects_malformed_or_unusable_responses(
    response: Mock,
    error_message: str,
) -> None:
    session = Mock()
    session.post.return_value = response
    adapter = OpenAIResponsesAdapter(TEST_API_KEY, "configured-model", session=session)

    with pytest.raises(EmailProviderError, match=error_message):
        adapter.generate(
            OpenAIEmailPrompt(
                product_name="StoreScore",
                value_proposition="Product value proposition.",
                evidence=(),
            )
        )


@pytest.mark.parametrize(
    ("status_code", "message"),
    [
        (401, "Check OPENAI_API_KEY"),
        (400, "supports the Responses API"),
        (404, "supports the Responses API"),
        (429, "rate-limited"),
        (503, "HTTP 503"),
    ],
)
def test_openai_adapter_handles_http_and_unsupported_model_errors(
    status_code: int,
    message: str,
) -> None:
    session = Mock()
    session.post.return_value = _api_response({}, status_code=status_code)
    adapter = OpenAIResponsesAdapter(TEST_API_KEY, "configured-model", session=session)

    with pytest.raises(EmailProviderError, match=message):
        adapter.generate(
            OpenAIEmailPrompt(
                product_name="StoreScore",
                value_proposition="Product value proposition.",
                evidence=(),
            )
        )


def test_openai_adapter_handles_timeout_without_exposing_credentials(caplog) -> None:
    session = Mock()
    session.post.side_effect = requests.Timeout(f"Bearer {TEST_API_KEY}")
    adapter = OpenAIResponsesAdapter(TEST_API_KEY, "configured-model", session=session)

    with pytest.raises(EmailProviderError, match="timed out") as error:
        adapter.generate(
            OpenAIEmailPrompt(
                product_name="StoreScore",
                value_proposition="Product value proposition.",
                evidence=(),
            )
        )

    assert TEST_API_KEY not in str(error.value)
    assert TEST_API_KEY not in caplog.text


def test_openai_adapter_rejects_missing_api_key_and_model() -> None:
    with pytest.raises(ValueError, match="API key"):
        OpenAIResponsesAdapter("", "some-model")
    with pytest.raises(ValueError, match="model"):
        OpenAIResponsesAdapter(TEST_API_KEY, " ")


def test_openai_mode_requires_configuration_and_never_falls_back(
    email_context,
) -> None:
    service = EmailService(email_context["database_path"])

    with pytest.raises(EmailProviderUnavailableError, match="OPENAI_API_KEY"):
        service.generate(
            email_context["workspace_id"],
            email_context["lead"].id,
            (),
            mode="openai",
        )

    provider = _FakeProvider(error=EmailProviderError("provider failed"))
    configured = EmailService(
        email_context["database_path"],
        openai_api_key=TEST_API_KEY,
        openai_model="configured-model",
        provider=provider,
    )
    with pytest.raises(EmailProviderError, match="provider failed"):
        configured.generate(
            email_context["workspace_id"],
            email_context["lead"].id,
            (),
            mode="openai",
        )
    assert len(provider.prompts) == 1
    assert configured.list_drafts(email_context["workspace_id"]) == ()


def test_openai_evidence_must_be_selected_and_exactly_supported(email_context) -> None:
    context = EmailService(email_context["database_path"]).get_generation_context(
        email_context["workspace_id"],
        email_context["lead"].id,
    )
    finding = context.evidence[0]
    provider = _FakeProvider(
        OpenAIEmailContent(
            observation="Invented paraphrase",
            evidence_ids=(finding.id,),
        )
    )
    service = EmailService(
        email_context["database_path"],
        openai_api_key=TEST_API_KEY,
        openai_model="configured-model",
        provider=provider,
    )

    with pytest.raises(EmailEvidenceError, match="exactly match"):
        service.generate(
            email_context["workspace_id"],
            email_context["lead"].id,
            (finding.id,),
            mode="openai",
        )

    unselected_provider = _FakeProvider(
        OpenAIEmailContent(
            observation=finding.claim,
            evidence_ids=(finding.id,),
        )
    )
    service_with_unselected = EmailService(
        email_context["database_path"],
        openai_api_key=TEST_API_KEY,
        openai_model="configured-model",
        provider=unselected_provider,
    )
    with pytest.raises(EmailEvidenceError, match="not supplied"):
        service_with_unselected.generate(
            email_context["workspace_id"],
            email_context["lead"].id,
            (),
            mode="openai",
        )


def test_openai_draft_uses_local_greeting_and_persists_provider_provenance(
    email_context,
) -> None:
    context = EmailService(email_context["database_path"]).get_generation_context(
        email_context["workspace_id"],
        email_context["lead"].id,
    )
    finding = context.evidence[0]
    provider = _FakeProvider(
        OpenAIEmailContent(
            observation=finding.claim,
            evidence_ids=(finding.id,),
        )
    )
    service = EmailService(
        email_context["database_path"],
        openai_api_key=TEST_API_KEY,
        openai_model="configured-model",
        provider=provider,
    )

    generated = service.generate(
        email_context["workspace_id"],
        email_context["lead"].id,
        (finding.id,),
        mode="openai",
    )
    saved = service.save_draft(
        email_context["workspace_id"],
        email_context["lead"].id,
        generated,
        supplied_evidence_ids=(finding.id,),
    )

    assert generated.generation_method == "openai"
    assert generated.model == "configured-model"
    assert generated.subject_a == (
        f"{context.product_name} and {context.company_name}"
    )
    assert generated.subject_b == f"A question for {context.company_name}"
    assert generated.body.startswith(f"Hi {email_context['contact'].full_name},")
    assert finding.claim in generated.body
    assert saved.generation_method == "openai"
    assert saved.model == "configured-model"
    assert tuple(item.id for item in saved.evidence) == (finding.id,)
    prompt_content = provider.prompts[0].model_dump_json()
    for private_value in (
        email_context["contact"].full_name,
        email_context["contact"].email,
        email_context["contact"].phone,
        email_context["contact"].linkedin_url,
    ):
        assert private_value not in prompt_content
    with database_connection(email_context["database_path"]) as connection:
        persisted_text = tuple(
            connection.execute(
                "SELECT generation_method, model, body FROM email_drafts WHERE id = ?",
                (saved.id,),
            ).fetchone()
        )
    assert TEST_API_KEY not in repr(persisted_text)


def test_openai_without_evidence_uses_generic_local_content(email_context) -> None:
    provider = _FakeProvider(
        OpenAIEmailContent(observation="", evidence_ids=())
    )
    service = EmailService(
        email_context["database_path"],
        openai_api_key=TEST_API_KEY,
        openai_model="configured-model",
        provider=provider,
    )

    generated = service.generate(
        email_context["workspace_id"],
        email_context["lead"].id,
        (),
        mode="openai",
    )

    assert generated.subject_a != generated.subject_b
    assert email_context["company"].name not in generated.subject_a
    assert email_context["company"].name not in generated.subject_b
    assert generated.body.startswith("Hi there,")
    assert email_context["company"].name not in generated.body
    assert generated.evidence_ids == ()


def test_persists_edits_and_exact_source_associations_without_secrets(email_context) -> None:
    database_path = email_context["database_path"]
    workspace_id = email_context["workspace_id"]
    lead = email_context["lead"]
    service = EmailService(database_path)
    context = service.get_generation_context(workspace_id, lead.id)
    finding = context.evidence[0]
    generated = service.generate(
        workspace_id,
        lead.id,
        (finding.id,),
        mode="template",
    )
    saved = service.save_draft(
        workspace_id,
        lead.id,
        generated,
        supplied_evidence_ids=(finding.id,),
    )

    assert saved.status == "draft"
    assert saved.generation_method == "template"
    assert saved.model is None
    assert tuple(item.id for item in saved.evidence) == (finding.id,)
    assert saved.evidence[0].source_url == finding.source_url
    assert saved.evidence[0].supporting_excerpt == finding.supporting_excerpt

    edited = service.edit_draft(
        workspace_id,
        saved.id,
        EmailDraftEdit(
            subject_a="Edited subject A",
            subject_b="Edited subject B",
            body="Edited body.",
        ),
    )
    assert edited.subject_a == "Edited subject A"
    assert edited.body == "Edited body."
    assert edited.generation_method == "template"
    assert tuple(item.id for item in edited.evidence) == (finding.id,)
    assert service.get_draft(workspace_id, saved.id) == edited
    assert service.list_drafts(workspace_id, lead_id=lead.id) == (edited,)

    with pytest.raises(EmailDraftNotFoundError):
        service.get_draft(email_context["workspace_ids"]["general-machines"], saved.id)

    with database_connection(database_path) as connection:
        rows = connection.execute(
            """
            SELECT d.subject_a, d.subject_b, d.body, d.model, de.research_finding_id
            FROM email_drafts AS d
            LEFT JOIN email_draft_evidence AS de ON de.email_draft_id = d.id
            WHERE d.id = ?
            """,
            (saved.id,),
        ).fetchall()
    assert TEST_API_KEY not in repr(rows)
    assert TEST_API_KEY not in database_path.read_bytes().decode("latin-1")


def test_save_rejects_unsupplied_and_cross_company_evidence(email_context) -> None:
    service = EmailService(email_context["database_path"])
    context = service.get_generation_context(
        email_context["workspace_id"],
        email_context["lead"].id,
    )
    finding = context.evidence[0]
    generated = GeneratedEmailDraft(
        subject_a="Subject A",
        subject_b="Subject B",
        body="A valid email body.",
        generation_method="template",
        evidence_ids=(finding.id,),
    )
    with pytest.raises(EmailEvidenceError, match="not supplied"):
        service.save_draft(
            email_context["workspace_id"],
            email_context["lead"].id,
            generated,
            supplied_evidence_ids=(),
        )

    other_company = email_context["leads"].create_company(
        email_context["workspace_id"],
        CompanyInput(name="Other Company"),
    )
    other_lead = email_context["leads"].create_lead(
        email_context["workspace_id"],
        LeadInput(company_id=other_company.id),
    )
    with pytest.raises(EmailEvidenceError, match="eligible source-backed"):
        service.save_draft(
            email_context["workspace_id"],
            other_lead.id,
            generated,
            supplied_evidence_ids=(finding.id,),
        )


def test_cross_workspace_lead_context_and_drafts_are_rejected(email_context) -> None:
    service = EmailService(email_context["database_path"])
    with pytest.raises(LeadNotFoundError):
        service.generate(
            email_context["workspace_ids"]["general-machines"],
            email_context["lead"].id,
            (),
            mode="template",
        )


def test_sql_constraint_rejects_cross_company_evidence_link(email_context) -> None:
    database_path = email_context["database_path"]
    workspace_id = email_context["workspace_id"]
    service = EmailService(database_path)
    context = service.get_generation_context(workspace_id, email_context["lead"].id)
    generated = service.generate(workspace_id, email_context["lead"].id, (), mode="template")
    first_draft = service.save_draft(workspace_id, email_context["lead"].id, generated, ())
    other_company = email_context["leads"].create_company(
        workspace_id,
        CompanyInput(name="Unrelated Evidence Company"),
    )
    other_lead = email_context["leads"].create_lead(
        workspace_id,
        LeadInput(company_id=other_company.id),
    )
    second_draft = service.save_draft(
        workspace_id,
        other_lead.id,
        service.generate(workspace_id, other_lead.id, (), mode="template"),
        (),
    )
    with database_connection(database_path) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="email evidence"):
            connection.execute(
                """
                INSERT INTO email_draft_evidence (
                    email_draft_id, research_finding_id
                )
                VALUES (?, ?)
                """,
                (second_draft.id, context.evidence[0].id),
            )
    assert service.get_draft(workspace_id, first_draft.id).evidence == ()


def test_settings_hide_api_key_and_allow_template_mode_without_credentials(
    tmp_path: Path,
) -> None:
    settings = load_settings(
        environ={
            "OPENAI_API_KEY": TEST_API_KEY,
            "OPENAI_MODEL": "configured-model",
        },
        project_root=tmp_path,
        load_dotenv_file=False,
    )
    assert settings.openai_api_key is not None
    assert settings.openai_api_key.get_secret_value() == TEST_API_KEY
    assert settings.openai_model == "configured-model"
    assert TEST_API_KEY not in repr(settings)

    defaults = load_settings(
        environ={},
        project_root=tmp_path,
        load_dotenv_file=False,
    )
    assert defaults.openai_api_key is None
    assert defaults.openai_model is None


def test_migration_six_upgrades_without_losing_existing_leads(
    database_path: Path,
    tmp_path: Path,
) -> None:
    old_migrations = tmp_path / "migrations_001_to_005"
    old_migrations.mkdir()
    for path in sorted(_MIGRATIONS.glob("00[1-5]_*.sql")):
        shutil.copyfile(path, old_migrations / path.name)
    initialize_database(database_path, old_migrations)
    workspace_service = WorkspaceService(database_path)
    workspace_service.ensure_initial_workspaces()
    workspace_id = workspace_service.get_workspace("silicon-bricks").id
    leads = LeadService(database_path)
    company = leads.create_company(workspace_id, CompanyInput(name="Preserved Company"))
    lead = leads.create_lead(workspace_id, LeadInput(company_id=company.id))

    initialize_database(database_path)

    assert get_schema_version(database_path) == 8
    assert leads.get_lead(workspace_id, lead.id).company_name == company.name
    with database_connection(database_path) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute(
            "SELECT COUNT(*) FROM email_drafts"
        ).fetchone()[0] == 0


def test_failed_email_migration_rolls_back_tables_and_version(
    database_path: Path,
    tmp_path: Path,
) -> None:
    old_migrations = tmp_path / "migrations_001_to_005"
    old_migrations.mkdir()
    for path in sorted(_MIGRATIONS.glob("00[1-5]_*.sql")):
        shutil.copyfile(path, old_migrations / path.name)
    initialize_database(database_path, old_migrations)
    migrations = list(discover_migrations())
    email_migration_index = next(
        index for index, item in enumerate(migrations) if item.version == 6
    )
    email_migration = migrations[email_migration_index]
    migrations[email_migration_index] = Migration(
        version=email_migration.version,
        name=email_migration.name,
        sql=email_migration.sql + "\nTHIS IS NOT VALID SQL;\n",
    )
    connection = connect_database(database_path)
    try:
        with pytest.raises(MigrationError, match="Migration 006"):
            apply_migrations(connection, migrations)
    finally:
        connection.close()

    assert get_schema_version(database_path) == 5
    with database_connection(database_path) as check:
        assert check.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'email_drafts'"
        ).fetchone() is None
        assert check.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'email_draft_evidence'"
        ).fetchone() is None
