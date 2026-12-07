# SignalDesk Product and Technical Specification

## 1. Product summary

SignalDesk is a local-first, evidence-backed B2B prospect research, lead qualification, and outbound management application. It demonstrates practical go-to-market engineering through a working workflow: organize prospects by business workspace, research public company websites, explain qualification scores, draft evidence-grounded outreach, record human-managed outreach events, and analyze only the events that were actually recorded.

The first release is a single-user Streamlit application backed by SQLite. It is not an email-sending service, a contact-data provider, or a multi-tenant hosted SaaS product. Those boundaries keep the initial product useful and testable without implying capabilities it does not have.

## 2. Business workspaces

Each lead, campaign, ICP configuration, and research record belongs to one workspace. The initial workspaces are seeded as editable product profiles:

| Workspace | Target customers | Geography | Value proposition |
|---|---|---|---|
| General Machines — StoreScore | Online store owners, e-commerce businesses, and AI teams working on shopping agents and commerce | Not specified in the supplied product context; no geographic ICP rule is enabled by default | StoreScore shows store owners what an AI agent sees when attempting to purchase from their store. |
| Silicon Bricks | Property developers, mall operators, and contractors | India and Thailand | A first 3D render of the customer's project in 24 hours, free. |

Workspace selection is explicit in the UI. Records must not leak between workspace views. Workspace data is stored rather than hard-coded into page logic so profiles and ICP rules can be edited without duplicating business logic.

## 3. Product principles and boundaries

1. **Evidence before inference.** Research facts retain their source URL and supporting excerpt. AI summaries are labeled separately and link to the facts they summarize. Missing information remains unknown.
2. **Explainability.** ICP Fit Score and Evidence Confidence are separate, inspectable measures. Every fit component and email personalization fact can be traced to its input or evidence.
3. **Human control.** The product creates drafts and records outreach; it never sends email. A human must approve a draft before it can be marked sent, and marking it sent is a manual record of an action taken elsewhere.
4. **Truthful analytics.** Metrics are calculated from stored leads, drafts, and manually recorded events. Empty or insufficient denominators display `N/A`; the app does not create example performance.
5. **Safe public-web research.** Research is limited to user-supplied public websites and bounded page fetches. The app does not bypass login, CAPTCHA, robots exclusions, or other access controls.
6. **Local-first and explicit data handling.** SQLite and uploaded CSV data remain local by default. Synthetic demonstration records are visibly labeled and are not presented as real customers or campaign results.
7. **Small, replaceable components.** Streamlit is the presentation layer; business rules, persistence, research, scoring, email generation, and diagnostics are separate modules.

## 4. Users and primary workflows

### 4.1 Prospect workflow

1. Select General Machines or Silicon Bricks.
2. Add a company and contact manually, or import a validated CSV.
3. Review duplicate warnings and field-validation results before committing an import.
4. Research the supplied company website and inspect source-linked findings.
5. Configure or review the workspace ICP and calculate a score.
6. Inspect score components, evidence, and missing-data reasons.
7. Generate an email draft from verified facts, review its evidence links, and edit it.
8. Approve the draft, then separately record real outreach or reply events as they occur.
9. Review campaign analytics calculated from recorded events.

### 4.2 Campaign workflow

Campaigns group leads, drafts, and outreach events within one workspace. Campaign membership and event records are not inferred from a lead score or a generated email. A user explicitly associates the relevant lead and campaign.

### 4.3 Research workflow

The user supplies a company website URL. The researcher validates the URL and host, checks applicable robots rules, fetches a small bounded set of public pages with timeouts and response-size limits, and extracts page text and candidate facts. Every extracted fact points to its source page and excerpt. Any AI-generated company summary is visibly marked as generated and links back to supporting extracted facts. A failed, blocked, or empty fetch is shown as such rather than replaced with invented content.

## 5. Application architecture

The application uses a layered modular monolith:

```text
Streamlit pages and reusable UI components
                  |
             application services
      /          |          |          \
 lead/import   research   scoring   email/outreach/analytics
                  |
          repositories and DB unit of work
                  |
       SQLite schema, constraints, migrations
```

### 5.1 Presentation layer

