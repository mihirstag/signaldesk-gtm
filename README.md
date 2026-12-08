# SignalDesk

SignalDesk is a local-first Streamlit application for evidence-backed B2B prospect research and outbound management.

> **Current status:** Phases 0–7 (minimal analytics) are implemented. SignalDesk provides two isolated workspaces, workspace-scoped lead management, reviewed CSV import, source-backed website research, explainable ICP scoring, evidence-backed Email Studio drafts, manual campaign/outreach management, and persisted-record analytics. Phase 8 DNS diagnostics are deferred. No sample prospects or campaign metrics are seeded, and no emails are sent.

## Requirements

- Python 3.12.x
- Windows PowerShell commands below assume the project virtual environment is `.venv`.

## Setup

Create and activate a virtual environment if one does not already exist:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Install the project's compatible dependencies:

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Create a local configuration file:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Configuration values:

| Variable | Default | Purpose |
|---|---|---|
| `SIGNALDESK_ENVIRONMENT` | `development` | Application environment label (`development`, `test`, or `production`). |
| `SIGNALDESK_DB_PATH` | `data/signaldesk.sqlite3` | Local database path. Relative paths resolve from the project root. The application creates the parent directory and initializes the SQLite schema on startup. |
| `SIGNALDESK_LOG_LEVEL` | `INFO` | Console log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |
| `OPENAI_API_KEY` | unset | Optional API key for explicitly selected OpenAI draft assistance. Template mode does not need it. |
| `OPENAI_MODEL` | unset | Optional model identifier; required together with `OPENAI_API_KEY` to enable OpenAI mode. |

Keep actual secrets in the ignored `.env` file or environment variables; never put credentials in source files or commit them. The copy command leaves an existing `.env` untouched.

## Run

```powershell
python -m streamlit run app.py
```

The server is configured to listen on `127.0.0.1` only. Silicon Bricks is selected by default; use the sidebar to switch workspaces. The **Workspaces** page edits company and product profiles. The **Leads** page manages companies, contacts, and leads within the active workspace, including search/filter/sort and create/edit flows.

The **Research** page researches a selected company's saved website URL after explicit user action. Requests are limited to public HTTP(S) hosts, robots.txt rules are applied fail-closed, redirects are disabled, and only bounded same-origin HTML pages are processed. Findings are static extracts with their source URL, supporting excerpt, fetch outcome, and retrieval time; the application does not create AI summaries or store full HTML.

The CSV Import section validates UTF-8 CSV files (up to 5 MB and 1,000 data rows), offers column mapping, shows row-level validation and duplicate results, and requires explicit confirmation before committing valid rows. Uploaded bytes are processed in memory; raw rejected rows and uploaded files are not retained. Similar company names require review and are never silently merged.

The **ICP & Scoring** page maintains independent, versioned criteria, weights, and qualification thresholds for General Machines — StoreScore and Silicon Bricks. Lead views show a deterministic ICP Fit Score, the evaluated criteria and explanations, and a separate Evidence Confidence assessment. Unknown criteria are excluded from both the score and its evaluated-weight denominator; if no criteria can be evaluated, the lead is Not Scored. Evidence Confidence is an inspectable coverage/attribution/freshness heuristic, not a probability, and does not change fit. Research findings are linked only when source-backed; old or unavailable evidence is identified rather than invented.

**Email Studio** creates editable drafts for a selected company and lead. Template mode works without credentials. Optional OpenAI mode is an explicit choice and sends only the workspace product context plus user-selected extracted claims and finding IDs; the model can select at most one exact claim. Subject lines, greeting, message structure, value proposition, CTA, and sign-off are assembled locally, so model-generated prospect claims are not inserted into the email. Contact name and other contact details are not sent to the provider. Provider failures are reported without silently switching modes. Drafts retain their generation method/model and exact source-backed evidence links. Email Studio never sends messages.

**Campaigns & Outreach** supports workspace-isolated campaigns, explicit qualified-prospect assignment (with a recorded reason for qualification overrides), ordered manual sequences, campaign-specific draft snapshots and approval, append-only manually recorded activity, and validated transactional CSV outcome import/export. Approved CSV exports exclude contact email, phone, and LinkedIn fields. Bounce and unsubscribe events create global email suppression across workspaces; explicit reactivation is audited and must be performed from the workspace that recorded the event. Campaigns never send email, sequences never run automatically, and campaign counts are operational totals rather than analytics.

**Analytics** filters persisted records by active workspace, optional campaign, and all-history or a custom inclusive date range. It reports lead and qualified-lead counts, saved drafts, manually recorded sends, reply events, positive replies, meetings, and bounces, plus bounce/reply/positive-reply rates. Lead, draft, and outreach dates use their respective creation/occurrence timestamps. Qualified leads use the latest saved ICP Fit Score and display the active workspace threshold. Only `email_sent` events with manual origin count as sent; draft generation, approval, export, and imported sent events do not. Reply events include `reply_received`, `positive_reply`, and `negative_reply`. Rates use event counts over manually recorded sent events and show `N/A` when no sent events exist. Synthetic-data disclosure uses only the explicit lead source and company synthetic flags.

**Deliverability:** DNS diagnostics are not included in this release. SPF, DKIM, DMARC, MX, and inbox-placement checks are deferred. SignalDesk does not send email.

**SSRF limitation:** The research engine resolves and validates every observed DNS address before requests and disables redirects and environment proxies. Requests does not pin the validated address to the socket connection, so a DNS change between validation and connection remains possible. This is defense in depth, not complete SSRF protection. Research does not bypass authentication, CAPTCHA, or access controls.

Minimal Phase 7 analytics are implemented from persisted records; Phase 8 DNS diagnostics are explicitly deferred. The dashboard intentionally shows no sample metrics or fabricated campaign results. Lead, contact, research evidence, ICP rule versions and score snapshots, email drafts, campaigns, approvals, and outreach events are stored in the local SQLite database configured by `SIGNALDESK_DB_PATH`.

## Test

```powershell
python -m pytest -q -W error
```

The tests cover configuration parsing, safe logging, migrations/constraints/transactions/rollback, workspace and lead isolation, CSV validation and rollback, research security and provenance, ICP scoring/versioning/recalculation, email generation/provider privacy/persistence, campaign qualification/approval/sequences/events/suppression, outreach CSV workflows, analytics filters/counts/rates, synthetic-data disclosure, and Streamlit navigation. External website and OpenAI requests are mocked; tests use temporary SQLite databases and do not send email. Latest submission-focused verification: **163 passed** with warnings treated as errors; `pip check`, `compileall -q .`, and `git diff --check` succeeded.
