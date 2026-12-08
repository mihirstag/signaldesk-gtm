# SignalDesk Build Plan

## Status and working agreement

**Status: Phases 0–5 complete; awaiting user review before Phase 6.**

This plan follows the reviewed product specification in `PROJECT_SPEC.md`. Work proceeds in small, testable increments. Each phase must pass its focused tests before the next dependent phase begins. The application code, local database, and secrets remain separate from the user's MCP configuration.

## Delivery sequence

### Phase 0 — Project bootstrap and conventions

**Deliverables**

- Python package skeleton, Streamlit entry point, dependency manifest, `.env.example`, and `.gitignore`.
- `docs/AI_BUILD_LOG.md` maintained for implementation decisions, debugging, and actual test outcomes; never include secrets or sensitive prospect information.
- Environment-backed settings and local database-path configuration.
- Basic logging with safe redaction conventions.
- Minimal app shell with navigation and explicit empty states; no fake dashboard metrics.

**Verification**

- Import/startup smoke test.
- Confirm settings load without requiring optional API credentials.
- Confirm `.env`, local SQLite files (including WAL/SHM), virtual environments, caches, and generated files are ignored.

### Phase 1 — Database foundation and workspaces

**Status: Complete.**

**Deliverables**

- Versioned migrations, SQLite connection/transaction helpers, repositories, and typed domain models.
- Workspace seed for General Machines — StoreScore and Silicon Bricks. Seed Silicon Bricks as the first demonstration workspace; both workspace records exist from the start.
- Workspace selector/context and a basic workspace profile view.

**Verification**

- Migration is repeatable and records schema version.
- Foreign keys are enabled and invalid references fail.
- Repository tests verify workspace isolation, transactions, and constraints using a temporary SQLite database.

### Phase 2 — Lead and company management

**Status: Complete.**

**Deliverables**

- Versioned schema for companies, contacts, leads, and import batches, with workspace/company foreign-key constraints, normalized duplicate keys, and indexes.
- Workspace-scoped company/contact/lead repositories and services with manual create/edit, retrieval, search, filtering, and sorting.
- Streamlit Companies, Contacts, Leads, and CSV Import sections with duplicate/error notices and clear empty states.
- Bounded CSV validation and configurable header mapping, row-level preview, duplicate review, explicit confirmation, transactional commit, and import summary. Uploaded files and raw rejected rows are not persisted.
- Forward-only migration preserving existing contact and lead records while allowing a contact's full name to be derived from either name part.

**Verification**

- Automated tests cover company/contact/lead CRUD, email/URL validation and normalization, duplicate handling, malformed headers/encoding, size and row limits, invalid rows, preview/commit summaries, transaction rollback, migration preservation, and workspace/relationship isolation.
- Full suite: `.\.venv\Scripts\python.exe -m pytest -q -W error` — 50 passed.
- Dependency check: `.\.venv\Scripts\python.exe -m pip check` — no broken requirements.
- Compilation: `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — succeeded.
- Live Streamlit smoke test used an isolated temporary database. Verified manual company/contact/lead create and edit, CSV preview and confirmed import, duplicate-domain warning, workspace isolation, and data persistence after restarting the app. Migration 003 applied on restart; preserved records passed `PRAGMA foreign_key_check`.

### Phase 3 — Website research and evidence provenance

**Status: Complete.**

**Deliverables**

- URL/DNS/IP validation and safe request configuration.
- Robots-aware bounded fetcher with timeout, page/response limits, and explicit fetch outcomes.
- Static HTML parser and source-backed finding persistence.
- Research UI showing source URL, excerpt, finding type, and research timestamp.

**Verification**

- Unit tests for invalid schemes, credentials in URLs, localhost/private/reserved IPs, unsafe DNS results, redirect policy, size/time limits, robots exclusions, and parse failures.
- Use mocked HTTP/DNS responses for tests; normal automated tests make no real network calls.
- Confirm a failed or empty fetch creates no fabricated finding and UI presents the failure accurately.
- Full suite: `.\.venv\Scripts\python.exe -m pytest -q -W error` — 102 passed.
- Dependency check: `.\.venv\Scripts\python.exe -m pip check` — no broken requirements.
- Compilation: `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — succeeded.
- Pylance syntax checks for the new research modules — no syntax errors. Workspace diagnostics reported no findings in Phase 3 files; existing unrelated warnings remain in the lead repository and `tests/test_imports.py`.
- Streamlit startup and the research UI were verified with an isolated temporary database. No public website was accessed during automated verification.
- Requests cannot pin the socket to the address returned during the preceding DNS validation. The implementation documents the resulting DNS-rebinding/TOCTOU limitation and does not claim complete SSRF protection.

