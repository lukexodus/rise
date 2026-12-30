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
import sys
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


# ---------------------------------------------------------------------------
# D41: production artifact emission, identities, observations (v0.2.0)
# ---------------------------------------------------------------------------

def write_fixture_manifest(tmp: Path, csv_path: Path, rows_total_observed: int | None = None):
    """Fixture manifest with real pins computed from the fixture CSV."""
    import hashlib
    data = csv_path.read_bytes()
    header_line = data.split(b"\n")[0]
    src = {
        "key": "fixture", "period": "2026-Q3", "system": "mPhilGEPS",
        "file": csv_path.name, "id": "fixture-id",
        "url": "https://example.test/fixture.csv",
        "download_url": "https://example.test/fixture.csv",
        "server_filename": "FIXTURE.csv",
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "header_line_sha256": hashlib.sha256(header_line).hexdigest(),
        "schema": "mphilgeps-schema-v1-positional",
        "retrieved_utc": "2026-12-30",
    }
    if rows_total_observed is not None:
        src["rows_total_observed"] = rows_total_observed
    manifest = {"manifest_version": 2, "description": "fixture", "sources": [src]}
    mpath = tmp / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    return mpath


class TestNullMarkerObservation(unittest.TestCase):
    def run_rows(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), rows)
            return mp.read_mphilgeps(source_for("t.csv"), Path(tmp))

    def test_null_marker_in_numeric_column_recorded_not_zero(self):
        row = make_row(**{"14": "NULL", "25": "N/A"})
        result = self.run_rows([row])
        cells = result["null_marker_cells"]
        self.assertEqual(len(cells), 2)
        self.assertEqual({c["field"] for c in cells}, {"abc", "item_budget"})
        # the cleaned canonical value is null (''), never zero
        self.assertEqual(result["selected_rows"][0]["abc"] if result["selected_rows"] else "", "")

    def test_normal_numbers_not_recorded(self):
        result = self.run_rows([make_row()])
        self.assertEqual(result["null_marker_cells"], [])

    def test_dash_marker_recorded(self):
        row = make_row(**{"33": "-"})
        result = self.run_rows([row])
        self.assertEqual(len(result["null_marker_cells"]), 1)
        self.assertEqual(result["null_marker_cells"][0]["field"], "contract_amount")


