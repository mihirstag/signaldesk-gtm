# SignalDesk AI Build Log

This log records development workflow, consequential implementation decisions, debugging, and validation. Keep entries factual and concise. Do not record credentials, secrets, or sensitive prospect information.

## 2026-12-07 — Architecture refinements approved

**Workflow:** Updated the approved product specification and phased build plan in response to the requested refinements. No application code was generated, and the MCP configuration was not accessed or changed.

**Decisions recorded:**

- Split lead qualification into an ICP Fit Score and a separate Evidence Confidence measure. Unknown ICP inputs are excluded from fit calculations; no evaluable ICP criteria produce a not-scored state.
- Defined editable, explainable default ICP signals for both workspaces using only the supplied product context. General Machines has no default geographic rule because its target geography was not specified. Contact-role assumptions remain evidence-based rather than inferred from titles.
- Kept the existing implementation phases and prioritized the complete Silicon Bricks workflow before configuring the General Machines workspace.
- Added this development log and clarified that implementation still requires explicit authorization.

**Validation:** Documentation-only update. Confirmed the requested files are present and reviewed the changed scoring and build-sequence sections. No application tests were run because application implementation has not started.

**Next step:** Await user review/authorization before beginning Phase 0.

## 2026-12-07 — Phase 0 implementation

**Scope delivered:** Added the `src/signaldesk` package skeleton, Streamlit entry point and navigation shell, shared design tokens, a startup configuration spinner, Pydantic/.env-backed settings, a configurable local database path, redacting console logging, dependency and package metadata, `.env.example`, `.gitignore`, startup/configuration/navigation tests, and setup instructions in `README.md`. Navigation clearly labels later-phase modules as inactive; the dashboard shows no sample metrics. Configuration resolves the default database path but does not create a database or data directory.

**Security and scope decisions:** Added `.streamlit/config.toml` to bind the development server to `127.0.0.1` and disable usage statistics. The first smoke-test launch used Streamlit's default network binding; after observing network URLs in its startup output, the server was stopped, a loopback-only default was added, and the app was restarted and verified at the local URL. Neither the existing `.agents` folder nor MCP configuration was changed. No Phase 1 work was started.

**Debugging:** The first test run reported 1 failure and 9 passes because a startup-test mock returned `None` where the production logger API returns a `Logger`. Startup now retains the already-configured logger for the error path, and the test uses a logger mock. Pylance also flagged `logging.getLevelName` as deprecated for string-to-level conversion; replaced it with `logging.getLevelNamesMapping()`. The final test run passed.

**Verification performed:**

- Confirmed `.venv` is running Python `3.12.10` and `pyvenv.cfg` identifies the same version.
- `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` — completed successfully; installed Streamlit 1.68.0, pandas 2.3.3, Pydantic 2.14.4, and pytest 8.4.2 (along with the declared dependencies).
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — completed successfully.
- `.\.venv\Scripts\python.exe -m pytest -q` — **11 passed**.
- Pylance Python syntax checks reported no syntax errors; workspace diagnostics returned no issues after the deprecation fix.
- `.\.venv\Scripts\python.exe -m streamlit run app.py` — server started on `127.0.0.1:8501`; `/_stcore/health` returned HTTP 200 (`ok`), `/` returned HTTP 200, and the browser showed the SignalDesk sidebar and empty states. Confirmed startup did not create the configured SQLite database. The test server was stopped after verification.

**Next step:** Stop for user review. Do not start Phase 1 without a separate instruction.

## 2026-12-07 — Phase 1 database foundation and workspaces

**Scope delivered:** Added short-lived SQLite connection helpers with foreign-key enforcement on every connection, explicit `BEGIN IMMEDIATE` transaction handling, a versioned migration runner and schema tracker, and the initial `workspaces` migration. Added validated workspace domain models, a parameterized repository, a workspace service, idempotent initial records for `general-machines` and `silicon-bricks`, and session-backed active workspace selection defaulting to Silicon Bricks. Startup initializes the configured local database and seeds only missing workspace slugs; saved profile edits are preserved. The Streamlit sidebar now switches workspaces, and the Workspaces page edits company, product, customer, value proposition, and geography profile fields. No Phase 2 functionality was added.