### Phase 4 — ICP configuration and explainable scoring

**Status: Complete.**

**Deliverables**

- Workspace-specific, versioned ICP rule sets and editor, with distinct editable defaults for General Machines — StoreScore and Silicon Bricks.
- Deterministic 0–100 ICP Fit Score that evaluates only known signals; unknown rules do not count as misses, and no evaluable criteria produce an explicit not-scored result.
- Separate Evidence Confidence assessment for evidence coverage, attribution, and freshness; it never contributes to fit.
- Persisted independent snapshots and per-criterion explanations for both measures.
- Lead and company score views with observed data, unknown-data status, evaluated-rule coverage, and source links.
- Fingerprint-based recalculation when scoring configuration or relevant lead, company, contact, or research inputs change; previous score snapshots remain inspectable.

**Verification**

- Tests cover each fit criterion, unknown-data exclusion from both numerator and denominator, not-scored behavior when nothing is evaluable, evidence linkage/freshness, rule-set versioning, score bounds, recalculation, workspace isolation, migration upgrade, and rollback.
- Evidence Confidence is calculated and persisted separately and is never included in ICP Fit Score.
- Full suite: `.\.venv\Scripts\python.exe -m pytest -q -W error` — **120 passed**.
- Dependency check: `.\.venv\Scripts\python.exe -m pip check` — no broken requirements.
- Compilation: `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — succeeded.
- Live Streamlit smoke test used an isolated temporary database. Saved a new Silicon Bricks rule-set version, created a company, contact, and lead, and inspected the lead score breakdown: ICP Fit Score 100, Qualified at threshold 71, evaluated weight 75/100, Evidence Confidence 0, and the unknown project/activity criterion excluded from scoring. The zero confidence correctly reflected the absence of source-backed research in this smoke-test database.
- Automated Streamlit tests verify configuration save/versioning and score UI rendering. Service/repository and migration tests use temporary SQLite databases; no configured application database was migrated.
- Phase 5 Email Studio implementation and verification are recorded below.

### Phase 5 — Email Studio and optional LLM adapter

**Status: Complete.**

**Deliverables**

- Migration `006_create_email_drafts.sql` adds workspace/lead-scoped email drafts and exact research-finding associations, with constraints and triggers enforcing source-backed evidence ownership.
- Typed, bounded generation/edit/draft models and deterministic templates for both workspaces, including generic non-personalized drafts when no evidence is selected.
- Explicit Template and optional OpenAI Responses API modes. OpenAI receives only workspace product context and user-selected extracted claims/IDs, and may select at most one exact claim. All subject/body wording is composed locally; the provider cannot supply unsupported free-form prospect claims.
- Optional `OPENAI_API_KEY` and `OPENAI_MODEL` configuration. Credentials are held as secret settings, never persisted, and are not required for application startup or Template mode.
- Email Studio UI for company/lead selection, evidence inspection and selection, generation mode, preview/edit, draft persistence/retrieval, source links, and explicit provider-unavailable/errors. It never sends email.

**Verification**

- Full suite: `.\.venv\Scripts\python.exe -m pytest -q -W error` — **148 passed**.
- Dependency check: `.\.venv\Scripts\python.exe -m pip check` — no broken requirements.
- Compilation: `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — succeeded.
- Migration tests cover schema upgrade, rollback, foreign-key constraints, and evidence eligibility using temporary databases. Workspace isolation, provider errors/timeouts/authentication/malformed responses, privacy payload contents, deterministic output, evidence provenance, and draft create/edit/retrieve are covered.
- OpenAI tests use mocked HTTP; no real API request or email send occurred. Website and DNS tests remain mocked as well.
- Pylance syntax checks passed for the new Phase 5 Python modules. Workspace diagnostics reported no Phase 5 findings; existing unused-import/fixture-argument warnings remain in `src/signaldesk/db/repositories/leads.py` and `tests/test_imports.py`.
- Manual Streamlit verification used an isolated temporary database. In Silicon Bricks, selected a source-backed finding, generated a template draft without an API key, saved and edited it, restarted Streamlit against the same database, and reloaded the draft with its evidence link. The database reported schema version 6 and no foreign-key violations. Switching to General Machines showed no Silicon Bricks company or draft. The research fixture was created with a mocked fetcher; no public site was contacted.
- The configured application database was not used or migrated. No MCP configuration or `.agents` files were changed.

