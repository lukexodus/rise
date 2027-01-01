#!/usr/bin/env python3
"""scripts/api_server.py v0.5.0 — RISE read-only API server (D51-D57, ADR 0003).

FastAPI application serving the canonical provenance model from PostgreSQL.
Read-only by design: no POST/PUT/DELETE endpoints. Write features remain
gated on legal/privacy review (ADR 0001 Option B, unchanged).

The OpenAPI 3.1 specification (auto-generated at /openapi.json) serves as
the versioned data contract.

Design principles:
1. Read-only — no write endpoints.
2. Status verbatim — responses carry PASS/REVIEW/FAIL and withheld-cell codes.
3. Provenance in every response — source document, producer version, timestamps.
4. Fail-closed on missing data — 404 with clear error, never empty success.
5. Local only — binds to localhost by default.

Usage:
  uvicorn scripts.api_server:app --host 127.0.0.1 --port 8000

Environment:
  RISE_DB_HOST     (default: localhost)
  RISE_DB_PORT     (default: 5432)
  RISE_DB_NAME     (default: rise_proto)
  RISE_DB_USER     (default: current user)
  RISE_DB_PASSWORD (default: none)
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    raise SystemExit("FATAL: psycopg2 required. Install with: pip install psycopg2-binary")

API_VERSION = "v0.7.0"


# ============================================================
# Database connection
# ============================================================

def get_db_connection():
    """Create a new database connection. Caller must close."""
    return psycopg2.connect(
        host=os.environ.get("RISE_DB_HOST", "localhost"),
        port=int(os.environ.get("RISE_DB_PORT", "5432")),
        dbname=os.environ.get("RISE_DB_NAME", "rise_proto"),
        user=os.environ.get("RISE_DB_USER", os.environ.get("USER", "postgres")),
        password=os.environ.get("RISE_DB_PASSWORD", ""),
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Verify database connectivity on startup. Fail closed if unreachable."""
    try:
        conn = get_db_connection()
        conn.close()
    except Exception as e:
        raise SystemExit(f"FATAL: cannot connect to database on startup: {e}")
    yield


# ============================================================
# Pydantic response models (OpenAPI contract)
# ============================================================

class SourceFileResponse(BaseModel):
    id: int
    url: str
    sha256: str
    bytes: int
    publisher: str
    retrieved_utc: str
    file_name: str


class DocumentSummary(BaseModel):
    doc_key: str
    domain: str
    lbm_number: Optional[str]
    fiscal_year: Optional[int]
    role: Optional[str]
    memo_date: Optional[str]
    status: str
    producer_version: str
    withheld_cell_count: int
    source_sha256: str
    source_url: str


class DocumentDetail(BaseModel):
    doc_key: str
    domain: str
    lbm_number: Optional[str]
    fiscal_year: Optional[int]
    role: Optional[str]
    memo_date: Optional[str]
    annex_page: Optional[int]
    terminology: Optional[str]
    formula_basis: Optional[str]
    status: str
    producer_version: str
    extracted_utc: str
    withheld_cell_count: int
    source: SourceFileResponse
    header: Optional[dict]
    identities: dict


class RegionObservation(BaseModel):
    region_name: str
    column_name: str
    value_numeric: Optional[Decimal]
    raw_text_channel: Optional[str]
    raw_ocr_channel: Optional[str]
    parse_status: Optional[str]
    provenance_channel: Optional[str]
    withheld: bool
    withholding_codes: list[str]


class RegionObservationsResponse(BaseModel):
    doc_key: str
    total: int
    withheld_count: int
    page: int
    page_size: int
    observations: list[RegionObservation]


class CrossDocumentDiff(BaseModel):
    check_type: str
    fiscal_year_from: Optional[int]
    fiscal_year_to: Optional[int]
    from_document_key: Optional[str]
    to_document_key: Optional[str]
    computed_diff: Optional[Decimal]
    memo_stated_diff: Optional[Decimal]
    status: str
    memo_corroborated: bool
    detail: str


class HealthResponse(BaseModel):
    status: str
    api_version: str
    database: str
    domains: list[str]


class ErrorResponse(BaseModel):
    error: str
    detail: str


# ============================================================
# FastAPI application
# ============================================================

app = FastAPI(
    title="RISE API",
    description=(
        "Read-only API for the RISE civic-accountability platform. "
        "Serves the canonical provenance model from PostgreSQL. "
        "All data carries source provenance (URL + SHA-256) and status verbatim. "
        "Withheld cells are null with reason codes — never zero."
    ),
    version=API_VERSION,
    lifespan=lifespan,
    responses={
        404: {"model": ErrorResponse, "description": "Resource not found"},
        500: {"model": ErrorResponse, "description": "Internal server error"},
    },
)

