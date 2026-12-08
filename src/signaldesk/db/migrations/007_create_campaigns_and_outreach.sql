CREATE UNIQUE INDEX uq_leads_id_workspace_company
    ON leads (id, workspace_id, company_id);

CREATE UNIQUE INDEX uq_email_drafts_id_workspace_lead
    ON email_drafts (id, workspace_id, lead_id);

CREATE TABLE campaigns (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 160),
    description TEXT CHECK (description IS NULL OR length(description) <= 2000),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'active', 'paused', 'completed')),
    start_date TEXT,
    end_date TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, workspace_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
    CHECK (start_date IS NULL OR date(start_date) IS NOT NULL),
    CHECK (end_date IS NULL OR date(end_date) IS NOT NULL),
    CHECK (start_date IS NULL OR end_date IS NULL OR start_date <= end_date)
);

CREATE TABLE campaign_prospects (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL,
    lead_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    contact_id INTEGER,
    qualification_status TEXT NOT NULL
        CHECK (qualification_status IN ('qualified', 'not_qualified', 'not_scored')),
    fit_score INTEGER CHECK (fit_score IS NULL OR fit_score BETWEEN 0 AND 100),
    evidence_confidence INTEGER NOT NULL CHECK (evidence_confidence BETWEEN 0 AND 100),
    override_reason TEXT CHECK (override_reason IS NULL OR length(override_reason) <= 1000),
    assigned_at TEXT NOT NULL,
    removed_at TEXT,
    UNIQUE (id, workspace_id, campaign_id, lead_id, company_id),
    UNIQUE (id, workspace_id, campaign_id, lead_id),
    FOREIGN KEY (campaign_id, workspace_id)
        REFERENCES campaigns(id, workspace_id),
    FOREIGN KEY (lead_id, workspace_id, company_id)
        REFERENCES leads(id, workspace_id, company_id),
    FOREIGN KEY (contact_id, company_id)
        REFERENCES contacts(id, company_id),
    CHECK (
        (qualification_status = 'qualified' AND override_reason IS NULL)
        OR
        (qualification_status IN ('not_qualified', 'not_scored')
         AND override_reason IS NOT NULL
         AND length(trim(override_reason)) > 0)
    )
);

CREATE UNIQUE INDEX uq_active_campaign_prospect
    ON campaign_prospects (campaign_id, lead_id)
    WHERE removed_at IS NULL;
CREATE INDEX ix_campaign_prospects_workspace
    ON campaign_prospects (workspace_id, campaign_id, removed_at, assigned_at);

CREATE TABLE campaign_sequences (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'active', 'paused', 'completed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, workspace_id, campaign_id),
    FOREIGN KEY (campaign_id, workspace_id)
        REFERENCES campaigns(id, workspace_id)
);

CREATE TABLE campaign_sequence_steps (
    id INTEGER PRIMARY KEY,
    sequence_id INTEGER NOT NULL,
    workspace_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL,
    step_number INTEGER NOT NULL CHECK (step_number BETWEEN 1 AND 3),
    step_type TEXT NOT NULL
        CHECK (step_type IN ('initial', 'follow_up_1', 'follow_up_2')),
    delay_days INTEGER NOT NULL CHECK (delay_days BETWEEN 0 AND 365),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (id, workspace_id, campaign_id),
    UNIQUE (id, sequence_id, workspace_id, campaign_id),
    UNIQUE (sequence_id, step_number),
    UNIQUE (sequence_id, step_type),
    FOREIGN KEY (sequence_id, workspace_id, campaign_id)
        REFERENCES campaign_sequences(id, workspace_id, campaign_id),
    CHECK (
        (step_number = 1 AND step_type = 'initial' AND delay_days = 0)
        OR (step_number = 2 AND step_type = 'follow_up_1')
        OR (step_number = 3 AND step_type = 'follow_up_2')
    )
);

