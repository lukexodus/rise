#!/usr/bin/env python3
"""Tests for scripts/verify_philgeps_raw.py (independent raw-CSV verifier).

Covers:
  * unit known-answer tests for the re-implemented primitives (cleaning,
    normalization, date aliases/identities, layout votes, title relations,
    union-find real-reference guard, component_identity hashing);
  * raw-reader tests for the current header-alias layout, the legacy
    positional TSV layout, the "legacy header but current rows" comma
    layout, and every tripwire (status, numeric budget, extra legacy
    values, mixed/ambiguous layout votes);
  * finding re-derivation tests (same-title exact-match gating,
    resolved-distinct via disjoint solicitations, different-date reasons,
    cross-title amount-signature findings, curated evidence);
  * notice/aggregate/gate known-answer tests (notice-level ABC never a row
    sum, ABC conflict values, award-grain and anonymous-line conflicts,
    aggregate completeness, withholding, contradictions, scope_failures
    labels, gate_for, manifest validation, check-triple gate logic);
  * end-to-end tests on a synthetic artifact + raw extracts proving the
    verifier PASSES consistent data and DETECTS: deleted findings (both
    copies and one copy only), fabricated findings, flipped gated flags,
    forged audit-row values behind locators, broken locators, tampered
    source SHA/row counts, duplicate notice IDs, unrecognized source
    shapes, mutated notice amounts (the reviewer's abc_php=1 class),
    mutated contract amounts, line-item variants, aggregate totals,
    grouped rows, status counts, top_notices, grouping_audit stats, gate
    statuses, provenance status, check statuses, source deletion,
    regenerated subsets, manifest hash mismatches, missing manifests and
    subset pins — plus gate-hiding attempts for award-grain,
    anonymous-line and ABC-conflict gate inputs;
  * real-artifact tests (provisioned mode only) including the reviewer's
    exact mutation (notice philgeps-0334854ecb458b0e9f2d4767 abc_php=1),
    real source deletion, a real regenerated subset and the reviewer's
    deletion-attack artifact;
  * turn-4 boundary fixtures: complete source-object presence comparison
    (system/url/download_url text injection, non-HTTPS and null urls, extra
    and deleted source fields, manifest id/system tamper), the
    location_context.notices publication-shape invariant (null injection,
    amount-bearing payload, key deletion under a "null" pin, missing pin),
    and per-entry amount_provenance (missing, unknown, coordinated re-pin
    and deletion, allowed-set tamper) — plus the same mutations against the
    real artifact in provisioned mode.

CI wiring (review Task D): synthetic tests ALWAYS run and need no artifact
or raw data. Real-artifact tests run ONLY when explicitly provisioned:
RISE_PHILGEPS_RAW_REAL=1 AND RISE_PHILGEPS_JSON AND RISE_PHILGEPS_DATA_DIR
all set with the files present; otherwise they skip with a printed reason.
Explicitly requesting real mode (RISE_PHILGEPS_RAW_REAL=1) without
provisioning FAILS at import (SystemExit, exit 1), never silently skips.
The ordinary build runs only the synthetic suite; a separate manually
dispatched provisioned workflow runs the real gate.

Run:  python scripts/test_verify_philgeps_raw.py -v
      RISE_PHILGEPS_RAW_REAL=1 RISE_PHILGEPS_JSON=/tmp/philgeps-full-v18.json \
          RISE_PHILGEPS_DATA_DIR=/tmp python scripts/test_verify_philgeps_raw.py -v
"""
from __future__ import annotations

import contextlib
import copy
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_philgeps_raw as V  # noqa: E402  (the verifier under test; never the importer)
import download_philgeps_sources as DL  # noqa: E402  (Task E provisioning helper under test)

CITY_PE = "CITY OF BATAC, ILOCOS NORTE"

# v0.6.4-style audit fields including locators.
AUDIT_FIELDS = [
    "pe", "title", "line_item_no", "quantity", "uom", "abc", "item_budget",
    "contract_amount", "award_date", "awardee", "item_name", "published_date",
    "bid_ref", "award_ref", "solicitation_no", "delivery_location", "category",
    "classification", "procurement_mode", "_source_key", "_row_number",
]

CURRENT_HEADER = [
    "Procuring Entity (PE)", "Region", "Province", "City/Municipality", "Government Branch",
    "PE Organization Type", "PE Organization Type (Grouped)", "Bid Reference No.",
    "Solicitation No.", "Notice Title", "Classification", "Procurement Mode",
    "Procurement Category", "Source of Funds", "Funding Instrument",
    "Applicable Procurement Rules", "Approved Budget of the Contract", "Published Date",
    "Closing Date", "Area of Delivery/Project Location", "Delivery Period", "Line Item No",
    "Item Name", "Item Description", "Quantity", "UOM", "Item Budget", "Bid Notice Status",
    "Award Reference No.", "Award Title", "UNSPSC Code", "UNSPSC Description",
    "Published Date(Award)", "Award Date", "Contract Amount", "Award Notice Status",
    "Notice to Proceed Date", "Contract Effectivity Date", "Contract End Date",
    "Awardee OrgID", "Awardee Organization Name", "Country of Awardee", "Region of Awardee",
    "Province of Awardee", "City/Municipality of Awardee", "Awardee Size",
    "Awardee Joint Venture",
]

# 2025-style header: contains "Calendar Type", no "Solicitation No.".
LEGACY_HEADER = [
    "Procuring Entity (PE)", "Region", "Province", "City/Municipality", "Government Branch",
    "PE Organization Type", "PE Organization Type (Grouped)", "Bid Reference No.",
    "Notice Title", "Classification", "Procurement Mode", "Business Category",
    "Funding Source", "Funding Instrument", "Trade Agreement",
    "Approved Budget of the Contract", "Published Date", "Closing Date", "Area of Delivery",
    "Contract Duration", "Calendar Type", "Line Item No", "Item Name", "Item Description",
    "Quantity", "UOM", "Item Budget", "Bid Notice Status", "Award Reference No.",
    "Award Title", "UNSPSC Code", "UNSPSC Description", "Published Date(Award)",
    "Award Date", "Contract Amount", "Award Notice Status", "Notice to Proceed Date",
    "Contract Effectivity Date", "Contract End Date", "Awardee Organization Name",
    "Country of Awardee", "Region of Awardee", "Province of Awardee",
    "City/Municipality of Awardee", "Awardee Size", "Awardee Joint Venture",
]


def current_row(**overrides):
    """One row for the 47-column current layout (header order)."""
    values = {
        "pe": CITY_PE, "region": "Region I", "province": "Ilocos Norte", "city": "Batac",
        "branch": "Executive", "org": "LGU", "org_group": "Local Government Units (LGU)",
        "bid_ref": "0", "solicitation": "", "title": "", "classification": "Goods",
        "mode": "Public Bidding", "category": "Food Stuff", "funds": "GOP",
        "instrument": "GAA", "rules": "IRR", "abc": "", "published": "",
        "closing": "", "delivery": "Batac", "duration": "30 days", "line": "1",
        "item": "", "description": "", "quantity": "", "uom": "",
        "budget": "", "status": "Awarded", "award_ref": "", "award_title": "",
        "unspsc": "", "unspsc_desc": "", "award_published": "", "award_date": "",
        "contract": "", "award_status": "", "ntp": "", "effectivity": "", "end": "",
        "awardee_org": "", "awardee": "", "country": "Philippines",
        "awardee_region": "", "awardee_province": "", "awardee_city": "",
        "awardee_size": "", "jv": "",
    }
    values.update(overrides)
    return [values[key] for key in [
        "pe", "region", "province", "city", "branch", "org", "org_group", "bid_ref",
        "solicitation", "title", "classification", "mode", "category", "funds",
        "instrument", "rules", "abc", "published", "closing", "delivery", "duration",
        "line", "item", "description", "quantity", "uom", "budget", "status",
        "award_ref", "award_title", "unspsc", "unspsc_desc", "award_published",
        "award_date", "contract", "award_status", "ntp", "effectivity", "end",
        "awardee_org", "awardee", "country", "awardee_region", "awardee_province",
        "awardee_city", "awardee_size", "jv",
    ]]


def legacy_row(**overrides):
    """One row for the shifted legacy layout: 45 positional values, NO
    Calendar Type value (header has 46 columns)."""
    values = {
        "pe": CITY_PE, "region": "Region I", "province": "Ilocos Norte", "city": "Batac",
        "branch": "Executive", "org": "LGU", "org_group": "Local Government Units (LGU)",
        "bid_ref": "0", "title": "", "classification": "Goods", "mode": "Public Bidding",
        "category": "Food Stuff", "funds": "GOP", "instrument": "GAA", "rules": "IRR",
        "abc": "", "published": "", "closing": "", "delivery": "Batac", "duration": "",
        "line": "1", "item": "", "description": "", "quantity": "", "uom": "",
        "budget": "", "status": "Active", "award_ref": "", "award_title": "",
        "unspsc": "", "unspsc_desc": "", "award_published": "", "award_date": "",
        "contract": "", "award_status": "", "ntp": "", "effectivity": "", "end": "",
        "awardee": "", "country": "Philippines", "awardee_region": "",
        "awardee_province": "", "awardee_city": "", "awardee_size": "", "jv": "",
    }
    values.update(overrides)
    return [values[key] for key in [
        "pe", "region", "province", "city", "branch", "org", "org_group", "bid_ref",
        "title", "classification", "mode", "category", "funds", "instrument", "rules",
        "abc", "published", "closing", "delivery", "duration", "line", "item",
        "description", "quantity", "uom", "budget", "status", "award_ref", "award_title",
        "unspsc", "unspsc_desc", "award_published", "award_date", "contract",
        "award_status", "ntp", "effectivity", "end", "awardee", "country",
        "awardee_region", "awardee_province", "awardee_city", "awardee_size", "jv",
    ]]


def write_csv(path: Path, header: list[str], rows: list[list[str]], delimiter: str = ",") -> None:
    import csv as _csv
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = _csv.writer(handle, delimiter=delimiter)
        writer.writerow(header)
        writer.writerows(rows)


def make_row(**overrides):
    """A canonical row dict (as produced by read_source) for derivation tests."""
    row = {field: "" for field in V.CANONICAL_FIELDS}
    row.update({
        "pe": CITY_PE, "city": "Batac", "bid_ref": "0", "title": "Purchase of Rice",
        "classification": "Goods", "procurement_mode": "Public Bidding",
        "category": "Food Stuff", "abc": "100000.00", "published_date": "15/01/2025",
        "delivery_location": "Batac", "line_item_no": "1", "item_name": "Rice",
        "quantity": "10", "uom": "kg", "item_budget": "100000.00", "bid_status": "Awarded",
        "_source_key": "synth", "_row_number": 2, "_period": "2025-Q1",
    })
    row.update(overrides)
    return row


def no_curated(left_info, right_info, left_id, right_id):
    return False


# --- CI / real-artifact wiring (review Task D) -------------------------------
# Synthetic tests ALWAYS run and need no artifact or raw data. Real-artifact
# tests run ONLY in the explicitly provisioned mode: RISE_PHILGEPS_RAW_REAL=1
# AND RISE_PHILGEPS_JSON AND RISE_PHILGEPS_DATA_DIR all set with the files
# present; otherwise they skip with a clear printed reason. Explicitly
# requesting real mode without provisioning FAILS at import (exit 1), never
# silently skips. The ordinary build runs only the synthetic suite; the
# provisioned workflow runs the real gate.
REAL_MODE_REQUESTED = os.environ.get("RISE_PHILGEPS_RAW_REAL") == "1"
JSON_PATH = Path(os.environ["RISE_PHILGEPS_JSON"]) if os.environ.get("RISE_PHILGEPS_JSON") else None
DATA_DIR = Path(os.environ["RISE_PHILGEPS_DATA_DIR"]) if os.environ.get("RISE_PHILGEPS_DATA_DIR") else None


def real_mode_problem():
    """None when real mode is fully provisioned, else a human-readable reason."""
    if JSON_PATH is None:
        return "RISE_PHILGEPS_JSON is not set"
    if DATA_DIR is None:
        return "RISE_PHILGEPS_DATA_DIR is not set"
    if not JSON_PATH.exists():
        return f"artifact missing: {JSON_PATH}"
    try:
        data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return f"artifact unreadable: {exc}"
    sources = (data.get("provenance") or {}).get("sources") or []
    if not sources:
        return "artifact lists no sources"
    missing = [str(s.get("file")) for s in sources
               if not (DATA_DIR / str(s.get("file"))).exists()]
    if missing:
        return f"raw extracts missing under {DATA_DIR}: {missing[:3]}"
    return None


if REAL_MODE_REQUESTED:
    _problem = real_mode_problem()
    if _problem:
        raise SystemExit(f"RISE_PHILGEPS_RAW_REAL=1 requested but real mode is not provisioned: {_problem}")
    REAL_MODE_AVAILABLE = True
    REAL_SKIP_REASON = ""
else:
    REAL_MODE_AVAILABLE = False
    REAL_SKIP_REASON = ("real-artifact tests run only when provisioned: set RISE_PHILGEPS_RAW_REAL=1 "
                        "with RISE_PHILGEPS_JSON and RISE_PHILGEPS_DATA_DIR (separate manually-dispatched "
                        "workflow); skipping")
    print(f"[info] {REAL_SKIP_REASON}")