- Streamlit provides navigation, workspace selection, forms, data tables, charts, confirmations, and error/empty/loading states.
- Page code calls application services and formats results; it does not contain SQL, scoring formulas, HTTP fetching, or prompt construction.
- Shared components own workspace context, status badges, evidence links, score breakdowns, and common feedback messages.
- Use Streamlit-native charts and layout primitives first; avoid an additional charting dependency unless a real requirement cannot be met natively.
- Treat Streamlit's column layout as responsive within its limits; keep tables and forms usable on narrow screens and avoid relying on custom CSS for core behavior.

### 5.2 Application/service layer

Services implement use cases and enforce cross-module invariants:

- Workspace service: resolve active workspace and provide its product profile.
- Lead service: validate and create/update companies, contacts, and leads; handle search, filters, duplicate checks, and import previews/commits.
- Research service: orchestrate safe fetches, parsing, finding persistence, and evidence provenance.
- Scoring service: evaluate the active ICP rules, persist a score snapshot and component explanations, and return a typed result.
- Email service: select evidence, invoke an optional provider or deterministic fallback, validate output shape, and persist the draft with its provenance.
- Outreach service: approve drafts, enforce suppression checks, and record manual status events.
- Analytics service: calculate counts and rates from persisted records/events with documented denominators.
- Deliverability service: perform bounded DNS lookups and return individual results and caveats.

Services raise explicit, domain-meaningful errors for invalid input, blocked websites, provider failures, missing records, and database conflicts. UI code converts known errors into actionable messages; unexpected errors are logged and surfaced without success-shaped fallbacks.

### 5.3 Persistence layer

- SQLite is the system of record. Repository functions use parameterized SQL and explicit transactions.
- Enable foreign keys for every connection. Use a short-lived connection per service operation or a clearly scoped context manager; do not share a mutable SQLite connection across Streamlit sessions.
- Apply schema changes through ordered, versioned migrations. Use database constraints for uniqueness and valid state where SQLite supports them, and service validation for the remainder.
- Keep uploaded CSV bytes in memory for validation/import. Do not persist raw upload files by default.
- Store timestamps in UTC ISO-8601 form. Normalize email addresses and company domains before duplicate checks.
- Use a configurable database path, defaulting to a local data directory ignored by Git.

### 5.4 Optional LLM integration

Define a small provider interface that accepts a typed prompt input and returns a typed email result. The deterministic template generator is always available. An optional HTTP-backed provider is enabled only when the user explicitly configures provider settings and an API key in environment variables; credentials are never stored in SQLite or committed to source control.

Provider errors are shown to the user. Do not silently turn a failed LLM request into a successful-looking LLM result. A user may explicitly retry with the template generator. Store the generation method (`template` or provider identifier), model when available, and the exact evidence IDs used for each saved draft. Validate generated fields and reject unsupported claims before saving.

### 5.5 External access

- Website research uses `requests` with explicit connect/read timeouts, a bounded response size, a small page limit, and a descriptive User-Agent.
- Accept only HTTP(S) URLs with a valid hostname. Reject credentials in URLs, local/private/reserved IP destinations, and unsafe DNS resolutions. Disable automatic redirects; if redirects are supported, validate every redirect target and resolution before requesting it.
- Check robots.txt before fetching a page and honor disallow rules. Do not access pages requiring authentication or bypass access controls.
- Parse HTML with BeautifulSoup; do not execute JavaScript or download arbitrary linked assets.
- DNS diagnostics use a DNS resolver dependency for TXT, MX, and selector-specific lookups. Keep each lookup bounded and report timeout/no-record/error distinctly.
- LLM calls, when enabled, are the only planned external service calls other than user-requested public-site research and DNS lookups. Never send prospect personal data to an LLM by default; send only the minimum evidence and contact fields needed for a draft, and make the configured provider clear.

## 6. Proposed folder structure