### Phase 6 — Campaigns, approval, events, and suppression

**Deliverables**

- Campaign CRUD and workspace ownership.
- Draft approval and manual outreach-event recording.
- Supported lifecycle labels, event-history view, and current-state derivation.
- Global suppression records and checks at draft, approval, and sent-event boundaries.
- No email-sending function or bulk-send integration.

**Verification**

- Integration tests exercise draft → approved → manually recorded sent → reply/positive reply/meeting and bounce/unsubscribe scenarios.
- Test that sending cannot be recorded before approval and is blocked for suppressed email addresses across either workspace.
- Test that unsubscribe and bounce create active suppression; reactivation requires an explicit action.
- Code-level verification confirms application services contain no mail transport or automatic send path.

### Phase 7 — Analytics from actual records

**Deliverables**

- Workspace/campaign/date filters and dashboard metric cards/charts.
- Counts for leads, qualified leads, drafts, sent, replies, positive replies, meetings, and bounces.
- Bounce, reply, and positive-reply rates with sent-event denominators.
- Empty-data and synthetic-data labels.

**Verification**

- Focused analytics tests with controlled event fixtures verify every count, filter boundary, denominator, zero-denominator `N/A`, and synthetic-data disclosure.
- Ensure draft/approval events are never counted as sent and no rate depends on opens.
- No synthetic outreach results are included in seed data.

### Phase 8 — Deliverability diagnostics

**Deliverables**

- Bounded DNS checks for SPF, optional selector-specific DKIM, DMARC, and MX.
- Per-check `found`, `not found`, `lookup error`, and `not checked` states.
- UI explanation that DNS records do not guarantee inbox placement.

**Verification**

- Tests use a mocked resolver for valid records, missing records, malformed input, and DNS timeouts/errors.
- Confirm no test sends email and no diagnostic result claims inbox placement.

### Phase 9 — Integration, usability, and release readiness

**Deliverables**

- Consistent typography, spacing, navigation, responsive layouts, and shared UI states.
- First complete and demonstrate the Silicon Bricks workflow end to end: lead intake, safe research, separate fit/confidence results, evidence-backed draft, human approval, manual event recording, analytics, and deliverability diagnostics.
- After that workflow passes, configure the same system with the General Machines — StoreScore ICP defaults and verify its separate workspace workflow.
- Optional synthetic demo seed command and conspicuous synthetic labels, if a demo dataset is useful.
- Setup/run instructions and final dependency/version review.
- End-to-end workflow polish and error-message review.

**Verification**

- Run the full pytest suite, static checks selected for the final dependency set, and manual Streamlit smoke test.
- Exercise the Silicon Bricks journey first and then the General Machines journey using an isolated temporary database.
- Review every dashboard value against persisted rows/events and verify no fabricated performance.
- Inspect the Git diff for secrets, local databases, raw uploads, MCP configuration changes, and unrelated files.

## Initial vertical slice

Phases 0–5 are complete. The local workflow includes lead intake, reviewed CSV import, isolated research persistence with mocked website responses, workspace-specific ICP configuration/scoring, and evidence-backed email drafts. General Machines and Silicon Bricks have separate defaults and workspace-isolated records. Wait for user review before beginning Phase 6.

## Testing strategy

- Keep pure business-logic tests fast and network-free.
- Use a fresh temporary SQLite database per test; test migrations and real SQL constraints rather than mocking the persistence layer.
- Mock DNS, HTTP, and LLM interfaces at service boundaries.
- Add integration tests for critical user workflows and cross-workspace/suppression invariants.
- For UI behavior, prefer small service-level tests plus a manual Streamlit smoke test unless an automated browser harness is already available.
- Run the narrowest tests for each phase, then the full suite at release readiness. Report actual command and outcome; do not infer passing tests from code inspection.

## Scope guardrails

- Do not implement email delivery, bulk send, open tracking, scraping behind access controls, or automatic data enrichment from third-party lead databases.
- Do not add user accounts, hosted multi-tenancy, background workers, or deployment infrastructure in the initial local-first release.
- Do not seed invented analytics or claim that diagnostics guarantee inbox delivery.
- Keep MCP configuration untouched and outside the app's settings/database paths.
- Do not begin Phase 6 or any later implementation until the user explicitly authorizes that phase.
