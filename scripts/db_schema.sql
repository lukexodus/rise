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
    status          TEXT NOT NULL CHECK (status IN ('pass', 'fail', 'not_verifiable', 'outliers_present', 'grain_difference', 'observation')),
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
    status              TEXT NOT NULL CHECK (status IN ('pass', 'fail', 'not_verifiable', 'observation', 'outliers_present', 'grain_difference')),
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

-- ============================================================
-- D52: Multi-grain domain extensions
-- ============================================================
-- Finding: observation grain is inherently domain-specific.
-- DBM NTA uses region_observations (region × column matrix).
-- BLGF SRE uses LGU-level financial data (individual LGU × line item).
-- Domain-specific observation tables coexist with shared provenance tables.

-- Add document_metadata JSONB for domain-specific document fields
-- (DBM: lbm_number, annex_page, terminology, formula_basis)
-- (BLGF: report_status, unit_label, title_rows_observed)
ALTER TABLE source_documents ADD COLUMN IF NOT EXISTS document_metadata JSONB DEFAULT '{}'::jsonb;

-- ============================================================
-- BLGF SRE domain tables (LGU-level grain)
-- ============================================================

-- BLGF SRE scope fields: Batac City's own financial line items
-- Grain: financial line item (identified by field key + header path)
CREATE TABLE IF NOT EXISTS blgf_sre_scope_fields (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES source_documents (id),
    field_key       TEXT NOT NULL,                 -- e.g. 'rpt_total', 'tax_on_business'
    column_letter   TEXT,                          -- e.g. 'H', 'I'
    header_path     TEXT NOT NULL,                 -- full hierarchical header path
    raw_value       TEXT,                          -- raw string from source
    value_numeric   NUMERIC(20, 2),                -- NULL when withheld
    codes           TEXT[],                        -- e.g. ['float_noise_rounded']
    withheld        BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (document_id, field_key)
);

CREATE INDEX IF NOT EXISTS idx_blgf_scope_fields_doc ON blgf_sre_scope_fields (document_id);

-- BLGF SRE LGU-level observations: per-LGU row data from the SRE
-- Grain: individual LGU × financial column
CREATE TABLE IF NOT EXISTS blgf_sre_lgu_observations (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES source_documents (id),
    lgu_name        TEXT NOT NULL,
    lgu_type        TEXT NOT NULL,                 -- City|Municipality|Province
    column_name     TEXT NOT NULL,                 -- e.g. 'net_increase_decrease_in_funds'
    column_letter   TEXT,                          -- e.g. 'BA'
    row_number      INTEGER,                       -- source row number
    raw_value       TEXT,
    value_numeric   NUMERIC(20, 2),                -- NULL when withheld
    codes           TEXT[],
    withheld        BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (document_id, lgu_name, column_name)
);

CREATE INDEX IF NOT EXISTS idx_blgf_lgu_obs_doc ON blgf_sre_lgu_observations (document_id);
CREATE INDEX IF NOT EXISTS idx_blgf_lgu_obs_type ON blgf_sre_lgu_observations (document_id, lgu_type);
CREATE INDEX IF NOT EXISTS idx_blgf_lgu_obs_withheld ON blgf_sre_lgu_observations (document_id, withheld);

-- BLGF SRE region aggregates: sums by LGU type within a region
-- Grain: region × LGU type
CREATE TABLE IF NOT EXISTS blgf_sre_region_sums (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES source_documents (id),
    region_name     TEXT NOT NULL,                 -- e.g. 'Region I'
    lgu_type        TEXT NOT NULL,                 -- City|Municipality|Province
    sum_numeric     NUMERIC(20, 2),
    lgu_count       INTEGER NOT NULL,
    withheld_cells  INTEGER NOT NULL DEFAULT 0,
    UNIQUE (document_id, region_name, lgu_type)
);

CREATE INDEX IF NOT EXISTS idx_blgf_region_sums_doc ON blgf_sre_region_sums (document_id);

-- ============================================================
-- D53: Errata domain (cross-cutting corrections/errata queue)
-- ============================================================
-- The errata queue references entries across all domains.
-- Evidence is highly variable (30+ different keys across entries),
-- so it is stored as JSONB. Related entries form a many-to-many
-- self-reference.

