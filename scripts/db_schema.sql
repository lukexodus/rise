-- scripts/db_schema.sql — PostgreSQL schema for RISE canonical provenance model (D51, ADR 0003).
--
-- Design principles:
-- 1. Immutable source registry — sources are never updated in place; new retrievals are new rows.
-- 2. Document-level provenance — every derived document references its source and carries producer version + status.
-- 3. Observation-level provenance — every cell carries raw channel reads, parse status, withholding codes.
-- 4. Identity results as first-class data — accounting identity checks stored as rows, not just computed on the fly.
-- 5. Fail-closed — withheld cells are NULL with reason codes, never zero.
--
-- This schema covers the DBM NTA domain as proof. The pattern extends to all
-- other domains (BLGF, PhilGEPS, mPhilGEPS, Batac portal, GAA, errata).
--
-- Status vocabulary: PASS / REVIEW / FAIL (matches artifact status vocabulary).
-- Severity vocabulary: material / review / observation (matches errata queue).

-- ============================================================
-- Source registry (immutable)
-- ============================================================

CREATE TABLE IF NOT EXISTS source_files (
    id              SERIAL PRIMARY KEY,
    url             TEXT NOT NULL,
    sha256          CHAR(64) NOT NULL,
    bytes           BIGINT NOT NULL,
    publisher       TEXT NOT NULL,
    retrieved_utc   TIMESTAMPTZ NOT NULL,
    license_terms   TEXT,
    file_name       TEXT NOT NULL,
    -- Immutability: a (url, sha256) pair is unique. Same URL with different
    -- hash is a NEW row (drift detected), never an UPDATE.
    UNIQUE (url, sha256)
);

CREATE INDEX IF NOT EXISTS idx_source_files_sha256 ON source_files (sha256);

-- ============================================================
-- Source documents (derived from source files by producers)
-- ============================================================

CREATE TABLE IF NOT EXISTS source_documents (
    id                SERIAL PRIMARY KEY,
    source_file_id    INTEGER NOT NULL REFERENCES source_files (id),
    doc_key           TEXT NOT NULL UNIQUE,
    domain            TEXT NOT NULL,              -- e.g. 'dbm-nta', 'blgf-sre', 'philgeps'
    lbm_number        TEXT,                         -- e.g. '80', '80-A', '92A', '92B' (mixed int/str in manifest)
    fiscal_year       INTEGER,
    role              TEXT,                        -- e.g. 'indicative', 'final', 'adjusted'
    memo_date         DATE,
    annex_page        INTEGER,
    terminology       TEXT,                        -- e.g. 'IRA', 'NTA'
    formula_basis     TEXT,
    producer_version  TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ('PASS', 'REVIEW', 'FAIL')),
    extracted_utc     TIMESTAMPTZ NOT NULL,
    withheld_cell_count INTEGER NOT NULL DEFAULT 0,
    artifact_generator TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_source_documents_domain_fy ON source_documents (domain, fiscal_year);
CREATE INDEX IF NOT EXISTS idx_source_documents_doc_key ON source_documents (doc_key);

-- ============================================================
-- Region-level observations (cell-level provenance)
-- ============================================================

CREATE TABLE IF NOT EXISTS region_observations (
    id                  SERIAL PRIMARY KEY,
    document_id         INTEGER NOT NULL REFERENCES source_documents (id),
    region_name         TEXT NOT NULL,
    column_name         TEXT NOT NULL,             -- provinces|cities|municipalities|barangays|grand_total
    -- Value is NULL when withheld (fail-closed). Never zero for withheld.
    value_numeric       NUMERIC(20, 2),
    -- Raw channel reads preserved for adjudication
    raw_text_channel    TEXT,
    raw_ocr_channel     TEXT,
    parse_status        TEXT,                      -- e.g. 'strict', 'strict_cents_suffix', 'withheld'
    provenance_channel  TEXT,                      -- e.g. 'dual_channel_agreement', 'single_channel_ocr'
    withheld            BOOLEAN NOT NULL DEFAULT FALSE,
    withholding_codes   TEXT[],                    -- array of reason codes
    UNIQUE (document_id, region_name, column_name)
);

