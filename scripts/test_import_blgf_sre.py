#!/usr/bin/env python3
"""Tests for scripts/import_blgf_sre.py (BLGF By-LGU SRE slice, D31).

Synthetic tests always run (invented fixture workbooks built with stdlib
zipfile; no real files). Real-mode tests are opt-in and FAIL rather than skip
when explicitly requested but unprovisioned:
  RISE_BLGF_REAL=1 RISE_BLGF_DATA_DIR=/tmp/blgf-raw \
      python3 scripts/test_import_blgf_sre.py -v
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("import_blgf_sre", ROOT / "scripts" / "import_blgf_sre.py")
m = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(m)

REAL = os.environ.get("RISE_BLGF_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_BLGF_DATA_DIR", "/tmp/blgf-raw"))
MANIFEST_PATH = ROOT / "scripts" / "blgf-sre-source-manifest.json"
MANIFEST = json.loads(MANIFEST_PATH.read_text())
COMMON = MANIFEST["common"]
COL_MAP = {int(c): v for c, v in COMMON["column_map"].items()}
KEY_TO_COL = {v["key"]: c for c, v in COL_MAP.items()}

if REAL:
    missing = [d["file"] for d in MANIFEST["documents"] if not (DATA_DIR / d["file"]).exists()]
    if missing:
        raise SystemExit(f"RISE_BLGF_REAL=1 but pinned workbooks missing in {DATA_DIR}: {missing}")


# ------------------------------------------------------- synthetic xlsx builder

def make_xlsx(path, sheet_name, cells, merges=(), extra_sheets=None):
    """cells: {(row, col0based): ('n', '123.45') | ('s', 'text')}. Builds a
    minimal xlsx my stdlib reader can parse (workbook, rels, sharedStrings,
    one sheet with optional mergeCells, optional Metadata sheet)."""
    path = Path(path)
    strings = []
    index = {}

    def sidx(text):
        if text not in index:
            index[text] = len(strings)
            strings.append(text)
        return index[text]

    def sheet_xml(cells, merges):
        rows = {}
        for (r, c), (kind, val) in cells.items():
            rows.setdefault(r, []).append((c, kind, val))
        out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
               '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
        for r in sorted(rows):
            out.append(f'<row r="{r}">')
            for c, kind, val in sorted(rows[r]):
                ref = f"{m.index_to_col(c)}{r}"
                if kind == 'n':
                    out.append(f'<c r="{ref}"><v>{val}</v></c>')
                else:
                    out.append(f'<c r="{ref}" t="s"><v>{sidx(val)}</v></c>')
            out.append('</row>')
        out.append('</sheetData>')
        if merges:
            out.append(f'<mergeCells count="{len(merges)}">')
            for ref in merges:
                out.append(f'<mergeCell ref="{ref}"/>')
            out.append('</mergeCells>')
        out.append('</worksheet>')
        return "".join(out)

    sheets = {sheet_name: (cells, list(merges))}
    if extra_sheets:
        sheets.update(extra_sheets)

    # shared strings must be collected before writing sheet xml
    sheet_xmls = {}
    for name, (cells, merges) in sheets.items():
        sheet_xmls[name] = sheet_xml(cells, merges)

    wb_sheets = "".join(
        f'<sheet name="{name}" sheetId="{i+1}" r:id="rId{i+1}"/>'
        for i, name in enumerate(sheets))
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                f'<sheets>{wb_sheets}</sheets></workbook>')
    rels = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">']
    for i, name in enumerate(sheets):
        rels.append(f'<Relationship Id="rId{i+1}" '
                    f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
                    f'Target="worksheets/sheet{i+1}.xml"/>')
    rels.append('</Relationships>')
    sst = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           f'<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="{len(strings)}">'
           + "".join(f'<si><t>{t}</t></si>' for t in strings) + '</sst>')

    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", "".join(rels))
        z.writestr("xl/sharedStrings.xml", sst)
        for i, name in enumerate(sheets):
            z.writestr(f"xl/worksheets/sheet{i+1}.xml", sheet_xmls[name])
    return path


# footing value set for all 53 financial keys (identities hold by construction)
def full_values():
    v = {
        "rpt_general_fund": "100.00", "rpt_special_education_fund": "50.00", "rpt_total": "150.00",
        "tax_on_business": "200.00", "other_taxes": "25.00", "total_tax_revenue": "375.00",
        "regulatory_fees": "10.00", "service_user_charges": "20.00",
        "receipts_economic_enterprises": "30.00", "other_receipts": "40.00",
        "total_non_tax_revenue": "100.00", "total_local_sources": "475.00",
        "nta": "1000.00", "other_shares_national_tax": "100.00", "inter_local_transfers": "50.00",
        "extraordinary_receipts": "25.00", "total_external_sources": "1175.00",
        "total_current_operating_income": "1650.00",
        "general_public_services": "100.00", "education_culture_sports": "50.00",
        "health_nutrition": "40.00", "labor_employment": "30.00",
        "housing_community_development": "20.00", "social_welfare": "10.00",
        "total_social_services": "150.00", "economic_services": "60.00",
        "debt_service_interest": "40.00", "total_current_operating_expenditures": "350.00",
        "net_operating_income": "1300.00",
        "proceeds_sale_of_assets": "10.00", "proceeds_sale_debt_securities": "20.00",
        "collection_loans_receivable": "30.00", "total_capital_investment_receipts": "60.00",
        "acquisition_of_loans": "100.00", "issuance_of_bonds": "200.00",
        "total_receipts_loans_borrowings": "300.00", "other_non_income_receipts": "40.00",
        "total_non_income_receipts": "400.00",
        "purchase_property_plant_equipment": "50.00", "purchase_debt_securities_investment": "30.00",
        "grants_loans_to_other_entities": "20.00", "total_capital_investment_expenditures": "100.00",
        "payment_loan_amortization": "60.00", "retirement_redemption_bonds": "40.00",
        "total_debt_service_principal": "100.00", "other_non_operating_expenditures": "50.00",
        "total_non_operating_expenditures": "250.00",
        "net_increase_decrease_in_funds": "1450.00", "cash_balance_beginning": "5000.00",
        "fund_cash_available": "6450.00", "prior_year_accounts_payable": "100.00",
        "continuing_appropriation": "50.00", "fund_cash_balance_end": "6300.00",
    }
    assert set(v) == {spec["key"] for c, spec in COL_MAP.items() if c >= 5}, \
        set(v) ^ {spec["key"] for c, spec in COL_MAP.items() if c >= 5}
    return v


def scope_cells(values, row=12, region="Region I", province="Ilocos Norte",
                name="Batac City", ltype="City"):
    cells = {(row, 1): ('s', region), (row, 2): ('s', province),
             (row, 3): ('s', name), (row, 4): ('s', ltype)}
    for key, val in values.items():
        cells[(row, KEY_TO_COL[key])] = ('n', val)
    return cells


def header_cells(year=2025, status="Final"):
    """Row-7 direct texts carrying each column's pinned keyword (no merges),
    plus a title row matching the doc's fiscal year/status."""
    cells = {}
    for c, spec in COL_MAP.items():
        cells[(7, c)] = ('s', spec["header_contains"])
    cells[(4, 1)] = ('s', f"FY {year} ({status})")
    cells[(5, 1)] = ('s', "In Php Million")
    return cells


