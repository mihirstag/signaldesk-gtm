CREATE TABLE contacts_new (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    first_name TEXT NOT NULL DEFAULT ''
        CHECK (length(trim(first_name)) <= 100),
    last_name TEXT NOT NULL DEFAULT ''
        CHECK (length(trim(last_name)) <= 100),
    full_name TEXT NOT NULL
        CHECK (length(trim(full_name)) BETWEEN 1 AND 200),
    job_title TEXT
        CHECK (job_title IS NULL OR length(trim(job_title)) <= 160),
    department TEXT
        CHECK (department IS NULL OR length(trim(department)) <= 120),
    email TEXT
        CHECK (email IS NULL OR length(trim(email)) BETWEEN 1 AND 254),
    normalized_email TEXT
        CHECK (
            normalized_email IS NULL OR
            length(trim(normalized_email)) BETWEEN 1 AND 254
        ),
    phone TEXT
        CHECK (phone IS NULL OR length(trim(phone)) <= 80),
    linkedin_url TEXT
        CHECK (linkedin_url IS NULL OR length(trim(linkedin_url)) <= 2048),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, company_id),
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE RESTRICT,
    CHECK (
        (email IS NULL AND normalized_email IS NULL) OR
        (email IS NOT NULL AND normalized_email IS NOT NULL)
    )
);

INSERT INTO contacts_new (
    id, company_id, first_name, last_name, full_name, job_title, department,
    email, normalized_email, phone, linkedin_url, created_at, updated_at
)
SELECT
    id, company_id, first_name, last_name, full_name, job_title, department,
    email, normalized_email, phone, linkedin_url, created_at, updated_at
FROM contacts;

CREATE TABLE leads_new (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    contact_id INTEGER,
    source TEXT NOT NULL
        CHECK (source IN ('manual', 'csv', 'synthetic_demo')),
    source_detail TEXT
        CHECK (source_detail IS NULL OR length(trim(source_detail)) <= 4096),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, workspace_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT,
    FOREIGN KEY (company_id, workspace_id)
        REFERENCES companies(id, workspace_id) ON DELETE RESTRICT,
    FOREIGN KEY (contact_id, company_id)
        REFERENCES contacts_new(id, company_id) ON DELETE RESTRICT
);

INSERT INTO leads_new (
    id, workspace_id, company_id, contact_id, source, source_detail,
    created_at, updated_at
)
SELECT
    id, workspace_id, company_id, contact_id, source, source_detail,
    created_at, updated_at
FROM leads;

DROP TABLE leads;
DROP TABLE contacts;

ALTER TABLE contacts_new RENAME TO contacts;
ALTER TABLE leads_new RENAME TO leads;

CREATE UNIQUE INDEX uq_contacts_company_email
    ON contacts (company_id, normalized_email)
    WHERE normalized_email IS NOT NULL;
CREATE INDEX ix_contacts_company_name
    ON contacts (company_id, full_name COLLATE NOCASE);

CREATE UNIQUE INDEX uq_leads_workspace_company_only
    ON leads (workspace_id, company_id)
    WHERE contact_id IS NULL;
CREATE UNIQUE INDEX uq_leads_workspace_contact
    ON leads (workspace_id, company_id, contact_id)
    WHERE contact_id IS NOT NULL;
CREATE INDEX ix_leads_workspace_created
    ON leads (workspace_id, created_at DESC);
CREATE INDEX ix_leads_workspace_source
    ON leads (workspace_id, source);
