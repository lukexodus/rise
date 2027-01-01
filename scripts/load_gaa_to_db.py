#!/usr/bin/env python3
"""scripts/load_gaa_to_db.py v0.1.0 — load GAA artifact JSON into PostgreSQL (D54, ADR 0003).

Loads GAA artifacts (gaa-fy2025.json, gaa-fy2026.json) into the GAA domain
tables. GAA has inline provenance (no separate manifest) — source URL and
SHA-256 are extracted from the artifact's provenance field.

Usage:
  python3 scripts/load_gaa_to_db.py \
    --artifact rise-frontend/public/data/gaa-fy2026.json \
    --dbname rise_proto

Environment:
  RISE_DB_HOST     (default: localhost)
  RISE_DB_PORT     (default: 5432)
  RISE_DB_USER     (default: current user)
  RISE_DB_PASSWORD (default: none)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    print("FATAL: psycopg2 required. Install with: pip install psycopg2-binary", file=sys.stderr)
    sys.exit(1)

LOADER_VERSION = "load_gaa_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DOMAIN = "gaa"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_numeric(val) -> float | None:
    if val is None:
        return None
    try:
        return float(Decimal(str(val)))
    except Exception:
        return None


def connect_db(args):
    try:
        return psycopg2.connect(
            host=os.environ.get("RISE_DB_HOST", "localhost"),
            port=int(os.environ.get("RISE_DB_PORT", "5432")),
            dbname=args.dbname,
            user=os.environ.get("RISE_DB_USER", os.environ.get("USER", "postgres")),
            password=os.environ.get("RISE_DB_PASSWORD", ""),
        )
    except psycopg2.OperationalError as e:
        print(f"FATAL: cannot connect to PostgreSQL: {e}", file=sys.stderr)
        sys.exit(1)


def apply_schema(conn) -> None:
    schema_sql = SCHEMA_PATH.read_text()
    with conn.cursor() as cur:
        cur.execute(schema_sql)
    conn.commit()


def clear_gaa(conn, fiscal_year: int) -> None:
    """Clear existing GAA data for a fiscal year before reload."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM gaa_breakdowns WHERE fiscal_year = %s", (fiscal_year,))
        cur.execute("DELETE FROM gaa_scope_aggregates WHERE fiscal_year = %s", (fiscal_year,))
        cur.execute("DELETE FROM gaa_reconciliation WHERE fiscal_year = %s", (fiscal_year,))
    conn.commit()


def load_scope_aggregates(conn, artifact: dict, fiscal_year: int) -> int:
    """Load scope-level aggregates (national, batac, region1, ilocos_norte)."""
    prov = artifact.get("provenance", {})
    source_url = prov.get("source_url", "")
    source_sha256 = prov.get("file_sha256", "")
    generator = prov.get("generator", "")
    units = prov.get("units", "")
    count = 0
    with conn.cursor() as cur:
        for scope in ("national", "batac", "region1", "ilocos_norte"):
            scope_data = artifact.get(scope)
            if not scope_data:
                continue
            cur.execute(
                """
                INSERT INTO gaa_scope_aggregates
                    (fiscal_year, scope, total_php, detail_rows, mention_rows,
                     rows_with_amounts, source_url, source_sha256, generator, units)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (fiscal_year, scope) DO UPDATE SET
                    total_php = EXCLUDED.total_php,
                    detail_rows = EXCLUDED.detail_rows,
                    mention_rows = EXCLUDED.mention_rows,
                    rows_with_amounts = EXCLUDED.rows_with_amounts,
                    source_url = EXCLUDED.source_url,
                    source_sha256 = EXCLUDED.source_sha256,
                    generator = EXCLUDED.generator,
                    units = EXCLUDED.units
                """,
                (
                    fiscal_year,
                    scope,
                    to_numeric(scope_data.get("total_php")),
                    scope_data.get("detail_rows"),
                    scope_data.get("mention_rows") or scope_data.get("mention_rows_total"),
                    scope_data.get("rows_with_amounts"),
                    source_url,
                    source_sha256,
                    generator,
                    units,
                ),
            )
            count += 1
    conn.commit()
    return count


def load_breakdowns(conn, artifact: dict, fiscal_year: int) -> int:
    """Load department and operating-unit breakdowns within each scope."""
    count = 0
    with conn.cursor() as cur:
        for scope in ("national", "batac", "region1", "ilocos_norte"):
            scope_data = artifact.get(scope)
            if not scope_data:
                continue
            # by_department
            for i, dept in enumerate(scope_data.get("by_department", [])):
                cur.execute(
                    """
                    INSERT INTO gaa_breakdowns
                        (fiscal_year, scope, breakdown_type, name, amount_php, sort_order)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (fiscal_year, scope, breakdown_type, name, department) DO NOTHING
                    """,
                    (
                        fiscal_year,
                        scope,
                        "by_department",
                        dept.get("name", ""),
                        to_numeric(dept.get("amount_php")),
                        i,
                    ),
                )
                count += 1
            # operating_units (batac scope)
            for i, ou in enumerate(scope_data.get("operating_units", [])):
                cur.execute(
                    """
                    INSERT INTO gaa_breakdowns
                        (fiscal_year, scope, breakdown_type, name, amount_php, department, sort_order)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (fiscal_year, scope, breakdown_type, name, department) DO NOTHING
                    """,
                    (
                        fiscal_year,
                        scope,
                        "operating_units",
                        ou.get("operating_unit", ""),
                        to_numeric(ou.get("amount_php")),
                        ou.get("department"),
                        i,
                    ),
                )
                count += 1
            # top_operating_units (region1 scope)
            for i, ou in enumerate(scope_data.get("top_operating_units", [])):
                cur.execute(
                    """
                    INSERT INTO gaa_breakdowns
                        (fiscal_year, scope, breakdown_type, name, amount_php, sort_order)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (fiscal_year, scope, breakdown_type, name, department) DO NOTHING
                    """,
                    (
                        fiscal_year,
                        scope,
                        "top_operating_units",
                        ou.get("name", ""),
                        to_numeric(ou.get("amount_php")),
                        i,
                    ),
                )
                count += 1
    conn.commit()
    return count


