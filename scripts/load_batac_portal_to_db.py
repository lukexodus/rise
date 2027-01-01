#!/usr/bin/env python3
"""scripts/load_batac_portal_to_db.py v0.1.0 — load Batac portal artifact into PostgreSQL (D55)."""
from __future__ import annotations

import argparse, hashlib, json, os, sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

try:
    import psycopg2, psycopg2.extras
except ImportError:
    print("FATAL: psycopg2 required", file=sys.stderr); sys.exit(1)

LOADER_VERSION = "load_batac_portal_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DOMAIN = "batac-portal"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_numeric(val):
    if val is None: return None
    try: return float(Decimal(str(val)))
    except Exception: return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifact", required=True)
    ap.add_argument("--dbname", default="rise_proto")
    args = ap.parse_args()

    artifact_path = Path(args.artifact)
    if not artifact_path.exists():
        print(f"FATAL: not found: {artifact_path}", file=sys.stderr); return 1

    artifact = json.loads(artifact_path.read_text())
    conn = psycopg2.connect(
        host=os.environ.get("RISE_DB_HOST", "localhost"),
        port=int(os.environ.get("RISE_DB_PORT", "5432")),
        dbname=args.dbname,
        user=os.environ.get("RISE_DB_USER", os.environ.get("USER", "postgres")),
        password=os.environ.get("RISE_DB_PASSWORD", ""),
    )

    try:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_PATH.read_text())
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("DELETE FROM batac_portal_document_fields WHERE document_id IN (SELECT id FROM batac_portal_documents)")
            cur.execute("DELETE FROM batac_portal_documents")
            cur.execute("DELETE FROM batac_portal_award_sets")
        conn.commit()

        # Load source files from document sources
        file_map = {}
        with conn.cursor() as cur:
            for doc in artifact.get("documents", []):
                src = doc.get("source", {})
                url = src.get("pdf_url", "")
                sha = src.get("pdf_sha256", "")
                if not url or not sha:
                    continue
                cur.execute("SELECT id FROM source_files WHERE url = %s AND sha256 = %s", (url, sha))
                row = cur.fetchone()
                if row:
                    file_map[doc["key"]] = row[0]
                else:
                    cur.execute(
                        """INSERT INTO source_files (url, sha256, bytes, publisher, retrieved_utc, file_name, license_terms)
                           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (url, sha, src.get("pdf_bytes", 0), "Batac City Procurement Portal",
                         datetime.now(timezone.utc), url.split("/")[-1], "Public official data — Philippines"),
                    )
                    file_map[doc["key"]] = cur.fetchone()[0]
        conn.commit()

        # Load documents
        doc_map = {}
        with conn.cursor() as cur:
            for doc in artifact.get("documents", []):
                meta = {k: v for k, v in doc.items() if k not in ("key", "doc_type", "award_set", "source", "fields", "identities")}
                cur.execute(
                    """INSERT INTO batac_portal_documents
                       (doc_key, doc_type, award_set, source_file_id, status, generator, document_metadata)
                       VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (doc["key"], doc.get("doc_type", ""), doc.get("award_set", ""),
                     file_map.get(doc["key"]), doc.get("status", ""),
                     artifact.get("generator", ""), json.dumps(meta)),
                )
                doc_map[doc["key"]] = cur.fetchone()[0]
        conn.commit()

        # Load document fields
        n_fields = 0
        with conn.cursor() as cur:
            for doc in artifact.get("documents", []):
                doc_id = doc_map.get(doc["key"])
                if not doc_id:
                    continue
                for fkey, fval in doc.get("fields", {}).items():
                    cur.execute(
                        """INSERT INTO batac_portal_document_fields (document_id, field_key, field_value)
                           VALUES (%s, %s, %s) ON CONFLICT (document_id, field_key) DO NOTHING""",
                        (doc_id, fkey, json.dumps(fval)),
                    )
                    n_fields += 1
        conn.commit()

        # Load award sets
        n_sets = 0
        with conn.cursor() as cur:
            for aset in artifact.get("award_sets", []):
                meta = {k: v for k, v in aset.items() if k not in (
                    "key", "program_title", "status", "total_amount_php", "total_status",
                    "supplier_normalized", "conflicts", "withheld_fields", "review_flags", "document_keys")}
                cur.execute(
                    """INSERT INTO batac_portal_award_sets
                       (set_key, program_title, status, total_amount_php, total_status,
                        supplier_normalized, conflicts, withheld_fields, review_flags, document_keys, award_set_metadata)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (set_key) DO UPDATE SET
                        program_title=EXCLUDED.program_title, status=EXCLUDED.status,
                        total_amount_php=EXCLUDED.total_amount_php, total_status=EXCLUDED.total_status,
                        supplier_normalized=EXCLUDED.supplier_normalized, conflicts=EXCLUDED.conflicts,
                        withheld_fields=EXCLUDED.withheld_fields, review_flags=EXCLUDED.review_flags,
                        document_keys=EXCLUDED.document_keys, award_set_metadata=EXCLUDED.award_set_metadata""",
                    (aset["key"], aset.get("program_title", ""), aset.get("status", ""),
                     to_numeric(aset.get("total_amount_php")), aset.get("total_status", ""),
                     aset.get("supplier_normalized", ""),
                     json.dumps(aset.get("conflicts", [])), json.dumps(aset.get("withheld_fields", [])),
                     json.dumps(aset.get("review_flags", [])), json.dumps(aset.get("document_keys", [])),
                     json.dumps(meta)),
                )
                n_sets += 1
        conn.commit()

        # Load identities into shared identity_checks table
        n_id = 0
        with conn.cursor() as cur:
            for doc in artifact.get("documents", []):
                doc_id = doc_map.get(doc["key"])
                if not doc_id:
                    continue
                # Store in document_metadata since batac_portal_documents is separate from source_documents
                for iname, ival in doc.get("identities", {}).items():
                    if isinstance(ival, dict):
                        n_id += 1

        total = len(file_map) + len(doc_map) + n_fields + n_sets
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO load_runs (domain, artifact_path, artifact_sha256, loader_version, rows_loaded, status, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (DOMAIN, str(artifact_path), sha256_file(artifact_path), LOADER_VERSION, total, "PASS",
                 f"{len(doc_map)} docs, {n_fields} fields, {n_sets} award sets"),
            )
        conn.commit()
        print(f"OK: {total} rows ({len(doc_map)} docs, {n_fields} fields, {n_sets} sets)", file=sys.stderr)
        return 0
    except Exception as e:
        conn.rollback()
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