CREATE TABLE IF NOT EXISTS errata_entries (
    id              TEXT PRIMARY KEY,              -- e.g. 'ERR-BLGF-XP-2024-MUNICIPALITY'
    class           TEXT NOT NULL,                 -- e.g. 'withheld_cell', 'cross_provider_conflict'
    severity        TEXT NOT NULL CHECK (severity IN ('material', 'review', 'observation')),
    status          TEXT NOT NULL,                 -- e.g. 'open', 'verified_open'
    title           TEXT NOT NULL,
    detail          TEXT NOT NULL,
    evidence        JSONB NOT NULL DEFAULT '{}'::jsonb,
    adjudication    TEXT,
    generated_utc   TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_errata_severity ON errata_entries (severity);
CREATE INDEX IF NOT EXISTS idx_errata_class ON errata_entries (class);
CREATE INDEX IF NOT EXISTS idx_errata_status ON errata_entries (status);
CREATE INDEX IF NOT EXISTS idx_errata_evidence_gin ON errata_entries USING GIN (evidence);

CREATE TABLE IF NOT EXISTS errata_related (
    entry_id        TEXT NOT NULL REFERENCES errata_entries (id) ON DELETE CASCADE,
    related_id      TEXT NOT NULL REFERENCES errata_entries (id) ON DELETE CASCADE,
    PRIMARY KEY (entry_id, related_id)
);

CREATE TABLE IF NOT EXISTS errata_queue_metadata (
    id              SERIAL PRIMARY KEY,
    generator       TEXT NOT NULL,
    generated_utc   TIMESTAMPTZ NOT NULL,
    scope_note      TEXT,
    counts          JSONB NOT NULL DEFAULT '{}'::jsonb,
    inputs          JSONB NOT NULL DEFAULT '[]'::jsonb,
    legend          JSONB NOT NULL DEFAULT '{}'::jsonb,
    artifact_sha256 CHAR(64) NOT NULL,
    loaded_utc      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================
-- D54: GAA domain (appropriation line-item grain)
-- ============================================================
-- GAA artifacts have inline provenance (no separate manifest).
-- Grain: scope-level aggregates (national, batac, region1, ilocos_norte)
-- with department and operating-unit breakdowns.

CREATE TABLE IF NOT EXISTS gaa_scope_aggregates (
    id              SERIAL PRIMARY KEY,
    fiscal_year     INTEGER NOT NULL,
    scope           TEXT NOT NULL,                 -- national|batac|region1|ilocos_norte
    total_php       NUMERIC(20, 2),
    detail_rows     INTEGER,
    mention_rows    INTEGER,
    rows_with_amounts INTEGER,
    source_url      TEXT NOT NULL,
    source_sha256   CHAR(64) NOT NULL,
    generator       TEXT NOT NULL,
    units           TEXT,
    UNIQUE (fiscal_year, scope)
);

CREATE INDEX IF NOT EXISTS idx_gaa_scope_fy ON gaa_scope_aggregates (fiscal_year, scope);

CREATE TABLE IF NOT EXISTS gaa_breakdowns (
    id              SERIAL PRIMARY KEY,
    fiscal_year     INTEGER NOT NULL,
    scope           TEXT NOT NULL,                 -- national|batac|region1|ilocos_norte
    breakdown_type  TEXT NOT NULL,                 -- by_department|operating_units|top_operating_units
    name            TEXT NOT NULL,                 -- department or operating unit name
    amount_php      NUMERIC(20, 2),
    department      TEXT,                          -- for operating_units: parent department
    sort_order      INTEGER NOT NULL DEFAULT 0,
    UNIQUE (fiscal_year, scope, breakdown_type, name, department)
);

CREATE INDEX IF NOT EXISTS idx_gaa_breakdowns_scope ON gaa_breakdowns (fiscal_year, scope, breakdown_type);

CREATE TABLE IF NOT EXISTS gaa_reconciliation (
    id              SERIAL PRIMARY KEY,
    fiscal_year     INTEGER NOT NULL UNIQUE,
    detail_sum_thousand NUMERIC(20, 2),
    grand_total_row_thousand NUMERIC(20, 2),
    expected_official_thousand NUMERIC(20, 2),
    tolerance_thousand NUMERIC(20, 2),
    official_diff_thousand NUMERIC(20, 2),
    official_reference TEXT,
    status          TEXT NOT NULL,                 -- pass|fail|not_verifiable
    detail          TEXT
);

-- ============================================================
-- D55: Batac portal domain (document-level procurement grain)
-- ============================================================

CREATE TABLE IF NOT EXISTS batac_portal_documents (
    id              SERIAL PRIMARY KEY,
    doc_key         TEXT NOT NULL UNIQUE,
    doc_type        TEXT NOT NULL,                 -- NOA|PO|NTP
    award_set       TEXT NOT NULL,
    source_file_id  INTEGER REFERENCES source_files (id),
    status          TEXT,
    generator       TEXT NOT NULL,
    document_metadata JSONB DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS batac_portal_document_fields (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES batac_portal_documents (id),
    field_key       TEXT NOT NULL,
    field_value     JSONB,
    UNIQUE (document_id, field_key)
);

CREATE TABLE IF NOT EXISTS batac_portal_award_sets (
    id              SERIAL PRIMARY KEY,
    set_key         TEXT NOT NULL UNIQUE,
    program_title   TEXT,
    status          TEXT,
    total_amount_php NUMERIC(20, 2),
    total_status    TEXT,
    supplier_normalized TEXT,
    conflicts       JSONB DEFAULT '[]'::jsonb,
    withheld_fields JSONB DEFAULT '[]'::jsonb,
    review_flags    JSONB DEFAULT '[]'::jsonb,
    document_keys   JSONB DEFAULT '[]'::jsonb,
    award_set_metadata JSONB DEFAULT '{}'::jsonb
);

-- ============================================================
-- D56: mPhilGEPS domain (procurement line-item grain)
-- ============================================================

CREATE TABLE IF NOT EXISTS mphilgeps_documents (
    id              SERIAL PRIMARY KEY,
    doc_key         TEXT NOT NULL UNIQUE,
    period          TEXT NOT NULL,
    system          TEXT,
    status          TEXT,
    rows_total      INTEGER,
    source_file_id  INTEGER REFERENCES source_files (id),
    generator       TEXT NOT NULL,
    document_metadata JSONB DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS mphilgeps_rows (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES mphilgeps_documents (id),
    row_number      INTEGER,
    row_data        JSONB NOT NULL,
    UNIQUE (document_id, row_number)
);

CREATE INDEX IF NOT EXISTS idx_mphilgeps_rows_doc ON mphilgeps_rows (document_id);

CREATE TABLE IF NOT EXISTS mphilgeps_aggregates (
    id              SERIAL PRIMARY KEY,
    document_id     INTEGER NOT NULL REFERENCES mphilgeps_documents (id),
    aggregate_type  TEXT NOT NULL,                 -- status_counts|lot_type_counts
    aggregate_data  JSONB NOT NULL,
    UNIQUE (document_id, aggregate_type)
);

-- ============================================================
-- D57: PhilGEPS domain (procurement notice/award grain)
-- ============================================================

CREATE TABLE IF NOT EXISTS philgeps_notices (
    id              SERIAL PRIMARY KEY,
    notice_key      TEXT NOT NULL UNIQUE,
    scope           TEXT NOT NULL,                 -- city_lgu|location_context
    pe              TEXT,
    title           TEXT,
    classification  TEXT,
    procurement_mode TEXT,
    period          TEXT,
    abc_php         NUMERIC(20, 2),
    abc_status      TEXT,
    contract_amount_php NUMERIC(20, 2),
    contract_status TEXT,
    bid_notice_status TEXT,
    notice_data     JSONB NOT NULL,
    line_item_count INTEGER DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_philgeps_notices_scope ON philgeps_notices (scope);
CREATE INDEX IF NOT EXISTS idx_philgeps_notices_period ON philgeps_notices (period);

CREATE TABLE IF NOT EXISTS philgeps_line_items (
    id              SERIAL PRIMARY KEY,
    notice_id       INTEGER NOT NULL REFERENCES philgeps_notices (id),
    line_item_no    TEXT,
    item_name       TEXT,
    quantity        NUMERIC(20, 4),
    uom             TEXT,
    item_budget_php NUMERIC(20, 2),
    contract_amount_php NUMERIC(20, 2),
    line_item_data  JSONB NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_philgeps_line_items_notice ON philgeps_line_items (notice_id);

CREATE TABLE IF NOT EXISTS philgeps_scope_aggregates (
    id              SERIAL PRIMARY KEY,
    scope           TEXT NOT NULL UNIQUE,          -- city_lgu|location_context
    notice_count    INTEGER,
    source_row_count INTEGER,
    line_item_count INTEGER,
    abc_total_php   NUMERIC(20, 2),
    abc_total_status TEXT,
    abc_available_total_php NUMERIC(20, 2),
    contract_total_php NUMERIC(20, 2),
    contract_total_status TEXT,
    contract_available_total_php NUMERIC(20, 2),
    gate_status     TEXT,
    aggregate_data  JSONB NOT NULL
);
