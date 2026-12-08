CREATE TABLE research_runs (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('running', 'completed', 'partial', 'failed')),
    started_at TEXT NOT NULL,
    completed_at TEXT,
    pages_attempted INTEGER NOT NULL DEFAULT 0 CHECK (pages_attempted >= 0),
    pages_researched INTEGER NOT NULL DEFAULT 0 CHECK (pages_researched >= 0),
    error_summary TEXT
        CHECK (error_summary IS NULL OR length(trim(error_summary)) <= 1000),
    UNIQUE (id, company_id),
    FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE RESTRICT,
    CHECK (pages_researched <= pages_attempted)
);

CREATE INDEX ix_research_runs_company_started
    ON research_runs (company_id, started_at DESC);

CREATE TABLE research_pages (
    id INTEGER PRIMARY KEY,
    research_run_id INTEGER NOT NULL,
    url TEXT NOT NULL CHECK (length(trim(url)) BETWEEN 1 AND 2048),
    final_url TEXT CHECK (final_url IS NULL OR length(trim(final_url)) <= 2048),
    http_status INTEGER CHECK (http_status IS NULL OR http_status BETWEEN 100 AND 599),
    content_type TEXT CHECK (content_type IS NULL OR length(trim(content_type)) <= 200),
    fetched_at TEXT NOT NULL,
    page_title TEXT CHECK (page_title IS NULL OR length(trim(page_title)) <= 500),
    fetch_status TEXT NOT NULL CHECK (
        fetch_status IN (
            'fetched', 'blocked_by_robots', 'rejected_url', 'too_large',
            'timeout', 'http_error', 'parse_error'
        )
    ),
    content_hash TEXT CHECK (
        content_hash IS NULL OR
        (length(content_hash) = 64 AND content_hash NOT GLOB '*[^0-9a-f]*')
    ),
    UNIQUE (id, research_run_id),
    FOREIGN KEY (research_run_id) REFERENCES research_runs(id) ON DELETE RESTRICT
);

CREATE INDEX ix_research_pages_run_fetched
    ON research_pages (research_run_id, fetched_at);

CREATE TABLE research_findings (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    research_run_id INTEGER NOT NULL,
    research_page_id INTEGER,
    finding_type TEXT NOT NULL
        CHECK (finding_type IN ('extracted_fact', 'ai_summary')),
    claim TEXT NOT NULL CHECK (length(trim(claim)) BETWEEN 1 AND 1000),
    supporting_excerpt TEXT
        CHECK (supporting_excerpt IS NULL OR length(trim(supporting_excerpt)) <= 2000),
    source_url TEXT CHECK (source_url IS NULL OR length(trim(source_url)) <= 2048),
    generator TEXT NOT NULL CHECK (length(trim(generator)) BETWEEN 1 AND 120),
    model TEXT CHECK (model IS NULL OR length(trim(model)) <= 120),
    created_at TEXT NOT NULL,
    FOREIGN KEY (research_run_id, company_id)
        REFERENCES research_runs(id, company_id) ON DELETE RESTRICT,
    FOREIGN KEY (research_page_id, research_run_id)
        REFERENCES research_pages(id, research_run_id) ON DELETE RESTRICT,
    CHECK (
        (finding_type = 'extracted_fact' AND supporting_excerpt IS NOT NULL AND source_url IS NOT NULL)
        OR
        (finding_type = 'ai_summary')
    )
);

CREATE INDEX ix_research_findings_company_created
    ON research_findings (company_id, created_at DESC);
CREATE INDEX ix_research_findings_run
    ON research_findings (research_run_id);

CREATE TABLE finding_sources (
    finding_id INTEGER NOT NULL,
    source_finding_id INTEGER NOT NULL,
    PRIMARY KEY (finding_id, source_finding_id),
    FOREIGN KEY (finding_id) REFERENCES research_findings(id) ON DELETE RESTRICT,
    FOREIGN KEY (source_finding_id) REFERENCES research_findings(id) ON DELETE RESTRICT,
    CHECK (finding_id <> source_finding_id)
);