# CORS: restrict to frontend origin (localhost only for development)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:4173", "http://localhost:5173", "http://127.0.0.1:4173"],
    allow_credentials=False,
    allow_methods=["GET"],
    allow_headers=["*"],
)


# ============================================================
# Health endpoint
# ============================================================

@app.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
def health():
    """API + database connectivity check."""
    conn = get_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT DISTINCT domain FROM source_documents ORDER BY domain")
            domains = [row[0] for row in cur.fetchall()]
            cur.execute("SELECT current_database()")
            db_name = cur.fetchone()[0]
    finally:
        conn.close()
    return HealthResponse(
        status="ok",
        api_version=API_VERSION,
        database=db_name,
        domains=domains,
    )


# ============================================================
# DBM NTA endpoints
# ============================================================

@app.get("/api/v1/dbm-nta/documents", response_model=list[DocumentSummary], tags=["dbm-nta"])
def list_documents(
    fiscal_year: Optional[int] = Query(None, description="Filter by fiscal year"),
    status: Optional[str] = Query(None, description="Filter by status (PASS/REVIEW/FAIL)"),
):
    """List all pinned DBM LBM documents with summary provenance."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            query = """
                SELECT sd.doc_key, sd.domain, sd.lbm_number, sd.fiscal_year, sd.role,
                       sd.memo_date, sd.status, sd.producer_version, sd.withheld_cell_count,
                       sf.sha256 AS source_sha256, sf.url AS source_url
                FROM source_documents sd
                JOIN source_files sf ON sf.id = sd.source_file_id
                WHERE sd.domain = 'dbm-nta'
            """
            params = []
            if fiscal_year is not None:
                query += " AND sd.fiscal_year = %s"
                params.append(fiscal_year)
            if status is not None:
                query += " AND sd.status = %s"
                params.append(status)
            query += " ORDER BY sd.fiscal_year, sd.memo_date"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                DocumentSummary(
                    doc_key=r["doc_key"],
                    domain=r["domain"],
                    lbm_number=r["lbm_number"],
                    fiscal_year=r["fiscal_year"],
                    role=r["role"],
                    memo_date=str(r["memo_date"]) if r["memo_date"] else None,
                    status=r["status"],
                    producer_version=r["producer_version"],
                    withheld_cell_count=r["withheld_cell_count"],
                    source_sha256=r["source_sha256"],
                    source_url=r["source_url"],
                )
                for r in rows
            ]
    finally:
        conn.close()


@app.get("/api/v1/dbm-nta/documents/{doc_key}", response_model=DocumentDetail, tags=["dbm-nta"])
def get_document(doc_key: str):
    """Get a single document with full provenance, header, and identity results."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT sd.*, sf.url, sf.sha256, sf.bytes, sf.publisher, sf.retrieved_utc, sf.file_name
                FROM source_documents sd
                JOIN source_files sf ON sf.id = sd.source_file_id
                WHERE sd.doc_key = %s AND sd.domain = 'dbm-nta'
                """,
                (doc_key,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")

            # Header
            cur.execute(
                "SELECT raw_line, stated_total, parse_rule, identity_status, identity_detail "
                "FROM header_stated_totals WHERE document_id = %s",
                (row["id"],),
            )
            header_row = cur.fetchone()
            header = dict(header_row) if header_row else None

            # Identities
            cur.execute(
                "SELECT check_type, status, detail, diff_numeric FROM identity_checks WHERE document_id = %s",
                (row["id"],),
            )
            identities = {
                r["check_type"]: {
                    "status": r["status"],
                    "detail": r["detail"],
                    "diff": str(r["diff_numeric"]) if r["diff_numeric"] is not None else None,
                }
                for r in cur.fetchall()
            }

            return DocumentDetail(
                doc_key=row["doc_key"],
                domain=row["domain"],
                lbm_number=row["lbm_number"],
                fiscal_year=row["fiscal_year"],
                role=row["role"],
                memo_date=str(row["memo_date"]) if row["memo_date"] else None,
                annex_page=row["annex_page"],
                terminology=row["terminology"],
                formula_basis=row["formula_basis"],
                status=row["status"],
                producer_version=row["producer_version"],
                extracted_utc=str(row["extracted_utc"]),
                withheld_cell_count=row["withheld_cell_count"],
                source=SourceFileResponse(
                    id=row["source_file_id"],
                    url=row["url"],
                    sha256=row["sha256"],
                    bytes=row["bytes"],
                    publisher=row["publisher"],
                    retrieved_utc=str(row["retrieved_utc"]),
                    file_name=row["file_name"],
                ),
                header=header,
                identities=identities,
            )
    finally:
        conn.close()


@app.get("/api/v1/dbm-nta/documents/{doc_key}/regions", response_model=RegionObservationsResponse, tags=["dbm-nta"])
def get_document_regions(
    doc_key: str,
    page: int = Query(1, ge=1, description="Page number (1-indexed)"),
    page_size: int = Query(50, ge=1, le=200, description="Results per page"),
    withheld_only: bool = Query(False, description="Show only withheld cells"),
):
    """Get region-level observations for a document (paginated)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            # Verify document exists
            cur.execute(
                "SELECT id FROM source_documents WHERE doc_key = %s AND domain = 'dbm-nta'",
                (doc_key,),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")
            doc_id = doc_row["id"]

            # Count total
            count_query = "SELECT COUNT(*) as total, COUNT(*) FILTER (WHERE withheld) as withheld_count FROM region_observations WHERE document_id = %s"
            count_params = [doc_id]
            if withheld_only:
                count_query += " AND withheld = TRUE"
            cur.execute(count_query, count_params)
            counts = cur.fetchone()

            # Fetch page
            offset = (page - 1) * page_size
            query = """
                SELECT region_name, column_name, value_numeric, raw_text_channel, raw_ocr_channel,
                       parse_status, provenance_channel, withheld, withholding_codes
                FROM region_observations
                WHERE document_id = %s
            """
            params = [doc_id]
            if withheld_only:
                query += " AND withheld = TRUE"
            query += " ORDER BY region_name, column_name LIMIT %s OFFSET %s"
            params.extend([page_size, offset])
            cur.execute(query, params)
            rows = cur.fetchall()

            return RegionObservationsResponse(
                doc_key=doc_key,
                total=counts["total"],
                withheld_count=counts["withheld_count"],
                page=page,
                page_size=page_size,
                observations=[
                    RegionObservation(
                        region_name=r["region_name"],
                        column_name=r["column_name"],
                        value_numeric=r["value_numeric"],
                        raw_text_channel=r["raw_text_channel"],
                        raw_ocr_channel=r["raw_ocr_channel"],
                        parse_status=r["parse_status"],
                        provenance_channel=r["provenance_channel"],
                        withheld=r["withheld"],
                        withholding_codes=r["withholding_codes"] or [],
                    )
                    for r in rows
                ],
            )
    finally:
        conn.close()


@app.get("/api/v1/dbm-nta/cross-document/diffs", response_model=list[CrossDocumentDiff], tags=["dbm-nta"])
def get_cross_document_diffs(
    check_type: Optional[str] = Query(None, description="Filter by check type"),
):
    """Get cross-document checks (consecutive-FY diffs, memo corroboration)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            query = """
                SELECT check_type, fiscal_year_from, fiscal_year_to,
                       from_document_key, to_document_key, computed_diff,
                       memo_stated_diff, status, memo_corroborated, detail
                FROM cross_document_checks
                WHERE domain = 'dbm-nta'
            """
            params = []
            if check_type:
                query += " AND check_type = %s"
                params.append(check_type)
            query += " ORDER BY fiscal_year_from, check_type"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                CrossDocumentDiff(
                    check_type=r["check_type"],
                    fiscal_year_from=r["fiscal_year_from"],
                    fiscal_year_to=r["fiscal_year_to"],
                    from_document_key=r["from_document_key"],
                    to_document_key=r["to_document_key"],
                    computed_diff=r["computed_diff"],
                    memo_stated_diff=r["memo_stated_diff"],
                    status=r["status"],
                    memo_corroborated=r["memo_corroborated"],
                    detail=r["detail"],
                )
                for r in rows
            ]
    finally:
        conn.close()


# ============================================================
# BLGF SRE endpoints (D52 — second domain, LGU-level grain)
# ============================================================

class BlgfScopeField(BaseModel):
    field_key: str
    column_letter: Optional[str]
    header_path: str
    raw_value: Optional[str]
    value_numeric: Optional[Decimal]
    codes: list[str]
    withheld: bool


class BlgfScopeFieldsResponse(BaseModel):
    doc_key: str
    total: int
    withheld_count: int
    fields: list[BlgfScopeField]


class BlgfRegionSum(BaseModel):
    region_name: str
    lgu_type: str
    sum_numeric: Optional[Decimal]
    lgu_count: int
    withheld_cells: int


class BlgfLguObservation(BaseModel):
    lgu_name: str
    lgu_type: str
    column_name: str
    column_letter: Optional[str]
    row_number: Optional[int]
    raw_value: Optional[str]
    value_numeric: Optional[Decimal]
    codes: list[str]
    withheld: bool


@app.get("/api/v1/blgf-sre/documents", response_model=list[DocumentSummary], tags=["blgf-sre"])
def list_blgf_documents(
    fiscal_year: Optional[int] = Query(None, description="Filter by fiscal year"),
):
    """List all BLGF SRE documents with summary provenance."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            query = """
                SELECT sd.doc_key, sd.domain, sd.lbm_number, sd.fiscal_year, sd.role,
                       sd.memo_date, sd.status, sd.producer_version, sd.withheld_cell_count,
                       sf.sha256 AS source_sha256, sf.url AS source_url
                FROM source_documents sd
                JOIN source_files sf ON sf.id = sd.source_file_id
                WHERE sd.domain = 'blgf-sre'
            """
            params = []
            if fiscal_year is not None:
                query += " AND sd.fiscal_year = %s"
                params.append(fiscal_year)
            query += " ORDER BY sd.fiscal_year"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                DocumentSummary(
                    doc_key=r["doc_key"],
                    domain=r["domain"],
                    lbm_number=r["lbm_number"],
                    fiscal_year=r["fiscal_year"],
                    role=r["role"],
                    memo_date=str(r["memo_date"]) if r["memo_date"] else None,
                    status=r["status"],
                    producer_version=r["producer_version"],
                    withheld_cell_count=r["withheld_cell_count"],
                    source_sha256=r["source_sha256"],
                    source_url=r["source_url"],
                )
                for r in rows
            ]
    finally:
        conn.close()


@app.get("/api/v1/blgf-sre/documents/{doc_key}/scope-fields", response_model=BlgfScopeFieldsResponse, tags=["blgf-sre"])
def get_blgf_scope_fields(doc_key: str):
    """Get BLGF SRE scope fields (Batac City's own financial line items)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT id FROM source_documents WHERE doc_key = %s AND domain = 'blgf-sre'",
                (doc_key,),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")
            doc_id = doc_row["id"]

            cur.execute(
                """
                SELECT field_key, column_letter, header_path, raw_value, value_numeric, codes, withheld
                FROM blgf_sre_scope_fields
                WHERE document_id = %s
                ORDER BY field_key
                """,
                (doc_id,),
            )
            rows = cur.fetchall()
            withheld_count = sum(1 for r in rows if r["withheld"])
            return BlgfScopeFieldsResponse(
                doc_key=doc_key,
                total=len(rows),
                withheld_count=withheld_count,
                fields=[
                    BlgfScopeField(
                        field_key=r["field_key"],
                        column_letter=r["column_letter"],
                        header_path=r["header_path"],
                        raw_value=r["raw_value"],
                        value_numeric=r["value_numeric"],
                        codes=r["codes"] or [],
                        withheld=r["withheld"],
                    )
                    for r in rows
                ],
            )
    finally:
        conn.close()


@app.get("/api/v1/blgf-sre/documents/{doc_key}/region-sums", response_model=list[BlgfRegionSum], tags=["blgf-sre"])
def get_blgf_region_sums(doc_key: str):
    """Get BLGF SRE region-level sums by LGU type."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT id FROM source_documents WHERE doc_key = %s AND domain = 'blgf-sre'",
                (doc_key,),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")
            doc_id = doc_row["id"]

            cur.execute(
                """
                SELECT region_name, lgu_type, sum_numeric, lgu_count, withheld_cells
                FROM blgf_sre_region_sums
                WHERE document_id = %s
                ORDER BY region_name, lgu_type
                """,
                (doc_id,),
            )
            rows = cur.fetchall()
            return [
                BlgfRegionSum(
                    region_name=r["region_name"],
                    lgu_type=r["lgu_type"],
                    sum_numeric=r["sum_numeric"],
                    lgu_count=r["lgu_count"],
                    withheld_cells=r["withheld_cells"],
                )
                for r in rows
            ]
    finally:
        conn.close()


@app.get("/api/v1/blgf-sre/documents/{doc_key}/lgu-observations", response_model=list[BlgfLguObservation], tags=["blgf-sre"])
def get_blgf_lgu_observations(
    doc_key: str,
    withheld_only: bool = Query(False, description="Show only withheld cells"),
    lgu_type: Optional[str] = Query(None, description="Filter by LGU type (City|Municipality|Province)"),
):
    """Get BLGF SRE LGU-level observations (withheld cells from identity scan)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT id FROM source_documents WHERE doc_key = %s AND domain = 'blgf-sre'",
                (doc_key,),
            )
            doc_row = cur.fetchone()
            if not doc_row:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")
            doc_id = doc_row["id"]

            query = """
                SELECT lgu_name, lgu_type, column_name, column_letter, row_number,
                       raw_value, value_numeric, codes, withheld
                FROM blgf_sre_lgu_observations
                WHERE document_id = %s
            """
            params = [doc_id]
            if withheld_only:
                query += " AND withheld = TRUE"
            if lgu_type:
                query += " AND lgu_type = %s"
                params.append(lgu_type)
            query += " ORDER BY lgu_name, column_name"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                BlgfLguObservation(
                    lgu_name=r["lgu_name"],
                    lgu_type=r["lgu_type"],
                    column_name=r["column_name"],
                    column_letter=r["column_letter"],
                    row_number=r["row_number"],
                    raw_value=r["raw_value"],
                    value_numeric=r["value_numeric"],
                    codes=r["codes"] or [],
                    withheld=r["withheld"],
                )
                for r in rows
            ]
    finally:
        conn.close()


