#!/usr/bin/env python3
"""Tests for scripts/import_mphilgeps.py (mPhilGEPS shape-test adapter, D29).

Synthetic tests always run (invented fixture content). Real-mode tests are
opt-in and FAIL rather than skip when explicitly requested but unprovisioned:
  RISE_MPHILGEPS_REAL=1 RISE_MPHILGEPS_DATA_DIR=/tmp \
      python3 scripts/test_import_mphilgeps.py -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("import_mphilgeps", ROOT / "scripts" / "import_mphilgeps.py")
mp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mp)
_imp = mp._imp

REAL = os.environ.get("RISE_MPHILGEPS_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_MPHILGEPS_DATA_DIR", "/tmp"))
MANIFEST = ROOT / "scripts" / "mphilgeps-source-manifest.json"
if REAL:
    pin = json.loads(MANIFEST.read_text())["sources"][0]
    if not (DATA_DIR / pin["file"]).exists():
        raise SystemExit(f"RISE_MPHILGEPS_REAL=1 but pinned extract missing in {DATA_DIR}")


def make_header():
    return list(mp.MPHILGEPS_SCHEMA_V1)


def make_row(**overrides):
    """One invented mPhilGEPS-shaped row (45 columns)."""
    row = [""] * len(mp.MPHILGEPS_SCHEMA_V1)
    row[0] = "ACME NATIONAL AGENCY - SAMPLE BRANCH"   # pe
    row[3] = "Sample City"                             # city
    row[7] = "12345"                                   # bid_ref
    row[8] = "Procurement of test items"               # title
    row[14] = "1000000.00"                             # abc
    row[15] = "14-Jul-2026"                            # published_date
    row[19] = "Single Lot"                             # lot type (unmapped)
    row[20] = "12345678"                               # item code (unmapped)
    row[21] = "Test item alpha"                        # item_name (notice-side)
    row[23] = "10"                                     # quantity
    row[24] = "PCS"                                    # uom
    row[25] = "100000.00"                              # item_budget
    row[26] = "Closed"                                 # bid_status
    row[30] = "NULL"                                   # award-side item name (unmapped)
    for k, v in overrides.items():
        row[int(k)] = v
    return row


def write_csv(path: Path, header, rows):
    import csv as _csv
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = _csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def source_for(filename):
    return {"key": "test", "period": "2026-Q3", "system": "mPhilGEPS", "file": filename}


class TestSchemaSignature(unittest.TestCase):
    def test_genuine_header_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), [make_row()])
            result = mp.read_mphilgeps(source_for("t.csv"), Path(tmp))
            self.assertEqual(result["rows_total"], 1)
            self.assertEqual(result["schema"], "mphilgeps-schema-v1-positional")

    def test_header_deviation_fails_closed(self):
        header = make_header()
        header[14] = "Approved Budget of the Contract"  # 1.5-style name
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", header, [make_row()])
            with self.assertRaises(mp.SourceError):
                mp.read_mphilgeps(source_for("t.csv"), Path(tmp))

    def test_short_row_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), [make_row()[:40]])
            with self.assertRaises(mp.SourceError):
                mp.read_mphilgeps(source_for("t.csv"), Path(tmp))

    def test_unknown_status_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), [make_row(**{"26": "Pending"})])
            with self.assertRaises(mp.SourceError) as ctx:
                mp.read_mphilgeps(source_for("t.csv"), Path(tmp))
            self.assertIn("status validation failed", str(ctx.exception))

    def test_mphilgeps_specific_statuses_accepted(self):
        for status in ("Published", "CONCLUDED", "CANCEL_APPROVED", "Awarded", "Failed", "Closed"):
            with tempfile.TemporaryDirectory() as tmp:
                write_csv(Path(tmp) / "t.csv", make_header(), [make_row(**{"26": status})])
                result = mp.read_mphilgeps(source_for("t.csv"), Path(tmp))
                self.assertEqual(result["rows_total"], 1, status)

    def test_non_numeric_budget_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), [make_row(**{"25": "abc"})])
            with self.assertRaises(mp.SourceError):
                mp.read_mphilgeps(source_for("t.csv"), Path(tmp))

    def test_pin_mismatch_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), [make_row()])
            source = source_for("t.csv")
            source["sha256"] = "0" * 64
            with self.assertRaises(mp.SourceError):
                mp.read_mphilgeps(source, Path(tmp))


class TestPositionalMapping(unittest.TestCase):
    def parse_one(self, row):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), [row])
            result = mp.read_mphilgeps(source_for("t.csv"), Path(tmp))
            # force materialization by scoping the row into location
            row[3] = "Batac"
            write_csv(Path(tmp) / "t.csv", make_header(), [row])
            result = mp.read_mphilgeps(source_for("t.csv"), Path(tmp))
            return result["selected_rows"][0]

    def test_duplicate_item_lot_name_disambiguated_positionally(self):
        row = make_row(**{"21": "Notice-side name", "30": "Award-side name"})
        rec = self.parse_one(row)
        self.assertEqual(rec["item_name"], "Notice-side name")
        # award-side name has no canonical home: unmapped, not silently merged
        self.assertNotIn("Award-side name", json.dumps({k: v for k, v in rec.items() if not k.startswith("_")}))

    def test_unmapped_columns_documented(self):
        self.assertIn(19, mp.UNMAPPED_COLUMNS)   # Lot Type
        self.assertIn(20, mp.UNMAPPED_COLUMNS)   # Item Code
        self.assertIn(30, mp.UNMAPPED_COLUMNS)   # award-side Item/Lot Name
        self.assertIsNone(mp.MPHILGEPS_FIELD_MAP[19])
        self.assertIsNone(mp.MPHILGEPS_FIELD_MAP[20])
        self.assertIsNone(mp.MPHILGEPS_FIELD_MAP[30])

    def test_line_item_no_stays_empty(self):
        # mPhilGEPS has no line numbers; the grain fact is preserved as empty,
        # never synthesized.
        rec = self.parse_one(make_row())
        self.assertEqual(rec["line_item_no"], "")

    def test_field_mapping_samples(self):
        row = make_row(**{"0": "CITY OF BATAC, ILOCOS NORTE", "3": "Batac",
                          "14": "440000.00", "21": "Rice", "26": "Awarded"})
        rec = self.parse_one(row)
        self.assertEqual(rec["pe"], "CITY OF BATAC, ILOCOS NORTE")
        self.assertEqual(rec["abc"], "440000.00")
        self.assertEqual(rec["item_name"], "Rice")
        self.assertEqual(rec["bid_status"], "Awarded")
        self.assertEqual(rec["_layout"], "mphilgeps-schema-v1-positional")


class TestScoping(unittest.TestCase):
    def run_rows(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), rows)
            return mp.read_mphilgeps(source_for("t.csv"), Path(tmp))

    def test_philrice_batac_branch_not_city_lgu(self):
        # Entity-resolution hazard from the genuine extract: a national agency
        # BRANCH located in Batac must not enter the city_lgu scope.
        row = make_row(**{"0": "PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION",
                          "3": "Batac"})
        result = self.run_rows([row])
        self.assertEqual(result["rows_city_lgu"], 0)
        self.assertEqual(result["rows_location"], 1)

    def test_deped_division_of_batac_not_city_lgu(self):
        row = make_row(**{"0": "DEPARTMENT OF EDUCATION - DIVISION OF BATAC CITY", "3": "Batac"})
        result = self.run_rows([row])
        self.assertEqual(result["rows_city_lgu"], 0)
        self.assertEqual(result["rows_location"], 1)

    def test_exact_city_pe_matches(self):
        row = make_row(**{"0": "CITY OF BATAC, ILOCOS NORTE", "3": "Batac"})
        result = self.run_rows([row])
        self.assertEqual(result["rows_city_lgu"], 1)
        self.assertEqual(result["rows_location"], 1)

    def test_substring_batac_pe_does_not_match(self):
        row = make_row(**{"0": "CITY OF BATACLINE", "3": "Elsewhere"})
        result = self.run_rows([row])
        self.assertEqual(result["rows_city_lgu"], 0)
        self.assertEqual(result["rows_location"], 0)


class TestDates(unittest.TestCase):
    def test_dd_mon_yyyy_parsed(self):
        aliases = mp.probe_date_aliases("14-Jul-2026")
        self.assertIn("2026-07-14", aliases)
        self.assertIn("14-jul-2026", aliases)  # raw preserved

    def test_numeric_dates_still_work(self):
        aliases = mp.probe_date_aliases("02/10/2024")
        self.assertTrue(any(a.startswith("2024-") for a in aliases))

    def test_garbage_date_stays_raw(self):
        aliases = mp.probe_date_aliases("orT 02 202")
        self.assertEqual(aliases, {"ort 02 202"})


@unittest.skipUnless(REAL, "real mode requires RISE_MPHILGEPS_REAL=1 + RISE_MPHILGEPS_DATA_DIR")
class TestRealExtract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pin = json.loads(MANIFEST.read_text())["sources"][0]
        cls.pin = pin
        cls.result = mp.read_mphilgeps(pin, DATA_DIR)

    def test_pin_verified(self):
        self.assertEqual(self.result["sha256"], self.pin["sha256"])
        self.assertEqual(self.result["bytes"], self.pin["bytes"])

    def test_row_count(self):
        self.assertEqual(self.result["rows_total"], 81801)

    def test_scope_counts_extract_local(self):
        # Genuine 2026 Q3 mPhilGEPS: no exact City of Batac PE row; 31 rows
        # with City/Municipality exactly 'Batac' (PhilRice branch, DepEd
        # division, MMSU) — observations about this extract only.
        self.assertEqual(self.result["rows_city_lgu"], 0)
        self.assertEqual(self.result["rows_location"], 31)

    def test_status_vocabulary_observed(self):
        self.assertEqual(set(self.result["status_counts"]), {
            "closed", "published", "awarded", "failed", "concluded", "cancel_approved"})

    def test_selected_rows_carry_layout_marker(self):
        for row in self.result["selected_rows"]:
            self.assertEqual(row["_layout"], "mphilgeps-schema-v1-positional")
            self.assertIn("_date_aliases", row)

    def test_selected_rows_are_batac_location_entities(self):
        pes = {row["pe"] for row in self.result["selected_rows"]}
        self.assertEqual(pes, {
            "PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION",
            "DEPARTMENT OF EDUCATION - DIVISION OF BATAC CITY",
            "MARIANO MARCOS STATE UNIVERSITY",
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
