#!/usr/bin/env python3
"""Tests for scripts/import_dbm_nta.py (DBM LBM NTA Annex A slice, D30).

Synthetic tests always run (invented fixture word-boxes; no real PDFs).
Real-mode tests are opt-in and FAIL rather than skip when explicitly requested
but unprovisioned:
  RISE_DBM_NTA_REAL=1 RISE_DBM_NTA_DATA_DIR=/tmp/dbm-nta-raw \
      python3 scripts/test_import_dbm_nta.py -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("import_dbm_nta", ROOT / "scripts" / "import_dbm_nta.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)

REAL = os.environ.get("RISE_DBM_NTA_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_DBM_NTA_DATA_DIR", "/tmp/dbm-nta-raw"))
MANIFEST_PATH = ROOT / "scripts" / "dbm-nta-source-manifest.json"
MANIFEST = json.loads(MANIFEST_PATH.read_text())
if REAL:
    missing = [d["file"] for d in MANIFEST["documents"] if not (DATA_DIR / d["file"]).exists()]
    if missing:
        raise SystemExit(f"RISE_DBM_NTA_REAL=1 but pinned PDFs missing in {DATA_DIR}: {missing}")

REGIONS2 = ["REGION I", "REGION II"]
COLS = m.COLUMNS


# ----------------------------------------------------------- synthetic words

def w(text, xc, y, width=60.0, height=10.0):
    return {"x0": xc - width / 2, "y0": y, "x1": xc + width / 2, "y1": y + height, "text": text}


COL_X = [350.0, 450.0, 550.0, 650.0, 750.0]


def table_words(rows, y0=100.0, dy=20.0, name_x=150.0, header="NTAP36,000"):
    """rows: list of (name, [5 cell strings or None]). Cells at fixed column
    x-centers; name words left of the cell area. Optional header line above."""
    words = []
    if header:
        words.append(w(header, 400.0, y0 - 40.0, width=200.0))
    y = y0
    for name, cells in rows:
        for i, part in enumerate(name.split()):
            words.append(w(part, name_x + i * 70.0, y, width=60.0))
        for ci, cell in enumerate(cells):
            if cell is None:
                continue
            if isinstance(cell, (list, tuple)):  # split token (OCR fragment)
                for j, frag in enumerate(cell):
                    words.append(w(frag, COL_X[ci] + j * 40.0, y, width=60.0))
            else:
                words.append(w(cell, COL_X[ci], y, width=60.0))
        y += dy
    return words


def good_rows():
    """Fresh fixture each call — tests mutate rows, so never share state."""
    return [
        ("REGION I", ["1,000", "2,000", "3,000", "4,000", "10,000"]),
        ("REGION II", ["5,000", "6,000", "7,000", "8,000", "26,000"]),
        ("GRAND TOTAL", ["6,000", "8,000", "10,000", "12,000", "36,000"]),
    ]


def make_doc(key="synthetic-doc", regions_key="regions2"):
    return {
        "key": key, "lbm_number": "T-1", "role": "synthetic test document",
        "fiscal_year": 2026, "memo_date": "2026-01-01",
        "article_url": "https://example.invalid/article", "pdf_url": "https://example.invalid/pdf",
        "file": "dummy.pdf", "sha256": "0" * 64, "bytes": 0,
        "annex_page": 1, "expected_regions": regions_key, "retrieved_utc": "2026-01-01",
    }


def run_synthetic(doc, manifest, words_text, words_ocr, tmpdir, memo_words=None, memo_pin=None):
    """Run process_document end-to-end on synthetic word boxes."""
    dummy = Path(tmpdir) / doc["file"]
    dummy.write_bytes(b"dummy")
    doc = dict(doc)
    doc["bytes"] = dummy.stat().st_size
    doc["sha256"] = m.sha256_file(dummy)
    manifest = dict(manifest)
    manifest["regions2"] = REGIONS2
    if memo_pin:
        manifest["memo_control_pins"] = {doc["key"]: memo_pin}

    orig = {k: getattr(m, k) for k in (
        "pdfinfo_meta", "extract_text_channel_words", "extract_ocr_channel_words")}
    m.pdfinfo_meta = lambda p: {"producer": "synthetic"}
    m.extract_text_channel_words = lambda p, page: (memo_words if (memo_words is not None and page == 99)
                                                    else words_text)
    m.extract_ocr_channel_words = lambda p, page, cache: (words_ocr, False)
    try:
        result, dec = m.process_document(doc, manifest, Path(tmpdir), skip_ocr=False)
    finally:
        for k, v in orig.items():
            setattr(m, k, v)
    return result, dec


def cell(result, region, column):
    for r in result["rows"]:
        if r["region"] == region:
            for c in r["cells"]:
                if c["column"] == column:
                    return c
    raise KeyError((region, column))


# ------------------------------------------------------------------- tests

class TestNumberParsing(unittest.TestCase):
    def test_strict_grouped(self):
        v, status, codes = m.parse_number("1,034,604,869,000")
        self.assertEqual(v, Decimal("1034604869000"))
        self.assertEqual(status, "strict")
        self.assertEqual(codes, [])

    def test_plain_digits_flagged(self):
        v, status, codes = m.parse_number("8869249627")
        self.assertEqual(v, Decimal("8869249627"))
        self.assertEqual(codes, ["separators_missing"])

    def test_mixed_separator_artifact_withheld(self):
        for raw in ("239,045,960.732", "11.266.846,178", "13,115,412.171"):
            v, status, codes = m.parse_number(raw)
            self.assertIsNone(v, raw)
            self.assertIn("separator_artifact_withheld", codes, raw)

    def test_bad_grouping_artifact_withheld(self):
        v, status, codes = m.parse_number("8,5610,443,296")  # OCR digit insertion
        self.assertIsNone(v)
        self.assertIn("bad_grouping_artifact_withheld", codes)

    def test_unparseable(self):
        v, _, codes = m.parse_number("abc")
        self.assertIsNone(v)
        self.assertIn("unparseable_token_withheld", codes)

    def test_format_grouped_roundtrip(self):
        self.assertEqual(m.format_grouped(Decimal("1190509672000")), "1,190,509,672,000")


class TestHeaderParsing(unittest.TestCase):
    def test_direct_p(self):
        v, rule, raw, codes = m.parse_header_stated_total("NTAP1,034,604,869,000")
        self.assertEqual(v, Decimal("1034604869000"))
        self.assertEqual(rule, "direct_P")
        self.assertEqual(codes, [])

    def test_leading_one_as_capital_i(self):
        v, rule, raw, codes = m.parse_header_stated_total("NTA PI,190,509,672,000")
        self.assertEqual(v, Decimal("1190509672000"))
        self.assertEqual(rule, "leading_one_as_capital_I")
        self.assertIn("peso_leading_one_normalized", codes)

    def test_leading_one_as_lowercase_l(self):
        v, rule, raw, codes = m.parse_header_stated_total("NTA Pl.190,509,672,000")
        self.assertEqual(v, Decimal("1190509672000"))
        self.assertEqual(rule, "leading_one_as_lowercase_l")

    def test_peso_sign_and_clean(self):
        v, rule, _, _ = m.parse_header_stated_total("NTA ₱1,190,509,672,000")
        self.assertEqual((v, rule), (Decimal("1190509672000"), "direct_peso_sign"))
        v, rule, _, _ = m.parse_header_stated_total("NTA 1,190,509,672,000")
        self.assertEqual((v, rule), (Decimal("1190509672000"), "direct_clean"))

    def test_label_line_not_a_header(self):
        v, rule, raw, codes = m.parse_header_stated_total("CY 2025 NTA OF LGUs Annex A")
        self.assertIsNone(v)
        self.assertIn("header_unparsed", codes)

    def test_unknown_form_withheld(self):
        v, rule, raw, codes = m.parse_header_stated_total("NTA xyzzy 123")
        self.assertIsNone(v)


class TestCellNumeric(unittest.TestCase):
    def test_name_digits_are_not_cells(self):
        for t in ("1", "11", "111", "454"):
            self.assertFalse(m.is_cell_numeric(t), t)

    def test_real_cells(self):
        for t in ("1,000", "8869249627", "11.266.846,178", ",681", "25,436,442"):
            self.assertTrue(m.is_cell_numeric(t), t)


class TestSyntheticEndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_doc(self, words_text, words_ocr, **kw):
        return run_synthetic(make_doc(), {}, words_text, words_ocr, self.tmp.name, **kw)

    def test_dual_channel_all_identities_pass(self):
        words = table_words(good_rows())
        result, _ = self.run_doc(words, [dict(x) for x in words])
        self.assertEqual(result["status"], "PASS", result["flags"])
        self.assertEqual(result["withheld_cell_count"], 0)
        for name, iv in result["identities"].items():
            self.assertEqual(iv["status"], "pass", (name, iv))
        c = cell(result, "REGION I", "cities")
        self.assertEqual(c["value"], "2000")
        self.assertEqual(c["provenance"], "dual_channel_agreement")
        self.assertEqual(result["header"]["stated_total"], "36000")

    def test_channel_conflict_withholds_cell(self):
        words_t = table_words(good_rows())
        rows_ocr = [list(r) for r in good_rows()]
        rows_ocr[0][1][1] = "9,999"  # OCR disagrees on REGION I cities
        words_o = table_words([(n, c) for n, c in rows_ocr])
        result, _ = self.run_doc(words_t, words_o)
        c = cell(result, "REGION I", "cities")
        self.assertIsNone(c["value"])
        self.assertIn("channel_conflict_cell_withheld", c["codes"])
        self.assertEqual(result["status"], "REVIEW")
        self.assertEqual(result["identities"]["row_identities"]["status"], "not_verifiable")

    def test_artifact_in_one_channel_resolves_from_other(self):
        words_t = table_words(good_rows())
        rows_ocr = [list(r) for r in good_rows()]
        rows_ocr[0][1][1] = "2.000"  # separator artifact in OCR only
        words_o = table_words([(n, c) for n, c in rows_ocr])
        result, _ = self.run_doc(words_t, words_o)
        c = cell(result, "REGION I", "cities")
        self.assertEqual(c["value"], "2000")
        self.assertEqual(c["provenance"], "single_channel_text")
        self.assertIn("separator_artifact_withheld", c["codes"])

    def test_split_number_is_ambiguous_not_truncated(self):
        words_t = table_words(good_rows())
        rows_ocr = [list(r) for r in good_rows()]
        rows_ocr[0][1][1] = ["2,000", "000"]  # OCR split a number into two tokens
        words_o = table_words([(n, c) for n, c in rows_ocr])
        result, _ = self.run_doc(words_t, words_o)
        c = cell(result, "REGION I", "cities")
        # OCR channel must NOT contribute a clean truncated '2,000';
        # text resolves single-channel instead
        self.assertEqual(c["value"], "2000")
        self.assertEqual(c["provenance"], "single_channel_text")
        self.assertIn("cell_ambiguous_in_channel", c["codes"])

    def test_stray_name_digit_does_not_hijack_columns(self):
        gr = good_rows()
        rows = [("REGION 1", gr[0][1])] + gr[1:]  # 'REGION 1' for 'REGION I'
        words = table_words(rows)
        result, _ = self.run_doc(words, [dict(x) for x in words])
        r1 = [r for r in result["rows"] if r["region"] == "REGION I"][0]
        self.assertEqual(r1["name_observed"]["text"], "REGION 1")
        self.assertEqual(cell(result, "REGION I", "provinces")["value"], "1000")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("row_name_positional_inferred", codes)

    def test_name_conflict_withholds_row_from_channel(self):
        words_t = table_words(good_rows())
        gr = good_rows()
        rows_ocr = [("REGION I", gr[0][1]),
                    ("REGION I", gr[1][1]),  # position 2 claims REGION I again
                    gr[2]]
        words_o = table_words(rows_ocr)
        result, _ = self.run_doc(words_t, words_o)
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("row_name_conflict", codes)
        # REGION II resolves from text only
        c = cell(result, "REGION II", "provinces")
        self.assertEqual(c["value"], "5000")
        self.assertEqual(c["provenance"], "single_channel_text")

    def test_row_count_mismatch_untrusts_channel(self):
        words_t = table_words(good_rows())
        words_o = table_words(good_rows()[:2])  # OCR missing the GRAND TOTAL row
        result, _ = self.run_doc(words_t, words_o)
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("row_count_mismatch", codes)
        self.assertIn("channel_position_unvalidated", codes)
        self.assertEqual(result["status"], "REVIEW")

    def test_identity_failure_gives_fail_status(self):
        rows = [list(r) for r in good_rows()]
        rows[2][1][4] = "36,001"  # GRAND TOTAL overall off by one
        words = table_words([(n, c) for n, c in rows], header="NTAP36,001")
        result, _ = self.run_doc(words, [dict(x) for x in words])
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["identities"]["grand_row_identity"]["status"], "fail")
        self.assertEqual(result["identities"]["header_stated_identity"]["status"], "pass")

    def test_header_unparsed_not_verifiable(self):
        words = table_words(good_rows(), header="CY 2026 NTA OF LGUs")
        result, _ = self.run_doc(words, [dict(x) for x in words])
        self.assertIsNone(result["header"]["stated_total"])
        self.assertEqual(result["identities"]["header_stated_identity"]["status"], "not_verifiable")
        self.assertEqual(result["status"], "REVIEW")

    def test_memo_control_pins_corroborated(self):
        memo_words = [
            w("BIR", 200.0, 100.0), w("868,654,499,000", 500.0, 100.0, width=120.0),
            w("BOC", 200.0, 120.0), w("321,788,965,000", 500.0, 120.0, width=120.0),
            w("Other", 200.0, 140.0), w("agencies", 260.0, 140.0),
            w("66,208,000", 500.0, 140.0, width=100.0),
            w("TOTAL", 200.0, 160.0), w("1,190,509,672,000", 500.0, 160.0, width=120.0),
            w("The", 200.0, 200.0), w("FY", 240.0, 200.0), w("2026", 280.0, 200.0),
            w("NTA", 320.0, 200.0), w("level", 360.0, 200.0), w("is", 400.0, 200.0),
            w("Php", 430.0, 200.0), w("155,904,803,000", 560.0, 200.0, width=120.0),
            w("or", 640.0, 200.0), w("15.07%", 680.0, 200.0), w("higher", 730.0, 200.0),
        ]
        pin = {"page": 99, "section": "2.2.1",
               "source_table": {"bir": 868654499000, "boc": 321788965000,
                                "other_agencies_btr": 66208000, "total": 1190509672000},
               "increase_stated_php": 155904803000, "increase_stated_pct": "15.07"}
        # annex GT overall must equal the memo total; build a footing table
        # from the real LBM 92B GRAND TOTAL row minus a footing REGION II row
        gt = ["273,817,224,560", "274,103,597,953", "404,486,915,087", "238,101,934,400", "1,190,509,672,000"]
        r2 = ["10,000,000,000", "20,000,000,000", "30,000,000,000", "40,000,000,000", "100,000,000,000"]
        r1 = [str(int(g.replace(",", "")) - int(r.replace(",", ""))) for g, r in zip(gt, r2)]
        r1 = [f"{int(x):,}" for x in r1]
        rows = [("REGION I", r1), ("REGION II", r2), ("GRAND TOTAL", gt)]
        # verify the synthetic table foots before running
        for n, cells in rows[:2]:
            assert sum(int(x.replace(",", "")) for x in cells[:4]) == int(cells[4].replace(",", "")), (n, cells)
        for ci in range(5):
            assert sum(int(rows[ri][1][ci].replace(",", "")) for ri in range(2)) == int(rows[2][1][ci].replace(",", ""))
        assert sum(int(x.replace(",", "")) for x in rows[2][1][:4]) == int(rows[2][1][4].replace(",", ""))
        words = table_words([(n, c) for n, c in rows], header="NTAP1,190,509,672,000")
        result, _ = self.run_doc(words, [dict(x) for x in words],
                                 memo_words=memo_words, memo_pin=pin)
        self.assertEqual(result["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        self.assertEqual(result["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")

    def test_memo_pin_disagreement_not_verifiable(self):
        memo_words = [
            w("BIR", 200.0, 100.0), w("999,999,999,000", 500.0, 100.0, width=120.0),
            w("TOTAL", 200.0, 160.0), w("1,190,509,672,000", 500.0, 160.0, width=120.0),
        ]
        pin = {"page": 99, "section": "2.2.1",
               "source_table": {"bir": 868654499000, "boc": 321788965000,
                                "other_agencies_btr": 66208000, "total": 1190509672000},
               "increase_stated_php": 155904803000, "increase_stated_pct": "15.07"}
        words = table_words(good_rows())
        result, _ = self.run_doc(words, [dict(x) for x in words],
                                 memo_words=memo_words, memo_pin=pin)
        self.assertEqual(result["identities"]["memo:memo_control_table"]["status"], "not_verifiable")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("memo_pin_disagreement", codes)


# ---------------------------------------------------------------- real mode

@unittest.skipUnless(REAL, "real mode requires RISE_DBM_NTA_REAL=1 + RISE_DBM_NTA_DATA_DIR")
class TestRealMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "dbm-nta.json"
        cls.proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "import_dbm_nta.py"),
             "--data-dir", str(DATA_DIR), "--out", str(cls.out)],
            capture_output=True, text=True)
        cls.artifact = json.loads(cls.out.read_text())
        cls.docs = cls.artifact["documents"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exit_code_matches_status(self):
        worst = self.artifact["status"]
        self.assertIn(worst, ("PASS", "REVIEW", "FAIL"))
        self.assertEqual(self.proc.returncode, 0 if worst == "PASS" else 2,
                         self.proc.stderr[-500:])

    def test_all_pins_verify(self):
        for d in MANIFEST["documents"]:
            doc = self.docs[d["key"]]
            self.assertTrue(doc.get("pin_verified"), d["key"])
            self.assertEqual(doc["source"]["sha256_observed"], d["sha256"])
            self.assertEqual(doc["source"]["bytes_observed"], d["bytes"])

    def test_region_counts_per_document(self):
        a90 = self.docs["lbm-90a-fy2025-final"]
        regions90 = [r["region"] for r in a90["rows"] if r["region"] != "GRAND TOTAL"]
        self.assertEqual(len(regions90), 17)
        self.assertNotIn("NEGROS ISLAND REGION", regions90)
        for k in ("lbm-92-fy2026-indicative", "lbm-92a-fy2026-adjusted", "lbm-92b-fy2026-final"):
            regions = [r["region"] for r in self.docs[k]["rows"] if r["region"] != "GRAND TOTAL"]
            self.assertEqual(len(regions), 18, k)
            self.assertIn("NEGROS ISLAND REGION", regions, k)

    def test_region1_cities_chain(self):
        chain = self.artifact["cross_document"]["region1_cities_chain"]
        self.assertEqual(chain["lbm-90a-fy2025-final"]["region1_cities"], "7814823499")
        self.assertEqual(chain["lbm-92-fy2026-indicative"]["region1_cities"], "8960917942")
        self.assertEqual(chain["lbm-92a-fy2026-adjusted"]["region1_cities"], "8869249627")
        self.assertEqual(chain["lbm-92b-fy2026-final"]["region1_cities"], "8869249627")

    def test_grand_totals(self):
        def gt(key):
            for r in self.docs[key]["rows"]:
                if r["region"] == "GRAND TOTAL":
                    return {c["column"]: c["value"] for c in r["cells"]}
            raise KeyError(key)
        self.assertEqual(gt("lbm-90a-fy2025-final")["grand_total"], "1034604869000")
        for k in ("lbm-92-fy2026-indicative", "lbm-92a-fy2026-adjusted", "lbm-92b-fy2026-final"):
            self.assertEqual(gt(k)["grand_total"], "1190509672000", k)

    def test_clean_documents_foot_everywhere(self):
        for k in ("lbm-90a-fy2025-final", "lbm-92-fy2026-indicative", "lbm-92b-fy2026-final"):
            doc = self.docs[k]
            self.assertEqual(doc["withheld_cell_count"], 0, k)
            for name, iv in doc["identities"].items():
                self.assertEqual(iv["status"], "pass", (k, name, iv))

    def test_92a_withheld_cells_are_null_not_zero(self):
        doc = self.docs["lbm-92a-fy2026-adjusted"]
        withheld = [(r["region"], c["column"]) for r in doc["rows"] for c in r["cells"]
                    if c["value"] is None]
        self.assertEqual(sorted(withheld), sorted([
            ("REGION II", "municipalities"),
            ("REGION III", "cities"),
            ("REGION III", "barangays"),
        ]))
        for r in doc["rows"]:
            for c in r["cells"]:
                if c["value"] is None:
                    self.assertNotEqual(c["value"], "0")
        self.assertEqual(doc["identities"]["grand_row_identity"]["status"], "pass")
        self.assertEqual(doc["identities"]["header_stated_identity"]["status"], "pass")

    def test_92b_known_hazard_cells_resolved(self):
        doc = self.docs["lbm-92b-fy2026-final"]

        def val(region, col):
            for r in doc["rows"]:
                if r["region"] == region:
                    for c in r["cells"]:
                        if c["column"] == col:
                            return c["value"]
            raise KeyError((region, col))
        # image-verified values from the 2026-12-28 visual review
        self.assertEqual(val("CORDILLERA ADMINISTRATIVE REGION", "provinces"), "11266846178")
        self.assertEqual(val("REGION IX", "provinces"), "13115412171")
        self.assertEqual(val("REGION V", "cities"), "8510443296")   # OCR digit-insertion caught
        self.assertEqual(val("REGION VIII", "provinces"), "16114945681")  # OCR split caught

    def test_cross_document_checks(self):
        cross = self.artifact["cross_document"]
        self.assertEqual(cross["fy2026_grand_total_row_invariance"]["status"], "pass")
        self.assertEqual(cross["memo_stated_increase_check"]["status"], "pass")
        self.assertEqual(cross["memo_stated_increase_check"]["computed_annex_diff"], "155904803000")
        for v in cross["fy2026_minus_fy2025_pool_diff"].values():
            self.assertEqual(v, "155904803000")

    def test_memo_control_reextracted(self):
        doc = self.docs["lbm-92-fy2026-indicative"]
        re = doc["memo_control"]["reextracted"]
        self.assertEqual(re["bir"], "868654499000")
        self.assertEqual(re["boc"], "321788965000")
        self.assertEqual(re["other_agencies_btr"], "66208000")
        self.assertEqual(re["total"], "1190509672000")
        self.assertEqual(doc["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        self.assertEqual(doc["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")

    def test_no_signatory_names_in_artifact(self):
        text = json.dumps(self.artifact).upper()
        for name in ("PANGANDAMAN", "TOLEDO"):
            self.assertNotIn(name, text)

    def test_scope_note_and_generator(self):
        self.assertEqual(self.artifact["generator"], m.GENERATOR)
        note = self.artifact["scope_note"].lower()
        self.assertIn("aggregates only", note)
        self.assertIn("per-lgu shares are not published", note)
        self.assertIn("null, never zero", note)


if __name__ == "__main__":
    unittest.main(verbosity=2)
