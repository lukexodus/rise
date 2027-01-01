#!/usr/bin/env python3
"""Tests for scripts/build_errata_queue.py (D36 errata/review queue).

Synthetic tests always run (fixture artifacts in a tmpdir). Real-mode tests are
opt-in and read the COMMITTED artifacts:
  RISE_ERRATA_REAL=1 python3 scripts/test_build_errata_queue.py -v
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "scripts" / "build_errata_queue.py"
DECLARED = ROOT / "scripts" / "errata-declared-entries.json"

REAL = os.environ.get("RISE_ERRATA_REAL") == "1"


def run_gen(tmp: Path, dbm=None, blgf=None, lgu=None, declared=None, extra_args=None):
    """Run the generator against fixture artifacts; returns (proc, artifact|None)."""
    args = [sys.executable, str(GEN)]
    paths = {}
    for name, data in (("dbm", dbm), ("blgf", blgf), ("lgu", lgu), ("declared", declared)):
        if data is None:
            continue
        p = tmp / f"{name}.json"
        p.write_text(json.dumps(data) if not isinstance(data, str) else data)
        paths[name] = p
        args += [f"--{name}-artifact" if name != "declared" else "--declared", str(p)]
    out = tmp / "out.json"
    args += ["--out", str(out), "--generated-utc", "2026-12-28T00:00:00Z"]
    if extra_args:
        args += extra_args
    proc = subprocess.run(args, capture_output=True, text=True)
    artifact = json.loads(out.read_text()) if out.exists() else None
    return proc, artifact


def fixture_dbm():
    return {
        "documents": {
            "doc-a": {
                "key": "doc-a",
                "rows": [
                    {"region": "REGION I", "cells": [
                        {"column": "provinces", "value": "100", "provenance": "dual_channel_agreement",
                         "raw_by_channel": {"text": "100", "ocr": "100"}, "codes": []},
                        {"column": "cities", "value": None, "provenance": "single_channel_ocr",
                         "raw_by_channel": {"ocr": "12,000", "text": None},
                         "codes": ["identity_failed_cell_withheld", "single_channel_cell"]},
                        {"column": "municipalities", "value": None, "provenance": "single_channel_ocr",
                         "raw_by_channel": {"ocr": "1.2,000", "text": None},
                         "codes": ["identity_failed_cell_withheld", "separator_artifact_withheld",
                                   "single_channel_cell"]},
                    ]},
                ],
                "identities_before_withholding": {"row_identities": {"status": "fail", "detail": "x"}},
                "flags": [{"code": "identity_failed_original", "severity": "verification", "detail": "row failures: ['REGION I']"}],
                "visual_review": {"comparisons": [
                    {"row": "REGION I", "column": "cities", "pinned": "2000", "resolved": None, "status": "not_verifiable"}]},
            },
            "doc-b": {
                "key": "doc-b",
                "rows": [{"region": "REGION II", "cells": [
                    {"column": "provinces", "value": "5", "provenance": "dual_channel_agreement",
                     "raw_by_channel": {}, "codes": []}]}],
                "flags": [],
            },
        }
    }


def fixture_blgf():
    return {
        "documents": {
            "blgf-sre-2025": {
                "all_row_identity_scan": {"withheld_cells": [
                    {"lgu_name": "Test City", "column": "net_increase_decrease_in_funds",
                     "raw_value": "123.456", "codes": ["sub_centavo_value_withheld"]}]},
            }
        },
        "cross_document": {
            "cross_provider_nta": {
                "2024": {"fiscal_year": 2024, "region": "Region I",
                         "dbm_source": {"artifact": "dbm.json", "document": "doc-a"},
                         "checks": {
                             "Municipality": {"status": "fail", "blgf_actuals_sum": "100.00",
                                              "dbm_share_pinned": "200", "diff": "-100.00", "lgu_count": 3},
                             "Province": {"status": "grain_difference", "blgf_actuals_sum": "50.08",
                                          "dbm_share_pinned": "50", "diff": "0.08", "lgu_count": 1},
                             "City": {"status": "pass", "blgf_actuals_sum": "70.00",
                                      "dbm_share_pinned": "70", "diff": "0.00", "lgu_count": 2},
                         }},
            },
            "yoy_nta_growth_scan": {
                "years": [2024, 2025], "method": "m",
                "per_type": {"Municipality": {"median_growth_pct": "18.6401", "outliers": [
                    {"lgu_name": "Test Municipal", "province": "Test Prov", "lgu_type": "Municipality",
                     "nta_earlier": "10.00", "nta_later": "30.00", "growth_pct": "200.0000",
                     "deviation_from_median_pp": "181.3599"}]}},
            },
            "fund_balance_continuity": {"description": "d", "2024_to_2025": {"status": "pass"}},
        },
    }


def fixture_lgu():
    return {"provenance": {"caveats": ["caveat one", "caveat two"]}}


def fixture_declared():
    return {"entries": [{
        "id": "ERR-DECL-TEST", "class": "open_item", "severity": "observation", "status": "open",
        "title": "declared test item", "detail": "d",
        "evidence": {"evidence_source": "decision_record", "ref": "docs/decisions.md TEST"},
        "adjudication": "a",
    }]}


class TestSynthetic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_full_derivation(self):
        proc, a = run_gen(self.dir, fixture_dbm(), fixture_blgf(), fixture_lgu(), fixture_declared())
        self.assertIsNotNone(a, proc.stderr)
        ids = {e["id"] for e in a["entries"]}
        # machine-derived DBM entries
        self.assertIn("ERR-DBM-DOC-A-IDENTITY-FAILURE", ids)
        self.assertIn("ERR-DBM-DOC-A-REGION-I-CITIES", ids)
        self.assertIn("ERR-DBM-DOC-A-REGION-I-MUNICIPALITIES", ids)
        self.assertNotIn("ERR-DBM-DOC-B-REGION-II-PROVINCES", ids)  # resolved cell -> no entry
        # machine-derived BLGF entries
        self.assertIn("ERR-BLGF-BLGF-SRE-2025-TEST-CITY-NET-INCREASE-DECREASE-IN-FUNDS", ids)
        self.assertIn("ERR-BLGF-XP-2024-MUNICIPALITY", ids)
        self.assertIn("ERR-BLGF-XP-2024-PROVINCE", ids)
        self.assertNotIn("ERR-BLGF-XP-2024-CITY", ids)  # pass -> no entry
        self.assertIn("ERR-BLGF-YOY-TEST-MUNICIPAL", ids)
        # continuity pass -> no entry
        self.assertNotIn("ERR-BLGF-CONTINUITY-2024-TO-2025", ids)
        # lgu caveats + declared
        self.assertIn("ERR-LGU-CAVEAT-01", ids)
        self.assertIn("ERR-LGU-CAVEAT-02", ids)
        self.assertIn("ERR-DECL-TEST", ids)
        # severities
        by_id = {e["id"]: e for e in a["entries"]}
        self.assertEqual(by_id["ERR-BLGF-XP-2024-MUNICIPALITY"]["severity"], "material")
        self.assertEqual(by_id["ERR-BLGF-XP-2024-PROVINCE"]["severity"], "observation")
        # D49: severity reflects whether the CELL ITSELF is suspect.
        # cities: only identity_failed_cell_withheld (parsed cleanly, caught in
        #   the diff-attribution net) => review
        # municipalities: separator_artifact_withheld (cell's own raw value
        #   is corrupted) => material
        self.assertEqual(by_id["ERR-DBM-DOC-A-REGION-I-CITIES"]["severity"], "review")
        self.assertEqual(by_id["ERR-DBM-DOC-A-REGION-I-MUNICIPALITIES"]["severity"], "material")
        self.assertEqual(by_id["ERR-DBM-DOC-A-IDENTITY-FAILURE"]["class"], "identity_failure")
        # visual pin attached to the withheld cell entry
        ev = by_id["ERR-DBM-DOC-A-REGION-I-CITIES"]["evidence"]
        self.assertEqual(ev["visual_review_pin"]["pinned"], "2000")
        self.assertEqual(ev["raw_by_channel"]["ocr"], "12,000")
        # bidirectional related links: outlier <-> conflict
        self.assertIn("ERR-BLGF-XP-2024-MUNICIPALITY",
                      by_id["ERR-BLGF-YOY-TEST-MUNICIPAL"]["related_entries"])
        self.assertIn("ERR-BLGF-YOY-TEST-MUNICIPAL",
                      by_id["ERR-BLGF-XP-2024-MUNICIPALITY"]["related_entries"])
        # evidence_source labels distinct
        self.assertEqual(by_id["ERR-DECL-TEST"]["evidence"]["evidence_source"], "decision_record")
        self.assertEqual(by_id["ERR-BLGF-XP-2024-MUNICIPALITY"]["evidence"]["evidence_source"], "artifact")
        # deterministic timestamp override + inputs hashed
        self.assertEqual(a["generated_utc"], "2026-12-28T00:00:00Z")
        self.assertEqual(len(a["inputs"]), 4)
        for v in a["inputs"].values():
            self.assertEqual(len(v["sha256"]), 64)
        # exit code: material entries open -> 2
        self.assertEqual(proc.returncode, 2)

    def test_missing_artifact_fails_closed(self):
        proc, a = run_gen(self.dir, fixture_dbm(), None, fixture_lgu(), fixture_declared(),
                         extra_args=["--blgf-artifact", str(self.dir / "nope.json")])
        self.assertIsNotNone(a)
        ids = {e["id"] for e in a["entries"]}
        self.assertIn("ERR-SOURCE-BLGF-SRE-BATAC", ids)
        e = next(e for e in a["entries"] if e["id"] == "ERR-SOURCE-BLGF-SRE-BATAC")
        self.assertEqual(e["class"], "source_unavailable")
        self.assertEqual(e["severity"], "material")
        self.assertEqual(proc.returncode, 2)

    def test_unreadable_artifact_fails_closed(self):
        proc, a = run_gen(self.dir, fixture_dbm(), "{not json", fixture_lgu(), fixture_declared())
        self.assertIsNotNone(a)
        ids = {e["id"] for e in a["entries"]}
        self.assertIn("ERR-SOURCE-BLGF-SRE-BATAC", ids)
        self.assertEqual(proc.returncode, 2)

    def test_hygiene_refusal_on_signatory_name(self):
        bad = fixture_declared()
        bad["entries"][0]["detail"] = "signed by PANGANDAMAN"
        proc, a = run_gen(self.dir, fixture_dbm(), fixture_blgf(), fixture_lgu(), bad)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("HYGIENE REFUSAL", proc.stderr)
        self.assertIsNone(a)  # output not written

    def test_hygiene_refusal_on_email(self):
        bad = fixture_lgu()
        bad["provenance"]["caveats"][0] = "contact treasurer@example.gov.ph"
        proc, a = run_gen(self.dir, fixture_dbm(), fixture_blgf(), bad, fixture_declared())
        self.assertEqual(proc.returncode, 2)
        self.assertIn("HYGIENE REFUSAL", proc.stderr)
        self.assertIsNone(a)

    def test_no_material_entries_exit_zero(self):
        blgf = fixture_blgf()
        blgf["cross_document"]["cross_provider_nta"]["2024"]["checks"]["Municipality"]["status"] = "pass"
        blgf["cross_document"]["yoy_nta_growth_scan"]["per_type"]["Municipality"]["outliers"] = []
        dbm = fixture_dbm()
        dbm["documents"]["doc-a"]["rows"][0]["cells"][1]["value"] = "2000"  # resolve cities
        dbm["documents"]["doc-a"]["rows"][0]["cells"][1]["codes"] = []
        dbm["documents"]["doc-a"]["rows"][0]["cells"][2]["value"] = "3000"  # resolve municipalities
        dbm["documents"]["doc-a"]["rows"][0]["cells"][2]["codes"] = []
        del dbm["documents"]["doc-a"]["identities_before_withholding"]
        dbm["documents"]["doc-a"]["flags"] = []
        proc, a = run_gen(self.dir, dbm, blgf, fixture_lgu(), fixture_declared())
        self.assertIsNotNone(a)
        self.assertEqual(a["counts"]["by_severity"].get("material", 0), 0)
        self.assertEqual(proc.returncode, 0)


@unittest.skipUnless(REAL, "real mode requires RISE_ERRATA_REAL=1 (reads committed artifacts)")
class TestRealMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "errata.json"
        cls.proc = subprocess.run(
            [sys.executable, str(GEN), "--out", str(cls.out), "--generated-utc", "2026-12-28T00:00:00Z"],
            capture_output=True, text=True, cwd=ROOT)
        cls.a = json.loads(cls.out.read_text())
        cls.by_id = {e["id"]: e for e in cls.a["entries"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_expected_material_entries(self):
        self.assertIn("ERR-BLGF-XP-2024-MUNICIPALITY", self.by_id)
        self.assertIn("ERR-DBM-LBM-87-FY2024-INDICATIVE-IDENTITY-FAILURE", self.by_id)
        self.assertIn("ERR-DBM-LBM-87-FY2024-INDICATIVE-REGION-VIII-CITIES", self.by_id)
        for eid in ("ERR-BLGF-XP-2024-MUNICIPALITY",
                    "ERR-DBM-LBM-87-FY2024-INDICATIVE-IDENTITY-FAILURE",
                    "ERR-DBM-LBM-87-FY2024-INDICATIVE-REGION-VIII-CITIES"):
            self.assertEqual(self.by_id[eid]["severity"], "material", eid)

    def test_expected_withheld_cells(self):
        # D31 sub-centavo four
        for name in ("MAKATI-CITY", "MANDALUYONG-CITY", "QUEZON-CITY", "VALENZUELA-CITY"):
            self.assertTrue(any(name in i and "NET-INCREASE" in i for i in self.by_id), name)
        # D35 LBM-87 three
        self.assertIn("ERR-DBM-LBM-87-FY2024-INDICATIVE-REGION-IV-A-MUNICIPALITIES", self.by_id)
        self.assertIn("ERR-DBM-LBM-87-FY2024-INDICATIVE-REGION-VII-GRAND-TOTAL", self.by_id)
        # D30 92A three
        self.assertIn("ERR-DBM-LBM-92A-FY2026-ADJUSTED-REGION-II-MUNICIPALITIES", self.by_id)
        self.assertIn("ERR-DBM-LBM-92A-FY2026-ADJUSTED-REGION-III-CITIES", self.by_id)
        self.assertIn("ERR-DBM-LBM-92A-FY2026-ADJUSTED-REGION-III-BARANGAYS", self.by_id)

    def test_declared_entries_present(self):
        for eid in ("ERR-DECL-D32-BALANCE-TENSION", "ERR-DECL-D32-REF-CELL",
                    "ERR-DECL-D30-PERLGU-SHARES", "ERR-DECL-D34-PSA-ACCESS",
                    "ERR-DECL-D36-FOOTNOTE-DATE"):
            self.assertIn(eid, self.by_id, eid)
            self.assertEqual(self.by_id[eid]["evidence"]["evidence_source"], "decision_record")
        self.assertEqual(self.by_id["ERR-DECL-D36-FOOTNOTE-DATE"]["status"], "verified_open")

    def test_gregorio_outlier_linked_to_conflict(self):
        yoy = self.by_id["ERR-BLGF-YOY-GREGORIO-DEL-PILAR"]
        self.assertIn("ERR-BLGF-XP-2024-MUNICIPALITY", yoy["related_entries"])
        self.assertIn("ERR-BLGF-YOY-GREGORIO-DEL-PILAR",
                      self.by_id["ERR-BLGF-XP-2024-MUNICIPALITY"]["related_entries"])
        self.assertIn("labeled inference", yoy["detail"])

    def test_every_entry_has_evidence_and_adjudication(self):
        for e in self.a["entries"]:
            self.assertTrue(e.get("evidence"), e["id"])
            self.assertTrue(e.get("adjudication"), e["id"])
            self.assertIn(e["evidence"].get("evidence_source"), ("artifact", "decision_record"), e["id"])
            self.assertIn(e["status"], ("open", "verified_open", "closed"), e["id"])

    def test_no_withheld_value_presented_as_zero(self):
        text = json.dumps(self.a)
        for e in self.a["entries"]:
            if e["class"] == "withheld_cell":
                ev = e["evidence"]
                self.assertNotEqual(ev.get("raw_by_channel", {}).get("ocr"), "0", e["id"])
                self.assertIn("null, never zero", e["detail"] + json.dumps(ev), e["id"])

    def test_exit_code_and_counts(self):
        self.assertEqual(self.proc.returncode, 2)  # material entries open
        self.assertEqual(self.a["counts"]["total"], len(self.a["entries"]))
        self.assertGreaterEqual(self.a["counts"]["by_severity"].get("material", 0), 3)
        self.assertEqual(sum(self.a["counts"]["by_class"].values()), self.a["counts"]["total"])

    def test_inputs_hashed(self):
        self.assertEqual(len(self.a["inputs"]), 4)
        for name, v in self.a["inputs"].items():
            self.assertEqual(len(v["sha256"]), 64, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