**Implementation decisions and debugging:** Migration statements are executed individually inside transactions rather than through `executescript`, which can implicitly commit. Migration tracking rows are written in the same transaction as their schema changes. The first focused test collection exposed a Python import-name collision between `db/migrations.py` and the `db/migrations/` SQL package; the runner was renamed to `db/migration_runner.py`, and imports were updated. Pylance reported the deprecated `Iterator` annotation pattern for `@contextmanager`; changed the helpers to `Generator` annotations and rechecked the workspace. An initial live HTTP-only smoke check reached Streamlit's static shell before a browser session had executed the app script; connecting with the integrated browser triggered startup, after which the seeded database and workspace-switch interaction were verified.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q` — **24 passed**.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — completed successfully.
- Pylance workspace diagnostics — **no issues**.
- Streamlit started on `127.0.0.1:8512` with an isolated temporary database. The health endpoint and app route returned HTTP 200; an interactive browser session showed Silicon Bricks selected by default and successfully switched to General Machines — StoreScore. The live database contained exactly the two expected workspace slugs and schema version 1.
- Edited the Silicon Bricks workspace name through the live profile form, stopped and restarted Streamlit against the same temporary database, and confirmed the edited name remained visible with the stable `silicon-bricks` slug. The isolated smoke-test databases were removed after verification.
- Automated Streamlit tests verified default selection, workspace switching, profile page rendering, and profile save. Temporary-database service tests verified duplicate-slug constraints, workspace isolation, repeated startup/seeding, and preservation of an edited profile after database reinitialization.
- No `.agents` files or MCP configuration were changed.

**Next step:** Stop for user review. Do not start Phase 2 until separately approved.

## 2026-12-08 — Phase 2 lead and company management

**Scope delivered:** Added the Phase 2 companies, contacts, leads, and import-batch schema with workspace/company relationship constraints, normalized duplicate keys, partial unique indexes, and workspace-scoped repositories/services. Added company, contact, lead, and CSV Import UI sections with search/filter/sort, create/edit, relationship selection, column mapping, row validation preview, duplicate warnings, explicit import confirmation, and transactional import summary. Uploaded CSV bytes are handled in memory, and import batches retain only the sanitized filename and summary. No Phase 3 research, scoring, or email functionality was added.

**Data integrity and debugging decisions:** The contact model's validated full-name derivation supports either name component or an explicit name. Review of the database constraints showed the earlier schema still rejected a contact with only a last name, so migration `003_allow_partial_contact_names.sql` rebuilds the contacts/leads tables transactionally, relaxes only that constraint, and preserves existing contact/lead IDs and relationships. A migration-upgrade test verifies existing rows, lead links, and foreign-key integrity. A live CSV smoke-test initially used misaligned blank columns; the row was rejected with clear field-specific validation errors. The test file was corrected and the UI preview/confirmation/import succeeded. The workspace isolation UI test was aligned with the actual Leads empty-state text.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q -W error tests\test_lead_management.py tests\test_imports.py tests\test_lead_management_ui.py tests\test_app_startup.py tests\test_app_shell.py` — **32 passed**.
- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **50 passed**. Warnings were treated as errors.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — completed successfully.
- Started Streamlit on `127.0.0.1:8537` with `SIGNALDESK_DB_PATH` set to a unique temporary database; `/_stcore/health` returned `ok`.
- Through the browser, created and edited a company, created and edited a contact, created and edited a company-only lead, and imported a valid CSV after preview and explicit confirmation. The import summary reported 1 total/valid row, 1 company, 1 contact, 1 lead, 0 duplicates, and 0 rejected rows. A separate duplicate-domain CSV preview reported 2 duplicate rows and 0 valid rows; it was not committed.
- Switched to General Machines and confirmed its Companies view was empty; switched back to Silicon Bricks and confirmed its data remained available.
- Stopped and restarted Streamlit against the same temporary database. Startup applied migration version 3. The Companies view showed the persisted records; a read-only database check confirmed 2 workspaces, 2 companies, 2 contacts, 2 leads, 1 import batch, schema version 3, and no `PRAGMA foreign_key_check` violations. The migration test separately verified that contact and lead relationships survive a version-2 upgrade.
- Tests use temporary databases; no configured application database was migrated. No network calls, emails, MCP configuration, or `.agents` files were used or changed.