def make_doc(key="synthetic", fiscal_year=2025, status="Final", sheet="SRE"):
    return {
        "key": key, "fiscal_year": fiscal_year, "report_status": status,
        "file": f"{key}.xlsx", "url": "https://example.invalid/x.xlsx",
        "sha256": "", "bytes": 0, "sheet_name": sheet,
        "title_observed": "", "extraction_date_observed": "", "retrieved_utc": "2026-01-01",
    }


def run_doc(tmpdir, cells, doc=None, common=None, merges=(), extra_sheets=None):
    doc = doc or make_doc()
    common = common or COMMON
    path = Path(tmpdir) / doc["file"]
    make_xlsx(path, doc["sheet_name"], cells, merges, extra_sheets)
    doc = dict(doc)
    doc["bytes"] = path.stat().st_size
    doc["sha256"] = m.sha256_file(path)
    return m.process_document(doc, common, Path(tmpdir))


def base_cells(values=None, year=2025, status="Final", **scope_kw):
    cells = header_cells(year=year, status=status)
    cells.update(scope_cells(values or full_values(), **scope_kw))
    return cells


# ------------------------------------------------------------------- tests

class TestParseMoney(unittest.TestCase):
    def test_blank_is_null_not_zero(self):
        v, s, codes = m.parse_money(None)
        self.assertIsNone(v)
        self.assertIn("blank_cell_not_zero", codes)
        v, s, codes = m.parse_money("")
        self.assertIsNone(v)

    def test_non_numeric_withheld(self):
        v, s, codes = m.parse_money("abc")
        self.assertIsNone(v)
        self.assertIn("non_numeric_cell", codes)

    def test_clean_value(self):
        v, s, codes = m.parse_money("100.00")
        self.assertEqual(v, Decimal("100.00"))
        self.assertEqual(codes, [])

    def test_float_noise_rounded_silently(self):
        v, s, codes = m.parse_money("972525991.28999996")
        self.assertEqual(v, Decimal("972525991.29"))
        self.assertEqual(codes, ["float_noise_rounded"])

    def test_billion_scale_noise_within_relative_tolerance(self):
        v, s, codes = m.parse_money("2598240767.9099994")
        self.assertEqual(v, Decimal("2598240767.91"))
        self.assertEqual(codes, ["float_noise_rounded"])

    def test_trillion_scale_noise_within_relative_tolerance(self):
        v, s, codes = m.parse_money("1000000000000.0002")
        self.assertEqual(v, Decimal("1000000000000.00"))
        self.assertEqual(codes, ["float_noise_rounded"])

    def test_genuine_sub_centavo_withheld(self):
        v, s, codes = m.parse_money("100.017")
        self.assertIsNone(v)
        self.assertIn("sub_centavo_value_withheld", codes)