def load_reconciliation(conn, artifact: dict, fiscal_year: int) -> int:
    """Load reconciliation against official totals."""
    prov = artifact.get("provenance", {})
    recon = prov.get("reconciliation", {})
    if not recon:
        return 0
    # Determine status from official_diff
    diff = recon.get("official_diff_thousand")
    tolerance = recon.get("tolerance_thousand", 0)
    if diff is not None and tolerance is not None:
        status = "pass" if abs(float(diff)) <= float(tolerance) else "fail"
    else:
        status = "not_verifiable"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO gaa_reconciliation
                (fiscal_year, detail_sum_thousand, grand_total_row_thousand,
                 expected_official_thousand, tolerance_thousand, official_diff_thousand,
                 official_reference, status, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (fiscal_year) DO UPDATE SET
                detail_sum_thousand = EXCLUDED.detail_sum_thousand,
                grand_total_row_thousand = EXCLUDED.grand_total_row_thousand,
                expected_official_thousand = EXCLUDED.expected_official_thousand,
                tolerance_thousand = EXCLUDED.tolerance_thousand,
                official_diff_thousand = EXCLUDED.official_diff_thousand,
                official_reference = EXCLUDED.official_reference,
                status = EXCLUDED.status,
                detail = EXCLUDED.detail
            """,
            (
                fiscal_year,
                to_numeric(recon.get("detail_sum_thousand")),
                to_numeric(recon.get("grand_total_row_thousand")),
                to_numeric(recon.get("expected_official_thousand")),
                to_numeric(recon.get("tolerance_thousand")),
                to_numeric(recon.get("official_diff_thousand")),
                recon.get("official_reference", "")[:500],
                status,
                json.dumps(recon)[:500],
            ),
        )
    conn.commit()
    return 1


def record_load_run(conn, artifact_path: Path, fiscal_year: int, rows_loaded: int, status: str, detail: str) -> None:
    artifact_sha = sha256_file(artifact_path)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO load_runs (domain, artifact_path, artifact_sha256, loader_version, rows_loaded, status, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (f"{DOMAIN}-fy{fiscal_year}", str(artifact_path), artifact_sha, LOADER_VERSION, rows_loaded, status, detail),
        )
    conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--dbname", default="rise_proto")
    args = ap.parse_args()

    artifact_path = Path(args.artifact)
    if not artifact_path.exists():
        print(f"FATAL: artifact not found: {artifact_path}", file=sys.stderr)
        return 1

    artifact = json.loads(artifact_path.read_text())
    fiscal_year = artifact.get("provenance", {}).get("fiscal_year")
    if not fiscal_year:
        print("FATAL: no fiscal_year in artifact provenance", file=sys.stderr)
        return 1

    conn = connect_db(args)
    try:
        print("Applying schema...", file=sys.stderr)
        apply_schema(conn)

        print(f"Clearing existing GAA FY{fiscal_year} data...", file=sys.stderr)
        clear_gaa(conn, fiscal_year)

        print("Loading scope aggregates...", file=sys.stderr)
        n_scope = load_scope_aggregates(conn, artifact, fiscal_year)
        print(f"  {n_scope} scope aggregates", file=sys.stderr)

        print("Loading breakdowns...", file=sys.stderr)
        n_break = load_breakdowns(conn, artifact, fiscal_year)
        print(f"  {n_break} breakdowns", file=sys.stderr)

        print("Loading reconciliation...", file=sys.stderr)
        n_recon = load_reconciliation(conn, artifact, fiscal_year)
        print(f"  {n_recon} reconciliation", file=sys.stderr)

        total_rows = n_scope + n_break + n_recon
        record_load_run(conn, artifact_path, fiscal_year, total_rows, "PASS",
                        f"FY{fiscal_year}: {n_scope} scopes, {n_break} breakdowns, {n_recon} reconciliation")

        print(f"OK: loaded {total_rows} rows for FY{fiscal_year} into database '{args.dbname}'", file=sys.stderr)
        return 0
    except Exception as e:
        conn.rollback()
        try:
            record_load_run(conn, artifact_path, fiscal_year, 0, "FAIL", str(e))
        except Exception:
            pass
        print(f"FATAL: load failed: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