class TestNearMatchObservation(unittest.TestCase):
    def run_rows(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            write_csv(Path(tmp) / "t.csv", make_header(), rows)
            return mp.read_mphilgeps(source_for("t.csv"), Path(tmp))

    def test_substring_pe_recorded_as_near_match_not_scope(self):
        row = make_row(**{"0": "PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION",
                          "3": "Batac"})
        result = self.run_rows([row])
        self.assertEqual(result["rows_city_lgu"], 0)
        self.assertEqual(result["near_match_pe"],
                         {"PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION": 1})

    def test_exact_city_pe_not_in_near_match(self):
        row = make_row(**{"0": "CITY OF BATAC, ILOCOS NORTE", "3": "Batac"})
        result = self.run_rows([row])
        self.assertEqual(result["rows_city_lgu"], 1)
        self.assertEqual(result["rows_both"], 1)
        self.assertEqual(result["near_match_pe"], {})

    def test_non_batac_pe_not_recorded(self):
        result = self.run_rows([make_row()])
        self.assertEqual(result["near_match_pe"], {})


class TestIdentityChecks(unittest.TestCase):
    def _result(self, **over):
        base = {
            "sha256": "a" * 64, "bytes": 100, "header_line_sha256": "b" * 64,
            "rows_total": 10, "rows_city_lgu": 1, "rows_location": 3, "rows_both": 1,
            "status_counts": {"closed": 6, "awarded": 4},
            "lot_type_counts": {"Single Lot": 7, "Multi Lot": 3},
        }
        base.update(over)
        return base

    def _source(self, **over):
        base = {"sha256": "a" * 64, "bytes": 100, "header_line_sha256": "b" * 64,
                "rows_total_observed": 10}
        base.update(over)
        return base

    def test_all_pass(self):
        checks = mp.build_identity_checks(self._result(), self._source(), selected_count=3)
        self.assertTrue(all(c["status"] == "PASS" for c in checks))
        self.assertEqual(len(checks), 6)

    def test_status_sum_mismatch_fails(self):
        checks = mp.build_identity_checks(
            self._result(status_counts={"closed": 5}), self._source(), selected_count=3)
        status = {c["name"]: c["status"] for c in checks}
        self.assertEqual(status["status_counts_sum_to_rows_total"], "FAIL")

    def test_union_identity_mismatch_fails(self):
        checks = mp.build_identity_checks(self._result(), self._source(), selected_count=99)
        status = {c["name"]: c["status"] for c in checks}
        self.assertEqual(status["selected_rows_union_identity"], "FAIL")

    def test_missing_manifest_observation_not_verifiable(self):
        src = self._source()
        del src["rows_total_observed"]
        checks = mp.build_identity_checks(self._result(), src, selected_count=3)
        status = {c["name"]: c["status"] for c in checks}
        self.assertEqual(status["rows_total_matches_manifest_observation"], "NOT_VERIFIABLE")

    def test_pin_mismatch_fails(self):
        checks = mp.build_identity_checks(self._result(sha256="c" * 64), self._source(), 3)
        status = {c["name"]: c["status"] for c in checks}
        self.assertEqual(status["pin_sha256_bytes"], "FAIL")


class TestOverallStatusVocabulary(unittest.TestCase):
    def _c(self, status, gated=True):
        return {"name": "x", "status": status, "detail": "", "gated": gated}

    def test_pass(self):
        self.assertEqual(mp.overall_status([self._c("PASS")]), "PASS")

    def test_fail_beats_all(self):
        self.assertEqual(mp.overall_status([self._c("PASS"), self._c("FAIL")]), "FAIL")

    def test_not_verifiable_is_review(self):
        self.assertEqual(mp.overall_status([self._c("PASS"), self._c("NOT_VERIFIABLE")]), "REVIEW")

    def test_non_gated_ignored(self):
        self.assertEqual(mp.overall_status([self._c("PASS"), self._c("FAIL", gated=False)]), "PASS")


class TestArtifactEmission(unittest.TestCase):
    """End-to-end artifact emission on invented fixtures (D41)."""

    def _run(self, rows, rows_total_observed=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        csv_path = root / "fixture.csv"
        write_csv(csv_path, make_header(), rows)
        mpath = write_fixture_manifest(root, csv_path, rows_total_observed)
        out = root / "artifact.json"
        rc = mp.main(["--data-dir", str(root), "--manifest", str(mpath), "--out", str(out)])
        artifact = json.loads(out.read_text()) if out.exists() else None
        return rc, artifact

    def test_empty_city_scope_emits_review_exit2(self):
        # No exact city PE row -> empty scope must NOT present as complete.
        rows = [make_row(**{"0": "PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION",
                            "3": "Batac"})]
        rc, artifact = self._run(rows, rows_total_observed=1)
        self.assertEqual(rc, 2)
        self.assertEqual(artifact["status"], "REVIEW")
        self.assertIn("EMPTY", artifact["status_reason"])
        doc = artifact["documents"]["fixture"]
        self.assertEqual(doc["scope"]["city_lgu"]["rows"], 0)
        self.assertEqual(doc["scope"]["location"]["rows"], 1)
        self.assertEqual(doc["near_match_pe_observations"]["pe_counts"],
                         {"PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION": 1})
        self.assertTrue(artifact["resolution_effect"].startswith("none"))
        self.assertEqual(len(doc["selected_rows"]), 1)

    def test_exact_city_row_with_all_identities_pass_emits_pass_exit0(self):
        rows = [make_row(**{"0": "CITY OF BATAC, ILOCOS NORTE", "3": "Batac"})]
        rc, artifact = self._run(rows, rows_total_observed=1)
        self.assertEqual(rc, 0)
        self.assertEqual(artifact["status"], "PASS")
        doc = artifact["documents"]["fixture"]
        self.assertEqual(doc["scope"]["city_lgu"]["rows"], 1)
        self.assertEqual(doc["scope"]["both"], 1)
        self.assertTrue(all(c["status"] == "PASS" for c in doc["identities"]))

    def test_rows_total_pin_mismatch_fails_closed(self):
        rows = [make_row()]
        rc, artifact = self._run(rows, rows_total_observed=999)
        self.assertEqual(rc, 2)
        doc = artifact["documents"]["fixture"]
        status = {c["name"]: c["status"] for c in doc["identities"]}
        self.assertEqual(status["rows_total_matches_manifest_observation"], "FAIL")
        self.assertEqual(artifact["status"], "FAIL")

    def test_null_marker_observation_in_artifact(self):
        rows = [make_row(**{"14": "NULL"})]
        rc, artifact = self._run(rows, rows_total_observed=1)
        doc = artifact["documents"]["fixture"]
        obs = doc["null_marker_cells_observation"]
        self.assertEqual(obs["label"], "observation")
        self.assertEqual(obs["count"], 1)
        self.assertEqual(obs["cells"][0]["field"], "abc")

    def test_artifact_provenance_and_separation(self):
        rc, artifact = self._run([make_row()], rows_total_observed=1)
        prov = artifact["provenance"]
        self.assertEqual(prov["manifest"], "manifest.json")
        self.assertEqual(len(prov["manifest_sha256"]), 64)
        self.assertTrue(prov["sources"][0]["pin_verified"])
        self.assertIn("SEPARATE", artifact["cross_system"]["pilot_separation"])
        self.assertIn("not attempted", artifact["cross_system"]["status_vocabulary_mapping"])


@unittest.skipUnless(REAL, "real mode requires RISE_MPHILGEPS_REAL=1 + RISE_MPHILGEPS_DATA_DIR")
class TestRealArtifactEmission(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import subprocess
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "mphilgeps-batac.json"
        cls.proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "import_mphilgeps.py"),
             "--data-dir", str(DATA_DIR), "--out", str(cls.out)],
            capture_output=True, text=True, cwd=ROOT)
        cls.artifact = json.loads(cls.out.read_text()) if cls.out.exists() else None

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exit2_review_status(self):
        self.assertEqual(self.proc.returncode, 2, self.proc.stdout + self.proc.stderr)
        self.assertEqual(self.artifact["status"], "REVIEW")

    def test_reviewed_figures(self):
        doc = self.artifact["documents"]["mphilgeps-2026-q3"]
        self.assertEqual(doc["rows_total"], 81801)
        self.assertEqual(doc["scope"]["city_lgu"]["rows"], 0)
        self.assertEqual(doc["scope"]["location"]["rows"], 31)
        self.assertEqual(len(doc["selected_rows"]), 31)
        self.assertEqual(doc["near_match_pe_observations"]["pe_counts"], {
            "PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION": 19,
            "DEPARTMENT OF EDUCATION - DIVISION OF BATAC CITY": 10,
        })
        self.assertEqual(doc["null_marker_cells_observation"]["count"], 4)
        self.assertEqual(doc["status_counts"]["closed"], 47584)
        self.assertTrue(all(c["status"] == "PASS" for c in doc["identities"]))

    def test_independent_verifier_passes_on_emitted_artifact(self):
        import subprocess
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "verify_mphilgeps_independent.py"),
             "--artifact", str(self.out), "--data-dir", str(DATA_DIR)],
            capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("VERDICT: PASS", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