CREATE TABLE campaign_prospect_drafts (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL,
    campaign_prospect_id INTEGER NOT NULL,
    lead_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    sequence_step_id INTEGER NOT NULL,
    email_draft_id INTEGER NOT NULL,
    approval_status TEXT NOT NULL DEFAULT 'pending'
        CHECK (approval_status IN ('pending', 'approved', 'rejected')),
    subject_a TEXT NOT NULL CHECK (length(trim(subject_a)) BETWEEN 1 AND 200),
    subject_b TEXT NOT NULL CHECK (length(trim(subject_b)) BETWEEN 1 AND 200),
    body TEXT NOT NULL CHECK (length(trim(body)) BETWEEN 1 AND 8000),
    associated_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT,
    rejected_at TEXT,
    rejection_reason TEXT CHECK (
        rejection_reason IS NULL OR length(rejection_reason) <= 1000
    ),
    UNIQUE (id, workspace_id, campaign_id, campaign_prospect_id, lead_id),
    UNIQUE (id, workspace_id, campaign_id, campaign_prospect_id, lead_id, email_draft_id),
    UNIQUE (campaign_prospect_id, sequence_step_id, email_draft_id),
    FOREIGN KEY (
        campaign_prospect_id, workspace_id, campaign_id, lead_id, company_id
    ) REFERENCES campaign_prospects(
        id, workspace_id, campaign_id, lead_id, company_id
    ),
    FOREIGN KEY (sequence_step_id, workspace_id, campaign_id)
        REFERENCES campaign_sequence_steps(id, workspace_id, campaign_id),
    FOREIGN KEY (email_draft_id, workspace_id, lead_id)
        REFERENCES email_drafts(id, workspace_id, lead_id),
    CHECK (
        (approval_status = 'pending' AND approved_at IS NULL
         AND rejected_at IS NULL AND rejection_reason IS NULL)
        OR (approval_status = 'approved' AND approved_at IS NOT NULL
            AND rejected_at IS NULL AND rejection_reason IS NULL)
        OR (approval_status = 'rejected' AND approved_at IS NULL
            AND rejected_at IS NOT NULL AND rejection_reason IS NOT NULL
            AND length(trim(rejection_reason)) > 0)
    )
);

CREATE UNIQUE INDEX uq_active_campaign_step_draft
    ON campaign_prospect_drafts (campaign_prospect_id, sequence_step_id)
    WHERE approval_status IN ('pending', 'approved');
CREATE INDEX ix_campaign_drafts_workspace
    ON campaign_prospect_drafts (
        workspace_id, campaign_id, campaign_prospect_id, approval_status
    );

CREATE TABLE outreach_import_batches (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    filename TEXT NOT NULL CHECK (length(trim(filename)) BETWEEN 1 AND 255),
    total_rows INTEGER NOT NULL CHECK (total_rows >= 0),
    valid_rows INTEGER NOT NULL CHECK (valid_rows >= 0),
    created_rows INTEGER NOT NULL CHECK (created_rows >= 0),
    duplicate_rows INTEGER NOT NULL CHECK (duplicate_rows >= 0),
    rejected_rows INTEGER NOT NULL CHECK (rejected_rows >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (id, workspace_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id),
    CHECK (
        total_rows = created_rows + duplicate_rows + rejected_rows
    ),
    CHECK (valid_rows = created_rows + duplicate_rows)
);

CREATE TABLE outreach_events (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    campaign_id INTEGER NOT NULL,
    campaign_prospect_id INTEGER NOT NULL,
    lead_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    contact_id INTEGER,
    email_draft_id INTEGER,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'email_prepared', 'email_approved', 'email_exported', 'email_sent',
        'reply_received', 'positive_reply', 'negative_reply', 'bounce',
        'unsubscribe', 'meeting_booked'
    )),
    occurred_at TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    note TEXT CHECK (note IS NULL OR length(note) <= 2000),
    origin TEXT NOT NULL DEFAULT 'manual' CHECK (origin IN ('manual', 'import')),
    event_fingerprint TEXT NOT NULL UNIQUE,
    import_batch_id INTEGER,
    UNIQUE (id, workspace_id),
    FOREIGN KEY (
        campaign_prospect_id, workspace_id, campaign_id, lead_id, company_id
    ) REFERENCES campaign_prospects(
        id, workspace_id, campaign_id, lead_id, company_id
    ),
    FOREIGN KEY (contact_id, company_id)
        REFERENCES contacts(id, company_id),
    FOREIGN KEY (email_draft_id, workspace_id, lead_id)
        REFERENCES email_drafts(id, workspace_id, lead_id),
    FOREIGN KEY (import_batch_id, workspace_id)
        REFERENCES outreach_import_batches(id, workspace_id)
);

