#!/usr/bin/env python3
"""scripts/load_philgeps_to_db.py v0.1.0 — load PhilGEPS artifact into PostgreSQL (D57)."""
from __future__ import annotations
import argparse, hashlib, json, os, sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
try:
    import psycopg2, psycopg2.extras
except ImportError:
    print("FATAL: psycopg2 required", file=sys.stderr); sys.exit(1)

LOADER_VERSION = "load_philgeps_to_db.py v0.1.0"
SCHEMA_PATH = Path(__file__).resolve().parent / "db_schema.sql"
DOMAIN = "philgeps"

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""): h.update(chunk)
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
            cur.execute("DELETE FROM philgeps_line_items WHERE notice_id IN (SELECT id FROM philgeps_notices)")
            cur.execute("DELETE FROM philgeps_notices")
            cur.execute("DELETE FROM philgeps_scope_aggregates")
        conn.commit()

        # Load source files
        prov = artifact.get("provenance", {})
        with conn.cursor() as cur:
            for src in prov.get("sources", []):
                url = src.get("url", "")
                sha = src.get("sha256", "")
                if not sha:
                    continue
                cur.execute("SELECT id FROM source_files WHERE sha256 = %s", (sha,))
                if not cur.fetchone():
                    cur.execute(
                        """INSERT INTO source_files (url, sha256, bytes, publisher, retrieved_utc, file_name, license_terms)
                           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                        (url, sha, src.get("bytes", 0), "PhilGEPS (Philippine Government Electronic Procurement System)",
                         datetime.now(timezone.utc), src.get("file", ""), "Public official data — Philippines"),
                    )
        conn.commit()

        # Load scope aggregates
        n_agg = 0
        with conn.cursor() as cur:
            for scope in ("city_lgu", "location_context"):
                scope_data = artifact.get(scope, {})
                if not scope_data:
                    continue
                # Extract aggregate fields, store rest as JSONB
                agg_fields = {k: v for k, v in scope_data.items()
                              if k not in ("notices", "status_counts", "by_period", "by_classification",
                                           "by_procurement_mode", "by_source_of_funds", "by_procuring_entity",
                                           "top_notices", "reconciliation_findings", "gate_failures", "gate_reviews")}
                cur.execute(
                    """INSERT INTO philgeps_scope_aggregates
                       (scope, notice_count, source_row_count, line_item_count,
                        abc_total_php, abc_total_status, abc_available_total_php,
                        contract_total_php, contract_total_status, contract_available_total_php,
                        gate_status, aggregate_data)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT (scope) DO UPDATE SET
                        notice_count=EXCLUDED.notice_count, source_row_count=EXCLUDED.source_row_count,
                        line_item_count=EXCLUDED.line_item_count, abc_total_php=EXCLUDED.abc_total_php,
                        abc_total_status=EXCLUDED.abc_total_status, abc_available_total_php=EXCLUDED.abc_available_total_php,
                        contract_total_php=EXCLUDED.contract_total_php, contract_total_status=EXCLUDED.contract_total_status,
                        contract_available_total_php=EXCLUDED.contract_available_total_php,
                        gate_status=EXCLUDED.gate_status, aggregate_data=EXCLUDED.aggregate_data""",
                    (scope, scope_data.get("notice_count"), scope_data.get("source_row_count"),
                     scope_data.get("line_item_count"), to_numeric(scope_data.get("abc_total_php")),
                     scope_data.get("abc_total_status"), to_numeric(scope_data.get("abc_available_total_php")),
                     to_numeric(scope_data.get("contract_total_php")), scope_data.get("contract_total_status"),
                     to_numeric(scope_data.get("contract_available_total_php")), scope_data.get("gate_status"),
                     json.dumps(agg_fields)),
                )
                n_agg += 1
        conn.commit()

        # Load notices (city_lgu scope only — location_context has notices=None)
        n_notices = 0
        n_items = 0
        with conn.cursor() as cur:
            for scope in ("city_lgu", "location_context"):
                notices = artifact.get(scope, {}).get("notices")
                if not notices:
                    continue
                for notice in notices:
                    notice_key = notice.get("notice_key") or notice.get("id", "")
                    if not notice_key:
                        continue
                    # Extract line_items for separate table
                    line_items = notice.get("line_items", [])
                    notice_copy = {k: v for k, v in notice.items() if k != "line_items"}
                    cur.execute(
                        """INSERT INTO philgeps_notices
                           (notice_key, scope, pe, title, classification, procurement_mode, period,
                            abc_php, abc_status, contract_amount_php, contract_status, bid_notice_status,
                            notice_data, line_item_count)
                           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                           ON CONFLICT (notice_key) DO NOTHING
                           RETURNING id""",
                        (notice_key, scope, notice.get("pe", "")[:200], notice.get("title", "")[:500],
                         notice.get("classification", ""), notice.get("procurement_mode", ""),
                         notice.get("period", ""), to_numeric(notice.get("abc_php")),
                         notice.get("abc_status", ""), to_numeric(notice.get("contract_amount_php")),
                         notice.get("contract_status", ""), notice.get("bid_notice_status", ""),
                         json.dumps(notice_copy), len(line_items)),
                    )
                    row = cur.fetchone()
                    if row:
                        notice_id = row[0]
                        n_notices += 1
                        for li in line_items:
                            cur.execute(
                                """INSERT INTO philgeps_line_items
                                   (notice_id, line_item_no, item_name, quantity, uom,
                                    item_budget_php, contract_amount_php, line_item_data)
                                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                                (notice_id, str(li.get("line_item_no", "")), li.get("item_name", "")[:300],
                                 to_numeric(li.get("quantity")), li.get("uom", ""),
                                 to_numeric(li.get("item_budget_php")), to_numeric(li.get("contract_amount_php")),
                                 json.dumps(li)),
                            )
                            n_items += 1
                    if n_notices % 100 == 0:
                        conn.commit()
                        print(f"  ...{n_notices} notices, {n_items} items", file=sys.stderr)
        conn.commit()

        total = n_agg + n_notices + n_items + 7  # 7 source files
        with conn.cursor() as cur:
            cur.execute(
                """INSERT INTO load_runs (domain, artifact_path, artifact_sha256, loader_version, rows_loaded, status, detail)
                   VALUES (%s, %s, %s, %s, %s, %s, %s)""",
                (DOMAIN, str(artifact_path), sha256_file(artifact_path), LOADER_VERSION, total, "PASS",
                 f"{n_notices} notices, {n_items} line items, {n_agg} aggregates"),
            )
        conn.commit()
        print(f"OK: {total} rows ({n_notices} notices, {n_items} items, {n_agg} aggregates)", file=sys.stderr)
        return 0
    except Exception as e:
        conn.rollback()
        print(f"FATAL: {e}", file=sys.stderr)
        return 2
    finally:
        conn.close()

if __name__ == "__main__":
    sys.exit(main())