```text
SignalDesk/
├── app.py                         # Streamlit entry point and home/dashboard
├── pages/
│   ├── 1_Workspaces.py
│   ├── 2_Leads.py
│   ├── 3_Research.py
│   ├── 4_ICP_and_Scoring.py
│   ├── 5_Email_Studio.py
│   ├── 6_Campaigns_and_Outreach.py
│   └── 7_Deliverability.py
├── src/
│   └── signaldesk/
│       ├── __init__.py
│       ├── config.py              # Environment-backed settings; no secrets in code
│       ├── domain/
│       │   ├── models.py          # Pydantic input/output/domain models
│       │   ├── enums.py           # Stable status and finding-type values
│       │   └── errors.py          # Domain/service error types
│       ├── db/
│       │   ├── connection.py      # Connection and transaction helpers
│       │   ├── migrations/        # Ordered SQL migration files
│       │   └── repositories/      # Parameterized SQL and row mapping
│       ├── services/
│       │   ├── workspaces.py
│       │   ├── leads.py
│       │   ├── imports.py
│       │   ├── research.py
│       │   ├── scoring.py
│       │   ├── email_studio.py
│       │   ├── outreach.py
│       │   ├── analytics.py
│       │   └── deliverability.py
│       ├── research/
│       │   ├── url_safety.py      # URL, DNS/IP and redirect checks
│       │   ├── fetcher.py         # Bounded requests and robots handling
│       │   └── extractors.py      # HTML text and evidence extraction
│       ├── email/
│       │   ├── providers.py       # Provider protocol and optional adapter
│       │   └── templates.py       # Deterministic evidence-aware fallback
│       └── ui/
│           ├── components.py
│           ├── workspace_context.py
│           └── formatting.py
├── tests/
│   ├── conftest.py
│   ├── unit/
│   │   ├── test_validation.py
│   │   ├── test_scoring.py
│   │   ├── test_email_generation.py
│   │   ├── test_analytics.py
│   │   ├── test_suppression.py
│   │   └── test_url_safety.py
│   ├── integration/
│   │   ├── test_database_repositories.py
│   │   ├── test_import_workflow.py
│   │   └── test_outreach_workflow.py
│   └── fixtures/
│       ├── leads_valid.csv
│       ├── leads_invalid.csv
│       └── public_page.html
├── scripts/
│   └── seed_demo.py               # Opt-in, explicitly synthetic demo records
├── .env.example                   # Variable names and safe placeholders only
├── .gitignore                     # Secrets, local DBs, caches, virtualenv
├── .streamlit/
│   └── config.toml                # Localhost-only Streamlit server defaults
├── requirements.txt
├── PROJECT_SPEC.md
├── BUILD_PLAN.md
└── docs/
    └── AI_BUILD_LOG.md            # Decisions, debugging, and actual validation outcomes
```

Keep the configured MCP settings outside this application structure. Do not read-modify or overwrite the user's MCP configuration as part of application setup.

## 7. Database schema

All tables use integer primary keys unless noted. `created_at`/`updated_at` values are UTC timestamps. Foreign keys are enabled. The schema below describes the intended relational model; exact SQL constraints and migration mechanics are implemented during the database foundation phase.

### 7.1 `workspaces`

Product/business separation and workspace defaults.

- `id`
- `slug` — unique stable key: `general-machines` or `silicon-bricks`
- `name`
- `product_name`
- `value_proposition`
- `target_customer_summary`
- `geography_summary`
- `is_active`
- `created_at`, `updated_at`

Seed only these two workspaces. Keep profile text editable through the workspace UI.

### 7.2 `companies`

- `id`, `workspace_id`
- `name`, `normalized_name`
- `website_url`, `normalized_domain`
- `industry`, `country`, `city`, `description` — nullable when unknown
- `is_synthetic` — marks opt-in demonstration records
- `created_at`, `updated_at`
- Unique within workspace on non-null `normalized_domain`; normalized-name duplicate detection is a warning, not an unconditional uniqueness constraint.

### 7.3 `contacts`

- `id`, `company_id`
- `first_name`, `last_name`, `full_name`
- `job_title`, `department`, `email`, `normalized_email`, `phone`, `linkedin_url`
- `created_at`, `updated_at`
- Unique on `(company_id, normalized_email)` when an email is present. Validate email format at input boundaries; a syntactically valid address is not proof that it exists.

### 7.4 `leads`

A workspace-specific prospect/qualification record linking one company and, optionally, one contact.