**Next step:** Stop for user review. Do not start Phase 3 until separately approved.

## 2026-12-08 — Phase 4 ICP configuration and explainable scoring

**Scope delivered:** Added migration `005_create_icp_scoring.sql`, typed scoring models, workspace-scoped scoring persistence and services, versioned ICP configuration for General Machines — StoreScore and Silicon Bricks, score snapshot persistence, and the ICP & Scoring page. Leads and company details now show ICP Fit Score, qualification, evaluated-weight coverage, per-criterion explanations, and a separate Evidence Confidence breakdown. Unknown criteria are excluded from fit calculations; no evaluable criteria produce Not Scored. Evidence is associated only through source-backed Phase 3 research records. Fingerprints trigger recalculation on score reads after relevant configuration, lead, company/contact, or research inputs change; earlier snapshots are retained.

**Implementation decisions:** Kept Evidence Confidence separate from ICP Fit Score; it summarizes evidence coverage, attribution, and freshness and is not a probability. Research older than the configured freshness window is not used as current fit evidence and is explicitly identified. The application does not fabricate evidence or treat missing data as a negative. Rule-set changes create new versions, while score reads refresh stale snapshots on demand; no background worker was introduced. Both workspaces have independent defaults and persisted versions.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **120 passed**.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — completed successfully.
- Migration tests verify upgrade to version 5, foreign-key integrity, and rollback using temporary SQLite databases.
- Streamlit manual smoke test used a temporary database. Saved a new Silicon Bricks ICP rule-set version and created a temporary company, contact, and lead. The lead view displayed score 100, Qualified at threshold 71, evaluated weight 75/100, Evidence Confidence 0, and an unknown project/activity criterion excluded from the denominator. The empty evidence result was expected because no research was performed in that isolated smoke test.
- Automated UI tests cover scoring-page rendering and saving a persistent rule-set version. Scoring and migration tests use temporary databases; no configured application database was migrated.
- No Phase 5 functionality was implemented. The live smoke test used only the temporary database; the configured application database and MCP configuration were not changed.

**Limitations:** Recalculation is lazy and occurs when scores are read, rather than via a background job. Evidence Confidence is a transparent heuristic, not a statistical likelihood. General Machines and Silicon Bricks defaults are starting ICP hypotheses and remain user-editable.

**Next step:** Stop for user review. Do not start Phase 5 until separately approved.

## 2026-12-08 — Phase 3 website research and evidence provenance

**Scope delivered:** Added migration `004_create_website_research.sql` for research runs, page outcomes, source-backed findings, and finding-source relationships. Added typed research models, workspace-scoped persistence/service layers, strict URL and public DNS validation, a bounded Requests fetcher, fail-closed robots.txt handling, same-origin-only HTML fetching with redirects disabled, static BeautifulSoup extraction, and a Research page with run history, page outcomes, status, and source excerpts. Complete response HTML remains in memory only; the database stores metadata, an optional content digest, and literal source excerpts. No AI summaries, lead scoring, email generation, or Phase 4 functionality were added.

**Safety decisions and limitations:** URL validation rejects non-HTTP(S) schemes, credentials, malformed/local/internal names, non-public IP literals, and DNS answers that include any non-public address. DNS resolution is bounded and repeated before each HTTP request; Requests uses explicit connect/read timeouts, disables redirects, environment proxies, and session authentication/cookies, and only accepts bounded HTML. Robots permission must be established before page requests; unknown robots outcomes fail closed. Requests does not pin the validated DNS address to its socket, so DNS rebinding between validation and connection remains possible. The UI and README explicitly state that the implementation is not complete SSRF protection. No automated test makes a real DNS or HTTP request.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **102 passed**.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — completed successfully.
- Pylance syntax checks for the research modules reported no syntax errors. Workspace diagnostics reported no Phase 3 findings; the remaining diagnostics are pre-existing unused imports/parameters in the lead repository and `tests/test_imports.py`.
- Started Streamlit on `127.0.0.1:8591` with a unique temporary SQLite database. Health and app routes returned HTTP 200. The browser showed Silicon Bricks selected, opened the Research page, and displayed an isolated company with the research action correctly disabled because it had no website. A read-only database check confirmed schema version 4, exactly the two initial workspaces, one temporary test company, no research runs, and no `PRAGMA foreign_key_check` violations. The server and temporary database were stopped/cleaned up after verification.
- Research service tests used temporary databases and mocked fetch results. URL tests used injected DNS answers, and fetcher tests used mocked Requests sessions. No real website was contacted and no configured application database was migrated.
- No dependencies were added. No `.agents` files or MCP configuration were changed.

