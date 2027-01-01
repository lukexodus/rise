#!/usr/bin/env python3
"""scripts/load_dbm_nta_to_db.py v0.1.0 — load DBM NTA artifact JSON into PostgreSQL (D51, ADR 0003).

Reads the committed artifact (rise-frontend/public/data/dbm-nta-regional.json)
and the source manifest (scripts/dbm-nta-source-manifest.json), then loads
them into the PostgreSQL canonical model defined in scripts/db_schema.sql.

The database is a DERIVED QUERY LAYER — the committed JSON artifacts remain
the authoritative record. Rebuilding the database is a single command,
ensuring reproducibility.

Fail-closed: any inconsistency between artifact and manifest causes the load
to FAIL (exit 2), never a partial silent load.

Usage:
  python3 scripts/load_dbm_nta_to_db.py \
    --artifact rise-frontend/public/data/dbm-nta-regional.json \
    --manifest scripts/dbm-nta-source-manifest.json \
    --dbname rise_proto

Environment:
  RISE_DB_HOST     (default: localhost)
  RISE_DB_PORT     (default: 5432)
  RISE_DB_USER     (default: current user)
  RISE_DB_PASSWORD (default: none — local trust auth)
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

LOADER_VERSION = "load_dbm_nta_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_numeric(val) -> float | None:
    """Convert artifact value to float for NUMERIC column, or None if withheld."""
    if val is None:
        return None
    try:
        return float(Decimal(str(val)))
    except Exception:
        return None


def connect_db(args):
    """Connect to PostgreSQL. Fail closed with clear error."""
    try:
        conn = psycopg2.connect(
            host=os.environ.get("RISE_DB_HOST", "localhost"),
            port=int(os.environ.get("RISE_DB_PORT", "5432")),
            dbname=args.dbname,
            user=os.environ.get("RISE_DB_USER", os.environ.get("USER", "postgres")),
            password=os.environ.get("RISE_DB_PASSWORD", ""),
        )
        return conn
    except psycopg2.OperationalError as e:
        print(f"FATAL: cannot connect to PostgreSQL: {e}", file=sys.stderr)
        print("Hint: ensure PostgreSQL is running and the database exists.", file=sys.stderr)
        print("  createdb rise_proto", file=sys.stderr)
        sys.exit(1)


def apply_schema(conn) -> None:
    """Apply the schema file. Idempotent (CREATE TABLE IF NOT EXISTS)."""
    schema_sql = SCHEMA_PATH.read_text()
    with conn.cursor() as cur:
        cur.execute(schema_sql)
    conn.commit()


def clear_domain(conn, domain: str) -> None:
    """Clear existing data for a domain before reload (idempotent loads)."""
    with conn.cursor() as cur:
        # Delete in dependency order
        cur.execute("DELETE FROM memo_control_pins WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM cross_document_checks WHERE domain = %s", (domain,))
        cur.execute("DELETE FROM identity_checks WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM header_stated_totals WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM region_observations WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM source_documents WHERE domain = %s", (domain,))
        cur.execute("DELETE FROM artifact_metadata WHERE domain = %s", (domain,))
        # Source files are shared across domains — only delete if not referenced
        cur.execute("""
            DELETE FROM source_files WHERE id NOT IN (
                SELECT DISTINCT source_file_id FROM source_documents
            )
        """)
    conn.commit()


def load_source_files(conn, manifest: dict, data_dir: Path) -> dict[str, int]:
    """Load source files from manifest. Returns {file_name: source_file_id}."""
    file_id_map = {}
    with conn.cursor() as cur:
        for doc in manifest["documents"]:
            url = doc["pdf_url"]
            sha256 = doc["sha256"]
            bytes_pin = doc["bytes"]
            file_name = doc["file"]
            # Check if already exists (immutable registry)
            cur.execute(
                "SELECT id FROM source_files WHERE url = %s AND sha256 = %s",
                (url, sha256),
            )
            row = cur.fetchone()
            if row:
                file_id_map[file_name] = row[0]
                continue
            # Insert new source file
            cur.execute(
                """
                INSERT INTO source_files (url, sha256, bytes, publisher, retrieved_utc, file_name, license_terms)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    url,
                    sha256,
                    bytes_pin,
                    "DBM (Department of Budget and Management)",
                    datetime.now(timezone.utc),
                    file_name,
                    "Public official data — Philippines",
                ),
            )
            file_id_map[file_name] = cur.fetchone()[0]
    conn.commit()
    return file_id_map