- `id`, `workspace_id`, `company_id`, nullable `contact_id`
- `source` — for example `manual`, `csv`, or `synthetic_demo`
- `source_detail` — optional import batch or user note
- `created_at`, `updated_at`
- Prevent duplicate company-only leads and duplicate contact leads within the same company/workspace using partial unique indexes where applicable.
- Enforce that a lead's company and contact belong to the same company/workspace.

### 7.5 `import_batches`

Import audit summary without retaining the uploaded file or raw invalid rows.

- `id`, `workspace_id`
- `filename` — sanitized display name only
- `total_rows`, `valid_rows`, `created_rows`, `duplicate_rows`, `rejected_rows`
- `created_at`

### 7.6 `research_runs`

- `id`, `company_id`
- `status` — `running`, `completed`, `partial`, or `failed`
- `started_at`, nullable `completed_at`
- `pages_attempted`, `pages_researched`
- `error_summary` — safe, concise diagnostic; no secrets or entire response bodies

### 7.7 `research_pages`

One row per fetched public page within a research run.

- `id`, `research_run_id`
- `url`, `final_url` (same as requested URL when redirects are disabled)
- `http_status`, `content_type`, `fetched_at`
- `page_title`
- `fetch_status` — `fetched`, `blocked_by_robots`, `rejected_url`, `too_large`, `timeout`, `http_error`, or `parse_error`
- `content_hash` — optional digest for change detection; do not store full HTML by default

### 7.8 `research_findings`

Traceable facts and clearly distinguished generated summaries.

- `id`, `company_id`, `research_run_id`, nullable `research_page_id`
- `finding_type` — `extracted_fact` or `ai_summary`
- `claim`
- `supporting_excerpt` — source text for an extracted fact; nullable only for a summary
- `source_url` — required for extracted facts
- `generator` — `parser`, `template`, or provider identifier
- `model` — nullable
- `created_at`

### 7.9 `finding_sources`

Evidence links for generated summaries and other derived findings.

- `finding_id` — derived finding
- `source_finding_id` — supporting extracted fact
- Composite primary key `(finding_id, source_finding_id)`; disallow self-reference.
- Service validation ensures summary source rows point to extracted facts for the same company.

### 7.10 `icp_rule_sets` and `icp_rules`

Versioned, workspace-specific scoring configuration.

`icp_rule_sets`:

- `id`, `workspace_id`
- `name`, `version`, `is_active`
- `created_at`, `updated_at`
- One active rule set per workspace.

`icp_rules`:

- `id`, `rule_set_id`
- `criterion` — business segment, geography fit, business activity/project signals, or decision-maker relevance
- `label`, `operator`, `match_value` — editable matching condition
- `weight` — bounded non-negative contribution weight for the ICP Fit Score; weights are normalized over criteria that can actually be evaluated
- `is_enabled`, `sort_order`

### 7.11 `lead_scores` and `lead_score_details`

Persisted, explainable **ICP Fit Score** snapshots; recalculation creates a new snapshot rather than overwriting history. This score measures ICP match only and does not include evidence completeness or confidence.

`lead_scores`:

- `id`, `lead_id`, `rule_set_id`
- `fit_score` — nullable integer from 0 to 100; null means there was not enough known information to evaluate any active rule
- `evaluated_weight` — total weight of rules evaluated as a match or non-match
- `scored_at`

`lead_score_details`:

- `id`, `lead_score_id`
- `criterion`, `rule_label`
- `evaluation_status` — `match`, `non_match`, or `unknown`
- `weight`, `fit_points_awarded`
- `observed_value` — actual input used, or a clear unknown marker
- `rationale`
- nullable `research_finding_id` — evidence for evidence-backed criteria

### 7.12 `lead_evidence_assessments` and `lead_evidence_assessment_details`

Independent snapshots of research evidence completeness and provenance. This measure is not an ICP criterion and never changes the ICP Fit Score.

`lead_evidence_assessments`:

- `id`, `lead_id`
- `confidence_score` — integer from 0 to 100, assessed independently of ICP fit
- `method_version`, `assessed_at`
- `summary` — concise explanation, including when no research evidence is available

`lead_evidence_assessment_details`:

- `id`, `assessment_id`
- `component` — for example research coverage, source attribution, or evidence freshness
- `points_awarded`, `points_possible`, `rationale`
- nullable `research_finding_id` — evidence supporting the assessment component

