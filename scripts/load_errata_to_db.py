#!/usr/bin/env python3
"""scripts/load_errata_to_db.py v0.1.0 — load errata queue JSON into PostgreSQL (D53, ADR 0003).

Loads the errata queue (rise-frontend/public/data/errata-queue.json) into
the errata domain tables. The errata domain is cross-cutting — entries
reference observations across all other domains (DBM NTA, BLGF SRE, etc.).

Usage:
  python3 scripts/load_errata_to_db.py \
    --artifact rise-frontend/public/data/errata-queue.json \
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
from pathlib import Path

try:
    import psycopg2
    import psycopg2.extras
except ImportError:
    print("FATAL: psycopg2 required. Install with: pip install psycopg2-binary", file=sys.stderr)
    sys.exit(1)

LOADER_VERSION = "load_errata_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DOMAIN = "errata"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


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


def clear_errata(conn) -> None:
    """Clear existing errata data before reload."""
    with conn.cursor() as cur:
        cur.execute("DELETE FROM errata_related")
        cur.execute("DELETE FROM errata_entries")
        cur.execute("DELETE FROM errata_queue_metadata")
    conn.commit()


def load_entries(conn, queue: dict) -> int:
    """Load errata entries with JSONB evidence."""
    count = 0
    generated_utc = queue.get("generated_utc", datetime.now(timezone.utc).isoformat())
    with conn.cursor() as cur:
        for entry in queue.get("entries", []):
            cur.execute(
                """
                INSERT INTO errata_entries
                    (id, class, severity, status, title, detail, evidence, adjudication, generated_utc)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    class = EXCLUDED.class,
                    severity = EXCLUDED.severity,
                    status = EXCLUDED.status,
                    title = EXCLUDED.title,
                    detail = EXCLUDED.detail,
                    evidence = EXCLUDED.evidence,
                    adjudication = EXCLUDED.adjudication,
                    generated_utc = EXCLUDED.generated_utc
                """,
                (
                    entry["id"],
                    entry["class"],
                    entry["severity"],
                    entry["status"],
                    entry["title"],
                    entry["detail"],
                    json.dumps(entry.get("evidence", {})),
                    entry.get("adjudication"),
                    generated_utc,
                ),
            )
            count += 1
    conn.commit()
    return count


def load_related(conn, queue: dict) -> int:
    """Load related_entries as many-to-many self-references."""
    count = 0
    with conn.cursor() as cur:
        for entry in queue.get("entries", []):
            entry_id = entry["id"]
            for related_id in entry.get("related_entries", []):
                # Only insert if the related entry exists
                cur.execute("SELECT 1 FROM errata_entries WHERE id = %s", (related_id,))
                if cur.fetchone():
                    cur.execute(
                        """
                        INSERT INTO errata_related (entry_id, related_id)
                        VALUES (%s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        (entry_id, related_id),
                    )
                    count += 1
    conn.commit()
    return count


def load_metadata(conn, queue: dict, artifact_path: Path) -> None:
    """Load queue-level metadata."""
    artifact_sha = sha256_file(artifact_path)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO errata_queue_metadata
                (generator, generated_utc, scope_note, counts, inputs, legend, artifact_sha256)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                queue.get("generator", ""),
                queue.get("generated_utc", datetime.now(timezone.utc).isoformat()),
                queue.get("scope_note", ""),
                json.dumps(queue.get("counts", {})),
                json.dumps(queue.get("inputs", [])),
                json.dumps(queue.get("legend", {})),
                artifact_sha,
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
    ap.add_argument("--dbname", default="rise_proto")
    args = ap.parse_args()

    artifact_path = Path(args.artifact)
    if not artifact_path.exists():
        print(f"FATAL: artifact not found: {artifact_path}", file=sys.stderr)
        return 1

    queue = json.loads(artifact_path.read_text())

    conn = connect_db(args)
    try:
        print("Applying schema...", file=sys.stderr)
        apply_schema(conn)

        print("Clearing existing errata data...", file=sys.stderr)
        clear_errata(conn)

        print("Loading errata entries...", file=sys.stderr)
        n_entries = load_entries(conn, queue)
        print(f"  {n_entries} entries", file=sys.stderr)

        print("Loading related entries...", file=sys.stderr)
        n_related = load_related(conn, queue)
        print(f"  {n_related} related links", file=sys.stderr)

        print("Loading queue metadata...", file=sys.stderr)
        load_metadata(conn, queue, artifact_path)

        total_rows = n_entries + n_related + 1
        record_load_run(conn, artifact_path, total_rows, "PASS",
                        f"Loaded {n_entries} entries, {n_related} related links")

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
