#!/usr/bin/env python3
"""scripts/import_mphilgeps.py v0.2.0 — mPhilGEPS production adapter (D41).

Emits the committed artifact rise-frontend/public/data/mphilgeps-batac.json:
a SEPARATE mPhilGEPS artifact with manifest-pinned inputs, gated identities,
and extract-local scope observations. It does NOT merge with, resolve, or
re-open the gated PhilGEPS 1.5 pilot (v0.6.8): cross-system merge rules
(status vocabulary mapping, dedup) do not exist yet and are explicitly left
for human/domain review — resolution_effect "none" is binding.

v0.1.0-prototype (D29) proved the versioned canonical model accepts the
mPhilGEPS schema WITHOUT modifying the gated PhilGEPS 1.5 importer. v0.2.0
(D41) adds: committed artifact emission, gated identities (rows_total vs
manifest pin, status/lot-type count sums, selected-union identity, header
line pin), near-match PE observations (substring 'batac' PEs that are NOT
exact matches — recorded so a reviewer sees exactly what the exact-match
rule excluded), rows_both tracking, and artifact status vocabulary
(PASS/REVIEW/FAIL; exit 0 only on PASS).

Shape findings this adapter encodes (genuine 2026 Q3 extract, 81,801 rows):
- 45 comma-separated quoted columns with DIFFERENT names than PhilGEPS 1.5
  ('Procuring Entity (PE)', 'Approved Budget for the Contract (ABC)', ...).
- The header REPEATS 'Item/Lot Name' (indices 21 and 30: notice-side and
  award-side item names). Name-based lookup would silently keep the last
  occurrence — this adapter maps POSITIONALLY and pins the exact header
  signature, failing closed on any deviation.
- Status vocabulary differs from 1.5: 'Published', 'CONCLUDED',
  'CANCEL_APPROVED' appear alongside 'Closed'/'Awarded'/'Failed'. Validated
  against the mPhilGEPS-specific set; raw values preserved; NO cross-system
  status mapping is attempted (semantic gap flagged for human review).
- Dates use 'DD-Mon-YYYY' (e.g. '14-Jul-2026'), which the 1.5 numeric-only
  date_aliases leaves raw. This adapter adds the unambiguous month-name parse
  (raw always preserved alongside).
- 'Item Code' (index 20) is 100% populated but has no canonical home;
  'Lot Type' (19) and the award-side 'Item/Lot Name' (30) are likewise
  unmapped — grain losses documented in UNMAPPED_COLUMNS, not silently dropped.
- Scopes use the same EXACT-match rules as the pilot: city_lgu = exact
  'CITY OF BATAC, ILOCOS NORTE' PE match (substring matching would wrongly
  pull in PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION and
  DEPARTMENT OF EDUCATION - DIVISION OF BATAC CITY); location = exact
  City/Municipality 'Batac'. Counts are observations about the parsed
  extract only, never universal claims. Genuine 2026 Q3 observation:
  city_lgu = 0 exact PE rows (no 'CITY OF BATAC' variant exists in this
  extract at all — verified by near-match scan), location = 31 rows, all
  OTHER procuring entities located in Batac.

Artifact status: REVIEW (exit 2) — the parse and pins are fully verified,
but (a) the Batac city_lgu scope is EMPTY in this extract (an empty scope
never presents as complete) and (b) cross-system semantic integration is
unresolved. PASS would overclaim; FAIL would misstate a clean parse.

Exit codes: 0 = artifact status PASS (written); 2 = REVIEW/FAIL status or
validation failure (artifact written for REVIEW/FAIL; fail-closed parse
errors write nothing); 1 = pin/IO error.

Usage:
  python scripts/import_mphilgeps.py --data-dir /tmp/mphilgeps-raw \
      --out rise-frontend/public/data/mphilgeps-batac.json
  python scripts/test_import_mphilgeps.py -v
  RISE_MPHILGEPS_REAL=1 RISE_MPHILGEPS_DATA_DIR=/tmp/mphilgeps-raw \
      python scripts/test_import_mphilgeps.py -v
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import re
import sys
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("import_philgeps", ROOT / "scripts" / "import_philgeps.py")
_imp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_imp)

# Reuse the gated importer's canonical model and helpers WITHOUT modifying it.
CANONICAL_FIELDS = _imp.CANONICAL_FIELDS
CITY_PE = _imp.CITY_PE
CITY_NAME = _imp.CITY_NAME
NULL_VALUES = _imp.NULL_VALUES
clean = _imp.clean
norm = _imp.norm
decimal_value = _imp.decimal_value
date_aliases = _imp.date_aliases
sha256_file = _imp.sha256_file
SourceError = _imp.SourceError

ADAPTER_VERSION = "0.2.0"
# Display forms of the casefolded match constants (CITY_PE/CITY_NAME are
# casefolded for matching; rules read better in canonical case).
CITY_PE_DISPLAY = "CITY OF BATAC, ILOCOS NORTE"
CITY_NAME_DISPLAY = "Batac"
DEFAULT_MANIFEST = Path(__file__).resolve().parent / "mphilgeps-source-manifest.json"
DEFAULT_OUT = ROOT / "rise-frontend" / "public" / "data" / "mphilgeps-batac.json"
ARTIFACT_STATUS_REVIEW_REASON = (
    "parse, pins, and identities fully verified, but (a) the Batac city_lgu scope is EMPTY in this "
    "extract (an empty scope never presents as complete — 0 exact PE rows is an extract-local "
    "observation, not a claim that no such notices exist anywhere) and (b) cross-system semantic "
    "integration (status vocabulary mapping, dedup with the PhilGEPS 1.5 pilot) is explicitly NOT "
    "attempted pending human/domain review"
)

# Exact 45-column header signature of the genuine mPhilGEPS 2026 Q3 extract
# (SHA-256-pinned in mphilgeps-source-manifest.json). Any deviation fails closed.
MPHILGEPS_SCHEMA_V1 = (
    "Procuring Entity (PE)", "Region", "Province", "City/Municipality",
    "Government Branch", "PE Organization Type", "PE Organization Type (Grouped)",
    "Bid Reference No.", "Notice Title", "Classification", "Procurement Mode",
    "Procurement Category", "Source of Funds", "Applicable Procurement Rules",
    "Approved Budget for the Contract (ABC)", "Published Date", "Closing Date",
    "Area of Delivery/Project Location", "Delivery Period/Contract Duration",
    "Lot Type", "Item Code", "Item/Lot Name", "Item/Lot Description", "Quantity",
    "Unit of Measure", "Item Budget", "Bid Notice Status", "Award Reference No.",
    "Award Title", "UNSPSC Code", "Item/Lot Name", "Published Date (Award)",
    "Award Date", "Contract Amount", "Award Notice Status (Item)",
    "Notice to Proceed Date", "Contract Effectivity Date", "Contract End Date",
    "Awardee Organization Name", "Country of Awardee", "Region of Awardee",
    "Province of Awardee", "City/Municipality of Awardee",
    "Awardee Size (MSME Category)", "Awardee Joint Venture",
)

# Positional map: column index -> canonical field. None = unmapped source
# column (grain loss documented in UNMAPPED_COLUMNS, never silently dropped).
# The duplicate 'Item/Lot Name' is disambiguated POSITIONALLY: index 21 is the
# notice-side line-item name (-> item_name); index 30 is the award-side name
# (unmapped — the canonical model has no award-item-name field yet).
MPHILGEPS_FIELD_MAP: dict[int, str | None] = {
    0: "pe", 1: "region", 2: "province", 3: "city", 4: "government_branch",
    5: "org_type", 6: "org_group", 7: "bid_ref", 8: "title", 9: "classification",
    10: "procurement_mode", 11: "category", 12: "source_of_funds",
    13: "procurement_rules", 14: "abc", 15: "published_date", 16: "closing_date",
    17: "delivery_location", 18: "delivery_period", 19: None,          # Lot Type
    20: None,                                                         # Item Code
    21: "item_name",                                                  # Item/Lot Name (notice-side)
    22: "item_description", 23: "quantity", 24: "uom", 25: "item_budget",
    26: "bid_status", 27: "award_ref", 28: "award_title", 29: "unspsc_code",
    30: None,                                                         # Item/Lot Name (award-side)
    31: "award_published_date", 32: "award_date", 33: "contract_amount",
    34: "award_status", 35: "notice_to_proceed_date",
    36: "contract_effectivity_date", 37: "contract_end_date",
    38: "awardee", 39: "awardee_country", 40: "awardee_region",
    41: "awardee_province", 42: "awardee_city", 43: "awardee_size",
    44: "awardee_joint_venture",
}

UNMAPPED_COLUMNS = {
    19: ("Lot Type", "no canonical field; candidate follow-up (canonical model extension)"),
    20: ("Item Code", "100% populated product code; no canonical field; candidate follow-up"),
    30: ("Item/Lot Name (award-side)", "duplicate header name; award-grain name has no canonical field"),
}

# Canonical fields with no mPhilGEPS source column (stay empty — source grain
# fact, recorded, never fabricated): line_item_no (no line numbers in mPhilGEPS),
# solicitation_no, funding_instrument, unspsc_description, awardee_org_id.
UNMAPPED_CANONICAL = ["line_item_no", "solicitation_no", "funding_instrument",
                      "unspsc_description", "awardee_org_id"]

# mPhilGEPS-specific status vocabulary (normalized), observed in the genuine
# 2026 Q3 extract. Raw values are preserved; NO mapping onto the PhilGEPS 1.5
# KNOWN_STATUSES is attempted — the semantic correspondence ('Published' vs
# 'active', 'CONCLUDED' vs 'closed', 'CANCEL_APPROVED' vs 'cancelled') is an
# open question for human/domain review, not a guess for the adapter.
MPHILGEPS_KNOWN_STATUSES = {"closed", "published", "awarded", "failed",
                             "concluded", "cancel_approved"}

NUMERIC_COLUMNS = ("abc", "item_budget", "contract_amount")
# raw column index per numeric field (for NULL-marker observation on RAW cells:
# clean() already maps NULL markers to '' in row_dict, so the observation must
# read the raw cell)
NUMERIC_RAW_IDX = {field: idx for idx, field in MPHILGEPS_FIELD_MAP.items() if field in NUMERIC_COLUMNS}

MONTH_NAME = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def probe_date_aliases(value) -> set[str]:
    """Importer date_aliases plus the unambiguous 'DD-Mon-YYYY' mPhilGEPS format.

    The month name removes day/month ambiguity, so a single ISO interpretation
    is safe; the raw value is always retained (same contract as date_aliases).
    """
    aliases = set(date_aliases(value))
    raw = norm(value)
    m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3,9})-(\d{4})", raw)
    if m:
        month = MONTH_NAME.get(m.group(2).lower()[:3])
        if month:
            try:
                aliases.add(date(int(m.group(3)), month, int(m.group(1))).isoformat())
            except ValueError:
                pass
    return aliases


def read_mphilgeps(source: dict, data_dir: Path) -> dict:
    """Stream one pinned mPhilGEPS extract into canonical rows (positional map).

    Fail-closed validations: pin hash/bytes, header line pin, exact header
    signature, row length, status vocabulary, numeric columns. Returns the
    same result shape as the pilot importer's read_source so downstream
    machinery can consume it, plus D41 additions (rows_both, near-match PE
    observations, header line sha).
    """
    path = data_dir / source["file"]
    if not path.exists():
        raise SourceError(f"missing source file: {path}")
    actual_sha = sha256_file(path)
    actual_bytes = path.stat().st_size
    if source.get("sha256") and actual_sha != source["sha256"]:
        raise SourceError(f"sha256 mismatch for {path}: {actual_sha} != pinned {source['sha256']}")
    if source.get("bytes") and actual_bytes != source["bytes"]:
        raise SourceError(f"bytes mismatch for {path}: {actual_bytes} != pinned {source['bytes']}")

    # D41: raw header line pin (independent of the column-tuple comparison;
    # definition pinned in the manifest: first line bytes excluding the
    # line terminator, BOM included if present).
    with open(path, "rb") as fb:
        header_line = fb.read().split(b"\n")[0]
    import hashlib as _hl
    header_line_sha = _hl.sha256(header_line).hexdigest()
    if source.get("header_line_sha256") and header_line_sha != source["header_line_sha256"]:
        raise SourceError(
            f"header line pin mismatch for {path}: {header_line_sha} != pinned "
            f"{source['header_line_sha256']}")

    selected_rows: list[dict] = []
    rows_total = rows_city = rows_location = rows_both = 0
    status_counts: Counter = Counter()
    lot_type_counts: Counter = Counter()
    near_match_pe: Counter = Counter()  # D41: substring 'batac' PEs that are NOT exact matches
    null_marker_cells: list[dict] = []  # D41: NULL-marker strings in numeric columns (observation)
    with open(path, "r", newline="", encoding="utf-8-sig", errors="replace") as f:
        first = f.readline()
        f.seek(0)
        delimiter = "\t" if first.count("\t") > first.count(",") else ","
        reader = csv.reader(f, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise SourceError(f"empty source: {path}") from exc
        if tuple(header) != MPHILGEPS_SCHEMA_V1:
            raise SourceError(
                f"mPhilGEPS schema signature mismatch in {path}: expected "
                f"{len(MPHILGEPS_SCHEMA_V1)} pinned columns, got {len(header)}; "
                f"first difference at index "
                f"{next((i for i, (a, b) in enumerate(zip(header, MPHILGEPS_SCHEMA_V1)) if a != b), 'length')}")
        for row_number, row in enumerate(reader, start=2):
            rows_total += 1
            if len(row) != len(MPHILGEPS_SCHEMA_V1):
                raise SourceError(
                    f"malformed row {path}:{row_number}: expected {len(MPHILGEPS_SCHEMA_V1)} "
                    f"columns, got {len(row)}")
            row_dict = {field: clean(row[i]) for i, field in MPHILGEPS_FIELD_MAP.items() if field}
            for field in CANONICAL_FIELDS:
                row_dict.setdefault(field, "")
            status_value = row_dict["bid_status"].strip()
            if status_value and norm(status_value) not in MPHILGEPS_KNOWN_STATUSES:
                raise SourceError(
                    f"mPhilGEPS status validation failed at {path}:{row_number}: {status_value!r} "
                    f"(vocabulary: {sorted(MPHILGEPS_KNOWN_STATUSES)})")
            status_counts[norm(status_value) or "(empty)"] += 1
            lot_type_counts[clean(row[19]) or "(empty)"] += 1
            for field in NUMERIC_COLUMNS:
                value = row_dict[field].strip()
                # D41: NULL-marker strings in numeric columns are null (canonical
                # NULL_VALUES via clean()), never zero and never a parse failure —
                # but their occurrence is recorded as a data-quality observation.
                # Detected on the RAW cell because clean() already mapped them to ''.
                raw_cell = row[NUMERIC_RAW_IDX[field]].strip()
                if raw_cell and raw_cell in NULL_VALUES:
                    null_marker_cells.append({"row": row_number, "field": field, "raw": raw_cell})
                if value and norm(value) and decimal_value(value) is None:
                    raise SourceError(
                        f"numeric {field} validation failed at {path}:{row_number}: {value!r}")
            pe_folded = row_dict["pe"].strip().casefold()
            city_folded = row_dict["city"].strip().casefold()
            is_city = pe_folded == CITY_PE
            is_location = city_folded == CITY_NAME
            if is_city:
                rows_city += 1
            if is_location:
                rows_location += 1
            if is_city and is_location:
                rows_both += 1
            # D41: near-match observation — PE names containing 'batac' that are
            # NOT exact city_lgu matches. Recorded so a reviewer sees exactly
            # what the exact-match rule excluded; NEVER used for scope selection.
            if "batac" in pe_folded and not is_city:
                near_match_pe[row_dict["pe"].strip()] += 1
            if not (is_city or is_location):
                continue
            row_dict["_source_key"] = source["key"]
            row_dict["_period"] = source["period"]
            row_dict["_periods"] = {source["period"]}
            row_dict["_row_number"] = row_number
            row_dict["_layout"] = "mphilgeps-schema-v1-positional"
            row_dict["_date_aliases"] = {f: sorted(probe_date_aliases(row_dict[f]))
                                         for f in ("published_date", "closing_date", "award_date")}
            selected_rows.append(row_dict)
    return {
        "source": source, "path": path, "sha256": actual_sha, "bytes": actual_bytes,
        "header_line_sha256": header_line_sha,
        "delimiter": delimiter, "schema": "mphilgeps-schema-v1-positional",
        "adapter_version": ADAPTER_VERSION,
        "rows_total": rows_total, "rows_city_lgu": rows_city, "rows_location": rows_location,
        "rows_both": rows_both,
        "status_counts": dict(status_counts), "lot_type_counts": dict(lot_type_counts),
        "near_match_pe": dict(near_match_pe),
        "null_marker_cells": null_marker_cells,
        "selected_rows": selected_rows,
    }


def load_manifest(path: Path) -> tuple[list[dict], str, dict]:
    """Return (sources, manifest_sha256, manifest_dict). Fail closed on a
    missing/unreadable manifest or empty sources list."""
    if not path.exists():
        raise SourceError(f"manifest missing: {path}")
    manifest_sha = sha256_file(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    sources = data.get("sources")
    if not isinstance(sources, list) or not sources:
        raise SourceError(f"manifest {path} has no sources list")
    return sources, manifest_sha, data


def build_identity_checks(result: dict, source: dict, selected_count: int) -> list[dict]:
    """D41 gated identities. Each check: {name, status, detail, gated}.
    Fail-closed: any gated FAIL or NOT_VERIFIABLE blocks a PASS status."""
    checks = []

    def check(name, ok, detail, gated=True, verifiable=True):
        status = "PASS" if (ok and verifiable) else ("NOT_VERIFIABLE" if not verifiable else "FAIL")
        checks.append({"name": name, "status": status, "detail": detail, "gated": gated})

    rows_total = result["rows_total"]
    status_sum = sum(result["status_counts"].values())
    lot_sum = sum(result["lot_type_counts"].values())
    expected_selected = result["rows_city_lgu"] + result["rows_location"] - result["rows_both"]

    check("pin_sha256_bytes",
          result["sha256"] == source.get("sha256") and result["bytes"] == source.get("bytes"),
          f"sha256 {result['sha256'][:16]}… bytes {result['bytes']:,} match the manifest pin")
    check("header_line_pin",
          result["header_line_sha256"] == source.get("header_line_sha256"),
          f"header line sha256 {result['header_line_sha256'][:16]}… matches the manifest pin",
          verifiable=bool(source.get("header_line_sha256")))
    observed = source.get("rows_total_observed")
    check("rows_total_matches_manifest_observation",
          rows_total == observed,
          (f"rows_total {rows_total:,} vs manifest rows_total_observed {observed:,}"
           if observed is not None else
           f"rows_total {rows_total:,}; manifest carries no rows_total_observed pin"),
          verifiable=observed is not None)
    check("status_counts_sum_to_rows_total",
          status_sum == rows_total,
          f"sum(status_counts) {status_sum:,} == rows_total {rows_total:,}")
    check("lot_type_counts_sum_to_rows_total",
          lot_sum == rows_total,
          f"sum(lot_type_counts) {lot_sum:,} == rows_total {rows_total:,}")
    check("selected_rows_union_identity",
          selected_count == expected_selected,
          f"selected {selected_count} == city_lgu {result['rows_city_lgu']} + location "
          f"{result['rows_location']} − both {result['rows_both']} = {expected_selected}")
    return checks


def overall_status(checks: list[dict]) -> str:
    gated = [c for c in checks if c["gated"]]
    if any(c["status"] == "FAIL" for c in gated):
        return "FAIL"
    if any(c["status"] == "NOT_VERIFIABLE" for c in gated):
        return "REVIEW"
    return "PASS"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default="/tmp/mphilgeps-raw")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--out", default=str(DEFAULT_OUT),
                        help="artifact output path (default: committed artifact location)")
    parser.add_argument("--report-only", action="store_true",
                        help="write the v0.1.0-style characterization report instead of the artifact")
    args = parser.parse_args(argv)

    try:
        sources, manifest_sha, manifest = load_manifest(Path(args.manifest))
        reports = []
        artifact_docs = {}
        all_checks: list[dict] = []
        for source in sources:
            result = read_mphilgeps(source, Path(args.data_dir))
            selected = result.pop("selected_rows")
            checks = build_identity_checks(result, source, len(selected))
            all_checks.extend(checks)
            doc_status = overall_status(checks)

            if args.report_only:
                report = {
                    "adapter": f"scripts/import_mphilgeps.py v{ADAPTER_VERSION}",
                    "source": {k: source.get(k) for k in ("key", "period", "system", "file", "id", "url")},
                    "pin_verification": "passed",
                    "sha256": result["sha256"], "bytes": result["bytes"],
                    "delimiter": result["delimiter"], "schema": result["schema"],
                    "rows_total": result["rows_total"],
                    "rows_city_lgu": result["rows_city_lgu"],
                    "rows_location": result["rows_location"],
                    "scope_note": ("counts are exact-match observations about THIS extract only; "
                                   "0 city_lgu rows means no exact 'CITY OF BATAC, ILOCOS NORTE' PE row "
                                   "in this file, not that no such notices exist anywhere"),
                    "status_counts": result["status_counts"],
                    "lot_type_counts": result["lot_type_counts"],
                    "selected_rows_materialized": len(selected),
                }
                reports.append(report)
            else:
                artifact_docs[source["key"]] = {
                    "key": source["key"],
                    "period": source["period"],
                    "system": source["system"],
                    "status": doc_status,
                    "source": {
                        "file": source["file"],
                        "id": source.get("id"),
                        "url": source.get("url"),
                        "download_url": source.get("download_url"),
                        "server_filename": source.get("server_filename"),
                        "sha256": result["sha256"],
                        "bytes": result["bytes"],
                        "header_line_sha256": result["header_line_sha256"],
                        "schema": result["schema"],
                        "retrieved_utc": source.get("retrieved_utc"),
                        "pin_verified": True,
                    },
                    "rows_total": result["rows_total"],
                    "scope": {
                        "city_lgu": {
                            "rule": f"exact PE match {CITY_PE_DISPLAY!r} (casefold equality)",
                            "rows": result["rows_city_lgu"],
                            "note": ("0 rows means no exact PE match in THIS extract — not that no such "
                                     "notices exist anywhere; an empty scope never presents as complete"),
                        },
                        "location": {
                            "rule": f"exact City/Municipality {CITY_NAME_DISPLAY!r} (casefold equality)",
                            "rows": result["rows_location"],
                            "note": ("these rows are OTHER procuring entities located in Batac (see "
                                     "near_match_pe_observations) — the exact-match rule prevents wrong "
                                     "attribution to the city LGU"),
                        },
                        "both": result["rows_both"],
                        "selected_union": len(selected),
                    },
                    "near_match_pe_observations": {
                        "label": "observation",
                        "rule": ("PE names containing 'batac' (casefold substring) that are NOT exact "
                                 "city_lgu matches — recorded so a reviewer sees exactly what the "
                                 "exact-match rule excluded; never used for scope selection"),
                        "pe_counts": result["near_match_pe"],
                    },
                    "status_counts": result["status_counts"],
                    "lot_type_counts": result["lot_type_counts"],
                    "identities": checks,
                    "selected_rows": [
                        {k: r[k] for k in CANONICAL_FIELDS} | {
                            "_source_key": r["_source_key"], "_period": r["_period"],
                            "_row_number": r["_row_number"], "_layout": r["_layout"],
                        }
                        for r in selected
                    ],
                    "unmapped_columns": {str(i): v for i, v in UNMAPPED_COLUMNS.items()},
                    "unmapped_canonical_fields": UNMAPPED_CANONICAL,
                    "null_marker_cells_observation": {
                        "label": "observation",
                        "note": ("NULL-marker strings (canonical NULL_VALUES) found in numeric columns; "
                                 "treated as null — never zero, never a parse failure. Recorded so a "
                                 "reviewer sees the raw data quality; not gated."),
                        "count": len(result["null_marker_cells"]),
                        "cells": result["null_marker_cells"],
                    },
                    "status_vocabulary_note": ("mPhilGEPS-specific vocabulary validated per row; raw values "
                                               "preserved; no cross-system mapping onto PhilGEPS 1.5 "
                                               "KNOWN_STATUSES attempted (semantic gap for human review)"),
                    "date_format_note": ("'DD-Mon-YYYY' parsed to ISO alongside raw (unambiguous month "
                                         "name); numeric-only 1.5 date_aliases leaves these raw"),
                }
            print(f"[src] {source['key']}: {result['rows_total']:,} rows; city LGU "
                  f"{result['rows_city_lgu']:,}; Batac location {result['rows_location']:,}; "
                  f"both {result['rows_both']}; schema={result['schema']}")
            print(f"[status] {dict(result['status_counts'])}")
            print(f"[scope] city_lgu={result['rows_city_lgu']} (exact PE match), "
                  f"location={result['rows_location']} (exact city match) — extract-local observation")
            for c in checks:
                print(f"[check] {c['status']} — {c['name']}: {c['detail']}")

        if args.report_only:
            if args.out:
                Path(args.out).write_text(json.dumps({"reports": reports}, indent=1) + "\n",
                                          encoding="utf-8")
                print(f"[out] {args.out}")
            print("RESULT: PASS — mPhilGEPS shape parsed into the canonical model (report mode)")
            return 0

        # ---- committed artifact (D41) ----
        doc_statuses = [d["status"] for d in artifact_docs.values()]
        if any(s == "FAIL" for s in doc_statuses):
            artifact_status = "FAIL"
        elif any(s != "PASS" for s in doc_statuses):
            artifact_status = "REVIEW"
        else:
            # All document parses PASS — but the artifact is Batac-scoped and the
            # city_lgu scope is empty in this extract plus cross-system semantics
            # are unresolved: fail closed at REVIEW, never present an empty scope
            # as complete.
            city_rows = sum(d["scope"]["city_lgu"]["rows"] for d in artifact_docs.values())
            artifact_status = "REVIEW" if city_rows == 0 else "PASS"
        status_reason = (ARTIFACT_STATUS_REVIEW_REASON if artifact_status == "REVIEW"
                         else ("gated identity failure — see documents[].identities" if artifact_status == "FAIL"
                               else "all gated identities pass"))

        artifact = {
            "artifact": "mphilgeps-batac",
            "generator": f"scripts/import_mphilgeps.py v{ADAPTER_VERSION}",
            "schema": "mphilgeps-artifact-v1",
            "status": artifact_status,
            "status_reason": status_reason,
            "scope_note": (
                "mPhilGEPS extract-local observations for the Batac scope, produced by the positional "
                "45-column adapter. Counts are observations about the pinned extract ONLY, never universal "
                "claims. city_lgu uses the same exact-match rule as the PhilGEPS 1.5 pilot; location rows "
                "are other procuring entities located in Batac. Withheld/unmapped grain is documented, "
                "never silently dropped; null is never zero."
            ),
            "resolution_effect": (
                "none — binding: this artifact does NOT merge with, resolve, or re-open any PhilGEPS 1.5 "
                "pilot gate. Cross-system merge rules (status vocabulary mapping, dedup) do not exist yet; "
                "no mPhilGEPS source may join the pilot config until they do (see manifest description)."
            ),
            "provenance": {
                "generator": f"scripts/import_mphilgeps.py v{ADAPTER_VERSION}",
                "manifest": Path(args.manifest).name,
                "manifest_sha256": manifest_sha,
                "manifest_version": manifest.get("manifest_version"),
                "sources": [
                    {
                        "key": s["key"], "period": s["period"], "system": s["system"],
                        "file": s["file"], "id": s.get("id"), "url": s.get("url"),
                        "download_url": s.get("download_url"),
                        "server_filename": s.get("server_filename"),
                        "sha256": s["sha256"], "bytes": s["bytes"],
                        "header_line_sha256": s.get("header_line_sha256"),
                        "schema": s.get("schema"),
                        "retrieved_utc": s.get("retrieved_utc"),
                        "pin_verified": True,
                    }
                    for s in sources
                ],
                "parsing": ("positional 45-column schema with exact header signature pin, per-row length/"
                            "status-vocabulary/numeric validation, fail-closed on any deviation"),
                "checks": all_checks,
            },
            "source_characterization": {
                "system": "mPhilGEPS",
                "discovered_via": "https://philgeps.gov.ph/CmsHomePages/open-data (dataset anchors carry data-year/data-system/data-quarter)",
                "coverage_observed": "mPhilGEPS coverage observed 2022-2026 on the Open Data page (89 public Drive downloads 2000-2026, split PhilGEPS 1.5 / mPhilGEPS)",
                "shape_findings": [
                    "45 comma-separated quoted columns with different names than PhilGEPS 1.5",
                    "header repeats 'Item/Lot Name' (indices 21 notice-side, 30 award-side) — mapped positionally",
                    "status vocabulary differs from 1.5 (Published/CONCLUDED/CANCEL_APPROVED alongside Closed/Awarded/Failed); no cross-system mapping attempted",
                    "dates use DD-Mon-YYYY (unambiguous month name) — parsed to ISO alongside raw",
                    "Item Code (index 20) 100% populated but unmapped; Lot Type (19) and award-side Item/Lot Name (30) unmapped — grain losses documented",
                ],
            },
            "documents": artifact_docs,
            "cross_system": {
                "pilot_separation": "SEPARATE from scripts/philgeps-source-manifest.json on purpose (the PhilGEPS raw verifier requires the pilot artifact's provenance.sources to equal that manifest EXACTLY)",
                "status_vocabulary_mapping": "not attempted — semantic correspondence ('Published' vs 'active', 'CONCLUDED' vs 'closed', 'CANCEL_APPROVED' vs 'cancelled') is an open question for human/domain review",
                "dedup_rules": "do not exist yet — no cross-system dedup attempted",
            },
        }

        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(artifact, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[out] {out_path} ({out_path.stat().st_size:,} bytes)")
        print(f"[done] artifact status: {artifact_status} — {status_reason[:120]}")
        return 0 if artifact_status == "PASS" else 2
    except SourceError as exc:
        print(f"RESULT: FAIL (fail closed) — {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