The confidence indicator describes the completeness, traceability, and freshness of available research. It is not a probability that a claim is true and must not imply independent verification of a source.

### 7.13 `campaigns`

- `id`, `workspace_id`
- `name`, `description`
- `status` — `draft`, `active`, `paused`, or `archived`
- `created_at`, `updated_at`

### 7.14 `email_drafts` and `email_draft_evidence`

`email_drafts`:

- `id`, `workspace_id`, `lead_id`, nullable `campaign_id`
- `status` — `draft` or `approved`
- `subject_a`, `subject_b`, `body`
- `generation_method` — `template` or provider identifier
- `model` — nullable
- `created_at`, nullable `approved_at`, `updated_at`

`email_draft_evidence`:

- `email_draft_id`, `research_finding_id`
- Composite primary key; each linked finding must be an eligible, source-backed fact for the same company's lead.

### 7.15 `outreach_events`

Append-only records of real, manually reported outreach lifecycle events.

- `id`, `workspace_id`, `lead_id`
- nullable `campaign_id`, nullable `email_draft_id`
- `event_type` — `draft`, `approved`, `sent`, `replied`, `positive_reply`, `bounced`, `meeting_booked`, or `unsubscribed`
- `occurred_at`, `recorded_at`
- `note` — optional user-entered context
- `recorded_manually` — true for user-entered events; there is no automated sender in this release

The UI validates sensible transitions and requires approval before a `sent` event. An event records an action that occurred outside the app; it must not be created simply because a draft was generated or approved.

### 7.16 `suppression_records`

Workspace-independent suppression by normalized email, so an unsubscribe or suppression is honored across both workspaces.

- `id`
- `normalized_email` — unique
- `reason` — at least `unsubscribed`, `bounced`, or `manual`
- `source_workspace_id`, nullable
- `created_at`, nullable `reactivated_at`

Active suppression blocks draft generation/approval as appropriate and always blocks recording a new send. Reactivation is an explicit, audited user action; no automatic removal.

### 7.17 `schema_migrations`

- `version` — primary key
- `applied_at`

### 7.18 Relationships and deletion policy

Workspace-owned records are isolated by workspace foreign keys and service checks. Prefer soft archive/status changes over destructive cascades for leads, campaigns, and events so analytics history is retained. Deleting a company with research, drafts, scores, or events should be blocked or implemented as an explicit, confirmed archival workflow.

## 8. Module responsibilities and business rules

### 8.1 Dashboard and analytics

The dashboard offers workspace-filtered totals and campaign views. Counts are based on persisted entities/events:

- Total leads: leads in the selected workspace.
- Qualified leads: leads with an evaluated ICP Fit Score at or above the explicitly displayed workspace threshold; not-scored leads are excluded, not treated as zero.
- Drafts generated: saved email drafts.
- Emails sent: manually recorded `sent` events.
- Replies received, positive replies, and meetings booked: counts of their corresponding recorded events.
- Bounce rate: bounced events divided by sent events.
- Reply rate: replied events divided by sent events.
- Positive reply rate: positive-reply events divided by sent events.

For rates, use the same selected date range and workspace/campaign filters for numerator and denominator. If the denominator is zero, show `N/A`. Document event-count semantics; do not treat opens as a primary metric. Synthetic records are visibly labeled; dashboards disclose when the selected data includes synthetic demo records.

### 8.2 Company workspaces and lead management

- All read/write operations are workspace-scoped.
- CSV import supports a documented set of company/contact columns and explicit column mapping where useful.
- Validate file size, row count, encodings, required headers, cell lengths, URLs, and email format before insert.
- Provide preview counts and row-level rejection reasons without persisting raw rejected rows.
- Duplicate detection uses normalized email, website domain, and company name. Show a reviewable warning; do not silently merge potentially distinct companies.
- Manual create/edit and table search/filter/sort use the same service validation as imports.

### 8.3 Website research and evidence

