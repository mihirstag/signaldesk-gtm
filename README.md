# SignalDesk

SignalDesk is a local-first Streamlit application for evidence-backed B2B prospect research and outbound management.

> **Current status:** Phases 0–2 are implemented. SignalDesk provides two isolated workspaces, editable company profiles, workspace-scoped company/contact/lead management, and reviewed CSV import. Website research, ICP scoring, email drafts, campaigns, analytics, and DNS diagnostics are planned for later phases. No sample prospects or campaign metrics are seeded, and no emails are sent.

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

Keep actual secrets in the ignored `.env` file or environment variables; never put credentials in source files or commit them. The copy command leaves an existing `.env` untouched.

## Run

```powershell
python -m streamlit run app.py
```

The server is configured to listen on `127.0.0.1` only. Silicon Bricks is selected by default; use the sidebar to switch workspaces. The **Workspaces** page edits company and product profiles. The **Leads** page manages companies, contacts, and leads within the active workspace, including search/filter/sort and create/edit flows.

The CSV Import section validates UTF-8 CSV files (up to 5 MB and 1,000 data rows), offers column mapping, shows row-level validation and duplicate results, and requires explicit confirmation before committing valid rows. Uploaded bytes are processed in memory; raw rejected rows and uploaded files are not retained. Similar company names require review and are never silently merged.

Other planned sections clearly show that they are not interactive. The dashboard intentionally shows no sample metrics or fabricated campaign results. Lead and contact changes are stored in the local SQLite database configured by `SIGNALDESK_DB_PATH`.

## Test

```powershell
python -m pytest
```

The tests cover configuration parsing, safe logging, database migrations/constraints/transactions, workspace and lead isolation, company/contact/lead validation and persistence, CSV validation/preview/commit/rollback, and Streamlit startup and UI flows. All normal tests use temporary SQLite databases and do not require network access.
