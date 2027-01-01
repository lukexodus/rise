#!/usr/bin/env python3
"""scripts/load_mphilgeps_to_db.py v0.1.0 — load mPhilGEPS artifact into PostgreSQL (D56)."""
from __future__ import annotations
import argparse, hashlib, json, os, sys
from datetime import datetime, timezone
from pathlib import Path
try:
    import psycopg2, psycopg2.extras
except ImportError:
    print("FATAL: psycopg2 required", file=sys.stderr); sys.exit(1)

LOADER_VERSION = "load_mphilgeps_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DOMAIN = "mphilgeps"

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
    return h.hexdigest()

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
            cur.execute("DELETE FROM mphilgeps_aggregates WHERE document_id IN (SELECT id FROM mphilgeps_documents)")
            cur.execute("DELETE FROM mphilgeps_rows WHERE document_id IN (SELECT id FROM mphilgeps_documents)")
            cur.execute("DELETE FROM mphilgeps_documents")
        conn.commit()
        # Load source files
        file_map = {}
        prov = artifact.get("provenance", {})
        with conn.cursor() as cur:
            for src in prov.get("sources", []):
                url = src.get("url", src.get("download_url", ""))
                sha = src.get("sha256", "")
                if not sha:
                    continue
                cur.execute("SELECT id FROM source_files WHERE sha256 = %s", (sha,))
                row = cur.fetchone()
                if row:
                    file_map[src.get("key", "")] = row[0]
                else:
                    cur.execute(
                        """INSERT INTO source_files (url, sha256, bytes, publisher, retrieved_utc, file_name, license_terms)
                           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                        (url, sha, src.get("bytes", 0), "mPhilGEPS (Modernized PhilGEPS)",
                         datetime.now(timezone.utc), src.get("file", ""), "Public official data — Philippines"),
                    )
                    file_map[src.get("key", "")] = cur.fetchone()[0]
        conn.commit()
        # Load documents
        doc_map = {}
        with conn.cursor() as cur:
            for doc_key, doc in artifact.get("documents", {}).items():
                meta = {k: v for k, v in doc.items() if k not in ("key", "source", "selected_rows", "status_counts", "lot_type_counts", "identities")}
                src_key = doc.get("source", {}).get("key", "") if isinstance(doc.get("source"), dict) else ""
                cur.execute(
                    """INSERT INTO mphilgeps_documents
                       (doc_key, period, system, status, rows_total, source_file_id, generator, document_metadata)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                    (doc_key, doc.get("period", ""), doc.get("system", ""), doc.get("status", ""),
                     doc.get("rows_total"), file_map.get(src_key), artifact.get("generator", ""), json.dumps(meta)),
                )
                doc_map[doc_key] = cur.fetchone()[0]
        conn.commit()
        # Load rows
        n_rows = 0
        with conn.cursor() as cur:
            for doc_key, doc in artifact.get("documents", {}).items():
                doc_id = doc_map.get(doc_key)
                if not doc_id:
                    continue
                for i, row in enumerate(doc.get("selected_rows", [])):
                    cur.execute(
                        """INSERT INTO mphilgeps_rows (document_id, row_number, row_data)
                           VALUES (%s, %s, %s) ON CONFLICT (document_id, row_number) DO NOTHING""",
                        (doc_id, row.get("_row_number", i), json.dumps(row)),
                    )
                    n_rows += 1
        conn.commit()
        # Load aggregates
        n_agg = 0
        with conn.cursor() as cur:
            for doc_key, doc in artifact.get("documents", {}).items():
                doc_id = doc_map.get(doc_key)
                if not doc_id:
                    continue
                for agg_type, agg_data in (("status_counts", doc.get("status_counts")), ("lot_type_counts", doc.get("lot_type_counts"))):
                    if agg_data:
                        cur.execute(
                            """INSERT INTO mphilgeps_aggregates (document_id, aggregate_type, aggregate_data)
                               VALUES (%s, %s, %s) ON CONFLICT (document_id, aggregate_type) DO NOTHING""",
                            (doc_id, agg_type, json.dumps(agg_data)),
                        )
                        n_agg += 1
        conn.commit()
        total = len(file_map) + len(doc_map) + n_rows + n_agg
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO load_runs (domain, artifact_path, artifact_sha256, loader_version, rows_loaded, status, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (DOMAIN, str(artifact_path), sha256_file(artifact_path), LOADER_VERSION, total, "PASS",
                 f"{len(doc_map)} docs, {n_rows} rows, {n_agg} aggregates"),
            )
        conn.commit()
        print(f"OK: {total} rows ({len(doc_map)} docs, {n_rows} rows, {n_agg} aggregates)", file=sys.stderr)
        return 0
    except Exception as e:
        conn.rollback()
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()

if __name__ == "__main__":
    sys.exit(main())