- Research only websites explicitly supplied by a user.
- Apply URL and DNS/IP safety checks, a request timeout, response-size cap, page-count cap, robots handling, and conservative fetch frequency.
- Do not fetch arbitrary external links, execute scripts, or attempt authentication.
- Store each finding with a URL and supporting excerpt, or link a generated summary to its source findings.
- Distinguish parser-extracted text/facts from AI summaries in schema and UI.
- No-fact/blocked/failed states remain explicit. Research data can become stale; show when it was gathered.

### 8.4 ICP configuration and scoring

Each workspace has an independent, versioned active ICP rule set. Keep the two outputs distinct:

- **ICP Fit Score (0–100):** how closely known prospect attributes match the workspace's ICP.
- **Evidence Confidence (0–100):** how complete, traceable, and fresh the research evidence is.

Evidence Confidence is not an input to ICP Fit Score. A promising lead with little public information must not lose fit points merely because information is missing. For each enabled ICP rule, evaluate only explicit, observed information: a supported match earns its configured weight; an explicitly supported non-match earns zero; missing or ambiguous information is `unknown` and is excluded from both the earned-weight numerator and evaluated-weight denominator. Calculate the fit score as the matched weight divided by evaluated weight, multiplied by 100. If no rule can be evaluated, show **Not scored — insufficient prospect data**, not zero. Display evaluated criteria/weight coverage alongside the result so a high score based on limited known criteria is not overstated.

Evidence Confidence is calculated and shown separately from the available research's coverage, source attribution, and freshness. No research is shown as no/low evidence confidence with a clear explanation, while leaving ICP Fit Score unaffected. Neither measure guesses missing information.

#### Initial editable ICP defaults

These are starting configurations derived only from the product context in this specification. They are hypotheses for the user to edit, not claims that either company has confirmed these scoring preferences. Weights below are relative fit weights, not evidence-confidence points. Each configured rule has an explanation and can be changed or disabled.

| Workspace | Fit criterion | Default weight | Initial match signal |
|---|---|---:|---|
| General Machines — StoreScore | Business segment | 45 | Publicly stated online store/e-commerce business, or an AI team working on shopping agents or commerce. |
| General Machines — StoreScore | Business activity | 35 | Evidence of online purchasing/e-commerce activity, or explicit work on shopping agents or commerce AI. |
| General Machines — StoreScore | Decision-maker relevance | 20 | A contact is explicitly identified as a store owner, or as responsible for relevant shopping-agent/commerce work. Do not assume a title from a job-title list. |
| Silicon Bricks | Business segment | 40 | Publicly stated property developer, mall operator, or contractor. |
| Silicon Bricks | Geography fit | 25 | Explicitly stated operating/project location in India or Thailand. |
| Silicon Bricks | Project/activity signal | 25 | Public evidence of a property, mall, or construction project; building drawings or a 3D-model/render use case count only when explicitly stated. |
| Silicon Bricks | Decision-maker relevance | 10 | A contact is explicitly identified as responsible for a relevant development, mall operation, contracting, or project decision; do not assume a title. |

The General Machines defaults intentionally contain no geography rule because no target geography was specified in the supplied product context. Rules are evaluated from the supplied lead fields or source-backed findings only. A missing location, business activity, segment, or relevant contact role stays unknown; it is not treated as a mismatch. Users can edit the signal text, match conditions, weights, and enabled state in each workspace's ICP editor.

Every score view shows ICP Fit Score, Evidence Confidence, evaluated-rule coverage, active rule-set version, each fit criterion's status and contribution, actual observed value, rationale, and source links when available. Persist both types of snapshots independently so changing ICP rules does not rewrite previous fit explanations and new research does not silently alter a historical evidence assessment.

### 8.5 Email Studio

- Generate two subject variations and a concise body with a personalized opening, relevant evidence-backed observation, workspace value proposition, and one clear CTA.
- Only use source-backed findings for company-specific personalization. Workspace value propositions are product configuration, not prospect facts.
- Store the evidence links and generation method on each draft.
- Template fallback is deterministic, clearly labeled, and available without an API key.
- Optional LLM output is validated against the required shape and source facts. Do not assert that a model response is verified merely because it names a source.
- Never send from the application. Provide copy/export and approval actions only.
- A new draft is blocked for an actively suppressed email. An approved draft is rechecked against suppression before a user records a sent event.

### 8.6 Outreach tracking

