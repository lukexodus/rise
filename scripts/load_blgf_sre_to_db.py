#!/usr/bin/env python3
"""scripts/load_blgf_sre_to_db.py v0.1.0 — load BLGF SRE artifact JSON into PostgreSQL (D52, ADR 0003).

Loads the BLGF SRE artifact (LGU-level financial data grain) into the
multi-grain canonical model. Proves that domain-specific observation tables
coexist with shared provenance tables.

Usage:
  python3 scripts/load_blgf_sre_to_db.py \
    --artifact rise-frontend/public/data/blgf-sre-batac.json \
    --manifest scripts/blgf-sre-source-manifest.json \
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

LOADER_VERSION = "load_blgf_sre_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DOMAIN = "blgf-sre"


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
        sys.exit(1)


def apply_schema(conn) -> None:
    schema_sql = SCHEMA_PATH.read_text()
    with conn.cursor() as cur:
        cur.execute(schema_sql)
    conn.commit()


def clear_domain(conn, domain: str) -> None:
    """Clear existing data for a domain before reload."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM blgf_sre_region_sums WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM blgf_sre_lgu_observations WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM blgf_sre_scope_fields WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM cross_document_checks WHERE domain = %s", (domain,))
        cur.execute("DELETE FROM identity_checks WHERE document_id IN (SELECT id FROM source_documents WHERE domain = %s)", (domain,))
        cur.execute("DELETE FROM source_documents WHERE domain = %s", (domain,))
        cur.execute("DELETE FROM artifact_metadata WHERE domain = %s", (domain,))
        cur.execute("""
            DELETE FROM source_files WHERE id NOT IN (
                SELECT DISTINCT source_file_id FROM source_documents
            )
        """)
    conn.commit()


def load_source_files(conn, manifest: dict) -> dict[str, int]:
    file_id_map = {}
    with conn.cursor() as cur:
        for doc in manifest["documents"]:
            url = doc.get("url", doc.get("pdf_url", ""))
            sha256 = doc["sha256"]
            file_name = doc["file"]
            cur.execute(
                "SELECT id FROM source_files WHERE url = %s AND sha256 = %s",
                (url, sha256),
            )
            row = cur.fetchone()
            if row:
                file_id_map[file_name] = row[0]
                continue
            cur.execute(
                """
                INSERT INTO source_files (url, sha256, bytes, publisher, retrieved_utc, file_name, license_terms)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    url,
                    sha256,
                    doc.get("bytes", 0),
                    "BLGF (Bureau of Local Government Finance)",
                    datetime.now(timezone.utc),
                    file_name,
                    "Public official data — Philippines",
                ),
            )
            file_id_map[file_name] = cur.fetchone()[0]
    conn.commit()
    return file_id_map


def load_documents(conn, artifact: dict, manifest: dict, file_id_map: dict[str, int]) -> dict[str, int]:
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
            # Domain-specific metadata as JSONB
            doc_metadata = {
                "report_status": art_doc.get("report_status"),
                "unit_label_observed": art_doc.get("unit_label_observed"),
                "title_rows_observed": art_doc.get("title_rows_observed"),
                "lgu_row_count": art_doc.get("lgu_row_count"),
                "excluded_row_count": art_doc.get("excluded_row_count"),
            }
            cur.execute(
                """
                INSERT INTO source_documents
                    (source_file_id, doc_key, domain, fiscal_year,
                     producer_version, status, extracted_utc, withheld_cell_count,
                     artifact_generator, document_metadata)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    file_id,
                    doc_key,
                    DOMAIN,
                    art_doc.get("fiscal_year"),
                    artifact["generator"],
                    art_doc.get("status", "REVIEW"),
                    datetime.now(timezone.utc),
                    art_doc.get("all_row_identity_scan", {}).get("withheld_cell_count", 0),
                    artifact["generator"],
                    json.dumps(doc_metadata),
                ),
            )
            doc_id_map[doc_key] = cur.fetchone()[0]
    conn.commit()
    return doc_id_map