CREATE INDEX IF NOT EXISTS idx_region_observations_doc ON region_observations (document_id);
CREATE INDEX IF NOT EXISTS idx_region_observations_withheld ON region_observations (document_id, withheld);

-- ============================================================
-- Header stated totals (per document)
-- ============================================================

CREATE TABLE IF NOT EXISTS header_stated_totals (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES source_documents (id) UNIQUE,
    raw_line        TEXT NOT NULL,
    stated_total    NUMERIC(20, 2),
    parse_rule      TEXT,                          -- e.g. 'ira_direct_P', 'direct_P'
    identity_status TEXT CHECK (identity_status IN ('pass', 'fail', 'not_verifiable')),
    identity_detail TEXT
);

-- ============================================================
-- Identity checks (first-class data, not just computed)
-- ============================================================

CREATE TABLE IF NOT EXISTS identity_checks (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES source_documents (id),
    check_type      TEXT NOT NULL,                 -- e.g. 'rows_present', 'row_identities', 'grand_row_identity'
    status          TEXT NOT NULL CHECK (status IN ('pass', 'fail', 'not_verifiable')),
    detail          TEXT NOT NULL,
    diff_numeric    NUMERIC(20, 2),
    UNIQUE (document_id, check_type)
);

CREATE INDEX IF NOT EXISTS idx_identity_checks_doc ON identity_checks (document_id);

-- ============================================================
-- Cross-document checks (consecutive-FY diffs, memo corroboration)
-- ============================================================

CREATE TABLE IF NOT EXISTS cross_document_checks (
    id                  SERIAL PRIMARY KEY,
    domain              TEXT NOT NULL,
    check_type          TEXT NOT NULL,             -- e.g. 'consecutive_fy_pool_diff', 'memo_stated_increase'
    fiscal_year_from    INTEGER,
    fiscal_year_to      INTEGER,
    from_document_key   TEXT,
    to_document_key     TEXT,
    computed_diff       NUMERIC(20, 2),
    memo_stated_diff    NUMERIC(20, 2),
    status              TEXT NOT NULL CHECK (status IN ('pass', 'fail', 'not_verifiable', 'observation')),
    memo_corroborated   BOOLEAN NOT NULL DEFAULT FALSE,
    detail              TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cross_document_domain ON cross_document_checks (domain, check_type);

-- ============================================================
-- Memo control pins (prose totals, increase statements, source tables)
-- ============================================================

CREATE TABLE IF NOT EXISTS memo_control_pins (
    id                  SERIAL PRIMARY KEY,
    document_id         INTEGER NOT NULL REFERENCES source_documents (id),
    pin_type            TEXT NOT NULL,             -- e.g. 'prose_total', 'increase_statement', 'source_table_row'
    pin_key             TEXT,                      -- e.g. 'bir', 'boc', 'total' for source_table rows
    pinned_value        NUMERIC(20, 2),
    pinned_text         TEXT,                      -- for percentage or non-numeric pins
    reextracted_value   NUMERIC(20, 2),
    status              TEXT NOT NULL CHECK (status IN ('pass', 'fail', 'not_verifiable')),
    provenance_note     TEXT,
    page_number         INTEGER,
    UNIQUE (document_id, pin_type, pin_key)
);

-- ============================================================
-- Artifact metadata (generator version, status, scope notes)
-- ============================================================

CREATE TABLE IF NOT EXISTS artifact_metadata (
    id              SERIAL PRIMARY KEY,
    domain          TEXT NOT NULL UNIQUE,
    artifact_name   TEXT NOT NULL,
    generator       TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('PASS', 'REVIEW', 'FAIL')),
    scope_note      TEXT,
    generated_utc   TIMESTAMPTZ NOT NULL,
    source_manifest_version INTEGER
);

-- ============================================================
-- Load metadata (tracks each data load for reproducibility)
-- ============================================================

CREATE TABLE IF NOT EXISTS load_runs (
    id              SERIAL PRIMARY KEY,
    domain          TEXT NOT NULL,
    artifact_path   TEXT NOT NULL,
    artifact_sha256 CHAR(64) NOT NULL,
    loaded_utc      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    loader_version  TEXT NOT NULL,
    rows_loaded     INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL CHECK (status IN ('PASS', 'FAIL')),
    detail          TEXT
);
