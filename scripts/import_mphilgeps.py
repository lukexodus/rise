#!/usr/bin/env python3
"""scripts/import_mphilgeps.py v0.1.0-prototype — mPhilGEPS shape-test adapter (D29).

PROTOTYPE: proves the versioned canonical model accepts the mPhilGEPS schema
WITHOUT modifying the gated PhilGEPS 1.5 importer (v0.6.8, release-gated).
Production integration (dispatch inside import_philgeps.py + version bump +
pilot-config decision + cross-system dedup rules) is a follow-up slice.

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
  extract only, never universal claims.

Exit codes: 0 = parse succeeded (report written); 2 = validation failure
(fail closed, no report); 1 = pin/IO error.

Usage:
  python scripts/import_mphilgeps.py --data-dir /tmp --out /tmp/mphil-report.json
  python scripts/test_import_mphilgeps.py -v
  RISE_MPHILGEPS_REAL=1 RISE_MPHILGEPS_DATA_DIR=/tmp \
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

ADAPTER_VERSION = "0.1.0-prototype"
DEFAULT_MANIFEST = Path(__file__).resolve().parent / "mphilgeps-source-manifest.json"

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

    Fail-closed validations: pin hash/bytes, exact header signature, row length,
    status vocabulary, numeric columns. Returns the same result shape as the
    pilot importer's read_source so downstream machinery can consume it.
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

    selected_rows: list[dict] = []
    rows_total = rows_city = rows_location = 0
    status_counts: Counter = Counter()
    lot_type_counts: Counter = Counter()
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
        "delimiter": delimiter, "schema": "mphilgeps-schema-v1-positional",
        "adapter_version": ADAPTER_VERSION,
        "rows_total": rows_total, "rows_city_lgu": rows_city, "rows_location": rows_location,
        "status_counts": dict(status_counts), "lot_type_counts": dict(lot_type_counts),
        "selected_rows": selected_rows,
    }


def load_manifest(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    sources = data.get("sources")
    if not isinstance(sources, list) or not sources:
        raise SourceError(f"manifest {path} has no sources list")
    return sources


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default="/tmp")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--out", default=None, help="write the characterization report JSON here")
    args = parser.parse_args(argv)

    try:
        sources = load_manifest(Path(args.manifest))
        reports = []
        for source in sources:
            result = read_mphilgeps(source, Path(args.data_dir))
            selected = result.pop("selected_rows")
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
                "status_vocabulary_note": ("mPhilGEPS-specific vocabulary validated per row; raw values "
                                           "preserved; no cross-system mapping onto PhilGEPS 1.5 "
                                           "KNOWN_STATUSES attempted (semantic gap for human review)"),
                "unmapped_columns": {str(i): v for i, v in UNMAPPED_COLUMNS.items()},
                "unmapped_canonical_fields": UNMAPPED_CANONICAL,
                "date_format_note": ("'DD-Mon-YYYY' parsed to ISO alongside raw (unambiguous month "
                                     "name); numeric-only 1.5 date_aliases leaves these raw"),
                "selected_rows_materialized": len(selected),
                "selected_rows_sample_keys": [
                    {k: r[k] for k in ("pe", "city", "bid_ref", "title", "bid_status", "_row_number")}
                    for r in selected[:5]],
            }
            reports.append(report)
            print(f"[src] {source['key']}: {result['rows_total']:,} rows; city LGU "
                  f"{result['rows_city_lgu']:,}; Batac location {result['rows_location']:,}; "
                  f"schema={result['schema']}")
            print(f"[status] {dict(result['status_counts'])}")
            print(f"[scope] city_lgu={result['rows_city_lgu']} (exact PE match), "
                  f"location={result['rows_location']} (exact city match) — extract-local observation")
        if args.out:
            Path(args.out).write_text(json.dumps({"reports": reports}, indent=1) + "\n",
                                      encoding="utf-8")
            print(f"[out] {args.out}")
        print("RESULT: PASS — mPhilGEPS shape parsed into the canonical model (prototype)")
        return 0
    except SourceError as exc:
        print(f"RESULT: FAIL (fail closed) — {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
