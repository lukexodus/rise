# ADR 0003 — Production target architecture (Postgres + FastAPI + OpenAPI)

- **Status:** Proposed 2027-01-01 — **pending maintainer ratification and external second opinion**. Not ratified. Nothing here authorizes push, deployment, publication, external communication, or any write feature. All implementation is local-only.
- **Supersedes/extends:** ADR 0002 (`0002-production-fullstack-architecture.md`) documents the as-built six-layer prototype (D26–D50). This ADR describes the **target state** the prototype should evolve into for production scale, and the migration path. ADR 0002's policies (no unattended scraping, no WAF bypass, fail-closed, read-only without authorization) are unchanged and re-affirmed.
- **Context:** D26–D50 built and independently verified the data plane across 7 official providers (DBM, BLGF, PhilGEPS, mPhilGEPS, Batac City portal, Batac City files, GAA) with 13 pinned DBM LBM documents spanning FY2020–FY2026, 9 committed artifacts, 18 UI routes, and 19 test suites. The prototype serves data as static JSON files (`rise-frontend/public/data/*.json`) consumed directly by a React SPA. This works for the pilot but has limits at production scale: no query layer, no incremental updates, no API versioning, no access control boundary between data and presentation.

## Target state

### Data layer — PostgreSQL

The canonical model moves from static JSON files to a PostgreSQL database with explicit provenance tracking. Schema design principles:

1. **Immutable source registry**: every raw source file is a row with URL, SHA-256, byte count, retrieval timestamp, publisher, and license/terms. Sources are never updated in place; new retrievals are new rows.
2. **Document-level provenance**: every derived document (e.g., a parsed LBM annex) references its source row(s) and carries the producer version, extraction timestamp, and status (PASS/REVIEW/FAIL).
3. **Observation-level provenance**: every data cell carries its raw channel reads, parse status, withholding codes, and identity-check results. Withheld cells are NULL with reason codes — never zero.
4. **Identity results as first-class data**: accounting identity checks (row footings, column footings, cross-document diffs) are stored as rows with status and diff amounts, not just computed on the fly.
5. **Errata as a separate domain**: the corrections/errata queue is its own set of tables, linked to the observations they reference.

Core tables (DBM NTA domain shown as proof; pattern extends to all domains):

```
source_files          (id, url, sha256, bytes, publisher, retrieved_utc, license_terms)
source_documents      (id, source_file_id, doc_key, lbm_number, fiscal_year, role,
                       memo_date, annex_page, producer_version, status, extracted_utc)
region_observations   (id, document_id, region_name, column_name, value_numeric,
                       value_raw_text, value_raw_ocr, parse_status, withheld,
                       withholding_codes, provenance_channel)
identity_checks       (id, document_id, check_type, status, detail, diff_numeric)
cross_document_checks (id, check_type, from_document_id, to_document_id,
                       fiscal_year_from, fiscal_year_to, computed_diff,
                       memo_stated_diff, status, detail)
memo_control_pins     (id, document_id, pin_type, pinned_value, reextracted_value,
                       status, provenance_note)
```

### API layer — FastAPI + OpenAPI

A read-only REST API serves the canonical model. FastAPI auto-generates the OpenAPI 3.1 specification, which serves as the **versioned data contract** (goal requirement: "versioned API/data contract"). Design principles:

1. **Read-only by design**: no POST/PUT/DELETE endpoints. Write features remain gated on legal/privacy review (ADR 0001 Option B, unchanged).
2. **Status verbatim**: API responses carry artifact/document status (PASS/REVIEW/FAIL) and withheld-cell reason codes. The API never computes official values; it serves what the pipeline produced.
3. **Provenance in every response**: every data point includes its source document reference, producer version, and extraction timestamp.
4. **Fail-closed on missing data**: unknown document keys return 404 with a clear error body, never an empty success.
5. **Pagination for large result sets**: region-level observations are paginated; pool-level aggregates are single responses.

Endpoint groups (DBM NTA domain shown as proof):

```
GET /api/v1/dbm-nta/documents                    — list all pinned LBM documents
GET /api/v1/dbm-nta/documents/{doc_key}           — single document with full provenance
GET /api/v1/dbm-nta/documents/{doc_key}/regions   — region-level observations (paginated)
GET /api/v1/dbm-nta/cross-document/diffs          — consecutive-FY pool diffs
GET /api/v1/dbm-nta/cross-document/memo-checks    — memo-stated increase checks
GET /api/v1/health                                 — API + database connectivity
GET /openapi.json                                  — OpenAPI 3.1 specification
```

### Migration path from prototype

| Prototype (ADR 0002) | Production target (this ADR) | Migration step |
|---|---|---|
| Static JSON in `public/data/` | PostgreSQL tables | `load_artifact_to_db.py` reads artifact JSON, inserts into Postgres with full provenance |
| React SPA fetches static JSON | React SPA fetches from API | Frontend config switch: `VITE_API_BASE` env var; static JSON remains as fallback |
| No API contract | OpenAPI 3.1 auto-generated | FastAPI `/openapi.json` is the contract; versioned at `/api/v1/` |
| Manual re-provisioning | Same (ADR 0002 L1 policy unchanged) | No change — maintainer-controlled, hash-pinned |
| File-based errata queue | Errata tables in Postgres | `load_errata_to_db.py` mirrors `errata-queue.json` into tables |

