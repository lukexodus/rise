#!/usr/bin/env python3
"""Tests for scripts/import_lgu_batac.py v0.2.0 (D39 hardened producer).

Synthetic tests always run (no network, no genuine files; fixture content is
INVENTED). Real-mode tests are opt-in and run the full producer on the
genuine pinned snapshots:
  RISE_LGU_IMPORT_REAL=1 .venv/bin/python scripts/test_import_lgu_batac.py -v
(requires the project venv: pandas/xlrd/python-calamine — see the producer
docstring; data dirs re-provisioned via scripts/reprovision_sources.py)
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("import_lgu_batac", ROOT / "scripts" / "import_lgu_batac.py")
imp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(imp)

REAL = os.environ.get("RISE_LGU_IMPORT_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_LGU_DATA_DIR", "/tmp/batac-city-raw"))
BLGF_DIR = Path(os.environ.get("RISE_BLGF_DATA_DIR", "/tmp/blgf-raw"))
VENV_PY = ROOT / ".venv" / "bin" / "python"
PRODUCER = ROOT / "scripts" / "import_lgu_batac.py"
COMMITTED_ARTIFACT = ROOT / "rise-frontend" / "public" / "data" / "lgu-batac.json"

if REAL and not (DATA_DIR.exists() and BLGF_DIR.exists()):
    raise SystemExit(f"RISE_LGU_IMPORT_REAL=1 but data dirs missing: {DATA_DIR} / {BLGF_DIR}")
if REAL and not VENV_PY.exists():
    raise SystemExit("real mode requires the project venv (.venv) — see producer docstring")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def make_minimal_xlsx(path: Path, error_cells=(), clean_cells=()):
    """Build a minimal valid .xlsx with optional t="e" error cells.
    error_cells/clean_cells: lists of (ref, value)."""
    def sheet_xml():
        rows = {}
        for ref, val, is_err in [(r, v, True) for r, v in error_cells] + [(r, v, False) for r, v in clean_cells]:
            rownum = int("".join(ch for ch in ref if ch.isdigit()))
            t = ' t="e"' if is_err else ""
            rows.setdefault(rownum, []).append(f'<c r="{ref}"{t}><v>{val}</v></c>')
        body = "".join(
            f'<row r="{rn}">{"".join(cells)}</row>' for rn, cells in sorted(rows.items()))
        return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                f'<sheetData>{body}</sheetData></worksheet>')

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                   '</Types>')
        z.writestr("_rels/.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
                   '</Relationships>')
        z.writestr("xl/workbook.xml",
                   '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                   '<sheets><sheet name="Fixture" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels",
                   '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
                   '</Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet_xml())


class TestNum(unittest.TestCase):
    def test_parses_comma_strings(self):
        self.assertEqual(imp.num("1,371,443,873.09"), 1371443873.09)

    def test_passthrough_numbers(self):
        self.assertEqual(imp.num(42), 42.0)
        self.assertEqual(imp.num(3.5), 3.5)

    def test_unparseable_is_null_never_zero(self):
        self.assertIsNone(imp.num("#REF!"))
        self.assertIsNone(imp.num("not a number"))
        self.assertIsNone(imp.num(""))
        self.assertIsNone(imp.num(None))

    def test_nan_is_null(self):
        self.assertIsNone(imp.num(float("nan")))


class TestFindRowsUnique(unittest.TestCase):
    def _df(self, labels):
        import pandas as pd
        # two columns: position 0 filler, position 1 the label column (matches
        # the producer's real usage where col=1 is the particulars column)
        return pd.DataFrame({0: ["x"] * len(labels), 1: labels})

    def test_exactly_one_match_returns_index(self):
        df = self._df(["alpha", "GRAND TOTAL", "beta"])
        flags = []
        self.assertEqual(imp.find_row_unique(df, "GRAND TOTAL", 1, flags, "ctx"), 1)
        self.assertEqual(flags, [])

    def test_zero_matches_withholds_with_flag(self):
        df = self._df(["alpha", "beta"])
        flags = []
        self.assertIsNone(imp.find_row_unique(df, "GRAND TOTAL", 1, flags, "ctx"))
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["flag"], "row_lookup_not_unique")
        self.assertEqual(flags[0]["matches"], [])

    def test_multiple_matches_withhold_never_first_match(self):
        df = self._df(["alpha", "GRAND TOTAL", "beta", "grand total again", "GRAND TOTAL"])
        flags = []
        self.assertIsNone(imp.find_row_unique(df, "GRAND TOTAL", 1, flags, "ctx"))
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["matches"], [1, 3, 4])
        self.assertIn("withheld", flags[0]["effect"])


class TestPickColumn(unittest.TestCase):
    def test_preferred_column_used(self):
        flags = []
        val, col, basis = imp.pick_column({"13": 100.0, "15": 100.0}, ["13", "15"], "k", flags)
        self.assertEqual((val, col, basis), (100.0, "13", "pinned_column"))
        self.assertEqual(flags, [])

    def test_legitimate_zero_does_not_fall_through(self):
        # v0.1.0 used `vals.get("13") or vals.get("15")` — a real 0.0 would
        # silently fall through to the next column. Explicit None-checks fix it.
        flags = []
        val, col, basis = imp.pick_column({"13": 0.0, "15": 999.0}, ["13", "15"], "k", flags)
        self.assertEqual((val, col), (0.0, "13"))

    def test_missing_preferred_flags_heuristic(self):
        flags = []
        val, col, basis = imp.pick_column({"7": 5.0, "9": 9.0}, ["13", "15"], "k", flags)
        self.assertEqual((val, col, basis), (9.0, "9", "heuristic_max_inferred"))
        self.assertEqual(flags[0]["flag"], "appropriations_column_heuristic")
        self.assertIn("INFERRED", flags[0]["effect"])

    def test_empty_withholds(self):
        flags = []
        val, col, basis = imp.pick_column({}, ["13"], "k", flags)
        self.assertEqual((val, col, basis), (None, None, "withheld"))


class TestCheckFunctionsNullNeverZero(unittest.TestCase):
    def test_continuity_genuine_pass(self):
        passed, detail, present = imp.check_blgf_continuity(2721893465.33, 2721893465.33)
        self.assertTrue(passed)
        self.assertTrue(present)
        self.assertIn("2,721,893,465.33", detail)

    def test_continuity_null_never_treated_as_zero(self):
        # v0.1.0: abs((None or 0) - (None or 0)) <= 1 -> True (PASS on missing data!)
        passed, detail, present = imp.check_blgf_continuity(None, None)
        self.assertFalse(present)
        passed, detail, present = imp.check_blgf_continuity(None, 5.0)
        self.assertFalse(present)
        passed, detail, present = imp.check_blgf_continuity(5.0, None)
        self.assertFalse(present)

    def test_continuity_real_mismatch_fails(self):
        passed, detail, present = imp.check_blgf_continuity(100.0, 200.0)
        self.assertTrue(present)
        self.assertFalse(passed)

    def test_nta_quarterly_null_inputs(self):
        _, _, present = imp.check_nta_quarterly(None, 226672042.0)
        self.assertFalse(present)
        _, _, present = imp.check_nta_quarterly(906688165.0, None)
        self.assertFalse(present)

    def test_nta_quarterly_genuine(self):
        passed, detail, present = imp.check_nta_quarterly(906688165.0, 226672042.0)
        self.assertTrue(passed)
        self.assertTrue(present)
        self.assertIn("diff 3.00", detail)

    def test_df_ratio_bounds(self):
        passed, _, present = imp.check_df_ratio(180337633.0, 906688165.0)
        self.assertTrue(passed and present)
        passed, _, present = imp.check_df_ratio(100.0, 906688165.0)
        self.assertTrue(present)
        self.assertFalse(passed)
        _, _, present = imp.check_df_ratio(None, 906688165.0)
        self.assertFalse(present)
        _, _, present = imp.check_df_ratio(180337633.0, None)
        self.assertFalse(present)

    def test_budget_vs_sre_informational(self):
        passed, detail, present = imp.check_budget_vs_sre(1371443873.09, 1379761909.69)
        self.assertTrue(passed and present)
        self.assertIn("informational, not gated", detail)
        _, _, present = imp.check_budget_vs_sre(None, 1379761909.69)
        self.assertFalse(present)


class TestOverallStatus(unittest.TestCase):
    def _c(self, status, gated=True):
        return {"name": "x", "status": status, "detail": "", "gated": gated}

    def test_all_pass(self):
        self.assertEqual(imp.overall_status([self._c("PASS"), self._c("PASS")]), "PASS")

    def test_any_gated_fail(self):
        self.assertEqual(imp.overall_status([self._c("PASS"), self._c("FAIL")]), "FAIL")

    def test_not_verifiable_blocks_pass(self):
        self.assertEqual(imp.overall_status([self._c("PASS"), self._c("NOT_VERIFIABLE")]), "REVIEW")

    def test_fail_beats_not_verifiable(self):
        self.assertEqual(imp.overall_status([self._c("NOT_VERIFIABLE"), self._c("FAIL")]), "FAIL")

    def test_non_gated_not_verifiable_does_not_block(self):
        self.assertEqual(imp.overall_status([self._c("PASS"), self._c("NOT_VERIFIABLE", gated=False)]), "PASS")


class TestHygieneScan(unittest.TestCase):
    def test_clean_text_passes(self):
        self.assertEqual(imp.hygiene_scan('{"a": "City of Batac budget"}'), [])

    def test_blocklisted_name_refused(self):
        hits = imp.hygiene_scan('{"signatory": "Hon. PANGANDAMAN"}')
        self.assertTrue(any("PANGANDAMAN" in h for h in hits))

    def test_email_refused(self):
        hits = imp.hygiene_scan('{"contact": "treasurer@batac.gov.ph"}')
        self.assertTrue(any("email" in h for h in hits))

    def test_phone_refused(self):
        hits = imp.hygiene_scan('{"tel": "0917 123 4567"}')
        self.assertTrue(any("phone" in h for h in hits))


class TestRawErrorCellScan(unittest.TestCase):
    def test_xlsx_error_cells_detected_with_context(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fixture.xlsx"
            make_minimal_xlsx(p, error_cells=[("M4111", "#REF!"), ("V203", "#DIV/0!")],
                              clean_cells=[("N4111", "1371443873.09")])
            found = imp.scan_xlsx_error_cells(p, "fixture")
            self.assertEqual(len(found), 2)
            by_ref = {e["cell"]: e for e in found}
            self.assertEqual(by_ref["M4111"]["value"], "#REF!")
            self.assertEqual(by_ref["M4111"]["row"], 4110)
            self.assertEqual(by_ref["M4111"]["column"], 12)
            self.assertEqual(by_ref["M4111"]["sheet"], "Fixture")
            self.assertEqual(by_ref["V203"]["value"], "#DIV/0!")

    def test_clean_xlsx_yields_no_errors(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "clean.xlsx"
            make_minimal_xlsx(p, clean_cells=[("A1", "hello"), ("B2", "42")])
            self.assertEqual(imp.scan_xlsx_error_cells(p, "clean"), [])

    def test_dispatch_by_extension(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "fixture.xlsx"
            make_minimal_xlsx(p, error_cells=[("A1", "#N/A")])
            found = imp.scan_error_cells(p, "fixture")
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["value"], "#N/A")


class TestPinVerificationFailClosed(unittest.TestCase):
    def _fixture(self, td: Path, tamper=False, missing=False):
        scripts = td / "scripts"
        scripts.mkdir()
        data = td / "data"
        data.mkdir()
        payload = data / "file_a.xlsx"
        payload.write_bytes(b"genuine-bytes")
        manifest = {
            "sources": [
                {"key": "a", "file": "file_a.xlsx", "url": "https://example.test/a",
                 "sha256": sha256_file(payload), "bytes": payload.stat().st_size,
                 "role": "fixture"},
                {"key": "b", "file": "file_b.xlsx", "url": "https://example.test/b",
                 "sha256": "0" * 64, "bytes": 1, "role": "fixture", "data_dir_hint": "blgf"},
            ]
        }
        (scripts / "manifest.json").write_text(json.dumps(manifest))
        blgf = td / "blgf"
        blgf.mkdir()
        if not missing:
            (blgf / "file_b.xlsx").write_bytes(b"b-bytes" if not tamper else b"tampered")
        if tamper:
            payload.write_bytes(b"tampered-bytes")
        return scripts / "manifest.json", data, blgf

    def test_matching_pins_pass(self):
        with tempfile.TemporaryDirectory() as td:
            mpath, data, blgf = self._fixture(Path(td))
            # fix pin b to match the actual b file
            m = json.loads(mpath.read_text())
            b = blgf / "file_b.xlsx"
            m["sources"][1]["sha256"] = sha256_file(b)
            m["sources"][1]["bytes"] = b.stat().st_size
            mpath.write_text(json.dumps(m))
            files, prov, msha, manifest = imp.load_and_verify_pins(mpath, data, blgf)
            self.assertEqual(set(files), {"a", "b"})
            self.assertTrue(all(s["pin_verified"] for s in prov))
            self.assertEqual(files["b"], blgf / "file_b.xlsx")  # data_dir_hint routing

    def test_tampered_file_refused(self):
        with tempfile.TemporaryDirectory() as td:
            mpath, data, blgf = self._fixture(Path(td), tamper=True)
            with self.assertRaises(SystemExit) as ctx:
                imp.load_and_verify_pins(mpath, data, blgf)
            self.assertIn("pin mismatch", str(ctx.exception).lower() or str(ctx.exception))

    def test_missing_file_refused(self):
        with tempfile.TemporaryDirectory() as td:
            mpath, data, blgf = self._fixture(Path(td), missing=True)
            with self.assertRaises(SystemExit) as ctx:
                imp.load_and_verify_pins(mpath, data, blgf)
            self.assertIn("missing", str(ctx.exception).lower())

    def test_missing_manifest_refused(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(SystemExit):
                imp.load_and_verify_pins(Path(td) / "nope.json", Path(td), Path(td))


@unittest.skipUnless(REAL, "real mode requires RISE_LGU_IMPORT_REAL=1 + project venv + data dirs")
class TestRealMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "lgu-batac.json"
        cls.proc = subprocess.run(
            [str(VENV_PY), str(PRODUCER), "--data-dir", str(DATA_DIR),
             "--blgf-dir", str(BLGF_DIR), "--out", str(cls.out)],
            capture_output=True, text=True, cwd=ROOT)
        cls.artifact = json.loads(cls.out.read_text()) if cls.out.exists() else None

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exit_zero_and_status_pass(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stdout + self.proc.stderr)
        self.assertEqual(self.artifact["status"], "PASS")
        self.assertEqual(self.artifact["provenance"]["status"], "PASS")

    def test_all_pins_verified(self):
        prov = self.artifact["provenance"]
        self.assertTrue(prov["pin_verification"].startswith("passed"))
        self.assertEqual(len(prov["sources"]), 7)
        self.assertTrue(all(s["pin_verified"] for s in prov["sources"]))
        self.assertEqual(len(prov["manifest_sha256"]), 64)

    def test_reviewed_figures(self):
        a = self.artifact
        self.assertEqual(a["fy2026"]["income_target"]["nta"]["income_target"], 906688165.00)
        self.assertEqual(a["fy2026"]["q1_actuals"]["nta_received_q1"], 226672042.00)
        self.assertEqual(a["fy2026"]["appropriations_grand_total"], 1371443873.09)
        self.assertEqual(a["appropriations_by_year"]["fy2024"], 857266938.66)
        self.assertEqual(a["fy2026"]["twenty_percent_development_fund"]["program_total"], 180337633.00)
        self.assertEqual(a["fy2026"]["twenty_percent_development_fund"]["project_count"], 27)
        self.assertEqual(a["blgf_sre"]["fy2025_preliminary"]["nta"], 792683507.00)
        self.assertEqual(a["blgf_sre"]["fy2024"]["nta"], 668190387.00)
        # fund_balance_end is stored in the workbook as a float that does not
        # round-trip exactly (2721893465.3300004); compare at centavo grain.
        self.assertAlmostEqual(a["blgf_sre"]["fy2024"]["fund_balance_end"], 2721893465.33, places=2)
        self.assertAlmostEqual(a["blgf_sre"]["fy2025_preliminary"]["cash_balance_beginning"], 2721893465.33, places=2)

    def test_checks_all_pass_with_expected_names(self):
        checks = {c["name"]: c for c in self.artifact["provenance"]["checks"]}
        self.assertEqual(set(checks), {"blgf_balance_continuity", "nta_quarterly_release",
                                       "twenty_percent_df_ratio", "budget_vs_sre_income_target"})
        for name, c in checks.items():
            self.assertEqual(c["status"], "PASS", name)

    def test_error_cells_recorded_raw(self):
        ec = self.artifact["provenance"]["error_cells"]
        self.assertEqual(len(ec), 197)
        self.assertEqual(self.artifact["provenance"]["error_cell_summary"],
                         {"budget_2026": {"LBP 2 2026": 197}})
        gt = [e for e in ec if e["row"] == 4110]
        self.assertEqual(len(gt), 1)
        self.assertEqual(gt[0]["cell"], "M4111")
        self.assertEqual(gt[0]["value"], "#REF!")

    def test_column_basis_recorded(self):
        basis = self.artifact["provenance"]["appropriations_column_basis"]
        self.assertEqual(basis["fy2026"], {"column": "13", "basis": "pinned_column"})
        self.assertEqual(basis["fy2024"], {"column": "8", "basis": "pinned_column"})
        self.assertEqual(self.artifact["provenance"]["flags"], [])

    def test_caveats_verbatim_six(self):
        self.assertEqual(len(self.artifact["provenance"]["caveats"]), 6)

    def test_output_additive_only_vs_committed_artifact(self):
        """Reproducibility gate: a fresh producer run must reproduce the
        committed artifact's data sections, checks, caveats and source pins
        exactly. 'status' (top-level) and provenance metadata are excluded as
        allowed additive/volatile fields; everything else must match."""
        old = json.loads(COMMITTED_ARTIFACT.read_text())
        new = self.artifact
        o_data = {k: v for k, v in old.items() if k not in ("provenance", "status")}
        n_data = {k: v for k, v in new.items() if k not in ("provenance", "status")}
        self.assertEqual(o_data, n_data, "data sections changed")
        self.assertEqual(old["provenance"]["checks"], new["provenance"]["checks"])
        self.assertEqual(old["provenance"]["caveats"], new["provenance"]["caveats"])
        for so, sn in zip(old["provenance"]["sources"], new["provenance"]["sources"]):
            self.assertEqual(so["key"], sn["key"])
            self.assertEqual(so["sha256"], sn["sha256"])
            self.assertEqual(so["bytes"], sn["bytes"])
            self.assertEqual(so["url"], sn["url"])

    def test_hygiene_clean(self):
        text = self.out.read_text()
        self.assertEqual(imp.hygiene_scan(text), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