CREATE INDEX ix_outreach_events_timeline
    ON outreach_events (workspace_id, campaign_id, campaign_prospect_id, occurred_at, id);

CREATE UNIQUE INDEX uq_single_outbound_event_per_draft
    ON outreach_events (campaign_prospect_id, email_draft_id, event_type)
    WHERE email_draft_id IS NOT NULL
      AND event_type IN ('email_prepared', 'email_approved', 'email_sent');

CREATE TABLE suppression_records (
    id INTEGER PRIMARY KEY,
    normalized_email TEXT NOT NULL UNIQUE
        CHECK (length(trim(normalized_email)) BETWEEN 3 AND 320),
    reason TEXT NOT NULL CHECK (reason IN ('bounce', 'unsubscribe')),
    source_workspace_id INTEGER,
    source_event_id INTEGER,
    created_at TEXT NOT NULL,
    reactivated_at TEXT,
    reactivation_reason TEXT CHECK (
        reactivation_reason IS NULL OR length(reactivation_reason) <= 1000
    ),
    FOREIGN KEY (source_workspace_id) REFERENCES workspaces(id),
    FOREIGN KEY (source_event_id, source_workspace_id)
        REFERENCES outreach_events(id, workspace_id),
    CHECK (
        (source_event_id IS NULL AND source_workspace_id IS NULL)
        OR (source_event_id IS NOT NULL AND source_workspace_id IS NOT NULL)
    ),
    CHECK (
        (reactivated_at IS NULL AND reactivation_reason IS NULL)
        OR (reactivated_at IS NOT NULL AND reactivation_reason IS NOT NULL
            AND length(trim(reactivation_reason)) > 0)
    )
);

CREATE TRIGGER campaign_prospect_draft_snapshot_immutable
BEFORE UPDATE OF
    workspace_id, campaign_id, campaign_prospect_id, lead_id, company_id,
    sequence_step_id, email_draft_id, subject_a, subject_b, body, associated_at
ON campaign_prospect_drafts
BEGIN
    SELECT RAISE(ABORT, 'Campaign draft snapshots cannot be changed');
END;

CREATE TRIGGER outreach_events_immutable_update
BEFORE UPDATE ON outreach_events
BEGIN
    SELECT RAISE(ABORT, 'Outreach events are append-only');
END;

CREATE TRIGGER outreach_events_immutable_delete
BEFORE DELETE ON outreach_events
BEGIN
    SELECT RAISE(ABORT, 'Outreach events are append-only');
END;

CREATE TRIGGER outreach_events_validate_draft
BEFORE INSERT ON outreach_events
WHEN NEW.email_draft_id IS NOT NULL
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM campaign_prospect_drafts AS cpd
        WHERE cpd.campaign_prospect_id = NEW.campaign_prospect_id
          AND cpd.workspace_id = NEW.workspace_id
          AND cpd.campaign_id = NEW.campaign_id
          AND cpd.lead_id = NEW.lead_id
          AND cpd.email_draft_id = NEW.email_draft_id
    ) THEN RAISE(ABORT, 'Draft is not associated with this campaign prospect') END;

    SELECT CASE WHEN NEW.event_type IN ('email_approved', 'email_exported', 'email_sent')
        AND NOT EXISTS (
            SELECT 1
            FROM campaign_prospect_drafts AS cpd
            WHERE cpd.campaign_prospect_id = NEW.campaign_prospect_id
              AND cpd.workspace_id = NEW.workspace_id
              AND cpd.campaign_id = NEW.campaign_id
              AND cpd.email_draft_id = NEW.email_draft_id
              AND cpd.approval_status = 'approved'
        )
        THEN RAISE(ABORT, 'Draft must be approved for this campaign prospect') END;
END;