Support the requested lifecycle labels: Draft, Approved, Sent, Replied, Positive Reply, Bounced, Meeting Booked, and Unsubscribed. Keep the event history; the visible current state can be derived from events according to explicit transition rules. Allow manual event recording with date/time and optional notes. No bulk-sending integration or automatic sending is in scope.

Unsubscribes and bounces create active suppression records. Suppression is checked across workspaces before any new outreach can be recorded.

### 8.7 Deliverability diagnostics

Given a sending domain and optional DKIM selector, query and report:

- SPF TXT record presence and returned record(s).
- DKIM TXT record at `<selector>._domainkey.<domain>` when a selector is provided.
- DMARC TXT record at `_dmarc.<domain>`.
- MX records for the domain.

Show `found`, `not found`, `lookup error`, or `not checked` distinctly, with returned records where safe and useful. Explain that DNS configuration checks cannot guarantee inbox placement, sender reputation, or deliverability. Do not send test messages.

## 9. Security, privacy, and reliability

- Read secrets only from environment variables via Python-dotenv in local development; `.env` is ignored and `.env.example` contains placeholders only.
- Ignore SQLite files, WAL/SHM files, uploads, cache files, virtual environments, and generated artifacts in Git.
- Use parameterized SQL exclusively; never interpolate user input into SQL statements.
- Validate all user input and uploaded files with Pydantic/domain validators and service-level checks.
- Use SQLite constraints/transactions for consistency and parameterized repository calls.
- Research fetches need SSRF defenses: HTTP(S)-only parsing, no URL credentials, reject non-public IP destinations and unsafe DNS results, bounded response size/time/page count, and validated redirect policy.
- Do not persist secrets, raw HTTP response bodies, or full uploaded files. Retain only needed evidence excerpts and user-entered prospect data.
- Restrict outbound data sent to optional LLM providers and clearly identify the provider. No silent provider fallback.
- Suppression is global across workspaces; suppression checks are part of draft/approval/send-event service invariants.
- No automatic email sending, bulk-sending endpoint, or open-tracking pixel.
- Use explicit logs for operational errors without logging credentials, full prospect records, or provider request bodies.
- Local-first SQLite does not provide user authentication or multi-user access control. Do not expose the app/database to untrusted networks without a separate security design.

## 10. Dependencies and runtime

Planned direct dependencies:

- `streamlit` — UI and navigation.
- `pandas` — CSV preview/import and tabular workflows.
- `requests` — bounded website and optional provider HTTP requests.
- `beautifulsoup4` — static HTML parsing.
- `pydantic` — typed validation and data contracts.
- `python-dotenv` — local environment loading.
- `dnspython` — TXT and MX diagnostics through a portable DNS API.
- `pytest` — tests.

Use Python's standard library for SQLite, logging, URL parsing, hashing, and other simple functionality. Do not add a charting package or provider SDK unless implementation demonstrates a concrete need. Define and test a supported Python version when the project bootstrap is reviewed.

## 11. Acceptance criteria

The first complete release is acceptable when:

1. Both workspaces exist and workspace-scoped data and ICP rules remain isolated.
2. A user can manually add, CSV-import, search, filter, and sort leads; invalid rows and duplicates are surfaced before persistence.
3. Research on an allowed public site produces traceable page findings; unsafe, blocked, or failed fetches are explicit and do not produce invented facts.
4. Each workspace can configure ICP rules and obtain an explainable 0–100 ICP Fit Score independently from Evidence Confidence. Unknown data does not lower fit, and a lead with no evaluable rules is shown as not scored.
5. Email Studio creates two subject options and a body from verified findings, stores evidence links, and labels template vs. LLM generation.
6. Drafts require human approval; no code path sends email. Suppressed contacts cannot be newly sent to through the application workflow.
7. Campaign analytics use actual records, correct denominators, and `N/A` for zero denominators. No fake campaign performance is seeded.
8. SPF, selector-based DKIM, DMARC, and MX diagnostics return explicit lookup states and the inbox-placement caveat.
9. Unit and integration tests cover the business rules and failure cases described in `BUILD_PLAN.md`.
10. Synthetic demo data, if included, is opt-in and visibly marked at record and UI level.
