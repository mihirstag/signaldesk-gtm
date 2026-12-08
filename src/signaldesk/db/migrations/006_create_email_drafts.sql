CREATE TABLE email_drafts (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    lead_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved')),
    subject_a TEXT NOT NULL
        CHECK (length(trim(subject_a)) BETWEEN 1 AND 200),
    subject_b TEXT NOT NULL
        CHECK (length(trim(subject_b)) BETWEEN 1 AND 200),
    body TEXT NOT NULL
        CHECK (length(trim(body)) BETWEEN 1 AND 8000),
    generation_method TEXT NOT NULL
        CHECK (generation_method IN ('template', 'openai')),
    model TEXT CHECK (model IS NULL OR length(trim(model)) BETWEEN 1 AND 120),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT,
    UNIQUE (id, workspace_id),
    FOREIGN KEY (lead_id, workspace_id)
        REFERENCES leads(id, workspace_id) ON DELETE RESTRICT,
    CHECK (
        (generation_method = 'template' AND model IS NULL)
        OR
        (generation_method = 'openai' AND model IS NOT NULL)
    ),
    CHECK (
        (status = 'draft' AND approved_at IS NULL)
        OR
        (status = 'approved' AND approved_at IS NOT NULL)
    )
);

CREATE INDEX ix_email_drafts_workspace_created
    ON email_drafts (workspace_id, created_at DESC, id DESC);
CREATE INDEX ix_email_drafts_lead_created
    ON email_drafts (lead_id, created_at DESC, id DESC);
CREATE INDEX ix_email_drafts_workspace_status
    ON email_drafts (workspace_id, status, updated_at DESC);

CREATE TABLE email_draft_evidence (
    email_draft_id INTEGER NOT NULL,
    research_finding_id INTEGER NOT NULL,
    PRIMARY KEY (email_draft_id, research_finding_id),
    FOREIGN KEY (email_draft_id) REFERENCES email_drafts(id) ON DELETE RESTRICT,
    FOREIGN KEY (research_finding_id)
        REFERENCES research_findings(id) ON DELETE RESTRICT
);

CREATE INDEX ix_email_draft_evidence_finding
    ON email_draft_evidence (research_finding_id, email_draft_id);

CREATE TRIGGER trg_email_draft_evidence_eligible_insert
BEFORE INSERT ON email_draft_evidence
WHEN NOT EXISTS (
    SELECT 1
    FROM email_drafts AS d
    JOIN leads AS l
      ON l.id = d.lead_id
     AND l.workspace_id = d.workspace_id
    JOIN research_findings AS f
      ON f.id = NEW.research_finding_id
     AND f.company_id = l.company_id
    JOIN companies AS c
      ON c.id = f.company_id
     AND c.workspace_id = l.workspace_id
    JOIN research_pages AS p
      ON p.id = f.research_page_id
     AND p.research_run_id = f.research_run_id
    WHERE d.id = NEW.email_draft_id
      AND f.finding_type = 'extracted_fact'
      AND f.source_url IS NOT NULL
      AND length(trim(f.source_url)) > 0
      AND f.supporting_excerpt IS NOT NULL
      AND length(trim(f.supporting_excerpt)) > 0
      AND p.fetch_status = 'fetched'
)
BEGIN
    SELECT RAISE(ABORT, 'email evidence must be a fetched source-backed fact for the lead company');
END;

CREATE TRIGGER trg_email_draft_evidence_eligible_update
BEFORE UPDATE OF email_draft_id, research_finding_id ON email_draft_evidence
WHEN NOT EXISTS (
    SELECT 1
    FROM email_drafts AS d
    JOIN leads AS l
      ON l.id = d.lead_id
     AND l.workspace_id = d.workspace_id
    JOIN research_findings AS f
      ON f.id = NEW.research_finding_id
     AND f.company_id = l.company_id
    JOIN companies AS c
      ON c.id = f.company_id
     AND c.workspace_id = l.workspace_id
    JOIN research_pages AS p
      ON p.id = f.research_page_id
     AND p.research_run_id = f.research_run_id
    WHERE d.id = NEW.email_draft_id
      AND f.finding_type = 'extracted_fact'
      AND f.source_url IS NOT NULL
      AND length(trim(f.source_url)) > 0
      AND f.supporting_excerpt IS NOT NULL
      AND length(trim(f.supporting_excerpt)) > 0
      AND p.fetch_status = 'fetched'
)
BEGIN
    SELECT RAISE(ABORT, 'email evidence must be a fetched source-backed fact for the lead company');
END;

CREATE TRIGGER trg_email_draft_lead_evidence_consistency
BEFORE UPDATE OF lead_id, workspace_id ON email_drafts
WHEN EXISTS (
    SELECT 1
    FROM email_draft_evidence AS de
    JOIN research_findings AS f ON f.id = de.research_finding_id
    WHERE de.email_draft_id = OLD.id
      AND f.company_id <> COALESCE((
          SELECT l.company_id
          FROM leads AS l
          WHERE l.id = NEW.lead_id
            AND l.workspace_id = NEW.workspace_id
      ), -1)
)
BEGIN
    SELECT RAISE(ABORT, 'email draft lead must own all linked research evidence');
END;

CREATE TRIGGER trg_lead_company_email_draft_evidence_consistency
BEFORE UPDATE OF company_id, workspace_id ON leads
WHEN EXISTS (
    SELECT 1
    FROM email_drafts AS d
    JOIN email_draft_evidence AS de ON de.email_draft_id = d.id
    JOIN research_findings AS f ON f.id = de.research_finding_id
    WHERE d.lead_id = OLD.id
      AND f.company_id <> NEW.company_id
)
BEGIN
    SELECT RAISE(ABORT, 'lead company must own all linked email evidence');
END;
