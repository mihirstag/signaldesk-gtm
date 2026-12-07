CREATE TABLE workspaces (
    id INTEGER PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE
        CHECK (length(trim(slug)) BETWEEN 1 AND 80),
    name TEXT NOT NULL
        CHECK (length(trim(name)) BETWEEN 1 AND 120),
    company_name TEXT NOT NULL
        CHECK (length(trim(company_name)) BETWEEN 1 AND 160),
    product_name TEXT NOT NULL
        CHECK (length(trim(product_name)) BETWEEN 1 AND 160),
    value_proposition TEXT NOT NULL
        CHECK (length(trim(value_proposition)) BETWEEN 1 AND 2000),
    target_customer_summary TEXT NOT NULL
        CHECK (length(trim(target_customer_summary)) BETWEEN 1 AND 1000),
    geography_summary TEXT NOT NULL
        CHECK (length(trim(geography_summary)) BETWEEN 1 AND 500),
    is_active INTEGER NOT NULL DEFAULT 1
        CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
