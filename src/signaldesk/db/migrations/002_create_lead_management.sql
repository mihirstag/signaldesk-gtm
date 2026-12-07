CREATE TABLE companies (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    name TEXT NOT NULL
        CHECK (length(trim(name)) BETWEEN 1 AND 200),
    normalized_name TEXT NOT NULL
        CHECK (length(trim(normalized_name)) BETWEEN 1 AND 200),
    website_url TEXT
        CHECK (website_url IS NULL OR length(trim(website_url)) <= 2048),
    normalized_domain TEXT
        CHECK (
            normalized_domain IS NULL OR
            length(trim(normalized_domain)) BETWEEN 1 AND 253
        ),
    industry TEXT
        CHECK (industry IS NULL OR length(trim(industry)) <= 120),
    country TEXT
        CHECK (country IS NULL OR length(trim(country)) <= 120),
    city TEXT
        CHECK (city IS NULL OR length(trim(city)) <= 120),
    description TEXT
        CHECK (description IS NULL OR length(trim(description)) <= 2000),
    is_synthetic INTEGER NOT NULL DEFAULT 0
        CHECK (is_synthetic IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, workspace_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX uq_companies_workspace_domain
    ON companies (workspace_id, normalized_domain)
    WHERE normalized_domain IS NOT NULL;
CREATE INDEX ix_companies_workspace_name
    ON companies (workspace_id, normalized_name);
CREATE INDEX ix_companies_workspace_industry
    ON companies (workspace_id, industry);
CREATE INDEX ix_companies_workspace_country
    ON companies (workspace_id, country);

CREATE TABLE contacts (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    first_name TEXT NOT NULL
        CHECK (length(trim(first_name)) BETWEEN 1 AND 100),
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

CREATE UNIQUE INDEX uq_contacts_company_email
    ON contacts (company_id, normalized_email)
    WHERE normalized_email IS NOT NULL;
CREATE INDEX ix_contacts_company_name
    ON contacts (company_id, full_name COLLATE NOCASE);

CREATE TABLE leads (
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
        REFERENCES contacts(id, company_id) ON DELETE RESTRICT
);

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

CREATE TABLE import_batches (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    filename TEXT NOT NULL
        CHECK (length(trim(filename)) BETWEEN 1 AND 255),
    total_rows INTEGER NOT NULL CHECK (total_rows >= 0),
    valid_rows INTEGER NOT NULL CHECK (valid_rows >= 0),
    created_rows INTEGER NOT NULL CHECK (created_rows >= 0),
    duplicate_rows INTEGER NOT NULL CHECK (duplicate_rows >= 0),
    rejected_rows INTEGER NOT NULL CHECK (rejected_rows >= 0),
    created_at TEXT NOT NULL,
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT,
    CHECK (total_rows = valid_rows + duplicate_rows + rejected_rows),
    CHECK (created_rows <= valid_rows)
);

CREATE INDEX ix_import_batches_workspace_created
    ON import_batches (workspace_id, created_at DESC);