@app.get("/api/v1/blgf-sre/cross-document/checks", response_model=list[CrossDocumentDiff], tags=["blgf-sre"])
def get_blgf_cross_document_checks():
    """Get BLGF SRE cross-document checks (fund balance continuity, cross-provider NTA)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT check_type, fiscal_year_from, fiscal_year_to,
                       from_document_key, to_document_key, computed_diff,
                       memo_stated_diff, status, memo_corroborated, detail
                FROM cross_document_checks
                WHERE domain = 'blgf-sre'
                ORDER BY fiscal_year_from, check_type
                """
            )
            rows = cur.fetchall()
            return [
                CrossDocumentDiff(
                    check_type=r["check_type"],
                    fiscal_year_from=r["fiscal_year_from"],
                    fiscal_year_to=r["fiscal_year_to"],
                    from_document_key=r["from_document_key"],
                    to_document_key=r["to_document_key"],
                    computed_diff=r["computed_diff"],
                    memo_stated_diff=r["memo_stated_diff"],
                    status=r["status"],
                    memo_corroborated=r["memo_corroborated"],
                    detail=r["detail"],
                )
                for r in rows
            ]
    finally:
        conn.close()


# ============================================================
# Errata endpoints (D53 — cross-cutting corrections/errata domain)
# ============================================================