# Synthetic curated identity_evidence entry for fixture coverage (turn 4
# Task 3). resolution="unresolved" so make_curated_checker ignores it and it
# can never affect finding derivation; references/notice_ids match nothing.
SYNTH_IE_ENTRY = {
    "references": ["900001", "900002"],
    "notice_ids": ["philgeps-synthetic00000000000001", "philgeps-synthetic00000000000002"],
    "amount_provenance": "philgeps_notice_review",
    "pe": "SYNTHETIC PE",
    "checked_at_utc": "2026-01-01",
    "urls": ["https://example.invalid/notice/900001", "https://example.invalid/notice/900002"],
    "observation": "Synthetic curated note for fixture coverage (not a real record).",
    "conclusion": "Synthetic conclusion; resolution is unresolved so it never affects grouping.",
    "resolution": "unresolved",
}
SYNTH_ALLOWED_AP = ["philgeps_notice_review", "signed_lgu_documents"]


def synth_source_meta(key, period, file_name):
    """Complete reviewed source metadata for a synthetic extract (turn 4
    Task 1 shape: system/id/url/download_url pinned, HTTPS, id embedded)."""
    drive_id = "synth" + key.replace("-", "") + "0" * 20
    return {
        "key": key, "period": period, "file": file_name,
        "system": "PhilGEPS 1.5 (synthetic)",
        "id": drive_id,
        "url": f"https://drive.google.com/uc?export=download&id={drive_id}",
        "download_url": (f"https://drive.usercontent.google.com/download?id={drive_id}"
                         f"&export=download&confirm=t"),
    }


def assemble_artifact(sources_meta, parsed, keys, audit_fields=AUDIT_FIELDS):
    """Assemble a complete artifact from raw parses, mirroring the documented
    output assembly with the verifier's OWN re-derivation functions (never the
    importer). `keys` selects which sources the artifact lists; the returned
    manifest always pins ALL configured sources."""
    selected = [dict(s) for s in sources_meta if s["key"] in keys]
    order = [s["key"] for s in selected]
    scoped = {key: parsed[key]["scoped_rows"] for key in order}
    scope_rows = {
        "city_lgu": [r for key in order for r in scoped[key]
                     if V.normalized(r["pe"]) == V.SCOPE_CITY_PE],
        "location_context": [r for key in order for r in scoped[key]
                             if V.normalized(r["city"]) == V.SCOPE_LOCATION_CITY],
    }
    artifact = {
        "provenance": {
            "generator": "synthetic fixture",
            # the importer does not publish the Drive "id" in provenance.sources;
            # the manifest pins it and the verifier checks it via the URLs
            "sources": [{k: v for k, v in s.items() if k != "id"} for s in selected],
            "audit_row_fields": list(audit_fields),
            "identity_evidence": [dict(SYNTH_IE_ENTRY)],
            "grouping_audit": {},
        },
        "coverage": {},
        "city_lgu": {},
        "location_context": {},
    }
    scope_derived = {}
    for scope in ("city_lgu", "location_context"):
        built = V.build_scope(scope_rows[scope], audit_fields, no_curated)
        agg = V.derive_aggregate(built["notices"], include_notices=(scope == "city_lgu"))
        failures = V.scope_failures(built["stats"], agg)
        unresolved = agg["abc_unresolved_count"]
        gate = V.gate_for(failures, unresolved)
        agg["gate_status"] = gate
        agg["gate_failures"] = failures
        agg["gate_reviews"] = ([f"{unresolved} notices in unresolved reconciliation pairs; "
                                f"complete headlines blocked"] if unresolved else [])
        if gate != "PASS":
            V.withhold_totals(agg)
        agg["reconciliation_findings"] = built["findings"]
        artifact[scope] = agg
        artifact["provenance"]["grouping_audit"][scope] = {
            k: v for k, v in built["stats"].items() if k != "cross_group_samples"}
        scope_derived[scope] = {"agg": agg, "stats": built["stats"], "gate": gate,
                                "failures": failures, "unresolved": unresolved,
                                "notices": built["notices"], "findings": built["findings"]}
    expectations = V.derive_provenance_expectations(scope_derived)
    rendered = V.derive_rendered_text(scope_derived, expectations, selected)
    artifact["provenance"]["status"] = expectations["status"]
    artifact["provenance"]["review_required"] = expectations["review_required"]
    artifact["provenance"]["checks"] = [
        {"name": name, "status": status, "gated": gated,
         "detail": rendered["check_details"][name]}
        for name, status, gated in expectations["triples"]]
    artifact["provenance"]["caveats"] = rendered["caveats"]
    artifact["provenance"]["source_page"] = rendered["source_page"]
    artifact["provenance"]["source_page_data_as_of"] = rendered["source_page_data_as_of"]
    artifact["provenance"]["generator"] = "scripts/import_philgeps.py v0.0.0-synthetic"
    artifact["provenance"]["accessed_at_utc"] = "2026-01-01T00:00:00+00:00"
    artifact["provenance"]["identity_evidence"] = [dict(SYNTH_IE_ENTRY)]
    for scope in ("city_lgu", "location_context"):
        artifact[scope]["abc_basis"] = rendered["abc_basis"]
        artifact[scope]["contract_basis"] = rendered["contract_basis"]
        artifact[scope]["scope_caveat"] = rendered["scope_caveat"][scope]
    artifact["coverage"] = {
        "periods": [s["period"] for s in selected],
        "source_count": len(selected),
        "q4_2026_included": any(s["period"] == "2026-Q4" for s in selected),
    }
    manifest = {
        "manifest_version": 2,
        "sources": [
            {f: s[f] for f in ("key", "period", "system", "file", "id", "url",
                               "download_url", "sha256", "bytes")}
            for s in sources_meta
        ],
        "identity_evidence": dict(
            V.identity_evidence_pin([dict(SYNTH_IE_ENTRY)], SYNTH_ALLOWED_AP),
            policy="synthetic fixture pin"),
        "scope_publication_pins": {
            "location_context.notices": "null",
            "policy": "synthetic fixture pin (mirrors importer v0.6.8: key present, value null)",
        },
    }
    return artifact, manifest, scope_derived