class TestSyntheticDocument(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_full_doc_all_identities_pass(self):
        result, aux = run_doc(self.tmp.name, base_cells())
        self.assertEqual(result["status"], "PASS", result["flags"])
        self.assertEqual(len(result["identities"]), 18)
        for name, iv in result["identities"].items():
            self.assertEqual(iv["status"], "pass", (name, iv))
        self.assertEqual(result["scope_fields"]["nta"]["value"], "1000.00")
        self.assertEqual(result["lgu_row_count"], 1)

    def test_preliminary_forces_review(self):
        doc = make_doc(status="Preliminary")
        cells = base_cells(status="Preliminary")
        result, _ = run_doc(self.tmp.name, cells, doc=doc)
        self.assertEqual(result["status"], "REVIEW")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("source_preliminary", codes)

    def test_identity_failure_gives_fail(self):
        values = full_values()
        values["total_current_operating_income"] = "9999.00"  # breaks income identity
        result, _ = run_doc(self.tmp.name, base_cells(values))
        self.assertEqual(result["status"], "FAIL")
        self.assertEqual(result["identities"]["total_current_operating_income"]["status"], "fail")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("identity_failed", codes)

    def test_blank_cell_not_verifiable_not_zero(self):
        cells = base_cells()
        del cells[(12, KEY_TO_COL["nta"])]  # blank NTA cell
        result, _ = run_doc(self.tmp.name, cells)
        self.assertEqual(result["status"], "REVIEW")
        self.assertIsNone(result["scope_fields"]["nta"]["value"])
        self.assertEqual(result["identities"]["total_external_sources"]["status"], "not_verifiable")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("blank_cell_not_zero", codes)

    def test_sub_centavo_cell_withheld(self):
        values = full_values()
        values["nta"] = "1000.017"
        result, _ = run_doc(self.tmp.name, base_cells(values))
        self.assertEqual(result["status"], "REVIEW")
        self.assertIsNone(result["scope_fields"]["nta"]["value"])
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("sub_centavo_value_withheld", codes)

    def test_scope_not_found_fails(self):
        # entity hazard: a name VARIANT must not match the exact 4-field scope
        result, _ = run_doc(self.tmp.name, base_cells(name="City of Batac"))
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("scope_row_not_found", codes)

    def test_scope_match_strips_cell_whitespace(self):
        # stray whitespace in a cell is normalized before the exact match
        result, _ = run_doc(self.tmp.name, base_cells(name="Batac City "))
        self.assertEqual(result["status"], "PASS", result["flags"])

    def test_scope_ambiguous_fails(self):
        cells = base_cells()
        cells.update(scope_cells(full_values(), row=13))  # duplicate scope row
        result, _ = run_doc(self.tmp.name, cells)
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("scope_row_ambiguous", codes)

    def test_sheet_name_mismatch_fails(self):
        doc = make_doc(sheet="Wrong Sheet")
        path = Path(self.tmp.name) / doc["file"]
        make_xlsx(path, "SRE", base_cells())  # file really has sheet 'SRE'
        doc = dict(doc)
        doc["bytes"] = path.stat().st_size
        doc["sha256"] = m.sha256_file(path)
        result, _ = m.process_document(doc, COMMON, Path(self.tmp.name))
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("sheet_name_mismatch", codes)

    def test_title_drift_fails(self):
        cells = base_cells()
        cells[(4, 1)] = ('s', "FY 2099 (Final)")
        doc = make_doc(status="Final")
        result, _ = run_doc(self.tmp.name, cells, doc=doc)
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("title_drift", codes)

    def test_header_keyword_drift_fails(self):
        cells = base_cells()
        cells[(7, KEY_TO_COL["nta"])] = ('s', "Something Else Entirely")
        result, _ = run_doc(self.tmp.name, cells)
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("header_keyword_drift", codes)

    def test_pin_mismatch_fails(self):
        doc = make_doc()
        path = Path(self.tmp.name) / doc["file"]
        make_xlsx(path, doc["sheet_name"], base_cells())
        doc = dict(doc)
        doc["bytes"] = path.stat().st_size
        doc["sha256"] = "0" * 64  # wrong pin
        result, _ = m.process_document(doc, COMMON, Path(self.tmp.name))
        self.assertEqual(result["status"], "FAIL")
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("pin_mismatch", codes)

    def test_footnote_rows_excluded(self):
        cells = base_cells()
        cells[(20, 2)] = ('s', "Note:")  # partial identity cells -> excluded
        cells[(21, 2)] = ('s', "Data of highlighted LGUs were not captured")
        result, _ = run_doc(self.tmp.name, cells)
        self.assertEqual(result["lgu_row_count"], 1)
        self.assertEqual(result["excluded_row_count"], 2)
        codes = [f["code"] for f in result["flags"]]
        self.assertIn("excluded_rows_observed", codes)
        self.assertEqual(result["status"], "PASS")  # informational only

    def test_out_of_vocabulary_type_excluded(self):
        cells = base_cells()
        cells.update(scope_cells(full_values(), row=13, name="Some Barangay", ltype="Barangay"))
        result, _ = run_doc(self.tmp.name, cells)
        self.assertEqual(result["lgu_row_count"], 1)
        self.assertEqual(result["excluded_row_count"], 1)

    def test_merged_header_path(self):
        # keyword carried by a merged anchor spanning rows 7-11
        cells = base_cells()
        del cells[(7, KEY_TO_COL["nta"])]
        cells[(9, KEY_TO_COL["nta"])] = ('s', "National Tax Allotment")
        merges = [f"{m.index_to_col(KEY_TO_COL['nta'])}9:{m.index_to_col(KEY_TO_COL['nta'])}11"]
        result, _ = run_doc(self.tmp.name, cells, merges=merges)
        self.assertEqual(result["status"], "PASS", result["flags"])
        path = result["scope_fields"]["nta"]["header_path"]
        self.assertIn("National Tax Allotment", path)

    def test_metadata_extraction_and_contact_hygiene(self):
        meta_cells = {
            (1, 0): ('s', "Title:"), (1, 1): ('s', "Statement of Receipts and Expenditures (SRE)"),
            (2, 0): ('s', "Originator:"), (2, 1): ('s', "Bureau of Local Government Finance (BLGF)"),
            (3, 0): ('s', "Disclaimer:"), (3, 1): ('s', "First disclaimer sentence."),
            (4, 1): ('s', "Continuation sentence without label."),
            (5, 0): ('s', "Primary Contact"), (5, 1): ('s', "Local Financial Data Analysis Division (LFDAD)"),
            (6, 0): ('s', "Contact Email Address:"), (6, 1): ('s', "secret@example.invalid"),
        }
        result, _ = run_doc(self.tmp.name, base_cells(),
                            extra_sheets={"Metadata": (meta_cells, [])})
        meta = result["metadata"]
        self.assertEqual(meta["Title"], "Statement of Receipts and Expenditures (SRE)")
        self.assertIn("Continuation sentence", meta["Disclaimer"])
        self.assertEqual(meta["Primary Contact"], "Local Financial Data Analysis Division (LFDAD)")
        blob = json.dumps(result)
        self.assertNotIn("secret@example.invalid", blob)
        self.assertNotIn("Contact Email", blob)


class TestCrossDocument(unittest.TestCase):
    """End-to-end main() over two synthetic years with a synthetic manifest."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def _write_year(self, key, year, status, balance_end, cash_beginning, nta="1000.00"):
        values = full_values()
        values["fund_cash_balance_end"] = balance_end
        values["cash_balance_beginning"] = cash_beginning
        values["nta"] = nta
        # keep identities footing after overrides
        values["fund_cash_available"] = str(Decimal(values["net_increase_decrease_in_funds"]) + Decimal(cash_beginning))
        values["fund_cash_balance_end"] = str(Decimal(values["fund_cash_available"])
                                             - Decimal(values["prior_year_accounts_payable"])
                                             - Decimal(values["continuing_appropriation"]))
        values["total_external_sources"] = str(Decimal(nta) + Decimal("100.00") + Decimal("50.00") + Decimal("25.00"))
        values["total_current_operating_income"] = str(Decimal(values["total_local_sources"]) + Decimal(values["total_external_sources"]))
        values["net_operating_income"] = str(Decimal(values["total_current_operating_income"]) - Decimal(values["total_current_operating_expenditures"]))
        values["net_increase_decrease_in_funds"] = str(Decimal(values["net_operating_income"]) + Decimal(values["total_non_income_receipts"]) - Decimal(values["total_non_operating_expenditures"]))
        values["fund_cash_available"] = str(Decimal(values["net_increase_decrease_in_funds"]) + Decimal(cash_beginning))
        values["fund_cash_balance_end"] = str(Decimal(values["fund_cash_available"]) - Decimal(values["prior_year_accounts_payable"]) - Decimal(values["continuing_appropriation"]))
        doc = make_doc(key=key, fiscal_year=year, status=status, sheet=f"SRE{year}")
        cells = header_cells(year=year, status=status)
        cells.update(scope_cells(values))
        path = self.dir / doc["file"]
        make_xlsx(path, doc["sheet_name"], cells)
        doc["bytes"] = path.stat().st_size
        doc["sha256"] = m.sha256_file(path)
        return doc

    def _manifest(self, docs, expectations=None, fiscal_year=2025):
        manifest = json.loads(json.dumps(MANIFEST))
        manifest["documents"] = docs
        if expectations is not None:
            # cross_provider_expectations is a list of per-FY entries (D33);
            # synthetic expectations REPLACE the whole list (a synthetic year
            # must never be checked against real DBM pins)
            manifest["cross_provider_expectations"] = [{
                "description": "synthetic", "source_artifact": "synthetic",
                "source_document": "synthetic", "region": "Region I", "column": "nta",
                "fiscal_year": fiscal_year, "expectations": expectations,
            }]
        else:
            manifest.pop("cross_provider_expectations", None)
        path = self.dir / "manifest.json"
        path.write_text(json.dumps(manifest))
        return path

    def _run_main(self, manifest_path):
        out = self.dir / "out.json"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "import_blgf_sre.py"),
             "--data-dir", str(self.dir), "--out", str(out), "--manifest", str(manifest_path)],
            capture_output=True, text=True)
        return proc, json.loads(out.read_text())

    def test_continuity_and_cross_provider_pass(self):
        d24 = self._write_year("y2024", 2024, "Final", balance_end="6300.00", cash_beginning="5000.00")
        d25 = self._write_year("y2025", 2025, "Preliminary", balance_end="9999.00", cash_beginning="6300.00")
        # Region I sums: one City row with nta=1000 -> expectation City=1000
        manifest = self._manifest([d24, d25], expectations={"Province": "0", "City": "1000.00", "Municipality": "0"})
        # Province/Municipality expectations of 0 would need rows; instead only check City via sums present
        proc, artifact = self._run_main(manifest)
        cont = artifact["cross_document"]["fund_balance_continuity"]["2024_to_2025"]
        self.assertEqual(cont["status"], "pass", cont)
        self.assertEqual(cont["diff"], "0.00")
        # cross-provider: City sum 1000.00 == pinned 1000.00
        checks = artifact["cross_document"]["cross_provider_nta"]["2025"]["checks"]
        self.assertEqual(checks["City"]["status"], "pass", checks["City"])
        # Province/Municipality have no rows -> sums absent -> not_verifiable, REVIEW not FAIL
        self.assertEqual(artifact["status"], "REVIEW")  # preliminary + not_verifiable grains
        self.assertEqual(proc.returncode, 2)

    def test_continuity_failure_marks_fail(self):
        d24 = self._write_year("y2024", 2024, "Final", balance_end="6300.00", cash_beginning="5000.00")
        d25 = self._write_year("y2025", 2025, "Final", balance_end="9999.00", cash_beginning="9999.00")  # breaks continuity
        manifest = self._manifest([d24, d25], expectations=None)
        proc, artifact = self._run_main(manifest)
        cont = artifact["cross_document"]["fund_balance_continuity"]["2024_to_2025"]
        self.assertEqual(cont["status"], "fail")
        self.assertEqual(artifact["documents"]["y2025"]["status"], "FAIL")
        self.assertEqual(artifact["status"], "FAIL")
        self.assertEqual(proc.returncode, 2)

    def test_cross_provider_mismatch_marks_fail(self):
        d24 = self._write_year("y2024", 2024, "Final", balance_end="6300.00", cash_beginning="5000.00")
        d25 = self._write_year("y2025", 2025, "Final", balance_end="6300.00", cash_beginning="6300.00")
        manifest = self._manifest([d24, d25], expectations={"City": "777.00"})  # wrong pin
        proc, artifact = self._run_main(manifest)
        checks = artifact["cross_document"]["cross_provider_nta"]["2025"]["checks"]
        self.assertEqual(checks["City"]["status"], "fail")
        self.assertEqual(artifact["documents"]["y2025"]["status"], "FAIL")
        self.assertEqual(artifact["status"], "FAIL")

    def test_cross_provider_sub_peso_grain_difference_not_fail(self):
        """D33 grain rule: a sub-peso diff (DBM whole-peso vs BLGF centavo grain)
        is recorded exactly as grain_difference (informational), never rounded
        away and never escalated to a material mismatch."""
        d24 = self._write_year("y2024", 2024, "Final", balance_end="6300.00", cash_beginning="5000.00")
        d25 = self._write_year("y2025", 2025, "Final", balance_end="6300.00", cash_beginning="6300.00")
        # City sum is 1000.00; pin 1000.08 -> diff -0.08 (sub-peso)
        manifest = self._manifest([d24, d25], expectations={"City": "1000.08"})
        proc, artifact = self._run_main(manifest)
        checks = artifact["cross_document"]["cross_provider_nta"]["2025"]["checks"]
        self.assertEqual(checks["City"]["status"], "grain_difference")
        self.assertEqual(checks["City"]["diff"], "-0.08")
        codes = [f["code"] for f in artifact["documents"]["y2025"]["flags"]]
        self.assertIn("cross_provider_grain_difference", codes)
        self.assertNotIn("cross_provider_mismatch", codes)
        self.assertNotEqual(artifact["documents"]["y2025"]["status"], "FAIL")


# ---------------------------------------------------------------- real mode

@unittest.skipUnless(REAL, "real mode requires RISE_BLGF_REAL=1 + RISE_BLGF_DATA_DIR")
class TestRealMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "blgf.json"
        cls.proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "import_blgf_sre.py"),
             "--data-dir", str(DATA_DIR), "--out", str(cls.out)],
            capture_output=True, text=True)
        cls.artifact = json.loads(cls.out.read_text())
        cls.docs = cls.artifact["documents"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exit_code_matches_status(self):
        worst = self.artifact["status"]
        self.assertEqual(self.proc.returncode, 0 if worst == "PASS" else 2, self.proc.stderr[-400:])

    def test_pins_verify_and_match_prior_session_hashes(self):
        # the committed lgu-batac.json (2026-12-27 session) recorded these same hashes
        prior = json.loads((ROOT / "rise-frontend/public/data/lgu-batac.json").read_text())
        prior_hashes = {s["key"]: s["sha256"] for s in prior["provenance"]["sources"]}
        for d in MANIFEST["documents"]:
            doc = self.docs[d["key"]]
            self.assertTrue(doc.get("pin_verified"), d["key"])
            self.assertEqual(doc["source"]["sha256_observed"], d["sha256"])
            prior_key = "blgf_sre_2025" if d["fiscal_year"] == 2025 else "blgf_sre_2024"
            self.assertEqual(doc["source"]["sha256_observed"], prior_hashes[prior_key],
                             "re-downloaded workbook must match the prior session's recorded hash")

    def test_batac_scope_row_values(self):
        d25 = self.docs["blgf-sre-2025"]
        d24 = self.docs["blgf-sre-2024"]
        f25 = {k: v["value"] for k, v in d25["scope_fields"].items()}
        f24 = {k: v["value"] for k, v in d24["scope_fields"].items()}
        self.assertEqual(f25["nta"], "792683507.00")
        self.assertEqual(f24["nta"], "668190387.00")
        self.assertEqual(f25["total_current_operating_income"], "972525991.29")
        self.assertEqual(f25["total_current_operating_expenditures"], "618643320.42")
        self.assertEqual(f25["fund_cash_balance_end"], "2598240767.91")
        self.assertEqual(f25["cash_balance_beginning"], "2721893465.33")
        self.assertEqual(f24["fund_cash_balance_end"], "2721893465.33")
        self.assertEqual(d25["scope_row"]["lgu_name"], "Batac City")
        self.assertEqual(d25["scope_row"]["lgu_type"], "City")

    def test_all_18_identities_pass_both_years(self):
        for key in ("blgf-sre-2025", "blgf-sre-2024"):
            idents = self.docs[key]["identities"]
            self.assertEqual(len(idents), 18)
            for name, iv in idents.items():
                self.assertEqual(iv["status"], "pass", (key, name, iv))

    def test_all_row_scan_observation(self):
        # No identity is VIOLATED anywhere (fail == 0). A few rows are
        # not_verifiable because specific cells carry sub-centavo precision
        # beyond representation-noise tolerance and are withheld (fail closed):
        # FY2025: Mandaluyong City, Quezon City, Valenzuela City (net_increase
        # column); FY2024: Makati City. Pinned here as observed reality.
        expected_nv = {
            "blgf-sre-2025": {"net_increase_decrease_in_funds": 3, "fund_cash_available": 3},
            "blgf-sre-2024": {"net_increase_decrease_in_funds": 1, "fund_cash_available": 1},
        }
        expected_withheld = {
            "blgf-sre-2025": {"Mandaluyong City", "Quezon City", "Valenzuela City"},
            "blgf-sre-2024": {"Makati City"},
        }
        for key in ("blgf-sre-2025", "blgf-sre-2024"):
            scan = self.docs[key]["all_row_identity_scan"]
            self.assertEqual(scan["lgu_rows_scanned"], 1716)
            for name, c in scan["identities"].items():
                self.assertEqual(c["fail"], 0, (key, name, c))
                self.assertEqual(c["not_verifiable"], expected_nv[key].get(name, 0), (key, name, c))
                self.assertEqual(c["pass"], 1716 - expected_nv[key].get(name, 0), (key, name, c))
            names = {w["lgu_name"] for w in scan["withheld_cells"]}
            self.assertEqual(names, expected_withheld[key], (key, names))
            for w in scan["withheld_cells"]:
                self.assertEqual(w["column"], "net_increase_decrease_in_funds")
                self.assertIn("sub_centavo_value_withheld", w["codes"])

    def test_continuity_and_cross_provider(self):
        cont = self.artifact["cross_document"]["fund_balance_continuity"]["2024_to_2025"]
        self.assertEqual(cont["status"], "pass")
        self.assertEqual(cont["diff"], "0.00")
        # FY2025 vs DBM LBM 90-A: exact match at all three grains (D31)
        checks25 = self.artifact["cross_document"]["cross_provider_nta"]["2025"]["checks"]
        for grain in ("Province", "City", "Municipality"):
            self.assertEqual(checks25[grain]["status"], "pass", (grain, checks25[grain]))
            self.assertEqual(checks25[grain]["diff"], "0.00")
        self.assertEqual(checks25["City"]["blgf_actuals_sum"], "7814823499.00")
        self.assertEqual(checks25["City"]["lgu_count"], 9)
        # FY2024 vs DBM LBM 87-A (D33): cities exact, provinces sub-peso grain
        # difference, municipalities a MATERIAL mismatch (fail-closed finding)
        checks24 = self.artifact["cross_document"]["cross_provider_nta"]["2024"]["checks"]
        self.assertEqual(checks24["City"]["status"], "pass")
        self.assertEqual(checks24["City"]["diff"], "0.00")
        self.assertEqual(checks24["Province"]["status"], "grain_difference")
        self.assertEqual(checks24["Province"]["diff"], "0.08")
        self.assertEqual(checks24["Municipality"]["status"], "fail")
        self.assertEqual(checks24["Municipality"]["blgf_actuals_sum"], "18579986298.46")
        self.assertEqual(checks24["Municipality"]["dbm_share_pinned"], "18585843452")
        self.assertEqual(checks24["Municipality"]["diff"], "-5857153.54")
        self.assertEqual(checks24["Municipality"]["lgu_count"], 116)

    def test_yoy_growth_scan_flags_gregorio_del_pilar(self):
        """D33: the YoY outlier scan names the review target behind the FY2024
        municipalities mismatch — extract-local observation, not proof."""
        scan = self.artifact["cross_document"]["yoy_nta_growth_scan"]
        self.assertEqual(scan["years"], [2024, 2025])
        mun = scan["per_type"]["Municipality"]
        self.assertEqual(mun["status"], "outliers_present")
        self.assertEqual(mun["matched_lgus"], 116)
        names = [o["lgu_name"] for o in mun["outliers"]]
        self.assertEqual(names, ["Gregorio Del Pilar"])
        o = mun["outliers"][0]
        self.assertEqual(o["province"], "Ilocos Sur")
        self.assertEqual(o["nta_earlier"], "64428689.38")
        self.assertEqual(o["nta_later"], "83262988.00")
        self.assertEqual(o["growth_pct"], "29.2328")
        # cities: uniform growth, no outliers
        self.assertEqual(scan["per_type"]["City"]["status"], "pass")
        self.assertEqual(scan["per_type"]["City"]["outliers"], [])

    def test_status_honesty(self):
        self.assertEqual(self.docs["blgf-sre-2025"]["status"], "REVIEW")  # preliminary
        # FY2024 fails closed on the material cross-provider municipalities mismatch
        self.assertEqual(self.docs["blgf-sre-2024"]["status"], "FAIL")
        self.assertEqual(self.artifact["status"], "FAIL")
        codes25 = [f["code"] for f in self.docs["blgf-sre-2025"]["flags"]]
        self.assertIn("source_preliminary", codes25)
        codes24 = [f["code"] for f in self.docs["blgf-sre-2024"]["flags"]]
        self.assertIn("cross_provider_mismatch", codes24)
        self.assertIn("cross_provider_grain_difference", codes24)

    def test_unit_label_and_inference_distinct(self):
        sc = self.artifact["source_characterization"]
        self.assertIn("In Php Million", sc["unit_label_observed"])
        self.assertEqual(sc["unit_determination"]["status"], "inference")
        self.assertEqual(sc["unit_determination"]["value"], "PHP (pesos)")
        # per-document observed label also recorded
        for key in ("blgf-sre-2025", "blgf-sre-2024"):
            self.assertEqual(self.docs[key]["unit_label_observed"], "In Php Million")

    def test_no_contact_details_in_artifact(self):
        blob = json.dumps(self.artifact)
        for tok in ("lfdad@", "5318", "Contact Email", "Contact Telephone"):
            self.assertNotIn(tok, blob)

    def test_scope_note_grain_facts(self):
        note = self.artifact["scope_note"].lower()
        self.assertIn("barangay grain is not present", note)
        self.assertIn("null, never zero", note)
        self.assertIn("no national", note.replace("no national or all-lgu totals are claimed", "no national"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