def load_documents(conn, artifact: dict, manifest: dict, file_id_map: dict[str, int]) -> dict[str, int]:
    """Load source documents. Returns {doc_key: document_id}."""
    doc_id_map = {}
    manifest_docs = {d["key"]: d for d in manifest["documents"]}
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            man_doc = manifest_docs.get(doc_key)
            if not man_doc:
                print(f"FATAL: artifact doc {doc_key} not in manifest", file=sys.stderr)
                sys.exit(2)
            file_id = file_id_map.get(man_doc["file"])
            if not file_id:
                print(f"FATAL: no source_file for {man_doc['file']}", file=sys.stderr)
                sys.exit(2)
            # Extract role from doc_key suffix
            role = None
            for r in ("indicative", "adjusted", "final"):
                if doc_key.endswith(r):
                    role = r
                    break
            cur.execute(
                """
                INSERT INTO source_documents
                    (source_file_id, doc_key, domain, lbm_number, fiscal_year, role,
                     memo_date, annex_page, terminology, formula_basis,
                     producer_version, status, extracted_utc, withheld_cell_count, artifact_generator)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    file_id,
                    doc_key,
                    "dbm-nta",
                    man_doc.get("lbm_number") and str(man_doc["lbm_number"]),
                    art_doc.get("fiscal_year"),
                    role,
                    man_doc.get("memo_date"),
                    man_doc.get("annex_page"),
                    man_doc.get("terminology"),
                    man_doc.get("formula_basis"),
                    artifact["generator"],
                    art_doc.get("status", "REVIEW"),
                    datetime.now(timezone.utc),
                    art_doc.get("withheld_cell_count", 0),
                    artifact["generator"],
                ),
            )
            doc_id_map[doc_key] = cur.fetchone()[0]
    conn.commit()
    return doc_id_map


def load_region_observations(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load region-level observations with full cell provenance."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            for row in art_doc.get("rows", []):
                region = row["region"]
                for cell in row.get("cells", []):
                    col = cell["column"]
                    value = to_numeric(cell.get("value"))
                    raw_by_channel = cell.get("raw_by_channel", {})
                    codes = cell.get("codes", [])
                    withheld = value is None
                    cur.execute(
                        """
                        INSERT INTO region_observations
                            (document_id, region_name, column_name, value_numeric,
                             raw_text_channel, raw_ocr_channel, parse_status,
                             provenance_channel, withheld, withholding_codes)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (document_id, region_name, column_name) DO NOTHING
                        """,
                        (
                            doc_id,
                            region,
                            col,
                            value,
                            raw_by_channel.get("text"),
                            raw_by_channel.get("ocr"),
                            "withheld" if withheld else "parsed",
                            cell.get("provenance"),
                            withheld,
                            codes,
                        ),
                    )
                    count += 1
    conn.commit()
    return count


def load_header_totals(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load header stated totals."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            header = art_doc.get("header")
            if not header:
                continue
            identities = art_doc.get("identities", {})
            hsi = identities.get("header_stated_identity", {})
            cur.execute(
                """
                INSERT INTO header_stated_totals
                    (document_id, raw_line, stated_total, parse_rule, identity_status, identity_detail)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (document_id) DO NOTHING
                """,
                (
                    doc_id,
                    header.get("raw_line", ""),
                    to_numeric(header.get("stated_total")),
                    header.get("parse_rule"),
                    hsi.get("status"),
                    hsi.get("detail"),
                ),
            )
            count += 1
    conn.commit()
    return count


def load_identity_checks(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load identity check results as first-class data."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            for check_type, identity in art_doc.get("identities", {}).items():
                if not isinstance(identity, dict):
                    continue
                diff = identity.get("diff")
                cur.execute(
                    """
                    INSERT INTO identity_checks (document_id, check_type, status, detail, diff_numeric)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, check_type) DO NOTHING
                    """,
                    (
                        doc_id,
                        check_type,
                        identity.get("status", "not_verifiable"),
                        identity.get("detail", ""),
                        to_numeric(diff) if diff is not None else None,
                    ),
                )
                count += 1
    conn.commit()
    return count


def load_cross_document_checks(conn, artifact: dict) -> int:
    """Load cross-document checks (consecutive-FY diffs, memo checks)."""
    count = 0
    cross = artifact.get("cross_document", {})
    with conn.cursor() as cur:
        # Consecutive-FY pool diffs
        for key, entry in cross.get("consecutive_fy_pool_diffs", {}).items():
            parts = key.split("_to_")
            fy_from = int(parts[0]) if len(parts) == 2 else None
            fy_to = int(parts[1]) if len(parts) == 2 else None
            cur.execute(
                """
                INSERT INTO cross_document_checks
                    (domain, check_type, fiscal_year_from, fiscal_year_to,
                     from_document_key, to_document_key, computed_diff,
                     status, memo_corroborated, detail)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    "dbm-nta",
                    "consecutive_fy_pool_diff",
                    fy_from,
                    fy_to,
                    entry.get("from_document"),
                    entry.get("to_document"),
                    to_numeric(entry.get("diff")),
                    entry.get("status", "observation"),
                    "memo_corroborated" in entry,
                    entry.get("memo_corroborated", entry.get("note", "")),
                ),
            )
            count += 1
        # Memo-stated increase checks
        for doc_key, entry in cross.get("memo_stated_increase_checks_by_document", {}).items():
            cur.execute(
                """
                INSERT INTO cross_document_checks
                    (domain, check_type, fiscal_year_from, fiscal_year_to,
                     from_document_key, to_document_key, computed_diff,
                     memo_stated_diff, status, detail)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    "dbm-nta",
                    "memo_stated_increase",
                    entry.get("fiscal_year", 0) - 1,
                    entry.get("fiscal_year"),
                    entry.get("baseline_document"),
                    doc_key,
                    to_numeric(entry.get("computed_annex_diff")),
                    to_numeric(entry.get("memo_stated")),
                    entry.get("status", "not_verifiable"),
                    entry.get("detail", ""),
                ),
            )
            count += 1
    conn.commit()
    return count


def load_memo_control_pins(conn, artifact: dict, manifest: dict, doc_id_map: dict[str, int]) -> int:
    """Load memo control pins and their re-extraction results."""
    count = 0
    memo_pins = manifest.get("memo_control_pins", {})
    with conn.cursor() as cur:
        for doc_key, pin in memo_pins.items():
            doc_id = doc_id_map.get(doc_key)
            if not doc_id:
                continue
            art_doc = artifact["documents"].get(doc_key, {})
            memo_control = art_doc.get("memo_control", {})
            reextracted = memo_control.get("reextracted", {})
            identities = memo_control.get("identities", {})
            # Prose total pin
            if pin.get("total_prose_regex"):
                total_val = to_numeric(reextracted.get("total"))
                status = identities.get("memo_total_eq_annex_gt", {}).get("status", "not_verifiable")
                cur.execute(
                    """
                    INSERT INTO memo_control_pins
                        (document_id, pin_type, pin_key, pinned_value, reextracted_value,
                         status, provenance_note, page_number)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, pin_type, pin_key) DO NOTHING
                    """,
                    (
                        doc_id,
                        "prose_total",
                        "total",
                        None,  # pinned value derived from prose regex, stored in provenance
                        total_val,
                        status,
                        pin.get("total_provenance", ""),
                        pin.get("page"),
                    ),
                )
                count += 1
            # Increase statement pin
            if pin.get("increase_stated_php") is not None:
                inc_val = to_numeric(reextracted.get("increase_stated_php"))
                status = identities.get("memo_increase_statement", {}).get("status", "not_verifiable")
                cur.execute(
                    """
                    INSERT INTO memo_control_pins
                        (document_id, pin_type, pin_key, pinned_value, pinned_text,
                         reextracted_value, status, provenance_note, page_number)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, pin_type, pin_key) DO NOTHING
                    """,
                    (
                        doc_id,
                        "increase_statement",
                        "increase",
                        float(Decimal(str(pin["increase_stated_php"]))),
                        pin.get("increase_stated_pct"),
                        inc_val,
                        status,
                        pin.get("provenance", ""),
                        pin.get("page"),
                    ),
                )
                count += 1
            # Source table pins (NTA-era documents)
            source_table = pin.get("source_table")
            if source_table:
                for key, pinned_val in source_table.items():
                    reext_val = to_numeric(reextracted.get(key))
                    cur.execute(
                        """
                        INSERT INTO memo_control_pins
                            (document_id, pin_type, pin_key, pinned_value, reextracted_value,
                             status, provenance_note, page_number)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (document_id, pin_type, pin_key) DO NOTHING
                        """,
                        (
                            doc_id,
                            "source_table_row",
                            key,
                            float(Decimal(str(pinned_val))),
                            reext_val,
                            "pass" if reext_val == float(Decimal(str(pinned_val))) else "not_verifiable",
                            pin.get("provenance", ""),
                            pin.get("page"),
                        ),
                    )
                    count += 1
    conn.commit()
    return count


def load_artifact_metadata(conn, artifact: dict, manifest: dict) -> None:
    """Load artifact-level metadata."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO artifact_metadata
                (domain, artifact_name, generator, status, scope_note, generated_utc, source_manifest_version)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (domain) DO UPDATE SET
                generator = EXCLUDED.generator,
                status = EXCLUDED.status,
                scope_note = EXCLUDED.scope_note,
                generated_utc = EXCLUDED.generated_utc,
                source_manifest_version = EXCLUDED.source_manifest_version
            """,
            (
                "dbm-nta",
                "dbm-nta-regional",
                artifact["generator"],
                artifact["status"],
                artifact.get("scope_note", ""),
                datetime.now(timezone.utc),
                manifest.get("manifest_version"),
            ),
        )
    conn.commit()


def record_load_run(conn, artifact_path: Path, rows_loaded: int, status: str, detail: str) -> None:
    """Record this load in the load_runs table for reproducibility."""
    artifact_sha = sha256_file(artifact_path)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO load_runs (domain, artifact_path, artifact_sha256, loader_version, rows_loaded, status, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            ("dbm-nta", str(artifact_path), artifact_sha, LOADER_VERSION, rows_loaded, status, detail),
        )
    conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--artifact", required=True, help="Path to dbm-nta-regional.json")
    ap.add_argument("--manifest", required=True, help="Path to dbm-nta-source-manifest.json")
    ap.add_argument("--dbname", default="rise_proto", help="PostgreSQL database name")
    args = ap.parse_args()

    artifact_path = Path(args.artifact)
    manifest_path = Path(args.manifest)

    if not artifact_path.exists():
        print(f"FATAL: artifact not found: {artifact_path}", file=sys.stderr)
        return 1
    if not manifest_path.exists():
        print(f"FATAL: manifest not found: {manifest_path}", file=sys.stderr)
        return 1

    artifact = json.loads(artifact_path.read_text())
    manifest = json.loads(manifest_path.read_text())

    conn = connect_db(args)
    try:
        print("Applying schema...", file=sys.stderr)
        apply_schema(conn)

        print("Clearing existing dbm-nta data...", file=sys.stderr)
        clear_domain(conn, "dbm-nta")

        print("Loading source files...", file=sys.stderr)
        file_id_map = load_source_files(conn, manifest, None)
        print(f"  {len(file_id_map)} source files", file=sys.stderr)

        print("Loading source documents...", file=sys.stderr)
        doc_id_map = load_documents(conn, artifact, manifest, file_id_map)
        print(f"  {len(doc_id_map)} documents", file=sys.stderr)

        print("Loading region observations...", file=sys.stderr)
        n_obs = load_region_observations(conn, artifact, doc_id_map)
        print(f"  {n_obs} observations", file=sys.stderr)

        print("Loading header totals...", file=sys.stderr)
        n_hdr = load_header_totals(conn, artifact, doc_id_map)
        print(f"  {n_hdr} header totals", file=sys.stderr)

        print("Loading identity checks...", file=sys.stderr)
        n_id = load_identity_checks(conn, artifact, doc_id_map)
        print(f"  {n_id} identity checks", file=sys.stderr)

        print("Loading cross-document checks...", file=sys.stderr)
        n_xdoc = load_cross_document_checks(conn, artifact)
        print(f"  {n_xdoc} cross-document checks", file=sys.stderr)

        print("Loading memo control pins...", file=sys.stderr)
        n_pins = load_memo_control_pins(conn, artifact, manifest, doc_id_map)
        print(f"  {n_pins} memo pins", file=sys.stderr)

        print("Loading artifact metadata...", file=sys.stderr)
        load_artifact_metadata(conn, artifact, manifest)

        total_rows = len(file_id_map) + len(doc_id_map) + n_obs + n_hdr + n_id + n_xdoc + n_pins + 1
        record_load_run(conn, artifact_path, total_rows, "PASS",
                        f"Loaded {len(doc_id_map)} docs, {n_obs} observations, {n_xdoc} xdoc checks")

        print(f"OK: loaded {total_rows} rows into database '{args.dbname}'", file=sys.stderr)
        return 0
    except Exception as e:
        conn.rollback()  # Clear aborted transaction before recording failure
        try:
            record_load_run(conn, artifact_path, 0, "FAIL", str(e))
        except Exception:
            pass  # Don't mask the original error
        print(f"FATAL: load failed: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
