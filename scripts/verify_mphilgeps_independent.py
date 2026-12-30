#!/usr/bin/env python3
"""scripts/verify_mphilgeps_independent.py v0.1.0 — independent re-derivation
verifier for the mPhilGEPS artifact (D41).

Deliberately DIFFERENT code path from the producer (scripts/import_mphilgeps.py
v0.2.0): this verifier does NOT import the adapter. It re-parses the pinned raw
CSV with its own streaming logic, its own normalization, its own scope matching,
and its own vocabulary/numeric validation, then compares every re-derived value
against the committed artifact field-by-field. Shared code would mean shared
bugs; independence is the point (same pattern as D32/D36 verifiers).

Checks (each recorded; overall PASS only if all pass):
  pin:file_sha256_bytes      raw file == manifest pin == artifact provenance
  pin:header_line            raw first-line sha256 == manifest == artifact
  header:structure           45 columns; duplicate 'Item/Lot Name' at 21 and 30
  rows:total                 re-derived == artifact == manifest observation
  rows:status_counts         re-derived Counter == artifact (exact)
  rows:lot_type_counts       re-derived Counter == artifact (exact)
  scope:city_lgu             re-derived exact-PE count == artifact (0 genuine)
  scope:location             re-derived exact-city count == artifact (31 genuine)
  scope:both                 re-derived overlap == artifact
  scope:selected_union       re-derived selected == artifact union == len(rows)
  scope:near_match_pe        re-derived near-match Counter == artifact
  rows:selected_fields       every artifact selected row re-derived field-exact
  vocab:per_row_status       every row status within the artifact's observed set
  numeric:columns            every non-empty abc/item_budget/contract_amount parses
  identity:artifact_sums     artifact's own identity claims re-computed
  artifact:status_form       status REVIEW + reason + resolution_effect "none"

Exit codes: 0 = PASS (all checks pass); 2 = FAIL (any check fails); 1 = usage/IO.

Usage:
  python3 scripts/verify_mphilgeps_independent.py \
      --artifact rise-frontend/public/data/mphilgeps-batac.json \
      --data-dir /tmp/mphilgeps-raw [--report /tmp/verify-mphil-report.json]
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "scripts" / "mphilgeps-source-manifest.json"
DEFAULT_ARTIFACT = ROOT / "rise-frontend" / "public" / "data" / "mphilgeps-batac.json"

VERIFIER_VERSION = "0.1.0"
# Independent copies of the pinned match rules (display form; matching is
# casefold equality). The verifier does not import the producer's constants.
CITY_PE_RULE = "city of batac, ilocos norte"
CITY_NAME_RULE = "batac"
# Canonical null-marker vocabulary (re-declared independently; clean() maps
# these to null — never zero, never a parse failure).
NULL_VALUES = {"", "NULL", "null", "None", "N/A", "NA", "-"}
NUMERIC_FIELDS = ("abc", "item_budget", "contract_amount")
# Positional indices in the mPhilGEPS 45-column schema (re-declared here
# independently; the header structure check below verifies them against the
# raw file rather than trusting this list).
IDX_PE, IDX_CITY, IDX_BID_STATUS, IDX_LOT_TYPE = 0, 3, 26, 19
IDX_ABC, IDX_ITEM_BUDGET, IDX_CONTRACT = 14, 25, 33
DUPLICATE_NAME_INDICES = (21, 30)
EXPECTED_COLUMN_COUNT = 45
# Full expected header, re-declared independently (the pinned schema contract;
# the producer declares the same 45 names in its own tuple — two independent
# declarations of one contract, so drift between them is caught by tests).
EXPECTED_HEADER = (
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


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clean(v) -> str:
    """Independent clean: strip; canonical NULL_VALUES map to null ('')."""
    text = "" if v is None else str(v).strip()
    return "" if text in NULL_VALUES else text


def norm(v) -> str:
    """Independent normalization: clean + collapse internal whitespace + casefold."""
    return " ".join(clean(v).split()).casefold()


class Report:
    def __init__(self):
        self.checks = []

    def check(self, name, ok, detail):
        self.checks.append({"name": name, "status": "pass" if ok else "fail", "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")

    @property
    def ok(self):
        return all(c["status"] == "pass" for c in self.checks)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--artifact", default=str(DEFAULT_ARTIFACT))
    ap.add_argument("--data-dir", default="/tmp/mphilgeps-raw")
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    rep = Report()
    try:
        artifact = json.loads(Path(args.artifact).read_text(encoding="utf-8"))
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"FAIL: cannot load artifact/manifest: {exc}")
        return 1

    msource = manifest["sources"][0]
    doc = artifact["documents"][msource["key"]]
    asource = artifact["provenance"]["sources"][0]
    path = Path(args.data_dir) / msource["file"]

    # ---- 1. pins ----
    if not path.exists():
        print(f"FAIL: missing raw file {path}")
        return 2
    actual_sha = sha256_file(path)
    actual_bytes = path.stat().st_size
    rep.check("pin:file_sha256_bytes",
              actual_sha == msource["sha256"] == asource["sha256"]
              and actual_bytes == msource["bytes"] == asource["bytes"],
              f"file sha256 {actual_sha[:16]}… bytes {actual_bytes:,} == manifest == artifact provenance")

    with open(path, "rb") as fb:
        header_line = fb.read().split(b"\n")[0]
    header_sha = hashlib.sha256(header_line).hexdigest()
    rep.check("pin:header_line",
              header_sha == msource.get("header_line_sha256") == doc["source"].get("header_line_sha256"),
              f"header line sha256 {header_sha[:16]}… == manifest == artifact")

    # ---- 2. independent re-parse ----
    rows_total = 0
    rows_city = rows_location = rows_both = 0
    status_counts: Counter = Counter()
    lot_type_counts: Counter = Counter()
    near_match_pe: Counter = Counter()
    selected: dict[int, dict] = {}  # row_number -> key fields
    header = None
    vocab_seen: set[str] = set()
    numeric_failures = 0
    null_marker_cells: list[dict] = []
    malformed = 0

    with open(path, "r", newline="", encoding="utf-8-sig", errors="replace") as f:
        reader = csv.reader(f)
        try:
            header = next(reader)
        except StopIteration:
            print("FAIL: empty source")
            return 2
        for row_number, row in enumerate(reader, start=2):
            rows_total += 1
            if len(row) != len(header):
                malformed += 1
                continue
            pe = clean(row[IDX_PE])
            city = clean(row[IDX_CITY])
            status_raw = clean(row[IDX_BID_STATUS])
            status_norm = norm(status_raw)
            status_counts[status_norm or "(empty)"] += 1
            vocab_seen.add(status_norm)
            lot_type_counts[clean(row[IDX_LOT_TYPE]) or "(empty)"] += 1
            for name, idx in (("abc", IDX_ABC), ("item_budget", IDX_ITEM_BUDGET),
                              ("contract_amount", IDX_CONTRACT)):
                raw_cell = row[idx].strip()
                if raw_cell and raw_cell in NULL_VALUES:
                    # null marker: null, never zero, never a parse failure — but
                    # recorded as a data-quality observation (D41 finding)
                    null_marker_cells.append({"row": row_number, "field": name, "raw": raw_cell})
                    continue
                v = clean(row[idx]).replace(",", "").replace("₱", "")
                if v:
                    try:
                        Decimal(v)
                    except InvalidOperation:
                        numeric_failures += 1
            is_city = norm(pe) == CITY_PE_RULE
            is_location = norm(city) == CITY_NAME_RULE
            if is_city:
                rows_city += 1
            if is_location:
                rows_location += 1
            if is_city and is_location:
                rows_both += 1
            if "batac" in norm(pe) and not is_city:
                near_match_pe[pe] += 1
            if is_city or is_location:
                selected[row_number] = {
                    "pe": pe, "city": city, "bid_ref": clean(row[7]),
                    "title": clean(row[8]), "bid_status": status_raw,
                    "abc": clean(row[IDX_ABC]), "contract_amount": clean(row[IDX_CONTRACT]),
                }

    # ---- 3. header structure (independent full comparison) ----
    first_diff = next((i for i, (a, b) in enumerate(zip(header, EXPECTED_HEADER)) if a != b), None)
    rep.check("header:structure",
              tuple(header) == EXPECTED_HEADER,
              f"{len(header)} columns match the independently declared 45-column schema"
              + ("" if first_diff is None else f"; FIRST DIFF at index {first_diff}: "
                 f"{header[first_diff]!r} != {EXPECTED_HEADER[first_diff]!r}"))
    rep.check("rows:well_formed", malformed == 0,
              f"malformed rows (length != header): {malformed}")

    # ---- 4. re-derived counts vs artifact ----
    rep.check("rows:total",
              rows_total == doc["rows_total"] == msource.get("rows_total_observed"),
              f"re-derived {rows_total:,} == artifact {doc['rows_total']:,} == manifest observation")
    rep.check("rows:status_counts",
              dict(status_counts) == doc["status_counts"],
              f"re-derived {dict(status_counts)} == artifact")
    rep.check("rows:lot_type_counts",
              dict(lot_type_counts) == doc["lot_type_counts"],
              f"re-derived {dict(lot_type_counts)} == artifact")
    rep.check("scope:city_lgu",
              rows_city == doc["scope"]["city_lgu"]["rows"],
              f"re-derived exact-PE rows {rows_city} == artifact {doc['scope']['city_lgu']['rows']} "
              f"(extract-local observation; 0 ≠ 'no notices anywhere')")
    rep.check("scope:location",
              rows_location == doc["scope"]["location"]["rows"],
              f"re-derived exact-city rows {rows_location} == artifact {doc['scope']['location']['rows']}")
    rep.check("scope:both",
              rows_both == doc["scope"]["both"],
              f"re-derived overlap {rows_both} == artifact {doc['scope']['both']}")
    rep.check("scope:selected_union",
              len(selected) == doc["scope"]["selected_union"] == len(doc["selected_rows"]),
              f"re-derived selected {len(selected)} == artifact union {doc['scope']['selected_union']} "
              f"== materialized rows {len(doc['selected_rows'])}")
    rep.check("scope:near_match_pe",
              dict(near_match_pe) == doc["near_match_pe_observations"]["pe_counts"],
              f"re-derived near-match PEs {dict(near_match_pe)} == artifact")

    # ---- 5. selected rows field-exact ----
    mismatches = []
    for arow in doc["selected_rows"]:
        rn = arow["_row_number"]
        r = selected.get(rn)
        if r is None:
            mismatches.append(f"row {rn} missing in re-derivation")
            continue
        for field in ("pe", "city", "bid_ref", "title", "bid_status", "abc", "contract_amount"):
            if clean(arow.get(field, "")) != r[field]:
                mismatches.append(f"row {rn} field {field}: artifact {arow.get(field)!r} vs re-derived {r[field]!r}")
    extra = set(selected) - {r["_row_number"] for r in doc["selected_rows"]}
    if extra:
        mismatches.append(f"re-derived rows not in artifact: {sorted(extra)[:5]}")
    rep.check("rows:selected_fields",
              not mismatches,
              f"{len(doc['selected_rows'])} selected rows field-exact"
              + ("" if not mismatches else f"; MISMATCHES: {mismatches[:3]}"))

    # ---- 6. vocabulary + numeric validation against the artifact's observed set ----
    artifact_vocab = set(doc["status_counts"].keys())
    unknown = vocab_seen - artifact_vocab - {"(empty)"}
    rep.check("vocab:per_row_status",
              not unknown,
              f"every row status within the artifact's observed vocabulary"
              + ("" if not unknown else f"; UNKNOWN: {sorted(unknown)[:5]}"))
    rep.check("numeric:columns",
              numeric_failures == 0,
              f"non-parseable numeric cells (abc/item_budget/contract_amount, null markers excluded): "
              f"{numeric_failures}")
    # D41: NULL-marker observation — re-derived count must match the artifact's
    rep.check("numeric:null_marker_observation",
              len(null_marker_cells) == doc.get("null_marker_cells_observation", {}).get("count"),
              f"re-derived NULL-marker cells in numeric columns: {len(null_marker_cells)} "
              f"== artifact observation count "
              f"{doc.get('null_marker_cells_observation', {}).get('count')} "
              f"(null, never zero; recorded not gated)")

    # ---- 7. artifact's own identity claims re-computed ----
    sums_ok = (sum(doc["status_counts"].values()) == doc["rows_total"]
               and sum(doc["lot_type_counts"].values()) == doc["rows_total"]
               and doc["scope"]["selected_union"] == doc["scope"]["city_lgu"]["rows"]
               + doc["scope"]["location"]["rows"] - doc["scope"]["both"])
    rep.check("identity:artifact_sums", sums_ok,
              "artifact status/lot-type sums and selected-union identity re-computed from artifact fields")
    artifact_checks_ok = all(c["status"] == "PASS" for c in doc["identities"] if c.get("gated"))
    rep.check("identity:artifact_checks_claimed_pass", artifact_checks_ok,
              f"all gated identity checks in the artifact claim PASS ({len(doc['identities'])} checks)")

    # ---- 8. artifact status form + scope consistency (derivable, not hard-coded) ----
    status = artifact.get("status")
    rep.check("artifact:status_form",
              status in ("PASS", "REVIEW", "FAIL")
              and bool(artifact.get("status_reason"))
              and str(artifact.get("resolution_effect", "")).startswith("none"),
              f"status {status!r} in vocabulary with reason; resolution_effect 'none' binding "
              f"(no merge with the PhilGEPS 1.5 pilot)")
    # Fail-closed scope rule: an EMPTY city_lgu scope across all documents must
    # never present as PASS (complete). Derived from the artifact's own scope
    # fields, not hard-coded to one expected status.
    docs = artifact.get("documents", {})
    city_rows_total = sum(d.get("scope", {}).get("city_lgu", {}).get("rows", 0)
                          for d in docs.values())
    all_identities_pass = all(
        c["status"] == "PASS" for d in docs.values() for c in d.get("identities", []) if c.get("gated"))
    if city_rows_total == 0:
        scope_consistent = status in ("REVIEW", "FAIL")
        detail = (f"empty city_lgu scope across {len(docs)} document(s) -> status must be REVIEW/FAIL, "
                  f"got {status!r} (an empty scope never presents as complete)")
    else:
        scope_consistent = (status == "PASS") == all_identities_pass or status in ("REVIEW", "FAIL")
        detail = (f"city_lgu rows {city_rows_total} > 0; identities all pass={all_identities_pass}; "
                  f"status {status!r} consistent")
    rep.check("artifact:status_scope_consistency", scope_consistent, detail)

    ok = rep.ok
    if args.report:
        Path(args.report).write_text(json.dumps({
            "verifier": f"scripts/verify_mphilgeps_independent.py v{VERIFIER_VERSION}",
            "artifact": args.artifact,
            "data_dir": args.data_dir,
            "checks": rep.checks,
            "verdict": "PASS" if ok else "FAIL",
        }, indent=1) + "\n", encoding="utf-8")
    print(f"VERDICT: {'PASS' if ok else 'FAIL'} — {sum(1 for c in rep.checks if c['status']=='pass')}/"
          f"{len(rep.checks)} checks pass")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