def load_scope_fields(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load BLGF SRE scope fields (Batac City's own financial line items)."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            scope_fields = art_doc.get("scope_fields", {})
            for field_key, field_data in scope_fields.items():
                value = to_numeric(field_data.get("value"))
                codes = field_data.get("codes", [])
                withheld = value is None
                cur.execute(
                    """
                    INSERT INTO blgf_sre_scope_fields
                        (document_id, field_key, column_letter, header_path,
                         raw_value, value_numeric, codes, withheld)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, field_key) DO NOTHING
                    """,
                    (
                        doc_id,
                        field_key,
                        field_data.get("column"),
                        field_data.get("header_path", ""),
                        field_data.get("raw"),
                        value,
                        codes,
                        withheld,
                    ),
                )
                count += 1
    conn.commit()
    return count


def load_lgu_observations(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load BLGF SRE LGU-level observations (withheld cells from identity scan)."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            scan = art_doc.get("all_row_identity_scan", {})
            for w in scan.get("withheld_cells", []):
                cur.execute(
                    """
                    INSERT INTO blgf_sre_lgu_observations
                        (document_id, lgu_name, lgu_type, column_name, column_letter,
                         row_number, raw_value, value_numeric, codes, withheld)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, lgu_name, column_name) DO NOTHING
                    """,
                    (
                        doc_id,
                        w.get("lgu_name", ""),
                        w.get("lgu_type", ""),
                        w.get("column", ""),
                        w.get("column_letter"),
                        w.get("row"),
                        w.get("raw"),
                        None,  # withheld cells have no resolved value
                        w.get("codes", []),
                        True,
                    ),
                )
                count += 1
    conn.commit()
    return count


def load_region_sums(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load BLGF SRE region-level sums by LGU type."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            region_sums = art_doc.get("region1_nta_sums", {})
            for lgu_type, data in region_sums.items():
                cur.execute(
                    """
                    INSERT INTO blgf_sre_region_sums
                        (document_id, region_name, lgu_type, sum_numeric, lgu_count, withheld_cells)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (document_id, region_name, lgu_type) DO NOTHING
                    """,
                    (
                        doc_id,
                        "Region I",
                        lgu_type,
                        to_numeric(data.get("sum")),
                        data.get("lgu_count", 0),
                        data.get("withheld_cells", 0),
                    ),
                )
                count += 1
    conn.commit()
    return count


def load_identity_checks(conn, artifact: dict, doc_id_map: dict[str, int]) -> int:
    """Load identity check results."""
    count = 0
    with conn.cursor() as cur:
        for doc_key, art_doc in artifact["documents"].items():
            doc_id = doc_id_map[doc_key]
            for check_type, identity in art_doc.get("identities", {}).items():
                if not isinstance(identity, dict):
                    continue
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
                        to_numeric(identity.get("diff")) if identity.get("diff") is not None else None,
                    ),
                )
                count += 1
    conn.commit()
    return count


def load_cross_document_checks(conn, artifact: dict) -> int:
    """Load cross-document checks (fund balance continuity, cross-provider NTA)."""
    count = 0
    cross = artifact.get("cross_document", {})
    with conn.cursor() as cur:
        # Fund balance continuity
        for key, entry in cross.get("fund_balance_continuity", {}).items():
            if isinstance(entry, dict):
                cur.execute(
                    """
                    INSERT INTO cross_document_checks
                        (domain, check_type, fiscal_year_from, fiscal_year_to,
                         computed_diff, status, detail)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        DOMAIN,
                        "fund_balance_continuity",
                        entry.get("from_fy"),
                        entry.get("to_fy"),
                        to_numeric(entry.get("diff")),
                        entry.get("status", "observation"),
                        entry.get("detail", json.dumps(entry)[:200]),
                    ),
                )
                count += 1
        # Cross-provider NTA checks
        for fy_key, entry in cross.get("cross_provider_nta", {}).items():
            if isinstance(entry, dict):
                for grain, check in entry.get("checks", {}).items():
                    if isinstance(check, dict):
                        cur.execute(
                            """
                            INSERT INTO cross_document_checks
                                (domain, check_type, fiscal_year_from, fiscal_year_to,
                                 computed_diff, status, detail)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            """,
                            (
                                DOMAIN,
                                f"cross_provider_nta_{grain}",
                                entry.get("fiscal_year"),
                                entry.get("fiscal_year"),
                                to_numeric(check.get("diff")),
                                check.get("status", "observation"),
                                f"BLGF actuals vs DBM shares at {grain} grain",
                            ),
                        )
                        count += 1
    conn.commit()
    return count


def load_artifact_metadata(conn, artifact: dict, manifest: dict) -> None:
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
                DOMAIN,
                "blgf-sre-batac",
                artifact["generator"],
                artifact["status"],
                artifact.get("scope_note", ""),
                datetime.now(timezone.utc),
                manifest.get("manifest_version"),
            ),
        )
    conn.commit()


def record_load_run(conn, artifact_path: Path, rows_loaded: int, status: str, detail: str) -> None:
    artifact_sha = sha256_file(artifact_path)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO load_runs (domain, artifact_path, artifact_sha256, loader_version, rows_loaded, status, detail)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (DOMAIN, str(artifact_path), artifact_sha, LOADER_VERSION, rows_loaded, status, detail),
        )
    conn.commit()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--dbname", default="rise_proto")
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

        print(f"Clearing existing {DOMAIN} data...", file=sys.stderr)
        clear_domain(conn, DOMAIN)

        print("Loading source files...", file=sys.stderr)
        file_id_map = load_source_files(conn, manifest)
        print(f"  {len(file_id_map)} source files", file=sys.stderr)

        print("Loading source documents...", file=sys.stderr)
        doc_id_map = load_documents(conn, artifact, manifest, file_id_map)
        print(f"  {len(doc_id_map)} documents", file=sys.stderr)

        print("Loading scope fields...", file=sys.stderr)
        n_scope = load_scope_fields(conn, artifact, doc_id_map)
        print(f"  {n_scope} scope fields", file=sys.stderr)

        print("Loading LGU observations...", file=sys.stderr)
        n_lgu = load_lgu_observations(conn, artifact, doc_id_map)
        print(f"  {n_lgu} LGU observations", file=sys.stderr)

        print("Loading region sums...", file=sys.stderr)
        n_sums = load_region_sums(conn, artifact, doc_id_map)
        print(f"  {n_sums} region sums", file=sys.stderr)

        print("Loading identity checks...", file=sys.stderr)
        n_id = load_identity_checks(conn, artifact, doc_id_map)
        print(f"  {n_id} identity checks", file=sys.stderr)

        print("Loading cross-document checks...", file=sys.stderr)
        n_xdoc = load_cross_document_checks(conn, artifact)
        print(f"  {n_xdoc} cross-document checks", file=sys.stderr)

        print("Loading artifact metadata...", file=sys.stderr)
        load_artifact_metadata(conn, artifact, manifest)

        total_rows = len(file_id_map) + len(doc_id_map) + n_scope + n_lgu + n_sums + n_id + n_xdoc + 1
        record_load_run(conn, artifact_path, total_rows, "PASS",
                        f"Loaded {len(doc_id_map)} docs, {n_scope} scope fields, {n_lgu} LGU obs, {n_sums} region sums")

        print(f"OK: loaded {total_rows} rows into database '{args.dbname}'", file=sys.stderr)
        return 0
    except Exception as e:
        conn.rollback()
        try:
            record_load_run(conn, artifact_path, 0, "FAIL", str(e))
        except Exception:
            pass
        print(f"FATAL: load failed: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
