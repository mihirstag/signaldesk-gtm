CREATE TABLE suppression_records_v8 (
    id INTEGER PRIMARY KEY,
    normalized_email TEXT NOT NULL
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

INSERT INTO suppression_records_v8 (
    id, normalized_email, reason, source_workspace_id, source_event_id,
    created_at, reactivated_at, reactivation_reason
)
SELECT
    id, normalized_email, reason, source_workspace_id, source_event_id,
    created_at, reactivated_at, reactivation_reason
FROM suppression_records;

DROP TABLE suppression_records;
ALTER TABLE suppression_records_v8 RENAME TO suppression_records;

CREATE INDEX ix_suppression_records_active_email
    ON suppression_records (normalized_email)
    WHERE reactivated_at IS NULL;
