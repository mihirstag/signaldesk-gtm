CREATE TABLE icp_rule_sets (
    id INTEGER PRIMARY KEY,
    workspace_id INTEGER NOT NULL,
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 160),
    version INTEGER NOT NULL CHECK (version > 0),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    qualification_threshold INTEGER NOT NULL DEFAULT 70
        CHECK (qualification_threshold BETWEEN 0 AND 100),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (workspace_id, version),
    UNIQUE (id, workspace_id),
    FOREIGN KEY (workspace_id) REFERENCES workspaces(id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX uq_icp_rule_sets_active_workspace
    ON icp_rule_sets (workspace_id)
    WHERE is_active = 1;

CREATE INDEX ix_icp_rule_sets_workspace_version
    ON icp_rule_sets (workspace_id, version DESC);

CREATE TABLE icp_rules (
    id INTEGER PRIMARY KEY,
    rule_set_id INTEGER NOT NULL,
    criterion TEXT NOT NULL CHECK (
        criterion IN (
            'business_segment',
            'geography_fit',
            'business_activity',
            'project_activity',
            'decision_maker_relevance'
        )
    ),
    label TEXT NOT NULL CHECK (length(trim(label)) BETWEEN 1 AND 160),
    operator TEXT NOT NULL CHECK (
        operator IN ('contains_any', 'contains_all', 'equals')
    ),
    match_value TEXT NOT NULL CHECK (length(trim(match_value)) BETWEEN 1 AND 1000),
    weight INTEGER NOT NULL CHECK (weight BETWEEN 0 AND 1000),
    is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    sort_order INTEGER NOT NULL DEFAULT 0 CHECK (sort_order >= 0),
    FOREIGN KEY (rule_set_id) REFERENCES icp_rule_sets(id) ON DELETE RESTRICT
);

CREATE INDEX ix_icp_rules_rule_set_sort
    ON icp_rules (rule_set_id, sort_order, id);

CREATE TABLE lead_scores (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER NOT NULL,
    rule_set_id INTEGER NOT NULL,
    fit_score INTEGER CHECK (fit_score IS NULL OR fit_score BETWEEN 0 AND 100),
    evaluated_weight INTEGER NOT NULL CHECK (evaluated_weight >= 0),
    input_fingerprint TEXT NOT NULL CHECK (
        length(input_fingerprint) = 64
        AND input_fingerprint NOT GLOB '*[^0-9a-f]*'
    ),
    scored_at TEXT NOT NULL,
    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE RESTRICT,
    FOREIGN KEY (rule_set_id) REFERENCES icp_rule_sets(id) ON DELETE RESTRICT,
    CHECK (
        (fit_score IS NULL AND evaluated_weight = 0)
        OR
        (fit_score IS NOT NULL AND evaluated_weight > 0)
    )
);

CREATE INDEX ix_lead_scores_lead_scored
    ON lead_scores (lead_id, scored_at DESC, id DESC);
CREATE INDEX ix_lead_scores_rule_set
    ON lead_scores (rule_set_id);

CREATE TRIGGER trg_lead_scores_same_workspace_insert
BEFORE INSERT ON lead_scores
WHEN (
    SELECT workspace_id FROM leads WHERE id = NEW.lead_id
) <> (
    SELECT workspace_id FROM icp_rule_sets WHERE id = NEW.rule_set_id
)
BEGIN
    SELECT RAISE(ABORT, 'lead and ICP rule set must belong to the same workspace');
END;

CREATE TRIGGER trg_lead_scores_same_workspace_update
BEFORE UPDATE OF lead_id, rule_set_id ON lead_scores
WHEN (
    SELECT workspace_id FROM leads WHERE id = NEW.lead_id
) <> (
    SELECT workspace_id FROM icp_rule_sets WHERE id = NEW.rule_set_id
)
BEGIN
    SELECT RAISE(ABORT, 'lead and ICP rule set must belong to the same workspace');
END;

CREATE TABLE lead_score_details (
    id INTEGER PRIMARY KEY,
    lead_score_id INTEGER NOT NULL,
    criterion TEXT NOT NULL CHECK (
        criterion IN (
            'business_segment',
            'geography_fit',
            'business_activity',
            'project_activity',
            'decision_maker_relevance'
        )
    ),
    rule_label TEXT NOT NULL CHECK (length(trim(rule_label)) BETWEEN 1 AND 160),
    evaluation_status TEXT NOT NULL
        CHECK (evaluation_status IN ('match', 'non_match', 'unknown')),
    weight INTEGER NOT NULL CHECK (weight BETWEEN 0 AND 1000),
    fit_points_awarded REAL CHECK (
        fit_points_awarded IS NULL
        OR (fit_points_awarded >= 0 AND fit_points_awarded <= 100)
    ),
    observed_value TEXT NOT NULL
        CHECK (length(trim(observed_value)) BETWEEN 1 AND 2000),
    rationale TEXT NOT NULL
        CHECK (length(trim(rationale)) BETWEEN 1 AND 1000),
    research_finding_id INTEGER,
    FOREIGN KEY (lead_score_id) REFERENCES lead_scores(id) ON DELETE RESTRICT,
    FOREIGN KEY (research_finding_id)
        REFERENCES research_findings(id) ON DELETE RESTRICT,
    CHECK (
        (evaluation_status = 'unknown' AND fit_points_awarded IS NULL)
        OR (evaluation_status = 'non_match' AND fit_points_awarded = 0)
        OR (evaluation_status = 'match' AND fit_points_awarded IS NOT NULL)
    )
);

CREATE INDEX ix_lead_score_details_snapshot
    ON lead_score_details (lead_score_id, id);

CREATE TRIGGER trg_lead_score_detail_finding_company_insert
BEFORE INSERT ON lead_score_details
WHEN NEW.research_finding_id IS NOT NULL
 AND (
    COALESCE((
        SELECT c.id
        FROM lead_scores AS ls
        JOIN leads AS l ON l.id = ls.lead_id
        JOIN companies AS c ON c.id = l.company_id
        WHERE ls.id = NEW.lead_score_id
    ), -1) <> COALESCE((
        SELECT company_id
        FROM research_findings
        WHERE id = NEW.research_finding_id
    ), -2)
    OR NOT EXISTS (
        SELECT 1
        FROM research_findings AS f
        JOIN research_pages AS p
          ON p.id = f.research_page_id
         AND p.research_run_id = f.research_run_id
        WHERE f.id = NEW.research_finding_id
          AND f.finding_type = 'extracted_fact'
          AND f.source_url IS NOT NULL
          AND f.supporting_excerpt IS NOT NULL
          AND p.fetch_status = 'fetched'
    )
 )
BEGIN
    SELECT RAISE(ABORT, 'score evidence must belong to the lead company');
END;

CREATE TRIGGER trg_lead_score_detail_finding_company_update
BEFORE UPDATE OF lead_score_id, research_finding_id ON lead_score_details
WHEN NEW.research_finding_id IS NOT NULL
 AND (
    COALESCE((
        SELECT c.id
        FROM lead_scores AS ls
        JOIN leads AS l ON l.id = ls.lead_id
        JOIN companies AS c ON c.id = l.company_id
        WHERE ls.id = NEW.lead_score_id
    ), -1) <> COALESCE((
        SELECT company_id
        FROM research_findings
        WHERE id = NEW.research_finding_id
    ), -2)
    OR NOT EXISTS (
        SELECT 1
        FROM research_findings AS f
        JOIN research_pages AS p
          ON p.id = f.research_page_id
         AND p.research_run_id = f.research_run_id
        WHERE f.id = NEW.research_finding_id
          AND f.finding_type = 'extracted_fact'
          AND f.source_url IS NOT NULL
          AND f.supporting_excerpt IS NOT NULL
          AND p.fetch_status = 'fetched'
    )
 )
BEGIN
    SELECT RAISE(ABORT, 'score evidence must belong to the lead company');
END;

CREATE TABLE lead_evidence_assessments (
    id INTEGER PRIMARY KEY,
    lead_id INTEGER NOT NULL,
    confidence_score INTEGER NOT NULL
        CHECK (confidence_score BETWEEN 0 AND 100),
    method_version TEXT NOT NULL
        CHECK (length(trim(method_version)) BETWEEN 1 AND 40),
    assessed_at TEXT NOT NULL,
    summary TEXT NOT NULL CHECK (length(trim(summary)) BETWEEN 1 AND 1000),
    input_fingerprint TEXT NOT NULL CHECK (
        length(input_fingerprint) = 64
        AND input_fingerprint NOT GLOB '*[^0-9a-f]*'
    ),
    FOREIGN KEY (lead_id) REFERENCES leads(id) ON DELETE RESTRICT
);

CREATE INDEX ix_lead_evidence_assessments_lead_assessed
    ON lead_evidence_assessments (lead_id, assessed_at DESC, id DESC);

CREATE TABLE lead_evidence_assessment_details (
    id INTEGER PRIMARY KEY,
    assessment_id INTEGER NOT NULL,
    component TEXT NOT NULL CHECK (
        component IN ('research_coverage', 'source_attribution', 'freshness')
    ),
    points_awarded INTEGER NOT NULL CHECK (points_awarded >= 0),
    points_possible INTEGER NOT NULL CHECK (points_possible > 0),
    rationale TEXT NOT NULL
        CHECK (length(trim(rationale)) BETWEEN 1 AND 1000),
    research_finding_id INTEGER,
    FOREIGN KEY (assessment_id)
        REFERENCES lead_evidence_assessments(id) ON DELETE RESTRICT,
    FOREIGN KEY (research_finding_id)
        REFERENCES research_findings(id) ON DELETE RESTRICT,
    CHECK (points_awarded <= points_possible)
);

CREATE INDEX ix_lead_evidence_assessment_details_snapshot
    ON lead_evidence_assessment_details (assessment_id, id);

CREATE TRIGGER trg_assessment_detail_finding_company_insert
BEFORE INSERT ON lead_evidence_assessment_details
WHEN NEW.research_finding_id IS NOT NULL
 AND (
    COALESCE((
        SELECT c.id
        FROM lead_evidence_assessments AS ea
        JOIN leads AS l ON l.id = ea.lead_id
        JOIN companies AS c ON c.id = l.company_id
        WHERE ea.id = NEW.assessment_id
    ), -1) <> COALESCE((
        SELECT company_id
        FROM research_findings
        WHERE id = NEW.research_finding_id
    ), -2)
    OR NOT EXISTS (
        SELECT 1
        FROM research_findings AS f
        JOIN research_pages AS p
          ON p.id = f.research_page_id
         AND p.research_run_id = f.research_run_id
        WHERE f.id = NEW.research_finding_id
          AND f.finding_type = 'extracted_fact'
          AND f.source_url IS NOT NULL
          AND f.supporting_excerpt IS NOT NULL
          AND p.fetch_status = 'fetched'
    )
 )
BEGIN
    SELECT RAISE(ABORT, 'assessment evidence must belong to the lead company');
END;

CREATE TRIGGER trg_assessment_detail_finding_company_update
BEFORE UPDATE OF assessment_id, research_finding_id
ON lead_evidence_assessment_details
WHEN NEW.research_finding_id IS NOT NULL
 AND (
    COALESCE((
        SELECT c.id
        FROM lead_evidence_assessments AS ea
        JOIN leads AS l ON l.id = ea.lead_id
        JOIN companies AS c ON c.id = l.company_id
        WHERE ea.id = NEW.assessment_id
    ), -1) <> COALESCE((
        SELECT company_id
        FROM research_findings
        WHERE id = NEW.research_finding_id
    ), -2)
    OR NOT EXISTS (
        SELECT 1
        FROM research_findings AS f
        JOIN research_pages AS p
          ON p.id = f.research_page_id
         AND p.research_run_id = f.research_run_id
        WHERE f.id = NEW.research_finding_id
          AND f.finding_type = 'extracted_fact'
          AND f.source_url IS NOT NULL
          AND f.supporting_excerpt IS NOT NULL
          AND p.fetch_status = 'fetched'
    )
 )
BEGIN
    SELECT RAISE(ABORT, 'assessment evidence must belong to the lead company');
END;