The static JSON artifacts remain the **authoritative committed record** (git-tracked, hash-pinned). The database is a **derived query layer** built from those artifacts. Rebuilding the database from artifacts is a single command, ensuring reproducibility.

### What does NOT change

- **L1 source acquisition**: maintainer-controlled, hash-pinned, no unattended scraping (ADR 0002 policy unchanged)
- **L2 ingestion adapters**: manifest-pinned, fail-closed, dual-channel (unchanged)
- **L3 verification**: independent verifiers, attack suites, identity arbiters (unchanged)
- **Fail-closed posture**: null never zero, withheld never complete (unchanged)
- **Read-only without authorization**: no write features, no auth, no citizen reports (unchanged)
- **Local commits only**: no push, deployment, or publication (unchanged)

## Security, privacy, legal posture

- Database runs locally (localhost only); no external exposure without authorization
- API binds to localhost by default; CORS restricted to the frontend origin
- No personal data, secrets, or signatory names in the database (same hygiene rules as committed artifacts)
- OpenAPI spec contains no sensitive information — it describes the data model, not the data
- All existing hygiene scanners (D36 blocklist) apply to API responses

## Non-goals

- No write endpoints, no auth, no moderation engine
- No real-time or scheduled updates — data changes only through maintainer-controlled re-provisioning + re-loading
- No cross-LGU comparison endpoints until scopes and definitions reconcile
- No caching layer, no CDN, no horizontal scaling — single-instance Postgres is sufficient for the pilot scale

## Open questions for ratification

1. Should the database be SQLite (simpler deployment, single file) or PostgreSQL (more robust, better for concurrent access)? PostgreSQL chosen for production target; SQLite could be a development fallback.
2. Should the API serve the frontend directly, or should the frontend continue reading static JSON with the API as a parallel/future path? (D51 implements the API; frontend migration is a separate slice.)
3. What is the versioning strategy for the OpenAPI contract? (Proposed: `/api/v1/` prefix, breaking changes increment to `/api/v2/`.)
4. Should errata adjudication outcomes be stored in the database, or remain as committed JSON entries? (Proposed: both — JSON is the committed record, DB is the query layer.)

## Multi-grain finding (D52 — assumption-changing)

D51 implemented the schema with `region_observations` as the observation table, using DBM NTA's region×column matrix grain (region_name × column_name: provinces/cities/municipalities/barangays/grand_total). D52 analysis reveals this grain is **DBM-NTA-specific**, not canonical:

| Domain | Grain | Observation unit |
|---|---|---|
| DBM NTA | Region × LGU-level column | Region aggregate cell (e.g., "REGION I" × "cities") |
| BLGF SRE | Individual LGU × financial line item | LGU row cell (e.g., "Batac City" × "rpt_total" with header_path) |
| PhilGEPS | Procurement project × award field | Award notice field (e.g., project title × awarded_amount) |
| mPhilGEPS | Procurement line item | Item-level row (e.g., item description × unit cost) |
| Batac portal | Award/PO document | Document field (e.g., PO number × amount in words) |
| GAA | Appropriation line item | Budget line (e.g., agency × program × amount) |

**Decision:** the canonical model uses **shared generic provenance tables** (source_files, artifact_metadata, load_runs, identity_checks, cross_document_checks) plus **domain-specific observation tables** (dbm_nta_region_observations, blgf_sre_scope_fields, blgf_sre_lgu_observations, etc.). The `source_documents` table retains a `domain` discriminator; domain-specific document metadata (lbm_number, annex_page, terminology for DBM; report_status, unit_label for BLGF) moves to a `document_metadata` JSONB column. This preserves the provenance-first design while acknowledging that observation grain is inherently domain-specific.

**Open questions for ratification (added D52):**
5. Should domain-specific document metadata use JSONB (flexible, queryable) or separate extension tables (strict, typed)? D52 uses JSONB for simplicity; extension tables may be preferred for domains with complex metadata.
6. Should the API expose a generic `/api/v1/observations/{domain}` endpoint, or domain-specific endpoints (`/api/v1/dbm-nta/...`, `/api/v1/blgf-sre/...`)? D52 uses domain-specific endpoints for type safety; a generic endpoint could be added later.

## Evidence appendix

Prototype state at D51: 37 scripts, 7 manifests, 9 artifacts, 18 routes, 19+ test suites, 0 gaps (`docs/system-inventory.json`). DBM NTA chain: 13 documents, FY2020–FY2026, all 6 consecutive-FY diffs memo-corroborated. Production architecture first slice (D51): PostgreSQL schema + loader + FastAPI + 20 tests. Multi-grain refactor (D52): BLGF SRE domain added as second proof. Decision records D1–D52 in `docs/decisions.md`.