class NoticeAggregateGateTests(unittest.TestCase):
    """Known-answer tests for the notice/aggregate/gate re-derivation (Tasks A/B)."""

    def test_json_number(self):
        self.assertIsNone(V.json_number(None))
        self.assertEqual(V.json_number(Decimal("100000.00")), 100000)
        self.assertIsInstance(V.json_number(Decimal("100000.00")), int)
        self.assertEqual(V.json_number(Decimal("43876.64")), 43876.64)
        self.assertIsInstance(V.json_number(Decimal("43876.64")), float)
        self.assertEqual(V.json_number(Decimal("0")), 0)

    def test_scope_failures_labels_and_order(self):
        stats = {k: 0 for k in V.GROUPING_AUDIT_SCALAR_STATS}
        agg = {"abc_missing_count": 0, "abc_conflict_count": 0}
        self.assertEqual(V.scope_failures(stats, agg), [])
        stats["award_grain_conflicts"] = 2
        self.assertEqual(V.scope_failures(stats, agg),
                         ["multi-award components without consistent real bid references"])
        stats["award_grain_conflicts"] = 0
        agg["abc_conflict_count"] = 1
        self.assertEqual(V.scope_failures(stats, agg), ["missing or conflicting ABC"])
        stats["incomplete_keys"] = 1
        stats["cross_group_duplicates"] = 3
        self.assertEqual(V.scope_failures(stats, agg),
                         ["incomplete notice keys", "cross-group duplicate suspects",
                          "missing or conflicting ABC"])

    def test_gate_for(self):
        self.assertEqual(V.gate_for([], 0), "PASS")
        self.assertEqual(V.gate_for([], 5), "REVIEW")
        self.assertEqual(V.gate_for(["x"], 0), "FAIL")
        self.assertEqual(V.gate_for(["x"], 5), "FAIL")

    def test_withhold_totals(self):
        agg = {"abc_total_php": 5, "abc_total_status": "complete", "contract_total_php": 3,
               "contract_total_status": "complete",
               "by_period": [{"period": "2025-Q1", "abc_php": 5, "abc_complete": True,
                              "abc_withheld": False}],
               "by_classification": [], "by_procurement_mode": [], "by_source_of_funds": [],
               "by_procuring_entity": [], "top_notices": [{"id": "x"}], "top_notices_withheld": False}
        V.withhold_totals(agg)
        self.assertIsNone(agg["abc_total_php"])
        self.assertEqual(agg["abc_total_status"], "withheld")
        self.assertIsNone(agg["contract_total_php"])
        self.assertEqual(agg["contract_total_status"], "withheld")
        self.assertIsNone(agg["by_period"][0]["abc_php"])
        self.assertFalse(agg["by_period"][0]["abc_complete"])
        self.assertTrue(agg["by_period"][0]["abc_withheld"])
        self.assertEqual(agg["top_notices"], [])
        self.assertTrue(agg["top_notices_withheld"])

    def test_output_contradictions(self):
        passing = {"gate_status": "PASS", "abc_total_php": 1, "abc_total_status": "complete"}
        self.assertEqual(V.output_contradictions(passing), [])
        withheld = {"gate_status": "FAIL", "abc_total_php": None, "abc_total_status": "withheld",
                    "contract_total_php": None, "contract_total_status": "withheld",
                    "by_period": [{"period": "p", "abc_php": None, "abc_complete": False,
                                   "abc_withheld": True}],
                    "by_classification": [], "by_procurement_mode": [], "by_source_of_funds": [],
                    "by_procuring_entity": [], "top_notices": [], "top_notices_withheld": True}
        self.assertEqual(V.output_contradictions(withheld), [])
        leaked = dict(withheld)
        leaked["abc_total_php"] = 99
        self.assertIn("ABC headline is not withheld", V.output_contradictions(leaked))
        leaked2 = dict(withheld)
        leaked2["top_notices"] = [{"id": "x"}]
        self.assertIn("top-notices ranking is not withheld", V.output_contradictions(leaked2))

    def test_build_scope_notice_amounts_never_row_sums(self):
        row_a = make_row(bid_ref="1", solicitation_no="SOL-1", abc="1000.00", item_budget="600.00",
                         contract_amount="900.00", award_date="20/01/2025", award_ref="A-1",
                         awardee="X", line_item_no="1", _row_number=2)
        row_b = make_row(bid_ref="1", solicitation_no="SOL-1", abc="1000.00", item_budget="400.00",
                         contract_amount="900.00", award_date="20/01/2025", award_ref="A-1",
                         awardee="X", line_item_no="2", _row_number=3)
        built = V.build_scope([row_a, row_b], AUDIT_FIELDS, no_curated)
        self.assertEqual(len(built["components"]), 1)
        notice = built["notices"][0]
        self.assertEqual(notice["abc_status"], "ok")
        self.assertEqual(notice["abc_php"], 1000)  # notice-level ABC, NOT the 2000 row sum
        self.assertEqual(notice["contract_status"], "ok")
        self.assertEqual(notice["contract_amount_php"], 900)
        self.assertEqual(notice["line_item_count"], 2)
        self.assertEqual(notice["source_row_count"], 2)
        self.assertEqual(notice["item_budget_total_php"], 1000)  # 600 + 400 across two lines
        self.assertEqual(notice["item_budget_total_status"], "ok")
        self.assertTrue(notice["award_data_present"])
        self.assertEqual(notice["award_grain_status"], "single_award")
        self.assertEqual(notice["reconciliation_status"], "clear")
        self.assertEqual(built["stats"]["cross_group_duplicates"], 0)
        # line items carry amounts, periods and source keys
        item = notice["line_items"][0]
        self.assertIn("item_budget_php", item)
        self.assertIn("contract_amount_php", item)
        self.assertEqual(item["periods"], ["2025-Q1"])
        self.assertEqual(item["source_keys"], ["synth"])
        self.assertEqual(item["variant_count"], 1)
        self.assertEqual(len(item["variants"]), 1)

    def test_build_scope_abc_conflict_never_sums(self):
        row_a = make_row(bid_ref="1", abc="1000.00", line_item_no="1", _row_number=2)
        row_b = make_row(bid_ref="1", abc="2000.00", line_item_no="2", _row_number=3)
        built = V.build_scope([row_a, row_b], AUDIT_FIELDS, no_curated)
        notice = built["notices"][0]
        self.assertEqual(notice["abc_status"], "conflict")
        self.assertIsNone(notice["abc_php"])
        self.assertEqual(notice["abc_conflict_values_php"], [1000, 2000])

    def test_build_scope_award_grain_conflict(self):
        common = dict(bid_ref="0", solicitation_no="SOL-X", title="Gated Purchase",
                      published_date="15/01/2025", abc="1000.00", item_budget="1000.00",
                      contract_amount="900.00", award_date="20/01/2025", awardee="X",
                      line_item_no="1", item_name="Rice", quantity="1", uom="kg")
        row_a = make_row(award_ref="A-1", _row_number=2, **common)
        row_b = make_row(award_ref="A-2", _row_number=3, **common)
        built = V.build_scope([row_a, row_b], AUDIT_FIELDS, no_curated)
        self.assertEqual(len(built["components"]), 1)  # unioned via shared metadata identifier
        notice = built["notices"][0]
        self.assertEqual(notice["award_reference_nos"], ["A-1", "A-2"])
        self.assertTrue(notice["award_grain_conflict"])
        self.assertEqual(notice["award_grain_status"], "multi_award")
        self.assertEqual(notice["contract_status"], "multi_award")
        self.assertEqual(built["stats"]["award_grain_conflicts"], 1)
        self.assertEqual(built["stats"]["multi_award_components"], 1)

    def test_build_scope_anonymous_line_conflict(self):
        row_a = make_row(bid_ref="5001", line_item_no="", item_name="Rice", quantity="1", uom="kg",
                         item_budget="100.00", abc="100.00", _row_number=2)
        row_b = make_row(bid_ref="5001", line_item_no="", item_name="Corn", quantity="2", uom="bag",
                         item_budget="200.00", abc="100.00", _row_number=3)
        built = V.build_scope([row_a, row_b], AUDIT_FIELDS, no_curated)
        notice = built["notices"][0]
        self.assertTrue(notice["anonymous_line_conflict"])
        self.assertIsNone(notice["item_budget_total_php"])
        self.assertEqual(notice["item_budget_total_status"], "conflict")
        self.assertIsNone(notice["item_budget_available_total_php"])
        self.assertEqual(built["stats"]["anonymous_line_conflicts"], 1)

    def test_derive_aggregate_counts_and_completeness(self):
        def notice(nid, abc_status, abc, recon):
            return {"id": nid, "abc_status": abc_status, "abc_php": abc,
                    "reconciliation_status": recon, "contract_status": "missing",
                    "contract_amount_php": None, "award_data_present": False,
                    "bid_notice_status": "Awarded", "period": "2025-Q1", "source_row_count": 1,
                    "line_item_count": 1, "duplicate_row_count": 0, "line_variant_count": 0,
                    "classification": "Goods", "procurement_mode": "Bid", "source_of_funds": "GOP",
                    "pe": "PE", "title": nid, "published_date_raw": "",
                    "award_grain_status": "no_award_data", "awardees": [], "source_keys": []}

        notices = [notice("a", "ok", 100, "clear"), notice("b", "missing", None, "clear"),
                   notice("c", "ok", 50, "unresolved")]
        agg = V.derive_aggregate(notices, include_notices=False)
        self.assertEqual(agg["notice_count"], 3)
        self.assertEqual(agg["abc_missing_count"], 1)
        self.assertEqual(agg["abc_unresolved_count"], 1)
        self.assertEqual(agg["abc_available_total_php"], 150)
        self.assertIsNone(agg["abc_total_php"])  # not complete: missing + unresolved
        self.assertEqual(agg["abc_total_status"], "incomplete")
        self.assertEqual(agg["status_counts"], [{"name": "Awarded", "count": 3}])
        row = agg["by_period"][0]
        self.assertEqual(row["notice_count"], 3)
        self.assertEqual(row["abc_available_php"], 150)
        self.assertIsNone(row["abc_php"])  # group incomplete
        self.assertFalse(row["abc_complete"])
        self.assertEqual(agg["contract_total_status"], "no_award_data")

    def test_load_source_manifest_validation(self):
        def entry(**over):
            e = {"key": "a", "period": "P", "system": "PhilGEPS 1.5", "file": "f",
                 "id": "id-a",
                 "url": "https://drive.google.com/uc?export=download&id=id-a",
                 "download_url": ("https://drive.usercontent.google.com/download?id=id-a"
                                  "&export=download&confirm=t"),
                 "sha256": "0" * 64, "bytes": 1}
            e.update(over)
            return e

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.json"
            path.write_text(json.dumps({"sources": [entry()]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["error"])
            self.assertEqual(len(doc["sources"]), 1)
            # missing identity_evidence / scope_publication_pins sections are not
            # load errors; verify() fails those pin checks separately (fail closed)
            self.assertIsNone(doc["identity_evidence"])
            self.assertIsNone(doc["scope_publication_pins"])
            path.write_text(json.dumps({"sources": [entry(sha256="xyz")]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("sha256", doc["error"])
            doc = V.load_source_manifest(Path(tmp) / "missing.json")
            self.assertIsNone(doc["sources"])
            self.assertIsNotNone(doc["error"])
            path.write_text(json.dumps({"sources": [entry(),
                                                    entry(period="Q", file="g",
                                                          sha256="1" * 64, bytes=2)]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("duplicate", doc["error"])
            # malformed identity_evidence section is a load error
            path.write_text(json.dumps({
                "sources": [entry()],
                "identity_evidence": {"entries": "not-a-list",
                                      "canonical_json_sha256": "0" * 64}}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("identity_evidence", doc["error"])
            # turn 4 Task 1: non-HTTPS url is rejected
            path.write_text(json.dumps({"sources": [
                entry(url="http://drive.google.com/uc?export=download&id=id-a")]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("HTTPS", doc["error"])
            # turn 4 Task 1: pinned id not embedded in the URLs is rejected
            path.write_text(json.dumps({"sources": [entry(id="other-id")]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("embedded", doc["error"])
            # turn 4 Task 1: extra entry field is rejected (presence-aware pin)
            path.write_text(json.dumps({"sources": [entry(note="injected text")]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("extra", doc["error"])
            # turn 4 Task 1: missing pinned field is rejected
            missing_field = entry()
            del missing_field["system"]
            path.write_text(json.dumps({"sources": [missing_field]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("missing", doc["error"])
            # turn 4 Task 1: null metadata field is rejected
            path.write_text(json.dumps({"sources": [entry(system=None)]}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("non-empty strings", doc["error"])
            # turn 4 Task 2: scope publication pin validation
            path.write_text(json.dumps({
                "sources": [entry()],
                "scope_publication_pins": {"location_context.notices": "bogus"}}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["sources"])
            self.assertIn("location_context.notices", doc["error"])
            path.write_text(json.dumps({
                "sources": [entry()],
                "scope_publication_pins": {"location_context.notices": "null"}}))
            doc = V.load_source_manifest(path)
            self.assertIsNone(doc["error"])
            self.assertEqual(doc["scope_publication_pins"]["location_context.notices"], "null")

    def test_expected_check_triples_gate_logic(self):
        base = {"status": "PASS", "contradictions": [], "gate_statuses": {"PASS"},
                "incomplete_count": 0, "cross_group_count": 0, "id_collisions": 0,
                "identifier_conflicts": 0, "conflict_count": 0, "missing_abc_count": 0,
                "metadata_conflicts": 0, "award_grain_conflicts": 0,
                "anonymous_line_conflict_count": 0, "mixed_reference_components": 0,
                "cross_group_review": 0, "line_item_conflicts": 0, "delivery_variants": 0,
                "city_award_data_notice_count": 5, "city_notice_count": 5,
                "city_contract_total_status": "complete",
                "location_contract_total_status": "complete"}
        triples = {n: (s, g) for n, s, g in V.expected_check_triples(base)}
        self.assertEqual(triples["headline_completeness"], ("PASS", True))
        self.assertEqual(triples["contract_coverage"], ("PASS", False))
        self.assertEqual(triples["external_reconciliation"], ("REVIEW", False))
        self.assertEqual(triples["award_field_coverage"], ("PASS", False))
        bad = dict(base)
        bad["award_grain_conflicts"] = 1
        bad["status"] = "FAIL"
        bad["gate_statuses"] = {"FAIL"}
        # a FAIL gate withholds totals, so the contract statuses become "withheld"
        bad["city_contract_total_status"] = "withheld"
        bad["location_contract_total_status"] = "withheld"
        triples = {n: (s, g) for n, s, g in V.expected_check_triples(bad)}
        self.assertEqual(triples["award_grain_consistency"], ("FAIL", True))
        self.assertEqual(triples["headline_completeness"], ("FAIL", True))
        self.assertEqual(triples["contract_coverage"], ("FAIL", False))




class PrimitiveTests(unittest.TestCase):
    def test_cleaned_null_tokens_case_sensitive(self):
        self.assertEqual(V.cleaned(" NULL "), "")
        self.assertEqual(V.cleaned("null"), "")
        self.assertEqual(V.cleaned("None"), "")
        self.assertEqual(V.cleaned("N/A"), "")
        self.assertEqual(V.cleaned("NA"), "")
        self.assertEqual(V.cleaned("-"), "")
        self.assertEqual(V.cleaned(""), "")
        self.assertEqual(V.cleaned(None), "")
        # case-sensitive: "Null" is NOT a null token
        self.assertEqual(V.cleaned("Null"), "Null")
        self.assertEqual(V.cleaned("  keep me  "), "keep me")

    def test_normalized_collapses_and_casefolds(self):
        self.assertEqual(V.normalized("  City   of\tBatac "), "city of batac")
        self.assertEqual(V.normalized(None), "")
        self.assertEqual(V.normalized("NULL"), "")

    def test_decimal_or_none(self):
        self.assertEqual(V.decimal_or_none("1,234.56"), Decimal("1234.56"))
        self.assertEqual(V.decimal_or_none("₱500"), Decimal("500"))
        self.assertEqual(V.decimal_or_none("100000.00"), Decimal("100000.00"))
        self.assertIsNone(V.decimal_or_none("abc"))
        self.assertIsNone(V.decimal_or_none(""))
        self.assertIsNone(V.decimal_or_none("N/A"))
        self.assertIsNone(V.decimal_or_none(None))

    def test_date_aliases_unambiguous_day_first(self):
        self.assertEqual(V.date_aliases("23/01/2025"), {"23/01/2025", "2025-01-23"})
        self.assertEqual(V.date_identity("23/01/2025"), "2025-01-23")

    def test_date_aliases_ambiguous_keeps_multiple(self):
        aliases = V.date_aliases("01/02/2025")
        self.assertEqual(aliases, {"01/02/2025", "2025-01-02", "2025-02-01"})
        self.assertEqual(V.date_identity("01/02/2025"), "raw:01/02/2025")

    def test_date_aliases_iso_and_same_day_month(self):
        self.assertEqual(V.date_aliases("2025-01-23"), {"2025-01-23"})
        self.assertEqual(V.date_identity("2025-01-23"), "2025-01-23")
        self.assertEqual(V.date_identity("02/02/2025"), "2025-02-02")

    def test_date_aliases_empty_and_unparseable(self):
        self.assertEqual(V.date_aliases("NULL"), set())
        self.assertEqual(V.date_aliases(""), set())
        self.assertEqual(V.date_aliases("not a date"), {"not a date"})
        self.assertEqual(V.date_identity("not a date"), "raw:not a date")
        self.assertEqual(V.date_identity(""), "raw:")

    def test_date_aliases_invalid_day_dropped(self):
        # 31/02/2025: day/month gives Feb 31 (invalid); month/day gives month 31 (invalid)
        self.assertEqual(V.date_aliases("31/02/2025"), {"31/02/2025"})
        self.assertEqual(V.date_identity("31/02/2025"), "raw:31/02/2025")

    def test_vote_row_layout(self):
        row = [""] * 30
        row[26] = "Awarded"
        self.assertIs(V.vote_row_layout(row), True)
        row = [""] * 30
        row[27] = "awarded"
        self.assertIs(V.vote_row_layout(row), False)
        row = [""] * 30
        row[26] = "Awarded"
        row[27] = "Closed"
        self.assertIsNone(V.vote_row_layout(row))
        row = [""] * 30
        self.assertIsNone(V.vote_row_layout(row))
        self.assertIsNone(V.vote_row_layout(["x"] * 20))

    def test_title_relation(self):
        self.assertEqual(V.title_relation("", "x"), "missing")
        self.assertEqual(V.title_relation("abc", "abc"), "same")
        self.assertEqual(V.title_relation("purchase of rice", "purchase of rice sacks"), "substring")
        self.assertEqual(V.title_relation("purchase of rice", "purchase of white rice"), "similar")
        self.assertEqual(V.title_relation("purchase of rice", "construction of road"), "different")


class RawReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def read(self, name, header, rows, delimiter=",", key="k"):
        path = self.dir / name
        write_csv(path, header, rows, delimiter)
        return V.read_source({"key": key, "file": name}, self.dir)

    def test_current_layout_header_aliases(self):
        rows = [
            current_row(bid_ref="1001", solicitation="SOL-1", title="Purchase of Rice",
                        abc="100000.00", published="15/01/2025", item="Rice",
                        budget="100000.00", award_ref="A-1", award_date="20/01/2025",
                        contract="99000.00", awardee="RICEMILL CORP"),
            current_row(pe="OTHER AGENCY", city="Manila", bid_ref="7", title="Other",
                        status="Active"),
        ]
        result = self.read("cur.csv", CURRENT_HEADER, rows)
        self.assertEqual(result["delimiter"], ",")
        self.assertEqual(result["schema"], "current-header-aliases")
        self.assertEqual(result["rows_total"], 2)
        self.assertEqual(result["rows_city_lgu"], 1)
        self.assertEqual(result["rows_location"], 1)
        scoped = result["scoped_rows"]
        self.assertEqual(len(scoped), 1)
        record = scoped[0]
        self.assertEqual(record["pe"], CITY_PE)
        self.assertEqual(record["solicitation_no"], "SOL-1")
        self.assertEqual(record["bid_ref"], "1001")
        self.assertEqual(record["award_ref"], "A-1")
        self.assertEqual(record["_row_number"], 2)
        self.assertEqual(record["_source_key"], "k")

    def test_legacy_header_with_current_rows_uses_header_aliases(self):
        # 2025 Q1-Q3 shape: header has Calendar Type, rows DO carry the value,
        # so the status sits at index 27 and the header-alias mapping applies.
        rows = []
        for bid_ref, line in (("1001", "1"), ("1002", "2")):
            values = legacy_row(bid_ref=bid_ref, title="Purchase of Rice",
                                abc="100000.00", published="15/01/2025", line=line,
                                item="Rice", budget="100000.00", status="Awarded")
            values.insert(20, "Calendar")  # rows carry the Calendar Type value
            rows.append(values)
        result = self.read("q1.csv", LEGACY_HEADER, rows)
        self.assertEqual(result["schema"], "current-header-aliases")
        self.assertEqual(result["delimiter"], ",")
        scoped = result["scoped_rows"]
        self.assertEqual(len(scoped), 2)
        # fields after Calendar Type must not be shifted
        self.assertEqual(scoped[0]["line_item_no"], "1")
        self.assertEqual(scoped[1]["line_item_no"], "2")
        self.assertEqual(scoped[0]["item_name"], "Rice")
        self.assertEqual(scoped[0]["bid_status"], "Awarded")
        self.assertEqual(scoped[0]["solicitation_no"], "")  # no such column

    def test_legacy_tsv_positional_layout(self):
        rows = [
            legacy_row(bid_ref="0", title="Legacy Purchase of Fuel", abc="25000.00",
                       published="03/02/2025", line="1", item="Gasoline", quantity="5",
                       uom="liter", budget="25000.00", status="Active"),
            legacy_row(pe="BATAC NATIONAL HIGH SCHOOL", bid_ref="4001",
                       title="Legacy School Supplies", abc="10000.00",
                       published="04/02/2025", line="1", item="Paper", budget="10000.00",
                       status="Active"),
        ]
        result = self.read("leg.tsv", LEGACY_HEADER, rows, delimiter="\t")
        self.assertEqual(result["delimiter"], "\t")
        self.assertEqual(result["schema"], "legacy-tsv-2025-positional")
        self.assertEqual(result["rows_total"], 2)
        self.assertEqual(result["rows_city_lgu"], 1)
        self.assertEqual(result["rows_location"], 2)
        scoped = result["scoped_rows"]
        self.assertEqual(len(scoped), 2)
        first = scoped[0]
        # positional mapping: index 20 is the line item number, 26 the status
        self.assertEqual(first["line_item_no"], "1")
        self.assertEqual(first["item_name"], "Gasoline")
        self.assertEqual(first["item_budget"], "25000.00")
        self.assertEqual(first["bid_status"], "Active")
        self.assertEqual(first["solicitation_no"], "")  # legacy has no solicitation column
        self.assertEqual(first["awardee_org_id"], "")

    def test_status_tripwire_rejects_unknown_status(self):
        rows = [current_row(title="X", status="NotAStatus")]
        with self.assertRaises(V.SourceShapeError):
            self.read("bad_status.csv", CURRENT_HEADER, rows)

    def test_budget_tripwire_rejects_non_numeric(self):
        rows = [current_row(title="X", budget="not-a-number")]
        with self.assertRaises(V.SourceShapeError):
            self.read("bad_budget.csv", CURRENT_HEADER, rows)

    def test_malformed_row_too_many_columns(self):
        rows = [current_row(title="X") + ["extra"]]
        with self.assertRaises(V.SourceShapeError):
            self.read("wide.csv", CURRENT_HEADER, rows)

    def test_legacy_extra_values_rejected(self):
        rows = [legacy_row(title="X") + ["unexpected"]]
        with self.assertRaises(V.SourceShapeError):
            self.read("legacy_extra.tsv", LEGACY_HEADER, rows, delimiter="\t")

    def test_mixed_layout_votes_rejected(self):
        shifted = legacy_row(title="A", status="Awarded")           # status at 26
        current = legacy_row(title="B", status="Awarded")
        current.insert(20, "Calendar")                               # status at 27
        with self.assertRaises(V.SourceShapeError):
            self.read("mixed.tsv", LEGACY_HEADER, [shifted, current], delimiter="\t")

    def test_missing_required_columns_rejected(self):
        header = [h for h in CURRENT_HEADER if h != "Item Budget"]
        rows = [["x"] * len(header)]
        with self.assertRaises(V.SourceShapeError):
            self.read("nobudget.csv", header, rows)

    def test_wanted_rows_are_captured_even_out_of_scope(self):
        rows = [current_row(pe="OTHER AGENCY", city="Manila", title="X", status="Active")]
        path = self.dir / "wanted.csv"
        write_csv(path, CURRENT_HEADER, rows)
        result = V.read_source({"key": "k", "file": "wanted.csv"}, self.dir, wanted_rows={2})
        self.assertEqual(result["scoped_rows"], [])
        self.assertIn(2, result["located"])
        self.assertEqual(result["located"][2]["pe"], "OTHER AGENCY")


class ComponentTests(unittest.TestCase):
    def test_union_find_never_merges_distinct_real_references(self):
        shared_meta = dict(title="Purchase of Rice", published_date="15/01/2025",
                           solicitation_no="SOL-1")
        row_a = make_row(bid_ref="1", **shared_meta)
        row_b = make_row(bid_ref="2", **shared_meta)
        row_c = make_row(bid_ref="0", **shared_meta)
        components, stats = V.build_components([row_a, row_b, row_c])
        sizes = sorted(len(rows) for rows in components.values())
        self.assertEqual(sizes, [1, 2])
        # the placeholder row joins the FIRST real-reference component only
        merged = [rows for rows in components.values() if len(rows) == 2][0]
        self.assertEqual({r["bid_ref"] for r in merged}, {"1", "0"})
        self.assertEqual(stats["incomplete_keys"], 0)

    def test_shared_real_reference_unions_rows(self):
        row_a = make_row(bid_ref="1", solicitation_no="SOL-1")
        row_b = make_row(bid_ref="1", solicitation_no="SOL-2", line_item_no="2")
        components, _ = V.build_components([row_a, row_b])
        self.assertEqual(len(components), 1)
        self.assertEqual(len(list(components.values())[0]), 2)

    def test_award_reference_unions_date_less_rows(self):
        row_a = make_row(bid_ref="0", title="", published_date="", award_ref="A-9")
        row_b = make_row(bid_ref="0", title="", published_date="", award_ref="A-9",
                         line_item_no="2")
        components, stats = V.build_components([row_a, row_b])
        self.assertEqual(len(components), 1)
        self.assertEqual(stats["award_fallback_rows"], 2)
        self.assertEqual(stats["incomplete_keys"], 0)

    def test_component_identity_known_answer(self):
        row = make_row(bid_ref="1001", award_ref="A-1", solicitation_no="SOL-1",
                       title="Purchase of Rice", published_date="15/01/2025")
        key, notice_id = V.component_identity([row])
        # hand-computed expectation, independent of the module under test
        pe = "city of batac, ilocos norte"
        identifiers = sorted({
            f"ref|{pe}|1001",
            f"award|{pe}|A-1",
            f"meta|{pe}|sol-1|purchase of rice|2025-01-15",
        })
        bases = [f"ref|{pe}|1001"]
        digest = hashlib.sha256("\n".join(identifiers + bases).encode()).hexdigest()[:24]
        self.assertEqual(notice_id, "philgeps-" + digest)
        self.assertEqual(key, f"ref|{pe}|1001#{digest}")
        self.assertRegex(notice_id, r"^philgeps-[0-9a-f]{24}$")

    def test_component_identity_bases_keep_duplicates(self):
        row_a = make_row(bid_ref="1", solicitation_no="SOL-1")
        row_b = make_row(bid_ref="1", solicitation_no="SOL-1", line_item_no="2")
        key, notice_id = V.component_identity([row_a, row_b])
        pe = "city of batac, ilocos norte"
        identifiers = sorted({
            f"ref|{pe}|1",
            f"meta|{pe}|sol-1|purchase of rice|2025-01-15",
        })
        bases = sorted([f"ref|{pe}|1", f"ref|{pe}|1"])  # duplicates kept
        digest = hashlib.sha256("\n".join(identifiers + bases).encode()).hexdigest()[:24]
        self.assertEqual(notice_id, "philgeps-" + digest)

    def test_ambiguous_date_keeps_raw_identity_in_identifiers(self):
        row = make_row(bid_ref="0", published_date="01/02/2025", solicitation_no="SOL-1")
        identifiers = V.row_identifiers(row)
        self.assertIn(
            "meta|city of batac, ilocos norte|sol-1|purchase of rice|raw:01/02/2025",
            identifiers)


class FindingDerivationTests(unittest.TestCase):
    def derive(self, rows):
        components, _ = V.build_components(rows)
        findings, identities = V.derive_findings(components, AUDIT_FIELDS, no_curated)
        return findings, identities, components

    def test_same_title_exact_match_is_gated_and_unresolved(self):
        common = dict(title="Purchase of Rice", published_date="15/01/2025",
                      abc="100000.00", item_budget="100000.00", contract_amount="99000.00",
                      award_date="20/01/2025", awardee="RICEMILL CORP", quantity="10",
                      uom="kg", line_item_no="1", item_name="Rice")
        row_a = make_row(bid_ref="1001", solicitation_no="SOL-1", award_ref="A-1", **common)
        row_b = make_row(bid_ref="1002", solicitation_no="SOL-2", award_ref="A-2", **common)
        findings, identities, components = self.derive([row_a, row_b])
        self.assertEqual(len(components), 2)
        same = [f for f in findings if f["finding_kind"] == "same_title"]
        self.assertEqual(len(same), 1)
        finding = same[0]
        self.assertTrue(finding["gated"])
        self.assertTrue(finding["exact_match"])
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertEqual(finding["reason"],
                         "exact line-item/amount/award-date match across components")
        self.assertEqual(finding["date_relation"], "compatible")
        self.assertTrue(finding["amount_signature_match"])
        self.assertEqual(finding["distinctness_evidence"], ["disjoint solicitation numbers"])
        self.assertFalse(finding["descriptive_conflict"])
        self.assertEqual(len(set(finding["notice_ids"])), 2)
        # the identical amount signature must NOT add a cross-title finding
        self.assertEqual([f for f in findings if f["finding_kind"] == "cross_title"], [])
        # audit rows carry locators
        left_row = finding["audit"]["left_rows"][0]
        self.assertEqual(len(left_row), len(AUDIT_FIELDS))
        self.assertEqual(left_row[AUDIT_FIELDS.index("_source_key")], "synth")
        self.assertEqual(left_row[AUDIT_FIELDS.index("bid_ref")], "1001")

    def test_same_title_disjoint_solicitations_resolve_distinct(self):
        common = dict(title="Purchase of Rice", published_date="15/01/2025",
                      abc="100000.00", award_date="", contract_amount="", awardee="")
        row_a = make_row(bid_ref="1001", solicitation_no="SOL-1", item_budget="100000.00",
                         **common)
        row_b = make_row(bid_ref="1002", solicitation_no="SOL-2", item_budget="100001.00",
                         **common)
        findings, _, _ = self.derive([row_a, row_b])
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding["finding_kind"], "same_title")
        self.assertFalse(finding["gated"])
        self.assertFalse(finding["exact_match"])
        self.assertEqual(finding["resolution"], "resolved_distinct")
        self.assertEqual(
            finding["reason"],
            "positive distinctness evidence (disjoint solicitation numbers); "
            "retained as separate notices")
        self.assertEqual(finding["distinctness_evidence"], ["disjoint solicitation numbers"])

    def test_same_title_different_dates_reason(self):
        row_a = make_row(bid_ref="1001", solicitation_no="", published_date="15/01/2025",
                         item_budget="100000.00", award_date="", contract_amount="")
        row_b = make_row(bid_ref="1002", solicitation_no="", published_date="16/01/2025",
                         item_budget="100001.00", award_date="", contract_amount="")
        findings, _, _ = self.derive([row_a, row_b])
        self.assertEqual(len(findings), 1)
        finding = findings[0]
        self.assertEqual(finding["date_relation"], "different")
        self.assertTrue(finding["descriptive_conflict"])
        self.assertFalse(finding["gated"])
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertEqual(
            finding["reason"],
            "same title with different or unparseable dates; reconciliation required")

    def test_cross_title_amount_signature_finding(self):
        common = dict(published_date="16/01/2025", abc="50000.00", item_budget="50000.00",
                      contract_amount="48000.00", award_date="21/01/2025",
                      awardee="MEDSUPPLY INC", quantity="5", uom="box", line_item_no="1",
                      item_name="Paracetamol", award_ref="")
        row_a = make_row(bid_ref="2001", solicitation_no="SOL-10",
                         title="Purchase of Medicine", **common)
        row_b = make_row(bid_ref="2002", solicitation_no="SOL-11",
                         title="Purchase of Medicines", **common)
        findings, _, components = self.derive([row_a, row_b])
        self.assertEqual(len(components), 2)
        cross = [f for f in findings if f["finding_kind"] == "cross_title"]
        self.assertEqual(len(cross), 1)
        self.assertEqual([f for f in findings if f["finding_kind"] == "same_title"], [])
        finding = cross[0]
        self.assertEqual(finding["title_relation"], "substring")
        self.assertTrue(finding["distinct_real_references"])
        self.assertFalse(finding["mixed_reference"])
        self.assertFalse(finding["gated"])
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertEqual(
            finding["reason"],
            "identical supplier/award-date/amount signature with substring titles and "
            "distinct real bid references, but no positive distinctness evidence; unresolved")
        self.assertTrue(finding["amount_signature_match"])
        self.assertEqual(len(finding["signature_components"]), 1)
        self.assertEqual(finding["titles"],
                         ["purchase of medicine", "purchase of medicines"])

    def test_curated_evidence_resolves_exact_match(self):
        common = dict(title="Purchase of Rice", published_date="15/01/2025",
                      abc="100000.00", item_budget="100000.00", contract_amount="99000.00",
                      award_date="20/01/2025", awardee="RICEMILL CORP", quantity="10",
                      uom="kg", line_item_no="1", item_name="Rice")
        row_a = make_row(bid_ref="1001", solicitation_no="SOL-1", award_ref="A-1", **common)
        row_b = make_row(bid_ref="1002", solicitation_no="SOL-2", award_ref="A-2", **common)
        components, _ = V.build_components([row_a, row_b])
        _, identities = V.derive_findings(components, AUDIT_FIELDS, no_curated)
        ids = sorted(identities[root][1] for root in components)

        def curated(left_info, right_info, left_id, right_id):
            entry_refs = {"1001", "1002"}
            return ({left_id, right_id} == set(ids)
                    and len(left_info["refs"] & entry_refs) == 1
                    and len(right_info["refs"] & entry_refs) == 1)

        findings, _ = V.derive_findings(components, AUDIT_FIELDS, curated)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["resolution"], "resolved_distinct")
        self.assertTrue(findings[0]["curated_evidence"])
        self.assertFalse(findings[0]["gated"])
        self.assertEqual(findings[0]["reason"],
                         "curated primary-source evidence; retained as separate notices")


class EndToEndTests(unittest.TestCase):
    """Synthetic artifact + raw extracts: pass case and tamper detection."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self._build_fixture()

    def tearDown(self):
        self.tmp.cleanup()

    # -- fixture construction ------------------------------------------------
    def _build_fixture(self):
        current_rows = [
            # same-title exact-match pair (city + location scope)
            current_row(bid_ref="1001", solicitation="SOL-2025-001", title="Purchase of Rice",
                        abc="100000.00", published="15/01/2025", item="Rice", quantity="10",
                        uom="kg", budget="100000.00", award_ref="A-1",
                        award_date="20/01/2025", contract="99000.00", awardee="RICEMILL CORP"),
            current_row(bid_ref="1002", solicitation="SOL-2025-002", title="Purchase of Rice",
                        abc="100000.00", published="15/01/2025", item="Rice", quantity="10",
                        uom="kg", budget="100000.00", award_ref="A-2",
                        award_date="20/01/2025", contract="99000.00", awardee="RICEMILL CORP"),
            # cross-title amount-signature pair (city + location scope)
            current_row(bid_ref="2001", solicitation="SOL-2025-010", title="Purchase of Medicine",
                        abc="50000.00", published="16/01/2025", item="Paracetamol", quantity="5",
                        uom="box", budget="50000.00", award_ref="", award_date="21/01/2025",
                        contract="48000.00", awardee="MEDSUPPLY INC", category="Drugs"),
            current_row(bid_ref="2002", solicitation="SOL-2025-011", title="Purchase of Medicines",
                        abc="50000.00", published="16/01/2025", item="Paracetamol", quantity="5",
                        uom="box", budget="50000.00", award_ref="", award_date="21/01/2025",
                        contract="48000.00", awardee="MEDSUPPLY INC", category="Drugs"),
            # location-scope-only row (different PE, city still Batac)
            current_row(pe="PROVINCIAL HOSPITAL OF BATAC", bid_ref="3001",
                        solicitation="SOL-2025-020", title="Medical Supplies",
                        abc="75000.00", published="17/01/2025", item="Gloves", quantity="2",
                        uom="box", budget="75000.00", status="Active", award_ref="",
                        award_date="", contract="", awardee=""),
        ]
        write_csv(self.dir / "synth-current.csv", CURRENT_HEADER, current_rows)
        legacy_rows = [
            # two rows unioned into ONE component via the legacy metadata identifier
            legacy_row(bid_ref="0", title="Legacy Purchase of Fuel", abc="25000.00",
                       published="03/02/2025", delivery="Batac City", line="1",
                       item="Gasoline", quantity="5", uom="liter", budget="25000.00",
                       status="Active"),
            legacy_row(bid_ref="0", title="Legacy Purchase of Fuel", abc="25000.00",
                       published="03/02/2025", delivery="Batac City", line="2",
                       item="Diesel", quantity="3", uom="liter", budget="25000.00",
                       status="Active"),
            # location-scope-only legacy row
            legacy_row(pe="BATAC NATIONAL HIGH SCHOOL", bid_ref="4001",
                       title="Legacy School Supplies", abc="10000.00",
                       published="04/02/2025", line="1", item="Paper", quantity="1",
                       uom="ream", budget="10000.00", status="Active"),
        ]
        write_csv(self.dir / "synth-legacy.tsv", LEGACY_HEADER, legacy_rows, delimiter="\t")

        self.sources_all = [
            synth_source_meta("synth-current", "2025-Q1", "synth-current.csv"),
            synth_source_meta("synth-legacy", "2025-Q4", "synth-legacy.tsv"),
        ]
        self.parsed = {}
        for source in self.sources_all:
            result = V.read_source(source, self.dir)
            source.update({
                "sha256": result["sha256"], "bytes": result["bytes"],
                "delimiter": result["delimiter"], "schema": result["schema"],
                "rows_total": result["rows_total"],
                "rows_city_lgu": result["rows_city_lgu"],
                "rows_location": result["rows_location"],
            })
            self.parsed[source["key"]] = result
        self.artifact_path = self.dir / "artifact.json"
        self.manifest_path = self.dir / "manifest.json"
        self.artifact, self.manifest, self.scope_derived = assemble_artifact(
            self.sources_all, self.parsed, [s["key"] for s in self.sources_all])
        self._write_artifact(self.artifact)
        self._write_manifest(self.manifest)
        # sanity: the fixture itself must produce the expected shape
        self.assertEqual(len(self.artifact["city_lgu"]["reconciliation_findings"]), 2)
        self.assertEqual(len(self.artifact["location_context"]["reconciliation_findings"]), 2)
        self.assertEqual(self.artifact["city_lgu"]["notice_count"], 5)
        self.assertEqual(self.artifact["location_context"]["notice_count"], 7)
        self.assertEqual(len(self.artifact["city_lgu"]["notices"]), 5)
        # the gated same-title pair forces a FAIL gate with withheld totals
        self.assertEqual(self.artifact["city_lgu"]["gate_status"], "FAIL")
        self.assertEqual(self.artifact["provenance"]["status"], "FAIL")
        self.assertTrue(self.artifact["city_lgu"]["top_notices_withheld"])

    def _write_artifact(self, artifact):
        self.artifact_path.write_text(json.dumps(artifact, ensure_ascii=False, indent=1),
                                      encoding="utf-8")

    def _write_manifest(self, manifest):
        self.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                      encoding="utf-8")

    def fresh_artifact(self):
        """A copy with no shared references, exactly like a real artifact
        file after a JSON round-trip (the in-memory fixture aliases the two
        published finding copies; a file never does)."""
        return json.loads(json.dumps(self.artifact))

    def run_verifier(self, artifact=None, manifest=None, artifact_path=None,
                     manifest_path=None, data_dir=None):
        if artifact is not None:
            self._write_artifact(artifact)
        if manifest is not None:
            self._write_manifest(manifest)
        report = V.Report()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = V.verify(artifact_path or self.artifact_path, data_dir or self.dir, report,
                            manifest_path or self.manifest_path)
        return code, report, buffer.getvalue()

    # -- pass case ------------------------------------------------------------
    def test_consistent_artifact_passes(self):
        code, report, out = self.run_verifier()
        self.assertEqual(code, 0, out)
        self.assertEqual(report.failures, [])
        self.assertIn("RESULT: PASS", out)
        # locator mode was exercised: audit rows re-read from the raw files
        self.assertIn("locators present: True", out)
        self.assertIn("audit rows re-read and verified", out)
        # notice-level, aggregate, gate and manifest checks all ran
        self.assertIn("every published notice field", out)
        self.assertIn("aggregate totals, counts, statuses and gate fields", out)
        self.assertIn("gate_status/gate_failures/gate_reviews match derived gate inputs", out)
        self.assertIn("pinned manifest exactly", out)
        self.assertIn("provenance.status matches derived gates", out)

    # -- turn-1 tamper detection (unchanged expectations) --------------------
    def test_deleted_finding_from_both_copies_is_detected(self):
        artifact = self.fresh_artifact()
        for scope in ("city_lgu", "location_context"):
            artifact[scope]["reconciliation_findings"].pop()
            artifact["provenance"]["grouping_audit"][scope]["cross_group_findings"].pop()
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        self.assertIn("RESULT: FAIL", out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("finding counts" in name for name in failed), failed)
        self.assertTrue(any("notice-ID pair set" in name for name in failed), failed)
        self.assertIn("missing from artifact", out)

    def test_deleted_finding_from_one_copy_only_is_detected(self):
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["reconciliation_findings"].pop()
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("copies identical" in name for name in failed), failed)

    def test_fabricated_finding_is_detected(self):
        artifact = self.fresh_artifact()
        forged = copy.deepcopy(artifact["city_lgu"]["reconciliation_findings"][0])
        forged["notice_ids"] = ["philgeps-" + "0" * 24, "philgeps-" + "1" * 24]
        artifact["city_lgu"]["reconciliation_findings"].append(forged)
        artifact["provenance"]["grouping_audit"]["city_lgu"]["cross_group_findings"].append(forged)
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("notice-ID pair set" in name for name in failed), failed)
        self.assertTrue(any("notice IDs exist" in name for name in failed), failed)
        self.assertIn("extra in artifact", out)

    def test_flipped_gated_flag_is_detected(self):
        artifact = self.fresh_artifact()
        for scope in ("city_lgu", "location_context"):
            for findings in (artifact[scope]["reconciliation_findings"],
                             artifact["provenance"]["grouping_audit"][scope]["cross_group_findings"]):
                for finding in findings:
                    finding["gated"] = not finding["gated"]
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("finding_kind/resolution/gated" in name for name in failed), failed)

    def test_forged_audit_row_value_is_detected(self):
        artifact = self.fresh_artifact()
        finding = artifact["city_lgu"]["reconciliation_findings"][0]
        row = finding["audit"]["left_rows"][0]
        row[AUDIT_FIELDS.index("abc")] = "99999999.00"  # forged amount
        artifact["provenance"]["grouping_audit"]["city_lgu"]["cross_group_findings"] = \
            copy.deepcopy(artifact["city_lgu"]["reconciliation_findings"])
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("locators re-read" in name for name in failed), failed)
        self.assertIn("forged", out)

    def test_broken_locator_is_detected(self):
        artifact = self.fresh_artifact()
        finding = artifact["city_lgu"]["reconciliation_findings"][0]
        finding["audit"]["left_rows"][0][AUDIT_FIELDS.index("_row_number")] = "99999"
        artifact["provenance"]["grouping_audit"]["city_lgu"]["cross_group_findings"] = \
            copy.deepcopy(artifact["city_lgu"]["reconciliation_findings"])
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        self.assertIn("locator does not resolve", out)

    def test_tampered_source_sha_is_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["sha256"] = "0" * 64
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("sha256" in name for name in failed), failed)

    def test_tampered_row_count_is_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["rows_total"] += 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("independent parse matches published meta" in name
                            for name in failed), failed)

    def test_finding_with_duplicate_notice_ids_is_detected(self):
        artifact = self.fresh_artifact()
        finding = artifact["city_lgu"]["reconciliation_findings"][0]
        finding["notice_ids"][1] = finding["notice_ids"][0]
        artifact["provenance"]["grouping_audit"]["city_lgu"]["cross_group_findings"] = \
            copy.deepcopy(artifact["city_lgu"]["reconciliation_findings"])
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("exactly two distinct" in name for name in failed), failed)

    def test_unrecognized_source_shape_fails_loudly(self):
        # corrupt the raw file after the artifact was built: status tripwire
        path = self.dir / "synth-current.csv"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace(",Awarded,", ",BogusStatus,", 1), encoding="utf-8")
        code, report, out = self.run_verifier()
        self.assertEqual(code, 2)
        self.assertIn("status validation failed", out)

    # -- Task A: notice-level and aggregate mutations -------------------------
    def _clear_city_notice(self, artifact):
        for notice in artifact["city_lgu"]["notices"]:
            if notice["reconciliation_status"] == "clear" and notice["abc_status"] == "ok":
                return notice
        self.fail("fixture has no clear notice with ok ABC")

    def test_mutated_notice_abc_php_detected(self):
        # the reviewer's mutation class: a clear notice's abc_php set to 1
        artifact = self.fresh_artifact()
        notice = self._clear_city_notice(artifact)
        self.assertNotEqual(notice["abc_php"], 1)
        notice["abc_php"] = 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("every published notice field" in n for n in failed), failed)
        self.assertIn(notice["id"], out)

    def test_mutated_notice_contract_amount_detected(self):
        artifact = self.fresh_artifact()
        target = None
        for notice in artifact["city_lgu"]["notices"]:
            if notice["contract_status"] == "ok" and notice["contract_amount_php"] is not None:
                target = notice
                break
        self.assertIsNotNone(target, "fixture has no notice with ok contract amount")
        target["contract_amount_php"] = 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("every published notice field" in n for n in failed), failed)

    def test_mutated_line_item_variant_detected(self):
        artifact = self.fresh_artifact()
        notice = artifact["city_lgu"]["notices"][0]
        self.assertTrue(notice["line_items"], "fixture notice has no line items")
        notice["line_items"][0]["variants"][0]["quantity"] = "999999"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("every published notice field" in n for n in failed), failed)

    def test_mutated_aggregate_total_detected(self):
        artifact = self.fresh_artifact()
        current = artifact["city_lgu"]["abc_available_total_php"]
        self.assertIsNotNone(current)
        artifact["city_lgu"]["abc_available_total_php"] = current + 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("aggregate totals" in n for n in failed), failed)

    def test_mutated_grouped_row_detected(self):
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["by_period"][0]["notice_count"] += 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("by_period grouped rows" in n for n in failed), failed)

    def test_mutated_status_counts_detected(self):
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["status_counts"][0]["count"] += 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("aggregate totals" in n for n in failed), failed)

    def test_mutated_top_notices_detected(self):
        artifact = self.fresh_artifact()
        self.assertTrue(artifact["city_lgu"]["top_notices_withheld"])
        artifact["city_lgu"]["top_notices"] = [{"id": "philgeps-" + "0" * 24}]
        artifact["city_lgu"]["top_notices_withheld"] = False
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("top_notices ranking" in n for n in failed), failed)

    def test_mutated_grouping_audit_stat_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["grouping_audit"]["city_lgu"]["duplicate_rows"] += 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("grouping_audit gate input" in n for n in failed), failed)

    # -- Task B: gate mutations ------------------------------------------------
    def test_mutated_gate_status_detected(self):
        artifact = self.fresh_artifact()
        self.assertEqual(artifact["city_lgu"]["gate_status"], "FAIL")
        artifact["city_lgu"]["gate_status"] = "PASS"
        artifact["city_lgu"]["gate_failures"] = []
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("gate_status/gate_failures/gate_reviews" in n for n in failed), failed)

    def test_mutated_provenance_status_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["status"] = "PASS"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("provenance.status" in n for n in failed), failed)

    def test_mutated_check_status_detected(self):
        artifact = self.fresh_artifact()
        # the fixture's gated same-title pair makes cross_group_duplicates derive FAIL
        derived = {c["name"]: c["status"] for c in artifact["provenance"]["checks"]}
        self.assertEqual(derived["cross_group_duplicates"], "FAIL")
        for check in artifact["provenance"]["checks"]:
            if check["name"] == "cross_group_duplicates":
                check["status"] = "PASS"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("provenance.checks" in n for n in failed), failed)

    # -- Task B: non-cross-group gate inputs cannot be hidden ------------------
    def _build_gate_fixture(self, kind, rows):
        """Build a single-source fixture whose derived gate FAILs from a
        non-cross-group input, plus its manifest; return paths."""
        gate_dir = self.dir / f"gate-{kind}"
        gate_dir.mkdir()
        write_csv(gate_dir / "gate.csv", CURRENT_HEADER, rows)
        source = synth_source_meta("gate-src", "2025-Q1", "gate.csv")
        result = V.read_source(source, gate_dir)
        source.update({"sha256": result["sha256"], "bytes": result["bytes"],
                       "delimiter": result["delimiter"], "schema": result["schema"],
                       "rows_total": result["rows_total"],
                       "rows_city_lgu": result["rows_city_lgu"],
                       "rows_location": result["rows_location"]})
        artifact, manifest, scope_derived = assemble_artifact([source], {"gate-src": result},
                                                              ["gate-src"])
        artifact_path = gate_dir / "artifact.json"
        manifest_path = gate_dir / "manifest.json"
        artifact_path.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        return artifact, artifact_path, manifest_path, gate_dir, scope_derived

    def _assert_gate_cannot_be_hidden(self, kind, rows, expected_failure_label):
        artifact, artifact_path, manifest_path, gate_dir, scope_derived = \
            self._build_gate_fixture(kind, rows)
        # the fixture genuinely carries the non-cross-group gate input
        self.assertEqual(scope_derived["city_lgu"]["gate"], "FAIL")
        self.assertIn(expected_failure_label, scope_derived["city_lgu"]["failures"])
        self.assertEqual(scope_derived["city_lgu"]["stats"]["cross_group_duplicates"], 0)
        # the verifier agrees with the derived (FAIL, withheld) artifact
        code, report, out = self.run_verifier(artifact_path=artifact_path,
                                              manifest_path=manifest_path, data_dir=gate_dir)
        self.assertEqual(code, 0, out)
        # hide the gate: claim PASS everywhere
        hidden = json.loads(json.dumps(artifact))
        for scope in ("city_lgu", "location_context"):
            hidden[scope]["gate_status"] = "PASS"
            hidden[scope]["gate_failures"] = []
            hidden[scope]["gate_reviews"] = []
        hidden["provenance"]["status"] = "PASS"
        hidden["provenance"]["review_required"] = False
        artifact_path.write_text(json.dumps(hidden, ensure_ascii=False), encoding="utf-8")
        code, report, out = self.run_verifier(artifact_path=artifact_path,
                                              manifest_path=manifest_path, data_dir=gate_dir)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("gate_status/gate_failures/gate_reviews" in n for n in failed), failed)
        self.assertTrue(any("provenance.status" in n for n in failed), failed)

    def test_award_grain_gate_cannot_be_hidden(self):
        common = dict(bid_ref="0", solicitation="SOL-X", title="Gated Purchase", abc="1000.00",
                      published="15/01/2025", item="Rice", quantity="1", uom="kg",
                      budget="1000.00", award_date="20/01/2025", contract="900.00",
                      awardee="X CORP")
        rows = [current_row(award_ref="A-1", **common), current_row(award_ref="A-2", **common)]
        self._assert_gate_cannot_be_hidden(
            "award-grain", rows,
            "multi-award components without consistent real bid references")

    def test_anonymous_line_gate_cannot_be_hidden(self):
        rows = [
            current_row(bid_ref="5001", solicitation="SOL-Y", title="Anonymous Purchase",
                        abc="100.00", published="15/01/2025", line="", item="Rice", quantity="1",
                        uom="kg", budget="100.00", status="Active", award_ref="", award_date="",
                        contract="", awardee=""),
            current_row(bid_ref="5001", solicitation="SOL-Y", title="Anonymous Purchase",
                        abc="100.00", published="15/01/2025", line="", item="Corn", quantity="2",
                        uom="bag", budget="200.00", status="Active", award_ref="", award_date="",
                        contract="", awardee=""),
        ]
        self._assert_gate_cannot_be_hidden(
            "anonymous-line", rows, "anonymous line-item identity conflicts")

    def test_abc_conflict_gate_cannot_be_hidden(self):
        rows = [
            current_row(bid_ref="6001", solicitation="SOL-Z", title="Conflict Purchase",
                        abc="100.00", published="15/01/2025", line="1", item="Rice", quantity="1",
                        uom="kg", budget="100.00", status="Active", award_ref="", award_date="",
                        contract="", awardee=""),
            current_row(bid_ref="6001", solicitation="SOL-Z", title="Conflict Purchase",
                        abc="200.00", published="15/01/2025", line="2", item="Corn", quantity="2",
                        uom="bag", budget="200.00", status="Active", award_ref="", award_date="",
                        contract="", awardee=""),
        ]
        self._assert_gate_cannot_be_hidden("abc-conflict", rows, "missing or conflicting ABC")

    # -- Task C: pinned manifest ------------------------------------------------
    def test_source_deletion_detected(self):
        artifact = self.fresh_artifact()
        removed = artifact["provenance"]["sources"].pop()
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("pinned manifest exactly" in n for n in failed), failed)
        self.assertIn(removed["key"], out)

    def test_regenerated_subset_rejected(self):
        # A fully self-consistent artifact regenerated from a SUBSET of sources
        # (importer --only style): every derivation check passes, but the pinned
        # manifest must still reject it.
        subset_keys = ["synth-current"]
        artifact, manifest, _ = assemble_artifact(self.sources_all, self.parsed, subset_keys)
        self._write_artifact(artifact)
        self._write_manifest(manifest)  # the pin still covers BOTH sources
        code, report, out = self.run_verifier()
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("pinned manifest exactly" in n for n in failed), failed)
        self.assertTrue(any("coverage matches pinned manifest" in n for n in failed), failed)
        self.assertIn("missing sources", out)
        # nothing else failed: the subset artifact is internally consistent
        derivation_failures = [n for n in failed
                               if "manifest" not in n and "coverage" not in n]
        self.assertEqual(derivation_failures, [], derivation_failures)

    def test_manifest_hash_mismatch_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["sha256"] = "f" * 64  # artifact lies vs manifest
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        # reported by the per-source three-way check (actual file vs artifact vs
        # manifest pin), which names the exact source
        self.assertTrue(any("sha256/bytes match provenance and pinned manifest" in n
                            for n in failed), failed)
        self.assertIn("synth-current", out)

    def test_artifact_metadata_lie_caught_by_complete_object_comparison(self):
        # A metadata lie that passes the sha/bytes checks (period swapped) is
        # caught by the post-parse complete-source-object comparison.
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["period"] = "2099-Q1"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("complete source object vs pinned manifest" in n
                            for n in failed), failed)

    def test_manifest_missing_fails_closed(self):
        missing = self.dir / "no-such-manifest.json"
        code, report, out = self.run_verifier(manifest_path=missing)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("pinned source manifest present" in n for n in failed), failed)

    def test_manifest_subset_pin_rejected(self):
        # a manifest that only pins a subset must not certify a subset artifact
        artifact = self.fresh_artifact()
        subset_manifest = {"manifest_version": 1, "sources": self.manifest["sources"][:1]}
        code, report, out = self.run_verifier(artifact, manifest=subset_manifest)
        self.assertEqual(code, 2)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("pinned manifest exactly" in n for n in failed), failed)


# ---------------------------------------------------------------------------
# Review turn 3 boundary fixtures (Tasks A/B/C) + provisioning helper (Task E)
# ---------------------------------------------------------------------------

# The inaccurate pre-v0.6.6 resolved-distinct wording (v0.6.5 and earlier): it
# claimed every resolved pair used solicitation/delivery evidence, which was
# wrong for curated primary-source pairs (distinctness_evidence=[] by design).
# v0.6.6 replaced it with the automatic/curated breakdown; this fixture proves
# the old wording is now REJECTED even when every interpolated number matches.
OLD_CROSS_GROUP_REVIEW_TEMPLATE = (
    "Unresolved suspect pairs retained for reconciliation (not automatically duplicates, but they "
    "block complete headlines): city={c_review}, location={l_review}. Pairs resolved as distinct by "
    "positive evidence (different solicitation numbers or disjoint delivery locations): "
    "city={c_resolved}, location={l_resolved}. Distinct real bid references alone do not resolve a pair.")

# Captured live from the Google Drive virus-scan warning page for the pinned
# 2025-q1 extract (file id 1bmgOnlLeP0MO3IHzXSTmu9NSM7cAQL8x): the download
# form uses method="get" with hidden id/export/confirm/uuid inputs (the uuid is
# session-bound, hence the cookie jar in the downloader).
DRIVE_WARNING_FORM_SNIPPET = (
    '<form id="download-form" action="https://drive.usercontent.google.com/download" method="get">'
    '<input type="submit" id="uc-download-link" class="goog-inline-block jfk-button jfk-button-action" '
    'value="Download anyway"/>'
    '<input type="hidden" name="id" value="1bmgOnlLeP0MO3IHzXSTmu9NSM7cAQL8x">'
    '<input type="hidden" name="export" value="download">'
    '<input type="hidden" name="confirm" value="t">'
    '<input type="hidden" name="uuid" value="815b6f51-0173-4fc1-a6d2-cd3879e855e0"></form>')


class BoundaryGapTests(unittest.TestCase):
    """Turn-3 fixtures: presence-aware field comparison (Task A), rendered
    free-text regeneration (Task B) and the pinned identity_evidence narrative
    (Task C). Reuses the EndToEndTests synthetic fixture without inheriting
    its test methods."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        EndToEndTests._build_fixture(self)

    def tearDown(self):
        self.tmp.cleanup()

    fresh_artifact = EndToEndTests.fresh_artifact
    run_verifier = EndToEndTests.run_verifier
    _write_artifact = EndToEndTests._write_artifact
    _write_manifest = EndToEndTests._write_manifest

    def failed_names(self, report):
        return [name for name, _ in report.failures]

    def assert_detected(self, code, report, out, needle):
        self.assertEqual(code, 2, out)
        failed = self.failed_names(report)
        self.assertTrue(any(needle in name for name in failed), failed)

    # -- Task A: key presence compared separately from values -----------------
    def test_delete_null_valued_notice_field_detected(self):
        artifact = self.fresh_artifact()
        target = next(n for n in artifact["city_lgu"]["notices"]
                      if n.get("contract_amount_php") is None)
        del target["contract_amount_php"]  # null-valued deletion must be visible
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "no derived notice fields missing from artifact")

    def test_add_extra_null_notice_field_detected(self):
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["notices"][0]["forged_null_field"] = None
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "no unexpected extra notice fields in artifact")

    def test_delete_nonnull_notice_field_detected(self):
        artifact = self.fresh_artifact()
        target = next(n for n in artifact["city_lgu"]["notices"] if n.get("abc_php") is not None)
        del target["abc_php"]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "no derived notice fields missing from artifact")

    def test_delete_null_aggregate_field_detected(self):
        artifact = self.fresh_artifact()
        self.assertIsNone(artifact["city_lgu"]["abc_total_php"])  # withheld -> null
        del artifact["city_lgu"]["abc_total_php"]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out,
                             "aggregate totals, counts, statuses and gate fields: "
                             "no derived scalar fields missing")

    def test_add_extra_aggregate_field_detected(self):
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["forged_aggregate_field"] = None
        code, report, out = self.run_verifier(artifact)
        # caught by the presence-aware scope-object deep equality (which covers
        # every published scope field, not only the known scalar subset)
        self.assert_detected(code, report, out, "no unexpected extra fields in artifact")

    # -- Task B: every rendered free-text string is regenerated ---------------
    def test_check_detail_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["checks"][0]["detail"] += " complete ABC total 999999999999999999 PHP"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "detail strings regenerated exactly")

    def test_abc_basis_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["abc_basis"] = "complete ABC total 999999999999999999 PHP"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "abc_basis matches pinned reviewed text")

    def test_contract_basis_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["location_context"]["contract_basis"] = "PHP 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "contract_basis matches pinned reviewed text")

    def test_scope_caveat_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["location_context"]["scope_caveat"] = "PHP 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "scope_caveat matches pinned reviewed text")

    def test_caveat_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["caveats"][0] += " PHP 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out,
                             "provenance.caveats match pinned/derived templates exactly")

    def test_caveat_deleted_detected(self):
        artifact = self.fresh_artifact()
        del artifact["provenance"]["caveats"][3]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out,
                             "provenance.caveats match pinned/derived templates exactly")

    def test_old_resolved_distinct_wording_rejected(self):
        """The pre-v0.6.6 wording (which misattributed curated pairs to
        solicitation/delivery evidence) must be rejected even though every
        interpolated number is identical to the derived ones."""
        artifact = self.fresh_artifact()
        ga = artifact["provenance"]["grouping_audit"]
        old = OLD_CROSS_GROUP_REVIEW_TEMPLATE.format(
            c_review=ga["city_lgu"]["cross_group_review"],
            l_review=ga["location_context"]["cross_group_review"],
            c_resolved=ga["city_lgu"]["cross_group_resolved_distinct"],
            l_resolved=ga["location_context"]["cross_group_resolved_distinct"])
        check = next(c for c in artifact["provenance"]["checks"]
                     if c["name"] == "cross_group_review")
        check["detail"] = old
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "detail strings regenerated exactly")

    # -- Task C: pinned identity_evidence narrative ---------------------------
    def test_identity_evidence_narrative_tamper_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["identity_evidence"] = [{
            "references": ["1001"], "resolution": "resolved_distinct",
            "observation": "forged narrative claiming PHP 999999999999999999"}]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out,
                             "artifact identity_evidence matches pinned reviewed narrative exactly")

    def test_identity_evidence_entry_deleted_from_artifact_detected(self):
        artifact = self.fresh_artifact()
        manifest = json.loads(json.dumps(self.manifest))
        # pin a non-empty reviewed narrative in the manifest, then delete it
        # from the artifact: the deletion must be detected
        entry = {"references": ["9999"], "resolution": "resolved_distinct",
                 "observation": "reviewed curated note", "effect": "none", "documents": []}
        manifest["identity_evidence"] = dict(V.identity_evidence_pin([entry]), policy="fixture")
        artifact["provenance"]["identity_evidence"] = []
        code, report, out = self.run_verifier(artifact, manifest=manifest)
        self.assert_detected(code, report, out,
                             "artifact identity_evidence matches pinned reviewed narrative exactly")

    def test_manifest_identity_evidence_sha_tamper_detected(self):
        manifest = json.loads(json.dumps(self.manifest))
        manifest["identity_evidence"]["canonical_json_sha256"] = "0" * 64
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out,
                             "manifest identity_evidence pin is internally consistent")

    def test_manifest_identity_evidence_section_removed_detected(self):
        manifest = json.loads(json.dumps(self.manifest))
        del manifest["identity_evidence"]
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out,
                             "manifest pins the reviewed identity_evidence narrative")


class RenderedTextUnitTests(unittest.TestCase):
    """Known-answer tests for the rendered-text helpers (Task B)."""

    def test_resolved_kind_counts_distinguishes_curated_from_automatic(self):
        findings = [
            {"resolution": "resolved_distinct", "curated_evidence": {"references": ["1"]},
             "distinctness_evidence": []},                                    # curated
            {"resolution": "resolved_distinct", "distinctness_evidence": ["sol"]},  # automatic
            {"resolution": "resolved_distinct"},                              # neither
            {"resolution": "unresolved"},
        ]
        self.assertEqual(V.resolved_kind_counts(findings), (3, 1, 1))

    def test_gated_kind_counts(self):
        findings = [
            {"gated": True, "finding_kind": "same_title"},
            {"gated": True, "finding_kind": "cross_title"},
            {"gated": False, "finding_kind": "same_title"},
        ]
        self.assertEqual(V.gated_kind_counts(findings), (1, 1))

    def test_expected_caveats_q4_wording(self):
        before = V.expected_caveats(False)
        after = V.expected_caveats(True)
        self.assertEqual(len(before), len(after))
        self.assertIn("Q4 2026 is not included", before[5])
        self.assertIn("Q4 2026 is included", after[5])
        self.assertEqual(before[:5] + before[6:], after[:5] + after[6:])

    def test_identity_evidence_pin_canonical_sha(self):
        entries = [{"b": 1, "a": "x"}]
        pin = V.identity_evidence_pin(entries)
        expected = hashlib.sha256(
            json.dumps(entries, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        self.assertEqual(pin["canonical_json_sha256"], expected)
        self.assertEqual(pin["entries"], entries)

    def test_generator_and_accessed_format_pins(self):
        self.assertIsNotNone(V.GENERATOR_RE.fullmatch("scripts/import_philgeps.py v0.6.6"))
        self.assertIsNone(V.GENERATOR_RE.fullmatch("scripts/import_philgeps.py"))
        self.assertIsNotNone(V.ACCESSED_RE.fullmatch("2026-01-01T00:00:00+00:00"))
        self.assertIsNone(V.ACCESSED_RE.fullmatch("yesterday"))


class DownloaderTests(unittest.TestCase):
    """Task E: scripts/download_philgeps_sources.py (stdlib Drive provisioner)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.script = Path(V.__file__).resolve().parent / "download_philgeps_sources.py"

    def tearDown(self):
        self.tmp.cleanup()

    def _entry(self, key, file_name, payload):
        return {"key": key, "period": "2025-Q1", "file": file_name,
                "sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload),
                "url": f"https://drive.google.com/uc?export=download&id={key}",
                "download_url": (f"https://drive.usercontent.google.com/download?id={key}"
                                 f"&export=download&confirm=t")}

    def _manifest(self, entries):
        path = self.dir / "manifest.json"
        path.write_text(json.dumps({"manifest_version": 1, "sources": entries}),
                        encoding="utf-8")
        return path

    def _run(self, *args):
        return subprocess.run([sys.executable, str(self.script), *args],
                              capture_output=True, text=True)

    def test_extract_download_url_from_real_warning_page(self):
        url = DL.extract_download_url(DRIVE_WARNING_FORM_SNIPPET)
        self.assertIsNotNone(url)
        self.assertTrue(url.startswith("https://drive.usercontent.google.com/download?"), url)
        for part in ("id=1bmgOnlLeP0MO3IHzXSTmu9NSM7cAQL8x", "export=download",
                     "confirm=t", "uuid=815b6f51-0173-4fc1-a6d2-cd3879e855e0"):
            self.assertIn(part, url)
        self.assertIsNone(DL.extract_download_url("<html><body>no form</body></html>"))

    def test_help_smoke(self):
        result = self._run("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--data-dir", result.stdout)
        self.assertIn("--only", result.stdout)
        self.assertIn("--dry-run", result.stdout)

    def test_dry_run_lists_pinned_urls_and_only_filters(self):
        manifest = self._manifest([self._entry("alpha", "a.csv", b"a"),
                                   self._entry("beta", "b.csv", b"b")])
        result = self._run("--manifest", str(manifest), "--data-dir", str(self.dir), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("alpha:", result.stdout)
        self.assertIn("beta:", result.stdout)
        only = self._run("--manifest", str(manifest), "--data-dir", str(self.dir),
                         "--dry-run", "--only", "beta")
        self.assertEqual(only.returncode, 0, only.stderr + only.stdout)
        self.assertNotIn("alpha:", only.stdout)
        self.assertIn("beta:", only.stdout)

    def test_existing_file_verified_then_tamper_fails_loudly(self):
        payload = b"pe,title\nX,Y\n"
        manifest = self._manifest([self._entry("alpha", "a.csv", payload)])
        (self.dir / "a.csv").write_bytes(payload)
        ok = self._run("--manifest", str(manifest), "--data-dir", str(self.dir))
        self.assertEqual(ok.returncode, 0, ok.stderr + ok.stdout)
        self.assertIn("already present and verified", ok.stdout)
        (self.dir / "a.csv").write_bytes(b"tampered")
        bad = self._run("--manifest", str(manifest), "--data-dir", str(self.dir))
        self.assertEqual(bad.returncode, 2, bad.stderr + bad.stdout)
        self.assertIn("does NOT match the manifest", bad.stdout)

    def test_missing_manifest_fails(self):
        result = self._run("--manifest", str(self.dir / "nope.json"),
                           "--data-dir", str(self.dir), "--dry-run")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)

    def test_unknown_only_key_fails(self):
        manifest = self._manifest([self._entry("alpha", "a.csv", b"a")])
        result = self._run("--manifest", str(manifest), "--data-dir", str(self.dir),
                           "--dry-run", "--only", "zzz")
        self.assertEqual(result.returncode, 1, result.stderr + result.stdout)


class Turn4BoundaryTests(unittest.TestCase):
    """Turn-4 fixtures: complete source-object pins + HTTPS/rendered metadata
    (Task 1), the location_context.notices publication-shape invariant (Task 2)
    and per-entry amount_provenance (Task 3). Reuses the EndToEndTests synthetic
    fixture without inheriting its test methods."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        EndToEndTests._build_fixture(self)

    def tearDown(self):
        self.tmp.cleanup()

    fresh_artifact = EndToEndTests.fresh_artifact
    run_verifier = EndToEndTests.run_verifier
    _write_artifact = EndToEndTests._write_artifact
    _write_manifest = EndToEndTests._write_manifest

    def failed_names(self, report):
        return [name for name, _ in report.failures]

    def assert_detected(self, code, report, out, needle):
        self.assertEqual(code, 2, out)
        failed = self.failed_names(report)
        self.assertTrue(any(needle in name for name in failed), failed)

    # -- Task 1: complete source objects, HTTPS, rendered metadata -------------
    def test_source_system_text_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["system"] += " complete ABC total 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "rendered system string matches pinned reviewed text")

    def test_source_url_non_https_detected(self):
        artifact = self.fresh_artifact()
        source = artifact["provenance"]["sources"][0]
        source["url"] = source["url"].replace("https://", "http://", 1)
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "rendered url is the pinned HTTPS URL")

    def test_source_url_null_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["url"] = None
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "rendered url is the pinned HTTPS URL")

    def test_source_url_text_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["url"] += "&note=complete ABC total 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "rendered url is the pinned HTTPS URL")

    def test_source_extra_field_injection_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["note"] = "complete ABC total 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "no unexpected extra fields in artifact")

    def test_source_field_deletion_detected(self):
        artifact = self.fresh_artifact()
        del artifact["provenance"]["sources"][0]["system"]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "no derived fields missing from artifact")

    def test_source_download_url_tamper_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["sources"][0]["download_url"] = "https://evil.example/x"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "rendered download_url is the pinned HTTPS URL")

    def test_manifest_source_id_tamper_detected(self):
        manifest = json.loads(json.dumps(self.manifest))
        manifest["sources"][0]["id"] = "tamperedId00000000000000000000"
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out, "pinned source manifest present and well-formed")

    def test_manifest_source_system_tamper_detected(self):
        manifest = json.loads(json.dumps(self.manifest))
        manifest["sources"][0]["system"] = "PhilGEPS 2.0"
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out, "complete source object vs pinned manifest")

    # -- Task 2: location_context.notices publication-shape invariant ----------
    # The reviewed manifest pin is "null" (importer v0.6.8, review turn 11): the
    # key must be PRESENT with value null. The synthetic fixture mirrors that
    # shape (derive_aggregate always emits the key), so the unmutated artifact
    # passes and every deviation fails presence-aware.
    def test_location_notices_key_deletion_detected(self):
        artifact = self.fresh_artifact()
        self.assertIn("notices", artifact["location_context"])
        self.assertIsNone(artifact["location_context"]["notices"])  # fixture shape
        del artifact["location_context"]["notices"]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "notices publication shape matches the reviewed manifest pin")
        self.assertTrue(any("no derived fields missing from artifact" in n
                            for n in self.failed_names(report)), self.failed_names(report))

    def test_location_notices_amount_payload_detected(self):
        artifact = self.fresh_artifact()
        artifact["location_context"]["notices"] = [
            {"id": "philgeps-forged0000000000000001", "abc_php": 999999999999999999}]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "notices publication shape matches the reviewed manifest pin")
        self.assertTrue(any("fields values match" in n for n in self.failed_names(report)),
                        self.failed_names(report))

    def test_location_notices_empty_list_detected(self):
        artifact = self.fresh_artifact()
        artifact["location_context"]["notices"] = []
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "notices publication shape matches the reviewed manifest pin")

    def test_location_notices_scalar_detected(self):
        artifact = self.fresh_artifact()
        artifact["location_context"]["notices"] = "none"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out, "notices publication shape matches the reviewed manifest pin")

    def test_city_notices_null_detected(self):
        # city notices must remain a fully published list (field-for-field)
        artifact = self.fresh_artifact()
        artifact["city_lgu"]["notices"] = None
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = self.failed_names(report)
        self.assertTrue(any("published notices[] list present" in n for n in failed), failed)

    def test_location_notices_pin_missing_from_manifest_fails_closed(self):
        manifest = json.loads(json.dumps(self.manifest))
        del manifest["scope_publication_pins"]
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out,
                             "manifest pins the location_context.notices publication shape")

    def test_location_notices_absent_pin_rejects_null_presence(self):
        """Proves the pin is enforced (not hardcoded): flipping the reviewed
        pin to "absent" makes the present-null shape a violation."""
        artifact = self.fresh_artifact()  # notices present, value null
        manifest = json.loads(json.dumps(self.manifest))
        manifest["scope_publication_pins"]["location_context.notices"] = "absent"
        code, report, out = self.run_verifier(artifact, manifest=manifest)
        self.assert_detected(code, report, out, "notices publication shape matches the reviewed manifest pin")
        self.assertTrue(any("no unexpected extra fields in artifact" in n
                            for n in self.failed_names(report)), self.failed_names(report))

    def test_location_notices_pinned_null_shape_passes(self):
        """Positive control: the pinned present-null shape passes every check."""
        code, report, out = self.run_verifier(self.fresh_artifact())
        self.assertEqual(code, 0, out)
        self.assertIn("notices publication shape matches the reviewed manifest pin ('null')", out)

    # -- Task 3: per-entry amount_provenance -----------------------------------
    def test_amount_provenance_missing_detected(self):
        artifact = self.fresh_artifact()
        del artifact["provenance"]["identity_evidence"][0]["amount_provenance"]
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out,
                             "artifact identity_evidence amount_provenance present and reviewed")

    def test_amount_provenance_unknown_value_detected(self):
        artifact = self.fresh_artifact()
        artifact["provenance"]["identity_evidence"][0]["amount_provenance"] = "self_declared_complete"
        code, report, out = self.run_verifier(artifact)
        self.assert_detected(code, report, out,
                             "artifact identity_evidence amount_provenance present and reviewed")

    def test_amount_provenance_coordinated_repin_detected(self):
        """A coordinated manifest+artifact re-pin with an UNREVIEWED provenance
        value passes pin equality but must still fail the reviewed-values check."""
        artifact = self.fresh_artifact()
        manifest = json.loads(json.dumps(self.manifest))
        entries = manifest["identity_evidence"]["entries"]
        entries[0]["amount_provenance"] = "self_declared_complete"
        artifact["provenance"]["identity_evidence"][0]["amount_provenance"] = "self_declared_complete"
        manifest["identity_evidence"] = dict(
            V.identity_evidence_pin(entries, SYNTH_ALLOWED_AP), policy="fixture re-pin")
        code, report, out = self.run_verifier(artifact, manifest=manifest)
        self.assertEqual(code, 2, out)
        failed = self.failed_names(report)
        self.assertTrue(any("amount_provenance present and reviewed" in n for n in failed), failed)
        # pin equality itself passed — the reviewed-values check is what caught it
        self.assertFalse(any("matches pinned reviewed narrative exactly" in n for n in failed), failed)

    def test_amount_provenance_coordinated_deletion_detected(self):
        artifact = self.fresh_artifact()
        manifest = json.loads(json.dumps(self.manifest))
        entries = manifest["identity_evidence"]["entries"]
        del entries[0]["amount_provenance"]
        del artifact["provenance"]["identity_evidence"][0]["amount_provenance"]
        manifest["identity_evidence"] = dict(
            V.identity_evidence_pin(entries, SYNTH_ALLOWED_AP), policy="fixture re-pin")
        code, report, out = self.run_verifier(artifact, manifest=manifest)
        self.assertEqual(code, 2, out)
        failed = self.failed_names(report)
        self.assertTrue(any("amount_provenance present and reviewed" in n for n in failed), failed)
        self.assertFalse(any("matches pinned reviewed narrative exactly" in n for n in failed), failed)

    def test_manifest_allowed_provenance_tamper_detected(self):
        manifest = json.loads(json.dumps(self.manifest))
        manifest["identity_evidence"]["allowed_amount_provenance"] = ["self_declared_complete"]
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out,
                             "manifest identity_evidence entries carry reviewed amount_provenance")

    def test_manifest_allowed_provenance_removed_fails_closed(self):
        manifest = json.loads(json.dumps(self.manifest))
        del manifest["identity_evidence"]["allowed_amount_provenance"]
        code, report, out = self.run_verifier(self.fresh_artifact(), manifest=manifest)
        self.assert_detected(code, report, out,
                             "manifest pins reviewed amount_provenance values")


