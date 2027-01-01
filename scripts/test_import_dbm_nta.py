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
    m.extract_ocr_channel_words = lambda p, page, cache, **kw: (words_ocr, False)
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


# ------------------------------------------------- D33: visual pins, channels

class TestVisualPinsAndChannels(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def _manifest_with_pins(self, doc, rows_pins, header_pin="36000"):
        return {
            "documents": [doc],
            "visual_review_pins": {doc["key"]: {
                "method": "synthetic fixture", "reviewed_utc": "2026-01-01",
                "header_stated_total": header_pin,
                "rows": rows_pins,
            }},
        }

    def test_visual_pin_corroborated(self):
        doc = make_doc()
        pins = {
            "REGION I": {"provinces": "1000", "cities": "2000", "municipalities": "3000",
                         "barangays": "4000", "grand_total": "10000"},
            "GRAND TOTAL": {"provinces": "6000", "cities": "8000", "municipalities": "10000",
                            "barangays": "12000", "grand_total": "36000"},
        }
        manifest = self._manifest_with_pins(doc, pins)
        words = table_words(good_rows())
        result, _ = run_synthetic(doc, manifest, words, [dict(x) for x in words], self.tmp.name)
        self.assertTrue(result["visual_review"]["all_corroborated"])
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("visual_pin_corroborated", codes)
        self.assertNotIn("visual_pin_disagreement", codes)

    def test_visual_pin_disagreement_fails_closed(self):
        doc = make_doc()
        pins = {"REGION I": {"provinces": "9999"}}  # wrong pin
        manifest = self._manifest_with_pins(doc, pins)
        words = table_words(good_rows())
        result, _ = run_synthetic(doc, manifest, words, [dict(x) for x in words], self.tmp.name)
        self.assertFalse(result["visual_review"]["all_corroborated"])
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("visual_pin_disagreement", codes)
        severities = {f["code"]: f["severity"] for f in result["flags"]}
        self.assertEqual(severities["visual_pin_disagreement"], "verification")
        self.assertEqual(result["status"], "REVIEW")  # verification flag forces REVIEW

    def test_visual_pin_withheld_cell_not_verifiable(self):
        doc = make_doc()
        pins = {"REGION I": {"provinces": "1000"}}
        manifest = self._manifest_with_pins(doc, pins)
        rows = good_rows()
        words_text = table_words(rows)
        # ocr channel conflicts on REGION I provinces -> cell withheld
        rows_ocr = [list(r) for r in rows]
        rows_ocr[0] = ("REGION I", ["1,001", "2,000", "3,000", "4,000", "10,000"])
        words_ocr = table_words([tuple(r) for r in rows_ocr])
        result, _ = run_synthetic(doc, manifest, words_text, words_ocr, self.tmp.name)
        self.assertIsNone(cell(result, "REGION I", "provinces")["value"])
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("visual_pin_not_verifiable", codes)
        self.assertFalse(result["visual_review"]["all_corroborated"])

    def test_ocr_only_channel_config(self):
        doc = make_doc()
        doc["channels"] = ["ocr", "ocr_b"]
        manifest = {"documents": [doc]}
        words = table_words(good_rows())
        # text channel must never be consulted for this document
        orig_text = m.extract_text_channel_words
        orig_ocr = m.extract_ocr_channel_words
        m.extract_text_channel_words = lambda p, page: (_ for _ in ()).throw(AssertionError("text channel called"))
        m.extract_ocr_channel_words = lambda p, page, cache, **kw: (words, False)
        try:
            dummy = Path(self.tmp.name) / doc["file"]
            dummy.write_bytes(b"dummy")
            doc = dict(doc)
            doc["bytes"] = dummy.stat().st_size
            doc["sha256"] = m.sha256_file(dummy)
            manifest = dict(manifest)
            manifest["regions2"] = REGIONS2
            orig_info = m.pdfinfo_meta
            m.pdfinfo_meta = lambda p: {"producer": "synthetic"}
            try:
                result, _ = m.process_document(doc, manifest, Path(self.tmp.name), skip_ocr=False)
            finally:
                m.pdfinfo_meta = orig_info
        finally:
            m.extract_text_channel_words = orig_text
            m.extract_ocr_channel_words = orig_ocr
        self.assertEqual(result["channels_configured"], ["ocr", "ocr_b"])
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("text_layer_absent", codes)
        self.assertIn("ocr_dual_render_reduced_independence", codes)
        # both OCR renderings agree -> dual_channel_agreement provenance
        self.assertEqual(cell(result, "REGION I", "provinces")["provenance"], "dual_channel_agreement")
        self.assertEqual(result["identities"]["header_stated_identity"]["status"], "pass")

    def test_unknown_channel_fails(self):
        doc = make_doc()
        doc["channels"] = ["bogus"]
        manifest = {"documents": [doc], "regions2": REGIONS2}
        words = table_words(good_rows())
        dummy = Path(self.tmp.name) / doc["file"]
        dummy.write_bytes(b"dummy")
        doc = dict(doc)
        doc["bytes"] = dummy.stat().st_size
        doc["sha256"] = m.sha256_file(dummy)
        orig_info, orig_text = m.pdfinfo_meta, m.extract_text_channel_words
        m.pdfinfo_meta = lambda p: {"producer": "synthetic"}
        m.extract_text_channel_words = lambda p, page: words
        try:
            result, _ = m.process_document(doc, manifest, Path(self.tmp.name), skip_ocr=False)
        finally:
            m.pdfinfo_meta, m.extract_text_channel_words = orig_info, orig_text
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("pin_mismatch", codes)

    def test_parse_tsv_dpi_scaling(self):
        tsv = "level\tpage\tblock\tpar\tline\tword\tleft\ttop\twidth\theight\tconf\ttext\n" \
              "5\t1\t1\t1\t1\t1\t300\t100\t60\t10\t95\thello\n"
        w300 = m.parse_tsv(tsv, dpi=300)[0]
        w600 = m.parse_tsv(tsv, dpi=600)[0]
        self.assertAlmostEqual(w300["x0"], 72.0)   # 300 * 72/300
        self.assertAlmostEqual(w600["x0"], 36.0)   # 300 * 72/600


# ------------------------------------------- D35: identity-failure hardening

class TestIdentityHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_doc(self, words_text, words_ocr, **kw):
        return run_synthetic(make_doc(), {}, words_text, words_ocr, self.tmp.name, **kw)

    def _leading_one_fixture(self):
        """Mimics the real LBM 87 p.14 REGION VIII cities case: the text channel
        cannot parse the cell (stray-mark artifact) and fresh OCR inserts a
        leading 1. REGION I cities: text '&apos;2,000' (unparseable), ocr '12,000'."""
        rows_t = [list(r) for r in good_rows()]
        rows_t[0][1][1] = "&apos;2,000"          # text channel: unparseable token
        words_t = table_words([(n, c) for n, c in rows_t])
        rows_o = [list(r) for r in good_rows()]
        rows_o[0][1][1] = "12,000"               # ocr channel: leading-1 insertion
        words_o = table_words([(n, c) for n, c in rows_o])
        return words_t, words_o

    def test_single_channel_culprit_withheld_with_attribution(self):
        words_t, words_o = self._leading_one_fixture()
        result, _ = self.run_doc(words_t, words_o)
        c = cell(result, "REGION I", "cities")
        # the wrong single-channel value is NOT presented as resolved data
        self.assertIsNone(c["value"])
        self.assertIn("identity_failed_cell_withheld", c["codes"])
        self.assertEqual(c["raw_by_channel"].get("ocr"), "12,000")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("identity_failed_original", codes)
        self.assertIn("identity_attribution_recorded", codes)
        self.assertIn("identity_failed_cell_withheld", codes)
        # original failure preserved
        before = result["identities_before_withholding"]
        self.assertEqual(before["row_identities"]["status"], "fail")
        self.assertEqual(before["column_identities"]["status"], "fail")
        # recomputed identities are not_verifiable, never a silent pass
        self.assertEqual(result["identities"]["row_identities"]["status"], "not_verifiable")
        self.assertEqual(result["identities"]["column_identities"]["status"], "not_verifiable")
        self.assertEqual(result["status"], "REVIEW")
        # unimplicated cells stay resolved
        self.assertEqual(cell(result, "REGION II", "cities")["value"], "6000")
        self.assertEqual(cell(result, "REGION I", "provinces")["value"], "1000")

    def test_dual_channel_failure_keeps_fail_no_withholding(self):
        rows = [list(r) for r in good_rows()]
        rows[2][1][4] = "36,001"  # GT overall wrong in BOTH channels
        words = table_words([(n, c) for n, c in rows], header="NTAP36,001")
        result, _ = self.run_doc(words, [dict(x) for x in words])
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["identities"]["grand_row_identity"]["status"], "fail")
        codes = [f["code"] for f in result["flags"]]
        self.assertNotIn("identity_failed_cell_withheld", codes)
        # dual-channel-corroborated cells are never nulled by the hardening
        self.assertEqual(cell(result, "GRAND TOTAL", "grand_total")["value"], "36001")

    def test_ambiguous_attribution_conservative_fallback(self):
        """Two independent single-channel errors: no single adjustment fixes all
        identities -> no clean attribution -> conservative fallback withholds all
        candidate single-channel cells in the failing scopes."""
        rows_t = [list(r) for r in good_rows()]
        rows_t[0][1][1] = "&apos;2,000"   # REGION I cities unparseable in text
        rows_t[1][1][2] = "&apos;7,000"   # REGION II municipalities unparseable in text
        words_t = table_words([(n, c) for n, c in rows_t])
        rows_o = [list(r) for r in good_rows()]
        rows_o[0][1][1] = "12,000"        # +10,000 error
        rows_o[1][1][2] = "12,000"       # +5,000 error
        words_o = table_words([(n, c) for n, c in rows_o])
        result, _ = self.run_doc(words_t, words_o)
        codes = [f["code"] for f in result["flags"]]
        self.assertNotIn("identity_attribution_recorded", codes)
        self.assertIsNone(cell(result, "REGION I", "cities")["value"])
        self.assertIsNone(cell(result, "REGION II", "municipalities")["value"])
        self.assertEqual(result["status"], "REVIEW")

    def test_prose_total_pin_reextracted(self):
        """A memo that states the pool total in prose (no table TOTAL row) is
        pinned via total_prose_regex and re-extracted strictly."""
        memo_words = [
            w("BIR", 100.0, 100.0), w("30,000", 300.0, 100.0),
            w("BOC", 100.0, 120.0), w("5,000", 300.0, 120.0),
            w("Other", 100.0, 140.0), w("agencies", 160.0, 140.0), w("(as", 220.0, 140.0),
            w("certified", 280.0, 140.0), w("by", 340.0, 140.0), w("the", 380.0, 140.0),
            w("BTr)", 420.0, 140.0), w("1,000", 500.0, 140.0),
            w("LGUs,", 100.0, 170.0), w("the", 160.0, 170.0), w("total", 200.0, 170.0),
            w("NTA", 250.0, 170.0), w("shares", 300.0, 170.0), w("of", 360.0, 170.0),
            w("LGUs", 400.0, 170.0), w("shall", 450.0, 170.0), w("be", 500.0, 170.0),
            w("Php", 540.0, 170.0), w("36,000", 600.0, 170.0),
            w("The", 100.0, 200.0), w("FY", 140.0, 200.0), w("2026", 180.0, 200.0),
            w("NTA", 230.0, 200.0), w("level", 280.0, 200.0), w("is", 330.0, 200.0),
            w("Php", 370.0, 200.0), w("1,000", 420.0, 200.0), w("or", 480.0, 200.0),
            w("2.5%", 520.0, 200.0), w("higher", 570.0, 200.0),
        ]
        pin = {
            "page": 99,
            "source_table": {"bir": 30000, "boc": 5000, "other_agencies_btr": 1000, "total": 36000},
            "total_prose_regex": r"shall be Php\s*([\d.,]+)",
            "increase_stated_php": 1000,
            "increase_stated_pct": "2.5",
        }
        words = table_words(good_rows())
        result, _ = self.run_doc(words, [dict(x) for x in words], memo_words=memo_words, memo_pin=pin)
        re = result["memo_control"]["reextracted"]
        self.assertEqual(re["bir"], "30000")
        self.assertEqual(re["boc"], "5000")
        self.assertEqual(re["other_agencies_btr"], "1000")
        self.assertEqual(re["total"], "36000")
        self.assertEqual(re["increase_stated_php"], "1000")
        self.assertEqual(result["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        self.assertEqual(result["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")

    def test_comma_decimal_pct_normalized(self):
        self.assertEqual(m.norm_pct("6,23"), "6.23")
        self.assertEqual(m.norm_pct("18.73"), "18.73")
        m_line = m.INCREASE_RX.search("The FY 2024 NTA level is Php 51,106,271,000 or 6,23% higher")
        self.assertIsNotNone(m_line)
        self.assertEqual(m.norm_pct(m_line.group(2)), "6.23")
        self.assertEqual(m_line.group(1), "51,106,271,000")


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

    # ---- D33: FY2024 final (LBM 87-A, pure image scan) and FY2025 indicative (LBM 90)

    def test_fy2024_final_document(self):
        d = self.docs["lbm-87a-fy2024-final"]
        self.assertTrue(d["pin_verified"])
        self.assertEqual(d["fiscal_year"], 2024)
        self.assertEqual(d["withheld_cell_count"], 0)
        for name, iv in d["identities"].items():
            self.assertEqual(iv["status"], "pass", (name, iv))
        # pure image scan: OCR-only channels with recorded reduced independence
        self.assertEqual(d["channels_configured"], ["ocr", "ocr_b"])
        codes = [f["code"] for f in d["flags"]]
        self.assertIn("text_layer_absent", codes)
        self.assertIn("ocr_dual_render_reduced_independence", codes)
        # every visual-review pin corroborated by the dual-OCR extraction
        self.assertTrue(d["visual_review"]["all_corroborated"])
        self.assertEqual(len(d["visual_review"]["comparisons"]), 11)
        # Region I row (the FY2024 cross-provider input)
        r1 = {c["column"]: c["value"] for r in d["rows"] if r["region"] == "REGION I" for c in r["cells"]}
        self.assertEqual(r1["provinces"], "10477223014")
        self.assertEqual(r1["cities"], "6587484024")
        self.assertEqual(r1["municipalities"], "18585843452")
        self.assertEqual(r1["barangays"], "10598042204")
        self.assertEqual(r1["grand_total"], "46248592694")
        # header stated total parsed via the peso-as-P rule
        self.assertEqual(d["header"]["stated_total"], "871375199000")
        self.assertEqual(d["header"]["parse_rule"], "direct_P")

    def test_fy2025_indicative_document(self):
        d = self.docs["lbm-90-fy2025-indicative"]
        self.assertTrue(d["pin_verified"])
        self.assertEqual(d["withheld_cell_count"], 0)
        for name, iv in d["identities"].items():
            self.assertEqual(iv["status"], "pass", (name, iv))
        # memo control table re-extracted from p.3 and foots exactly
        re = d["memo_control"]["reextracted"]
        self.assertEqual(re["bir"], "776559602000")
        self.assertEqual(re["boc"], "258003912000")
        self.assertEqual(re["other_agencies_btr"], "41355000")
        self.assertEqual(re["total"], "1034604869000")
        self.assertEqual(re["increase_stated_php"], "163229670000")
        self.assertEqual(re["increase_stated_pct"], "18.73")
        self.assertEqual(d["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        self.assertEqual(d["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")
        # FY2025 pool invariance: indicative GT == final GT
        gt = {c["column"]: c["value"] for r in d["rows"] if r["region"] == "GRAND TOTAL" for c in r["cells"]}
        self.assertEqual(gt["grand_total"], "1034604869000")

    def test_memo_increase_checks_by_document(self):
        checks = self.artifact["cross_document"]["memo_stated_increase_checks_by_document"]
        c90 = checks["lbm-90-fy2025-indicative"]
        self.assertEqual(c90["status"], "pass")
        self.assertEqual(c90["computed_annex_diff"], "163229670000")
        self.assertEqual(c90["baseline_document"], "lbm-87a-fy2024-final")
        c92 = checks["lbm-92-fy2026-indicative"]
        self.assertEqual(c92["status"], "pass")
        self.assertEqual(c92["computed_annex_diff"], "155904803000")
        self.assertEqual(c92["baseline_document"], "lbm-90a-fy2025-final")

    def test_consecutive_fy_pool_diffs(self):
        diffs = self.artifact["cross_document"]["consecutive_fy_pool_diffs"]
        self.assertEqual(diffs["2024_to_2025"]["diff"], "163229670000")
        self.assertIn("memo_corroborated", diffs["2024_to_2025"])
        self.assertEqual(diffs["2025_to_2026"]["diff"], "155904803000")
        self.assertIn("memo_corroborated", diffs["2025_to_2026"])

    # ---- D35: FY2024 indicative (LBM 87) with identity-failure hardening

    def test_fy2024_indicative_document(self):
        d = self.docs["lbm-87-fy2024-indicative"]
        self.assertTrue(d["pin_verified"])
        self.assertEqual(d["fiscal_year"], 2024)
        # memo control: prose total re-extracted strictly, table foots, increase normalized
        re = d["memo_control"]["reextracted"]
        self.assertEqual(re["bir"], "687998360000")
        self.assertEqual(re["boc"], "183357236000")
        self.assertEqual(re["other_agencies_btr"], "19603000")
        self.assertEqual(re["total"], "871375199000")
        self.assertEqual(re["increase_stated_php"], "51106271000")
        self.assertEqual(re["increase_stated_pct"], "6.23")  # comma-decimal artifact normalized
        self.assertEqual(d["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        self.assertEqual(d["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")
        # identity-failure hardening: the leading-1-insertion cell is withheld,
        # NOT presented as resolved data; original failure preserved
        codes = [f["code"] for f in d["flags"]]
        self.assertIn("identity_failed_original", codes)
        self.assertIn("identity_attribution_recorded", codes)
        self.assertIn("identity_failed_cell_withheld", codes)
        before = d["identities_before_withholding"]
        self.assertEqual(before["row_identities"]["status"], "fail")
        self.assertEqual(before["column_identities"]["status"], "fail")
        r8 = {c["column"]: c for r in d["rows"] if r["region"] == "REGION VIII" for c in r["cells"]}
        self.assertIsNone(r8["cities"]["value"])
        self.assertIn("identity_failed_cell_withheld", r8["cities"]["codes"])
        self.assertEqual(r8["cities"]["raw_by_channel"].get("ocr"), "18,708,595,528")
        # the two channel-conflict cells stay withheld with raw reads preserved
        r4a = {c["column"]: c for r in d["rows"] if r["region"] == "REGION IV.A" for c in r["cells"]}
        self.assertIsNone(r4a["municipalities"]["value"])
        self.assertEqual(r4a["municipalities"]["raw_by_channel"].get("text"), "29,426,729,028")
        r7 = {c["column"]: c for r in d["rows"] if r["region"] == "REGION VII" for c in r["cells"]}
        self.assertIsNone(r7["grand_total"]["value"])
        self.assertEqual(r7["grand_total"]["raw_by_channel"].get("text"), "61,579,886,761")
        # unimplicated single-channel cells stay resolved (existing posture)
        car = {c["column"]: c for r in d["rows"] if r["region"] == "CORDILLERA ADMINISTRATIVE REGION" for c in r["cells"]}
        self.assertEqual(car["cities"]["value"], "2740644864")
        # Region I row (FY2024 INDICATIVE values — distinct from the 87-A final row)
        r1 = {c["column"]: c["value"] for r in d["rows"] if r["region"] == "REGION I" for c in r["cells"]}
        self.assertEqual(r1["provinces"], "10477223014")
        self.assertEqual(r1["cities"], "6605378429")
        self.assertEqual(r1["municipalities"], "18583288958")
        self.assertEqual(r1["grand_total"], "46257642295")
        # visual-review pins present; withheld pinned cells are not_verifiable
        self.assertIn("visual_review", d)
        vr_status = {(c["row"], c["column"]): c["status"] for c in d["visual_review"]["comparisons"]}
        self.assertEqual(vr_status[("REGION VIII", "cities")], "not_verifiable")
        self.assertEqual(vr_status[("REGION I", "cities")], "corroborated")
        self.assertEqual(d["status"], "REVIEW")
        self.assertEqual(d["header"]["stated_total"], "871375199000")

    def test_implied_prior_fy_observation(self):
        """D44+D45+D46: FY2021 (LBM 80 IRA), FY2022 (LBM 82 + 82-A), and FY2023
        (LBM 85) are all pinned. EVERY memo-stated increase/decrease check
        is now VERIFIED cross-document — the chain spans FY2021–FY2026 with
        no remaining implied/derived pool observations."""
        checks = self.artifact["cross_document"]["memo_stated_increase_checks_by_document"]
        # FY2024 increase check: VERIFIED against the primary-source FY2023 document
        c87 = checks["lbm-87-fy2024-indicative"]
        self.assertEqual(c87["status"], "pass")
        self.assertEqual(c87["memo_stated"], "51106271000")
        self.assertEqual(c87["computed_annex_diff"], "51106271000")
        self.assertEqual(c87["baseline_document"], "lbm-85-fy2023-indicative")
        # FY2023 decrease check: VERIFIED against the primary-source FY2022 document
        c85 = checks["lbm-85-fy2023-indicative"]
        self.assertEqual(c85["status"], "pass")
        self.assertEqual(c85["memo_stated"], "-138772322000")
        self.assertEqual(c85["computed_annex_diff"], "-138772322000")
        self.assertEqual(c85["baseline_document"], "lbm-82a-fy2022-adjusted")
        # D46: FY2022 increase check: now VERIFIED against the primary-source FY2021 IRA document
        c82 = checks["lbm-82-fy2022-indicative"]
        self.assertEqual(c82["status"], "pass")
        self.assertEqual(c82["memo_stated"], "263548501000")
        self.assertEqual(c82["computed_annex_diff"], "263548501000")
        # D48: baseline is now LBM 80-A (FY2021 FINAL) — the last document in
        # manifest order per FY takes precedence as the baseline
        self.assertEqual(c82["baseline_document"], "lbm-80a-fy2021-ira-final")

    def test_region1_row_chain(self):
        chain = self.artifact["cross_document"]["region1_row_chain"]
        self.assertEqual(chain["lbm-87-fy2024-indicative"]["cells"]["cities"]["value"], "6605378429")
        self.assertEqual(chain["lbm-87-fy2024-indicative"]["cells"]["municipalities"]["value"], "18583288958")
        self.assertEqual(chain["lbm-87a-fy2024-final"]["cells"]["municipalities"]["value"], "18585843452")
        self.assertEqual(chain["lbm-90-fy2025-indicative"]["fiscal_year"], 2025)
        self.assertEqual(chain["lbm-90a-fy2025-final"]["cells"]["municipalities"]["value"], "22052682434")
        self.assertEqual(chain["lbm-92b-fy2026-final"]["cells"]["grand_total"]["value"], "62401927410")
        # D44: FY2023 (LBM 85) now joins the Region I chain
        self.assertIn("lbm-85-fy2023-indicative", chain)
        self.assertEqual(chain["lbm-85-fy2023-indicative"]["fiscal_year"], 2023)
        # D45: FY2022 (LBM 82 + 82-A) now joins the Region I chain
        self.assertIn("lbm-82-fy2022-indicative", chain)
        self.assertIn("lbm-82a-fy2022-adjusted", chain)
        self.assertEqual(chain["lbm-82-fy2022-indicative"]["fiscal_year"], 2022)
        # D46: FY2021 (LBM 80 IRA) now joins the Region I chain
        self.assertIn("lbm-80-fy2021-ira-indicative", chain)
        self.assertEqual(chain["lbm-80-fy2021-ira-indicative"]["fiscal_year"], 2021)
        # D48: FY2021 FINAL (LBM 80-A) now joins the Region I chain
        self.assertIn("lbm-80a-fy2021-ira-final", chain)
        self.assertEqual(chain["lbm-80a-fy2021-ira-final"]["fiscal_year"], 2021)

    def test_fy2021_final_grand_total_verified(self):
        """D48: LBM 80-A (FY2021 IRA FINAL) annex GRAND TOTAL overall must
        equal 695,492,749,000 — pool invariant with LBM 80 indicative."""
        doc = self.docs["lbm-80a-fy2021-ira-final"]
        gt_row = next(r for r in doc["rows"] if r["region"] == "GRAND TOTAL")
        gt_overall = next(c for c in gt_row["cells"] if c["column"] == "grand_total")
        self.assertEqual(gt_overall["value"], "695492749000")
        # header stated total identity must pass
        self.assertEqual(doc["identities"]["header_stated_identity"]["status"], "pass")
        # grand row identity must pass (all 5 GT cells resolved)
        self.assertEqual(doc["identities"]["grand_row_identity"]["status"], "pass")

    def test_fy2021_indicative_final_pool_invariance(self):
        """D48: LBM 80 (indicative) and LBM 80-A (final) must have identical
        GRAND TOTAL overall — pool invariance across indicative→final."""
        doc_ind = self.docs["lbm-80-fy2021-ira-indicative"]
        doc_fin = self.docs["lbm-80a-fy2021-ira-final"]
        gt_ind = next(r for r in doc_ind["rows"] if r["region"] == "GRAND TOTAL")
        gt_fin = next(r for r in doc_fin["rows"] if r["region"] == "GRAND TOTAL")
        val_ind = next(c for c in gt_ind["cells"] if c["column"] == "grand_total")["value"]
        val_fin = next(c for c in gt_fin["cells"] if c["column"] == "grand_total")["value"]
        self.assertEqual(val_ind, val_fin, "Pool total must be invariant indicative→final")
        self.assertEqual(val_ind, "695492749000")

    def test_fy2021_ira_grand_total_verified(self):
        """D46: LBM 80 (FY2021 IRA INDICATIVE, pre-Mandanas) annex GRAND TOTAL
        overall must equal 695,492,749,000 — the value previously derived as
        an implied observation from LBM 82's memo-stated increase."""
        doc = self.docs["lbm-80-fy2021-ira-indicative"]
        gt_row = next(r for r in doc["rows"] if r["region"] == "GRAND TOTAL")
        gt_overall = next(c for c in gt_row["cells"] if c["column"] == "grand_total")
        self.assertEqual(gt_overall["value"], "695492749000")
        # header stated total identity must pass (IRA header rules)
        self.assertEqual(doc["identities"]["header_stated_identity"]["status"], "pass")

    def test_fy2021_to_fy2022_pool_diff_memo_corroborated(self):
        """D46: the FY2021→FY2022 pool diff (263,548,501,000) must be
        memo-corroborated by LBM 82's pinned increase statement. This is the
        IRA→NTA terminology transition (pre-Mandanas → post-Mandanas)."""
        diffs = self.artifact["cross_document"]["consecutive_fy_pool_diffs"]
        d = diffs["2021_to_2022"]
        self.assertEqual(d["diff"], "263548501000")
        self.assertIn("memo_corroborated", d)
        self.assertIn("lbm-82-fy2022-indicative", d["memo_corroborated"])

    def test_ira_header_parse_rule(self):
        """D46: the IRA header parse rules must handle the pre-Mandanas
        'IRA P' prefix (LBM 80 header: 'IRA P695,492,749000')."""
        val, rule, raw, codes = m.parse_header_stated_total("IRA P695,492,749000")
        self.assertEqual(str(val), "695492749000")
        self.assertEqual(rule, "ira_direct_P")

    def test_fy2022_grand_total_verified(self):
        """D45: LBM 82 (FY2022 INDICATIVE) and LBM 82-A (FY2022 ADJUSTED) both
        state the FY2022 pool total at 959,041,250,000 — exactly the implied
        value previously derived from LBM 85's memo-stated decrease."""
        for key in ("lbm-82-fy2022-indicative", "lbm-82a-fy2022-adjusted"):
            doc = self.docs[key]
            gt_row = next(r for r in doc["rows"] if r["region"] == "GRAND TOTAL")
            gt_overall = next(c for c in gt_row["cells"] if c["column"] == "grand_total")
            self.assertEqual(gt_overall["value"], "959041250000", key)
            self.assertEqual(doc["identities"]["header_stated_identity"]["status"], "pass", key)
        # LBM 82 memo source table must foot
        doc82 = self.docs["lbm-82-fy2022-indicative"]
        self.assertEqual(doc82["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        self.assertEqual(doc82["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")

    def test_fy2022_to_fy2023_pool_diff_memo_corroborated(self):
        """D45: the FY2022→FY2023 pool diff (-138,772,322,000, a DECREASE) must
        be memo-corroborated by LBM 85's pinned decrease statement."""
        diffs = self.artifact["cross_document"]["consecutive_fy_pool_diffs"]
        d = diffs["2022_to_2023"]
        self.assertEqual(d["diff"], "-138772322000")
        self.assertIn("memo_corroborated", d)
        self.assertIn("lbm-85-fy2023-indicative", d["memo_corroborated"])

    def test_cents_suffix_dot00_parse_rule(self):
        """D45: the explicit '.00' zero-centavos parse rule (LBM 82/82-A format)
        must parse correctly and record the cents_suffix_dot00 flag."""
        val, status, codes = m.parse_number("759,095,759.00")
        self.assertEqual(str(val), "759095759")
        self.assertEqual(status, "strict_cents_suffix")
        self.assertIn("cents_suffix_dot00", codes)
        # non-zero decimals must still be withheld (fail closed)
        val2, status2, codes2 = m.parse_number("759,095,759.50")
        self.assertIsNone(val2)
        self.assertIn("separator_artifact_withheld", codes2)

    def test_fy2023_grand_total_verified(self):
        """D44: LBM 85 (FY2023 INDICATIVE) annex GRAND TOTAL overall must equal
        820,268,928,000 — the value previously derived as an implied observation
        from LBM 87's memo-stated increase. Now verified against the primary source."""
        doc = self.docs["lbm-85-fy2023-indicative"]
        gt_row = next(r for r in doc["rows"] if r["region"] == "GRAND TOTAL")
        gt_overall = next(c for c in gt_row["cells"] if c["column"] == "grand_total")
        self.assertEqual(gt_overall["value"], "820268928000")
        # header stated total identity must pass
        self.assertEqual(doc["identities"]["header_stated_identity"]["status"], "pass")
        # memo source table must foot (BIR+BOC+Other == TOTAL)
        self.assertEqual(doc["identities"]["memo:memo_source_table_foots"]["status"], "pass")
        # memo total must equal annex GT
        self.assertEqual(doc["identities"]["memo:memo_total_eq_annex_gt"]["status"], "pass")

    def test_fy2023_to_fy2024_pool_diff_memo_corroborated(self):
        """D44: the FY2023→FY2024 pool diff must be memo-corroborated by LBM 87's
        pinned increase statement (51,106,271,000)."""
        diffs = self.artifact["cross_document"]["consecutive_fy_pool_diffs"]
        d = diffs["2023_to_2024"]
        self.assertEqual(d["diff"], "51106271000")
        self.assertIn("memo_corroborated", d)
        self.assertIn("lbm-87-fy2024-indicative", d["memo_corroborated"])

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