**Next step:** Stop for user review. Do not start Phase 4 until separately approved.

## 2026-12-08 — Phase 5 Email Studio and optional LLM adapter

**Scope delivered:** Added migration `006_create_email_drafts.sql`, typed email generation/draft models, deterministic templates for both workspaces, an optional Requests-backed OpenAI Responses adapter, workspace-scoped draft/evidence persistence, optional OpenAI environment settings, and the Email Studio page. Drafts are editable and retain generation method, model identifier, UTC timestamps, and exact source-backed research finding associations. No campaign, outreach event, approval workflow, or email-sending capability was added.

**Evidence and privacy decisions:** Only fetched, source-backed `extracted_fact` findings for the selected lead's company/workspace are eligible. Selected evidence IDs are checked before generation and again before persistence; database triggers enforce evidence eligibility and lead/company consistency. OpenAI mode sends only product context and user-selected finding claims/IDs, and accepts at most one exact selected claim. The application composes both subject lines, greeting, body, CTA, and sign-off locally; no free-form model text is used as prospect claims. Contact name, email, phone, LinkedIn URL, and source URLs are not sent to OpenAI. The API key is optional, stored as a secret setting, and never written to draft rows. Provider failures are explicit and do not trigger template fallback.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **148 passed**; warnings were treated as errors.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — completed successfully.
- Migration upgrade and rollback, workspace isolation, evidence integrity, draft persistence/edit/retrieval, template behavior, provider response/error handling, and privacy payload checks passed in tests using temporary databases and mocked external dependencies.
- Pylance syntax checks passed for the new Phase 5 modules. Workspace diagnostics reported no findings in Phase 5 files; remaining diagnostics are pre-existing unused imports/fixture arguments in the lead repository and `tests/test_imports.py`.
- Started Streamlit on `127.0.0.1:8742` with a temporary database under the system temp directory. The isolated fixture used a mocked research fetcher. In Silicon Bricks, selected evidence, generated and saved a template draft without an API key, edited it, restarted Streamlit against the same database, and reloaded the draft with its source association. The temporary database was at schema version 6 with no foreign-key violations. Switching to General Machines showed an empty Email Studio, confirming workspace separation.
- No OpenAI API request, real website request, or email send was performed. The configured application database, `.agents`, and MCP configuration were not changed.

**Limitations:** OpenAI behavior was validated with mocked HTTP responses only; a real API key/model request was not made. OpenAI mode intentionally uses the model only to select an exact user-selected evidence claim; all email wording is generated locally to prevent unsupported model-written claims. Existing Phase 3 Requests DNS-rebinding/connection-pinning limitations remain as documented.

**Next step:** Phase 5 is complete; Phase 6 implementation and verification are recorded below. Stop before Phase 7 until the user approves it.

## Phase 6 — Campaign management and manual outreach

**Scope delivered:** Added migration `007_create_campaigns_and_outreach.sql` without modifying migrations 001–006. The migration adds workspace-constrained campaigns and prospects, a three-step sequence, immutable campaign-specific draft snapshots and approvals, append-only outreach events, import batches, and audited global suppression records. Added typed campaign/outreach models, workspace-scoped repositories and services, CSV preview/import/export, and the Campaigns & Outreach page. Campaign prospect rows retain qualification and score snapshots; non-qualified/not-scored inclusion requires an explicit reason. Sequence operations are manual only. Phase 5 email drafts remain unchanged when associated and approved for a campaign.

