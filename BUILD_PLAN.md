# SignalDesk Build Plan

## Status and working agreement

**Status: Phases 0–7 (minimal analytics) implemented and verified. Phase 8 is deferred; the focused Phase 9 release-readiness pass is complete.**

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

**Status: Implemented and verified.**

**Deliverables**

- Versioned migration `007_create_campaigns_and_outreach.sql` adds workspace-bound campaigns, prospect assignments, ordered sequence steps, immutable email-draft snapshots/approval, append-only outreach events, import batches, and audited global email suppression. Migrations 001–006 were not modified.
- Workspace-isolated campaign creation/editing and overview; qualified leads can be assigned, while Not Qualified/Not Scored leads require a saved override reason. Duplicate active assignments and cross-workspace references are rejected.
- Campaign-specific draft association, immutable content snapshot, explicit approve/reject actions, and separately tracked preparation/approval/export events. The Phase 5 draft remains unchanged.
- Initial, Follow-up 1, and Follow-up 2 steps with validated delays and explicit start/pause/resume/complete controls. No sequence step is sent automatically.
- Append-only event history for sent (manual record), replies, positive/negative replies, bounce, unsubscribe, and meeting booked, with duplicate detection and campaign/lead/contact/draft relationships.
- CSV export contains approved subject/body content and company/campaign identifiers but omits contact email, phone, and LinkedIn details. Outcome CSV import previews validation/duplicates and commits transactionally within the active workspace.
- Bounce/unsubscribe creates global suppression and blocks drafts and outbound activity across both workspaces. Explicit audited reactivation is limited to the workspace that recorded the source event. Prospect outreach state is derived from current suppression and recorded events.
- Streamlit Campaigns & Outreach page provides campaign management, prospect assignment, sequence/draft approval, activity timeline, suppression controls, and CSV workflows. No sending, automatic follow-ups, analytics dashboard, or deliverability feature was added.

**Verification**

- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **156 passed**; warnings treated as errors.
- Targeted campaign, database migration, Email Studio, and app-shell tests — **46 passed**.
- Tests cover campaign CRUD/isolation, qualification override, duplicate assignment, draft association/snapshots/approval/rejection, sequence validation/transitions, event history/duplicates, suppression across workspaces/reactivation audit, CSV import/export and rollback, migration rollback, and Phase 0–5 regression behavior.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — succeeded.
- Migration tests upgrade temporary databases through version 7, verify rollback of a failed version-7 migration to version 6, and check foreign-key integrity. The configured application database was not migrated.
- Pylance diagnostics for `src/signaldesk/ui/campaigns_page.py` and `src/signaldesk/db/repositories/campaigns.py` — no findings.
- Manual Streamlit verification used a disposable database on `127.0.0.1:8744`: created a campaign, inspected its overview, prospects empty state, activity timeline, and global suppression empty state. The server and temporary database were stopped/removed. The reactivation control is covered by service/UI tests but was not manually exercised with a real suppression record.
- No email was sent, no OpenAI/network request was made, and no Phase 7 work was started.

**Limitations**

- Email-suppression status is global by normalized address; records are listed and reactivated only from the workspace that recorded their source event.
- Manual UI smoke testing used empty prospect/activity data; cross-workspace and stateful workflows are verified in automated temporary-database tests.
- At Phase 6 completion, analytics remained planned for Phase 7; the focused implementation and verification are recorded below.

### Phase 7 — Analytics from actual records

**Status: Minimal submission-focused analytics implemented and verified. No schema migration was needed.**

**Deliverables**

- Read-only SQLite analytics for the active workspace, an optional workspace-owned campaign, and all history or a custom inclusive UTC date range.
- Counts for total leads, qualified leads, saved drafts, manually recorded sent events, reply events, positive reply events, meetings booked, and bounces.
- Qualified leads use the latest saved score for the active ICP rule set and the displayed workspace threshold; leads without a scored fit are excluded.
- Lead counts filter by lead creation time, draft counts by draft creation time, and event counts by event occurrence time. Campaign selection scopes leads by campaign assignment, drafts by campaign association, and events by campaign ID.
- Sent counts include only `email_sent` events with `origin = 'manual'`; draft, approval, export, and imported sent records do not count as manually sent. Reply events include `reply_received`, `positive_reply`, and `negative_reply`.
- Bounce, reply, and positive-reply event rates use manually recorded sent-event counts as the denominator; zero denominators display `N/A`.
- Synthetic-data disclosure is based only on the explicit `leads.source = 'synthetic_demo'` or `companies.is_synthetic` markers in the selected dataset. No chart or new schema/table was necessary for this minimal view.

**Verification**

- Analytics and navigation tests cover all eight counts, all three rates, date boundaries, workspace/campaign isolation, imported versus manual sent events, non-synthetic name text, explicit synthetic markers, empty results, and `N/A` denominators.
- Full suite: `.\.venv\Scripts\python.exe -m pytest -q -W error` — **163 passed**; warnings treated as errors.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q .` — succeeded.
- `git diff --check` — succeeded.
- Pylance diagnostics for analytics domain, repository, service, UI, and app shell — no findings.
- Manual Streamlit verification on an isolated temporary database showed all eight zero-valued metric cards, `N/A` rates, the empty state, the displayed ICP threshold, and the explicit Deliverability deferral. No configured database or production/outreach event was used.

### Phase 8 — Deliverability diagnostics

**Status: Deferred at the user's request; not implemented.**

**Deliverables**

- No SPF, DKIM, DMARC, MX, DNS, or inbox-placement checks are present in this release.
- The Deliverability navigation page explicitly states that diagnostics are deferred and that SignalDesk does not send email.

**Verification**

- Automated navigation tests and manual UI inspection verify the deferred-status message.
- No DNS lookups were added or performed.

### Phase 9 — Integration, usability, and release readiness

**Status: Focused submission-readiness checks completed; no broad redesign or new workflows added.**

**Deliverables**

- Reviewed README setup/run steps and current local-first/no-send boundaries.
- Verified navigation routes for analytics and deferred deliverability; existing automated UI coverage remains in place for leads, research, scoring, Email Studio, and campaigns.
- Verified analytics workspace separation and campaign scoping with temporary-database fixtures.
- Preserved the existing two-workspace and Phase 0–6 workflows. No demo seed records, external services, or broad UI refactors were added.

**Verification**

- The full regression suite, dependency check, compilation, and whitespace validation passed as recorded above.
- Manual live UI check used a temporary database and verified analytics empty-state output and the deferred Deliverability message. It did not populate and manually traverse the entire prospect-to-export workflow; its component workflows are covered by existing automated tests.
- No emails, external API calls, DNS lookups, or real prospect interactions occurred. The configured database, `.agents`, and MCP configuration were untouched.

## Initial vertical slice

Phases 0–7 minimal analytics are implemented. The local workflow includes lead intake, reviewed CSV import, isolated research persistence, workspace-specific ICP configuration/scoring, evidence-backed email drafts, campaign-specific approvals, manual outreach tracking, and analytics from saved records. General Machines and Silicon Bricks remain workspace-isolated. Phase 8 deliverability diagnostics are explicitly deferred.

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
- Do not begin deferred Phase 8 DNS diagnostics or expand the Phase 9 release-readiness work without explicit user authorization.