@unittest.skipUnless(REAL_MODE_AVAILABLE, REAL_SKIP_REASON or "real mode not provisioned")
class RealArtifactTests(unittest.TestCase):
    """Full raw-CSV verification against the real artifact, run ONLY in the
    explicitly provisioned mode (RISE_PHILGEPS_RAW_REAL=1 with RISE_PHILGEPS_JSON
    and RISE_PHILGEPS_DATA_DIR set and present — review Task D). Each test runs
    the complete verifier over the real extracts, so these are slow by design."""

    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(JSON_PATH.read_text(encoding="utf-8"))
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmpdir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_verifier(self, artifact=None, artifact_path=None):
        if artifact is not None:
            artifact_path = self.tmpdir / "artifact.json"
            artifact_path.write_text(json.dumps(artifact, ensure_ascii=False), encoding="utf-8")
        report = V.Report()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = V.verify(artifact_path or JSON_PATH, DATA_DIR, report, V.DEFAULT_MANIFEST_PATH)
        return code, report, buffer.getvalue()

    def test_real_artifact_passes_every_check(self):
        code, report, out = self.run_verifier()
        self.assertEqual(code, 0, out)
        self.assertIn("RESULT: PASS", out)

    def test_reviewer_abc_php_mutation_detected(self):
        # The reviewer's exact mutation: a clear city notice's abc_php set to 1.
        target_id = "philgeps-0334854ecb458b0e9f2d4767"
        artifact = json.loads(json.dumps(self.data))
        target = [n for n in artifact["city_lgu"]["notices"] if n.get("id") == target_id]
        self.assertEqual(len(target), 1, "reviewer mutation target notice not found")
        self.assertEqual(target[0]["reconciliation_status"], "clear")
        self.assertEqual(target[0]["abc_status"], "ok")
        self.assertNotEqual(target[0]["abc_php"], 1)
        target[0]["abc_php"] = 1
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("every published notice field" in n for n in failed), failed)
        self.assertIn(target_id, out)

    def test_real_source_system_injection_detected(self):
        # Turn 4 Task 1: the reviewer's source-metadata injection class.
        artifact = json.loads(json.dumps(self.data))
        artifact["provenance"]["sources"][0]["system"] += " complete ABC total 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("rendered system string matches pinned reviewed text" in n
                            for n in failed), failed)

    def test_real_source_url_scheme_mutation_detected(self):
        artifact = json.loads(json.dumps(self.data))
        source = artifact["provenance"]["sources"][0]
        source["url"] = source["url"].replace("https://", "http://", 1)
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("rendered url is the pinned HTTPS URL" in n for n in failed), failed)

    def test_real_source_extra_field_injection_detected(self):
        artifact = json.loads(json.dumps(self.data))
        artifact["provenance"]["sources"][0]["note"] = "complete ABC total 999999999999999999"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("no unexpected extra fields in artifact" in n for n in failed), failed)

    def test_real_location_notices_payload_detected(self):
        # Turn 4 Task 2: an amount-bearing location notices payload must be
        # rejected under the reviewed publication-shape pin.
        artifact = json.loads(json.dumps(self.data))
        artifact["location_context"]["notices"] = [
            {"id": "philgeps-forged0000000000000001", "abc_php": 999999999999999999}]
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("notices publication shape" in n for n in failed), failed)

    def test_real_location_notices_key_deletion_detected(self):
        # Turn 4 Task 2 / review turn 11: under the reviewed "null" pin the key
        # must be present with value null; deleting it must fail.
        artifact = json.loads(json.dumps(self.data))
        self.assertIn("notices", artifact["location_context"])
        self.assertIsNone(artifact["location_context"]["notices"])
        del artifact["location_context"]["notices"]
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("notices publication shape" in n for n in failed), failed)
        self.assertTrue(any("no derived fields missing from artifact" in n for n in failed), failed)

    def test_real_location_notices_empty_list_detected(self):
        artifact = json.loads(json.dumps(self.data))
        artifact["location_context"]["notices"] = []
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("notices publication shape" in n for n in failed), failed)

    def test_real_city_notices_null_detected(self):
        artifact = json.loads(json.dumps(self.data))
        artifact["city_lgu"]["notices"] = None
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("published notices[] list present" in n for n in failed), failed)

    def test_real_amount_provenance_tamper_detected(self):
        # Turn 4 Task 3: per-entry amount provenance is reviewed content.
        artifact = json.loads(json.dumps(self.data))
        entries = artifact["provenance"]["identity_evidence"]
        self.assertTrue(entries, "real artifact carries no identity_evidence entries")
        entries[0]["amount_provenance"] = "self_declared_complete"
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("amount_provenance present and reviewed" in n for n in failed), failed)

    def test_real_source_deletion_detected(self):
        artifact = json.loads(json.dumps(self.data))
        removed = artifact["provenance"]["sources"].pop()
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("pinned manifest exactly" in n for n in failed), failed)
        self.assertIn(removed["key"], out)

    def test_real_regenerated_subset_rejected(self):
        # Simulate an artifact regenerated with importer --only (source subset).
        artifact = json.loads(json.dumps(self.data))
        artifact["provenance"]["sources"] = artifact["provenance"]["sources"][:3]
        code, report, out = self.run_verifier(artifact)
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("pinned manifest exactly" in n for n in failed), failed)
        self.assertIn("missing sources", out)

    def test_real_amount_attack_artifact_detected(self):
        attack = Path("/tmp/philgeps-full-v15-amount-attack.json")
        if not attack.exists():
            self.skipTest("reviewer amount-attack artifact not present")
        report = V.Report()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = V.verify(attack, DATA_DIR, report, V.DEFAULT_MANIFEST_PATH)
        out = buffer.getvalue()
        self.assertEqual(code, 2, out)
        failed = [name for name, _ in report.failures]
        self.assertTrue(any("every published notice field" in n for n in failed), failed)

    def test_reviewer_deletion_attack_artifact_detected(self):
        attack = Path("/tmp/philgeps-full-v14-deletion-attack.json")
        if not attack.exists():
            self.skipTest("reviewer deletion-attack artifact not present")
        report = V.Report()
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = V.verify(attack, DATA_DIR, report, V.DEFAULT_MANIFEST_PATH)
        out = buffer.getvalue()
        self.assertEqual(code, 2, out)
        self.assertIn("missing from artifact", out)



if __name__ == "__main__":
    unittest.main(verbosity=2)