**Safety and data decisions:** Composite foreign keys and service/repository scoping validate campaign, lead, contact, draft, sequence, and workspace relationships. Repeated active assignment and duplicate events are rejected. CSV outcomes are previewed and imported transactionally; export omits email, phone, and LinkedIn details. Bounce/unsubscribe creates a global suppression keyed by normalized email and blocks draft/outbound actions in both workspaces. Reactivation requires an audit reason and can be performed only from the source workspace. No email transport, automatic sequence execution, analytics dashboard, or deliverability diagnostics were added.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **156 passed**.
- Targeted campaign, migration, Email Studio, and app-shell tests — **46 passed**.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q app.py src tests` — succeeded.
- Migration tests apply schema version 7 to temporary databases, verify rollback of an invalid migration 007 to version 6, and check foreign-key integrity. The configured application database was not migrated.
- Pylance diagnostics for the campaign repository and Campaigns & Outreach UI reported no findings.
- Started Streamlit on `127.0.0.1:8744` using a disposable database. Created a campaign in the UI and inspected its overview, prospect empty state, activity timeline, and global suppression empty state. Stopped the app and removed the temporary database. Stateful suppression reactivation is covered by automated service tests; the manual smoke test did not seed a suppression record.
- No email was sent, no real provider/network request was made, and no Phase 7 work was started.

**Limitations:** Suppression is global by normalized email, while its record is visible/reactivatable only in the workspace that recorded the source event. Performance analytics remain out of scope until Phase 7. Manual UI smoke testing did not exercise a populated prospect or suppression workflow; those boundaries are covered by automated tests.

**Next step:** Stop for user review. Do not start Phase 7 without approval.

## 2026-12-08 — Submission-focused analytics and release checks

**Scope delivered:** Added typed analytics filters/results, a read-only workspace-scoped SQLite repository query, an analytics service, and a minimal Analytics navigation page. The view supports the active workspace, an optional campaign, and all history or an inclusive custom date range. It displays the eight requested counts, the active ICP threshold, three rates, an empty state, and disclosure based only on explicit synthetic lead/company markers. No migration, table, event type, charting dependency, or external service was added. The Deliverability page now explicitly says DNS diagnostics are deferred and email is not sent by SignalDesk.

**Metric semantics:** Leads are date-filtered by creation time, drafts by creation time, and events by occurrence time. Campaign selection scopes leads to campaign assignments, drafts to campaign associations, and events to their campaign. Qualified leads use the latest saved score from the active workspace ICP at or above its displayed threshold; not-scored leads are excluded. Sent counts include only manually originated `email_sent` events. Reply counts include `reply_received`, `positive_reply`, and `negative_reply`; positive replies are included in the reply count. Each rate divides its event count by manually recorded sent events and is `N/A` when that denominator is zero.

**Verification performed:**

- `.\.venv\Scripts\python.exe -m pytest -q -W error` — **163 passed**.
- `.\.venv\Scripts\python.exe -m pip check` — `No broken requirements found.`
- `.\.venv\Scripts\python.exe -m compileall -q .` — succeeded.
- `git diff --check` — succeeded.
- Focused analytics tests cover all requested counts/rates, zero denominator, workspace/campaign isolation, inclusive date boundaries, draft/approval versus sent semantics, imported versus manual sent events, empty data, and explicit synthetic flags versus misleading names.
- Pylance diagnostics for the new analytics modules and modified app shell reported no findings.
- Manual Streamlit check used a temporary database on `127.0.0.1:8745`. Analytics displayed zero counts, `N/A` rates, the threshold, and an empty state. Deliverability displayed the explicit deferred message. The server and temporary database were stopped/removed.
- README setup/run instructions were reviewed. Existing automated UI/service tests cover the component workflow; the manual smoke test did not populate and traverse the entire prospect-to-export workflow. No configured database was migrated, and no email, external API call, DNS lookup, or real prospect interaction occurred.

**Phase status:** Minimal Phase 7 analytics and the focused submission-readiness checks are complete. Phase 8 DNS diagnostics are explicitly deferred; they were not implemented.

**Next step:** Stop for submission review; do not begin DNS diagnostics or additional roadmap work without authorization.