class ErrataEntrySummary(BaseModel):
    id: str
    class_: str
    severity: str
    status: str
    title: str


class ErrataEntryDetail(BaseModel):
    id: str
    class_: str
    severity: str
    status: str
    title: str
    detail: str
    evidence: dict
    adjudication: Optional[str]
    related_entries: list[str]


class ErrataListResponse(BaseModel):
    total: int
    material_count: int
    review_count: int
    observation_count: int
    entries: list[ErrataEntrySummary]


@app.get("/api/v1/errata", response_model=ErrataListResponse, tags=["errata"])
def list_errata(
    severity: Optional[str] = Query(None, description="Filter by severity (material|review|observation)"),
    class_: Optional[str] = Query(None, alias="class", description="Filter by entry class"),
    status: Optional[str] = Query(None, description="Filter by status (open|verified_open)"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    """List errata entries with optional filters (paginated)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            where_parts = []
            params = []
            if severity:
                where_parts.append("severity = %s")
                params.append(severity)
            if class_:
                where_parts.append("class = %s")
                params.append(class_)
            if status:
                where_parts.append("status = %s")
                params.append(status)
            where_clause = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""

            cur.execute(
                """
                SELECT
                    COUNT(*) as total,
                    COUNT(*) FILTER (WHERE severity = 'material') as material_count,
                    COUNT(*) FILTER (WHERE severity = 'review') as review_count,
                    COUNT(*) FILTER (WHERE severity = 'observation') as observation_count
                FROM errata_entries
                """
            )
            counts = cur.fetchone()

            cur.execute(f"SELECT COUNT(*) as cnt FROM errata_entries {where_clause}", params)
            filtered_total = cur.fetchone()["cnt"]

            offset = (page - 1) * page_size
            query = f"""
                SELECT id, class, severity, status, title
                FROM errata_entries
                {where_clause}
                ORDER BY
                    CASE severity WHEN 'material' THEN 0 WHEN 'review' THEN 1 ELSE 2 END,
                    id
                LIMIT %s OFFSET %s
            """
            params.extend([page_size, offset])
            cur.execute(query, params)
            rows = cur.fetchall()

            return ErrataListResponse(
                total=filtered_total,
                material_count=counts["material_count"],
                review_count=counts["review_count"],
                observation_count=counts["observation_count"],
                entries=[
                    ErrataEntrySummary(
                        id=r["id"],
                        class_=r["class"],
                        severity=r["severity"],
                        status=r["status"],
                        title=r["title"],
                    )
                    for r in rows
                ],
            )
    finally:
        conn.close()


@app.get("/api/v1/errata/metadata", response_model=dict, tags=["errata"])
def get_errata_metadata():
    """Get errata queue metadata (generator, counts, inputs)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT generator, generated_utc, scope_note, counts, inputs, legend, artifact_sha256, loaded_utc
                FROM errata_queue_metadata
                ORDER BY loaded_utc DESC
                LIMIT 1
                """
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Errata metadata not found")
            return dict(row)
    finally:
        conn.close()


@app.get("/api/v1/errata/{entry_id}", response_model=ErrataEntryDetail, tags=["errata"])
def get_errata_entry(entry_id: str):
    """Get a single errata entry with full evidence and related entries."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, class, severity, status, title, detail, evidence, adjudication
                FROM errata_entries
                WHERE id = %s
                """,
                (entry_id,),
            )
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail=f"Errata entry not found: {entry_id}")

            cur.execute(
                """
                SELECT related_id FROM errata_related WHERE entry_id = %s
                UNION
                SELECT entry_id FROM errata_related WHERE related_id = %s
                """,
                (entry_id, entry_id),
            )
            related = [r["related_id"] if "related_id" in r else r["entry_id"] for r in cur.fetchall()]

            return ErrataEntryDetail(
                id=row["id"],
                class_=row["class"],
                severity=row["severity"],
                status=row["status"],
                title=row["title"],
                detail=row["detail"],
                evidence=row["evidence"],
                adjudication=row["adjudication"],
                related_entries=related,
            )
    finally:
        conn.close()


# ============================================================
# GAA endpoints (D54 — appropriation line-item grain)
# ============================================================

class GaaScopeAggregate(BaseModel):
    fiscal_year: int
    scope: str
    total_php: Optional[Decimal]
    detail_rows: Optional[int]
    mention_rows: Optional[int]
    rows_with_amounts: Optional[int]
    source_url: str
    source_sha256: str
    generator: str


class GaaBreakdown(BaseModel):
    breakdown_type: str
    name: str
    amount_php: Optional[Decimal]
    department: Optional[str]
    sort_order: int


class GaaReconciliation(BaseModel):
    fiscal_year: int
    detail_sum_thousand: Optional[Decimal]
    grand_total_row_thousand: Optional[Decimal]
    expected_official_thousand: Optional[Decimal]
    tolerance_thousand: Optional[Decimal]
    official_diff_thousand: Optional[Decimal]
    official_reference: Optional[str]
    status: str


@app.get("/api/v1/gaa/scopes", response_model=list[GaaScopeAggregate], tags=["gaa"])
def list_gaa_scopes(
    fiscal_year: Optional[int] = Query(None, description="Filter by fiscal year"),
):
    """List GAA scope-level aggregates (national, batac, region1, ilocos_norte)."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            query = """
                SELECT fiscal_year, scope, total_php, detail_rows, mention_rows,
                       rows_with_amounts, source_url, source_sha256, generator
                FROM gaa_scope_aggregates
            """
            params = []
            if fiscal_year is not None:
                query += " WHERE fiscal_year = %s"
                params.append(fiscal_year)
            query += " ORDER BY fiscal_year, scope"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                GaaScopeAggregate(
                    fiscal_year=r["fiscal_year"],
                    scope=r["scope"],
                    total_php=r["total_php"],
                    detail_rows=r["detail_rows"],
                    mention_rows=r["mention_rows"],
                    rows_with_amounts=r["rows_with_amounts"],
                    source_url=r["source_url"],
                    source_sha256=r["source_sha256"],
                    generator=r["generator"],
                )
                for r in rows
            ]
    finally:
        conn.close()


@app.get("/api/v1/gaa/breakdowns", response_model=list[GaaBreakdown], tags=["gaa"])
def list_gaa_breakdowns(
    fiscal_year: int = Query(..., description="Fiscal year (required)"),
    scope: str = Query(..., description="Scope (national|batac|region1|ilocos_norte)"),
    breakdown_type: Optional[str] = Query(None, description="Filter by type (by_department|operating_units|top_operating_units)"),
):
    """List GAA breakdowns (department/operating-unit) within a scope."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            query = """
                SELECT breakdown_type, name, amount_php, department, sort_order
                FROM gaa_breakdowns
                WHERE fiscal_year = %s AND scope = %s
            """
            params = [fiscal_year, scope]
            if breakdown_type:
                query += " AND breakdown_type = %s"
                params.append(breakdown_type)
            query += " ORDER BY breakdown_type, sort_order"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                GaaBreakdown(
                    breakdown_type=r["breakdown_type"],
                    name=r["name"],
                    amount_php=r["amount_php"],
                    department=r["department"],
                    sort_order=r["sort_order"],
                )
                for r in rows
            ]
    finally:
        conn.close()


@app.get("/api/v1/gaa/reconciliation", response_model=list[GaaReconciliation], tags=["gaa"])
def list_gaa_reconciliation(
    fiscal_year: Optional[int] = Query(None, description="Filter by fiscal year"),
):
    """List GAA reconciliation results against official control totals."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            query = """
                SELECT fiscal_year, detail_sum_thousand, grand_total_row_thousand,
                       expected_official_thousand, tolerance_thousand, official_diff_thousand,
                       official_reference, status
                FROM gaa_reconciliation
            """
            params = []
            if fiscal_year is not None:
                query += " WHERE fiscal_year = %s"
                params.append(fiscal_year)
            query += " ORDER BY fiscal_year"
            cur.execute(query, params)
            rows = cur.fetchall()
            return [
                GaaReconciliation(
                    fiscal_year=r["fiscal_year"],
                    detail_sum_thousand=r["detail_sum_thousand"],
                    grand_total_row_thousand=r["grand_total_row_thousand"],
                    expected_official_thousand=r["expected_official_thousand"],
                    tolerance_thousand=r["tolerance_thousand"],
                    official_diff_thousand=r["official_diff_thousand"],
                    official_reference=r["official_reference"],
                    status=r["status"],
                )
                for r in rows
            ]
    finally:
        conn.close()


# ============================================================
# Batac portal endpoints (D55 — document-level procurement grain)
# ============================================================

class BatacPortalDocument(BaseModel):
    doc_key: str
    doc_type: str
    award_set: str
    status: Optional[str]
    fields: dict

class BatacPortalAwardSet(BaseModel):
    set_key: str
    program_title: Optional[str]
    status: Optional[str]
    total_amount_php: Optional[Decimal]
    total_status: Optional[str]
    supplier_normalized: Optional[str]
    conflicts: list
    withheld_fields: list
    document_keys: list

@app.get("/api/v1/batac-portal/documents", response_model=list[BatacPortalDocument], tags=["batac-portal"])
def list_batac_portal_documents():
    """List Batac portal procurement documents with extracted fields."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT d.doc_key, d.doc_type, d.award_set, d.status,
                       COALESCE(json_object_agg(f.field_key, f.field_value) FILTER (WHERE f.field_key IS NOT NULL), '{}'::json) as fields
                FROM batac_portal_documents d
                LEFT JOIN batac_portal_document_fields f ON f.document_id = d.id
                GROUP BY d.id, d.doc_key, d.doc_type, d.award_set, d.status
                ORDER BY d.doc_key
            """)
            rows = cur.fetchall()
            return [BatacPortalDocument(
                doc_key=r["doc_key"], doc_type=r["doc_type"], award_set=r["award_set"],
                status=r["status"], fields=r["fields"] if isinstance(r["fields"], dict) else {},
            ) for r in rows]
    finally:
        conn.close()

@app.get("/api/v1/batac-portal/award-sets", response_model=list[BatacPortalAwardSet], tags=["batac-portal"])
def list_batac_portal_award_sets():
    """List Batac portal award set aggregates."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT set_key, program_title, status, total_amount_php, total_status,
                       supplier_normalized, conflicts, withheld_fields, document_keys
                FROM batac_portal_award_sets ORDER BY set_key
            """)
            rows = cur.fetchall()
            return [BatacPortalAwardSet(
                set_key=r["set_key"], program_title=r["program_title"], status=r["status"],
                total_amount_php=r["total_amount_php"], total_status=r["total_status"],
                supplier_normalized=r["supplier_normalized"],
                conflicts=r["conflicts"] if isinstance(r["conflicts"], list) else [],
                withheld_fields=r["withheld_fields"] if isinstance(r["withheld_fields"], list) else [],
                document_keys=r["document_keys"] if isinstance(r["document_keys"], list) else [],
            ) for r in rows]
    finally:
        conn.close()


# ============================================================
# mPhilGEPS endpoints (D56 — procurement line-item grain)
# ============================================================

class MphilgepsDocument(BaseModel):
    doc_key: str
    period: str
    system: Optional[str]
    status: Optional[str]
    rows_total: Optional[int]

class MphilgepsRow(BaseModel):
    row_number: Optional[int]
    row_data: dict

class MphilgepsAggregate(BaseModel):
    aggregate_type: str
    aggregate_data: dict

@app.get("/api/v1/mphilgeps/documents", response_model=list[MphilgepsDocument], tags=["mphilgeps"])
def list_mphilgeps_documents():
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT doc_key, period, system, status, rows_total FROM mphilgeps_documents ORDER BY doc_key")
            return [MphilgepsDocument(**r) for r in cur.fetchall()]
    finally:
        conn.close()

@app.get("/api/v1/mphilgeps/documents/{doc_key}/rows", response_model=list[MphilgepsRow], tags=["mphilgeps"])
def get_mphilgeps_rows(doc_key: str, limit: int = Query(50, ge=1, le=200)):
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT id FROM mphilgeps_documents WHERE doc_key = %s", (doc_key,))
            doc = cur.fetchone()
            if not doc:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")
            cur.execute(
                "SELECT row_number, row_data FROM mphilgeps_rows WHERE document_id = %s ORDER BY row_number LIMIT %s",
                (doc["id"], limit),
            )
            return [MphilgepsRow(row_number=r["row_number"], row_data=r["row_data"]) for r in cur.fetchall()]
    finally:
        conn.close()

@app.get("/api/v1/mphilgeps/documents/{doc_key}/aggregates", response_model=list[MphilgepsAggregate], tags=["mphilgeps"])
def get_mphilgeps_aggregates(doc_key: str):
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT id FROM mphilgeps_documents WHERE doc_key = %s", (doc_key,))
            doc = cur.fetchone()
            if not doc:
                raise HTTPException(status_code=404, detail=f"Document not found: {doc_key}")
            cur.execute(
                "SELECT aggregate_type, aggregate_data FROM mphilgeps_aggregates WHERE document_id = %s",
                (doc["id"],),
            )
            return [MphilgepsAggregate(aggregate_type=r["aggregate_type"], aggregate_data=r["aggregate_data"]) for r in cur.fetchall()]
    finally:
        conn.close()


# ============================================================
# PhilGEPS endpoints (D57 — procurement notice/award grain)
# ============================================================

class PhilgepsNotice(BaseModel):
    notice_key: str
    scope: str
    pe: Optional[str]
    title: Optional[str]
    classification: Optional[str]
    procurement_mode: Optional[str]
    period: Optional[str]
    abc_php: Optional[Decimal]
    abc_status: Optional[str]
    contract_amount_php: Optional[Decimal]
    contract_status: Optional[str]
    bid_notice_status: Optional[str]
    line_item_count: int

class PhilgepsScopeAggregate(BaseModel):
    scope: str
    notice_count: Optional[int]
    line_item_count: Optional[int]
    abc_total_php: Optional[Decimal]
    abc_total_status: Optional[str]
    abc_available_total_php: Optional[Decimal]
    contract_total_php: Optional[Decimal]
    contract_total_status: Optional[str]
    gate_status: Optional[str]

@app.get("/api/v1/philgeps/notices", response_model=list[PhilgepsNotice], tags=["philgeps"])
def list_philgeps_notices(
    scope: Optional[str] = Query(None, description="Filter by scope (city_lgu|location_context)"),
    period: Optional[str] = Query(None, description="Filter by period"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
):
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            where_parts, params = [], []
            if scope:
                where_parts.append("scope = %s"); params.append(scope)
            if period:
                where_parts.append("period = %s"); params.append(period)
            where = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
            offset = (page - 1) * page_size
            cur.execute(f"""
                SELECT notice_key, scope, pe, title, classification, procurement_mode, period,
                       abc_php, abc_status, contract_amount_php, contract_status, bid_notice_status, line_item_count
                FROM philgeps_notices {where}
                ORDER BY notice_key LIMIT %s OFFSET %s
            """, params + [page_size, offset])
            return [PhilgepsNotice(**r) for r in cur.fetchall()]
    finally:
        conn.close()

@app.get("/api/v1/philgeps/aggregates", response_model=list[PhilgepsScopeAggregate], tags=["philgeps"])
def list_philgeps_aggregates():
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""
                SELECT scope, notice_count, line_item_count, abc_total_php, abc_total_status,
                       abc_available_total_php, contract_total_php, contract_total_status, gate_status
                FROM philgeps_scope_aggregates ORDER BY scope
            """)
            return [PhilgepsScopeAggregate(**r) for r in cur.fetchall()]
    finally:
        conn.close()
