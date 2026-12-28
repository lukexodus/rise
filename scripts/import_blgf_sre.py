#!/usr/bin/env python3
"""import_blgf_sre.py v0.2.0 — BLGF By-LGU SRE slice (D31, extended D33).

Reads the Bureau of Local Government Finance (DOF) By-LGU Statement of
Receipts and Expenditures workbooks (one row per LGU; province/city/
municipality grain — barangay grain is NOT present) and emits the Batac City
scope row with field-level provenance, the workbook's own accounting
identities as arbiters, an all-row identity scan (extract-local observation),
cross-year fund-balance continuity, a cross-provider reconciliation of
BLGF Region I NTA actuals against pinned DBM Annex A shares for every pinned
fiscal year (FY2025 vs LBM 90-A, D31; FY2024 vs LBM 87-A, D33) under a
declared grain rule (exact diffs; sub-peso = grain_difference informational;
|diff| >= 1 PHP = material mismatch, FAIL), and a year-over-year per-LGU NTA
growth outlier scan over Region I rows (extract-local observation; outliers
are review targets, not proof).

Stdlib only (zipfile + xml.etree + decimal): the xlsx is parsed directly from
its XML — numbers are read as their exact stored strings (Decimal), never
through binary floats. Cells are rounded to the centavo grain; stored float
noise at double-precision scale (<= max(1e-6 absolute, 1e-15 relative)) is
rounded silently with provenance, and any larger sub-centavo precision is
ambiguous and WITHHELD.
Blank cells are null, never zero.

Fail-closed rules:
  - pins (SHA-256 + bytes) verified before parsing; mismatch => FAIL;
  - sheet name must match the pin exactly; title row must match the pinned
    fiscal year/status; every pinned column's observed (merged-cell-aware)
    header path must contain its pinned keyword — any drift => FAIL;
  - the Batac scope is an exact 4-field match (name/province/region/type)
    and must yield EXACTLY one row — zero or multiple => FAIL;
  - a gated identity that cannot be evaluated (withheld/blank cell) is
    not_verifiable, never counted as pass; a computed identity that fails
    => FAIL; any verification flag or a Preliminary report status => REVIEW.
Exit codes: 0 = overall PASS, 2 = REVIEW/FAIL (artifact still written),
1 = missing file / IO error (no artifact).

Usage:
  python3 scripts/import_blgf_sre.py --data-dir /tmp/blgf-raw \
      --out rise-frontend/public/data/blgf-sre-batac.json
"""

import argparse
import hashlib
import json
import re
import sys
import zipfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from xml.etree import ElementTree as ET

GENERATOR = "import_blgf_sre.py v0.2.0"
CENT = Decimal("0.01")

FLAG_SEVERITY = {
    "pin_mismatch": "verification",
    "sheet_name_mismatch": "verification",
    "title_drift": "verification",
    "header_keyword_drift": "verification",
    "scope_row_not_found": "verification",
    "scope_row_ambiguous": "verification",
    "blank_cell_not_zero": "verification",
    "non_numeric_cell": "verification",
    "sub_centavo_value_withheld": "verification",
    "identity_not_verifiable": "verification",
    "identity_failed": "verification",
    "cross_provider_mismatch": "verification",
    "cross_provider_not_verifiable": "verification",
    "cross_provider_grain_difference": "informational",
    "yoy_growth_outlier": "informational",
    "continuity_not_verifiable": "verification",
    "continuity_failed": "verification",
    "source_preliminary": "verification",
    "float_noise_rounded": "informational",
    "excluded_rows_observed": "informational",
    "metadata_field_missing": "informational",
}


def flag(code, detail):
    return {"code": code, "severity": FLAG_SEVERITY.get(code, "verification"), "detail": detail}


# ------------------------------------------------------------- xlsx reader

def _local(tag):
    return tag.split("}")[-1]


def col_to_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch.upper()) - 64)
    return n - 1  # 0-based


def index_to_col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


CELL_REF = re.compile(r"^([A-Z]+)(\d+)$")


class Xlsx:
    """Minimal stdlib xlsx reader: sheets, shared strings, cell grid (raw
    strings), merged-cell ranges. Numbers stay as their exact stored strings."""

    def __init__(self, path):
        self.path = Path(path)
        self.z = zipfile.ZipFile(self.path)
        self.shared = self._shared_strings()
        self.sheets = self._sheet_map()  # name -> xml path
        self._grids = {}
        self._merges = {}

    def _read(self, name):
        return self.z.read(name)

    def _shared_strings(self):
        if "xl/sharedStrings.xml" not in self.z.namelist():
            return []
        root = ET.fromstring(self._read("xl/sharedStrings.xml"))
        out = []
        for si in root:
            if _local(si.tag) != "si":
                continue
            text = "".join(t.text or "" for t in si.iter() if _local(t.tag) == "t")
            out.append(text)
        return out

    def _sheet_map(self):
        wb = ET.fromstring(self._read("xl/workbook.xml"))
        rels = ET.fromstring(self._read("xl/_rels/workbook.xml.rels"))
        rid_to_target = {}
        for rel in rels:
            if _local(rel.tag) == "Relationship":
                rid_to_target[rel.get("Id")] = rel.get("Target")
        sheets = {}
        for el in wb.iter():
            if _local(el.tag) == "sheet":
                rid = el.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")
                target = rid_to_target.get(rid, "")
                if not target.startswith("xl/"):
                    target = "xl/" + target.lstrip("/")
                sheets[el.get("name")] = target
        return sheets

    def grid(self, sheet_name):
        """{(row, col): raw string} with 1-based rows, 0-based cols."""
        if sheet_name in self._grids:
            return self._grids[sheet_name]
        root = ET.fromstring(self._read(self.sheets[sheet_name]))
        grid = {}
        merges = []
        for el in root.iter():
            tag = _local(el.tag)
            if tag == "c":
                ref = el.get("r")
                m = CELL_REF.match(ref or "")
                if not m:
                    continue
                col = col_to_index(m.group(1))
                row = int(m.group(2))
                t = el.get("t")
                v = None
                for child in el:
                    ctag = _local(child.tag)
                    if ctag == "v":
                        v = child.text
                    elif ctag == "is":
                        v = "".join(x.text or "" for x in child.iter() if _local(x.tag) == "t")
                if v is None:
                    continue
                if t == "s":
                    v = self.shared[int(v)]
                grid[(row, col)] = v
            elif tag == "mergeCell":
                merges.append(el.get("ref"))
        self._grids[sheet_name] = grid
        self._merges[sheet_name] = merges
        return grid

    def merges(self, sheet_name):
        self.grid(sheet_name)
        return self._merges[sheet_name]

    def merge_anchor(self, sheet_name, row, col):
        """If (row, col) is inside a merged range, return the anchor (row, col)."""
        for ref in self.merges(sheet_name):
            m = re.match(r"^([A-Z]+)(\d+):([A-Z]+)(\d+)$", ref)
            if not m:
                continue
            c1, r1, c2, r2 = col_to_index(m.group(1)), int(m.group(2)), col_to_index(m.group(3)), int(m.group(4))
            if r1 <= row <= r2 and c1 <= col <= c2:
                return (r1, c1)
        return None

    def close(self):
        self.z.close()


# ------------------------------------------------------------- number grain

def parse_money(raw, cent=CENT):
    """Parse a raw stored string to the centavo grain.

    Returns (Decimal|None, rounded_str|None, codes). Blank => null, never zero.
    Non-numeric => withheld. Representation noise at double-precision scale
    (<= max(1e-6 absolute, 1e-15 relative — observed up to 6e-7 on billion-scale
    cells) is rounded silently with an informational code; ANY larger
    sub-centavo precision is ambiguous (the true centavo value cannot be
    recovered) and the cell is WITHHELD (fail closed)."""
    if raw is None or str(raw).strip() == "":
        return None, None, ["blank_cell_not_zero"]
    s = str(raw).strip().replace(",", "")
    try:
        d = Decimal(s)
    except Exception:
        return None, None, ["non_numeric_cell"]
    rounded = d.quantize(cent, rounding=ROUND_HALF_UP)
    noise = abs(d - rounded)
    tol = max(Decimal("0.000001"), abs(d) * Decimal("1e-15"))
    if noise > tol:
        return None, None, ["sub_centavo_value_withheld"]
    codes = ["float_noise_rounded"] if noise > 0 else []
    return rounded, format(rounded, "f"), codes


# ------------------------------------------------------------- header paths

def header_path(xlsx, sheet, header_rows, col):
    """Merged-cell-aware header path for a column: direct cell text, else the
    text of the merged range anchor covering the cell."""
    grid = xlsx.grid(sheet)
    parts = []
    for r in header_rows:
        v = grid.get((r, col))
        if v is None:
            anchor = xlsx.merge_anchor(sheet, r, col)
            if anchor:
                v = grid.get(anchor)
        if v is not None and str(v).strip():
            text = str(v).strip()
            if not parts or parts[-1] != text:  # dedupe merged anchors spanning rows
                parts.append(text)
    return " / ".join(parts)


# ------------------------------------------------------------- identities

IDENTITIES = [
    ("rpt_total", "rpt_total", [("rpt_general_fund", 1), ("rpt_special_education_fund", 1)]),
    ("total_tax_revenue", "total_tax_revenue", [("rpt_total", 1), ("tax_on_business", 1), ("other_taxes", 1)]),
    ("total_non_tax_revenue", "total_non_tax_revenue", [("regulatory_fees", 1), ("service_user_charges", 1),
                                                         ("receipts_economic_enterprises", 1), ("other_receipts", 1)]),
    ("total_local_sources", "total_local_sources", [("total_tax_revenue", 1), ("total_non_tax_revenue", 1)]),
    ("total_external_sources", "total_external_sources", [("nta", 1), ("other_shares_national_tax", 1),
                                                           ("inter_local_transfers", 1), ("extraordinary_receipts", 1)]),
    ("total_current_operating_income", "total_current_operating_income",
     [("total_local_sources", 1), ("total_external_sources", 1)]),
    ("total_social_services", "total_social_services", [("education_culture_sports", 1), ("health_nutrition", 1),
                                                         ("labor_employment", 1), ("housing_community_development", 1),
                                                         ("social_welfare", 1)]),
    ("total_current_operating_expenditures", "total_current_operating_expenditures",
     [("general_public_services", 1), ("total_social_services", 1), ("economic_services", 1), ("debt_service_interest", 1)]),
    ("net_operating_income", "net_operating_income",
     [("total_current_operating_income", 1), ("total_current_operating_expenditures", -1)]),
    ("total_capital_investment_receipts", "total_capital_investment_receipts",
     [("proceeds_sale_of_assets", 1), ("proceeds_sale_debt_securities", 1), ("collection_loans_receivable", 1)]),
    ("total_receipts_loans_borrowings", "total_receipts_loans_borrowings",
     [("acquisition_of_loans", 1), ("issuance_of_bonds", 1)]),
    ("total_non_income_receipts", "total_non_income_receipts",
     [("total_capital_investment_receipts", 1), ("total_receipts_loans_borrowings", 1), ("other_non_income_receipts", 1)]),
    ("total_capital_investment_expenditures", "total_capital_investment_expenditures",
     [("purchase_property_plant_equipment", 1), ("purchase_debt_securities_investment", 1),
      ("grants_loans_to_other_entities", 1)]),
    ("total_debt_service_principal", "total_debt_service_principal",
     [("payment_loan_amortization", 1), ("retirement_redemption_bonds", 1)]),
    ("total_non_operating_expenditures", "total_non_operating_expenditures",
     [("total_capital_investment_expenditures", 1), ("total_debt_service_principal", 1),
      ("other_non_operating_expenditures", 1)]),
    ("net_increase_decrease_in_funds", "net_increase_decrease_in_funds",
     [("net_operating_income", 1), ("total_non_income_receipts", 1), ("total_non_operating_expenditures", -1)]),
    ("fund_cash_available", "fund_cash_available",
     [("net_increase_decrease_in_funds", 1), ("cash_balance_beginning", 1)]),
    ("fund_cash_balance_end", "fund_cash_balance_end",
     [("fund_cash_available", 1), ("prior_year_accounts_payable", -1), ("continuing_appropriation", -1)]),
]


def evaluate_identities(fields):
    """fields: key -> Decimal|None. Returns {name: {status, diff, detail}}."""
    out = {}
    for name, lhs, rhs in IDENTITIES:
        lv = fields.get(lhs)
        terms = [(fields.get(k), sign) for k, sign in rhs]
        if lv is None or any(v is None for v, _ in terms):
            out[name] = {"status": "not_verifiable",
                         "detail": f"{lhs} or a component cell is withheld/blank"}
            continue
        total = sum((v * sign) for v, sign in terms)
        diff = lv - total
        out[name] = {"status": "pass" if diff == 0 else "fail",
                     "diff": str(diff),
                     "detail": f"{lhs}={lv} vs components sum={total}"}
    return out


FAIL_CODES = {
    "pin_mismatch", "sheet_name_mismatch", "title_drift", "header_keyword_drift",
    "scope_row_not_found", "scope_row_ambiguous", "identity_failed",
    "continuity_failed", "cross_provider_mismatch",
}


def compute_status(result):
    """Single status arbiter, applied after ALL flags (including cross-document
    checks) are present. FAIL codes or a failed identity => FAIL; any
    not-verifiable identity or verification-severity flag => REVIEW; else PASS."""
    codes = {f["code"] for f in result.get("flags", [])}
    idents = result.get("identities", {})
    if result.get("status") == "FAIL" or codes & FAIL_CODES:
        return "FAIL"
    if any(iv["status"] == "fail" for iv in idents.values()):
        return "FAIL"
    if any(iv["status"] == "not_verifiable" for iv in idents.values()):
        return "REVIEW"
    if any(f["severity"] == "verification" for f in result.get("flags", [])):
        return "REVIEW"
    return "PASS"


# ------------------------------------------------------------- metadata

def extract_metadata(xlsx, sheet_name, fields):
    """Extract pinned metadata fields by label; continuation rows (no label)
    append to the previous field. Contact phone/email rows are NOT pinned and
    are therefore never propagated."""
    if sheet_name not in xlsx.sheets:
        return {}, ["metadata sheet missing"]
    grid = xlsx.grid(sheet_name)
    max_row = max((r for r, _ in grid), default=0)
    out = {}
    missing = []
    current = None
    for r in range(1, max_row + 1):
        cells = [(c, grid[(r, c)]) for c in range(0, 10) if (r, c) in grid and str(grid[(r, c)]).strip()]
        if not cells:
            continue
        first_col, first_text = cells[0]
        label = None
        stripped = str(first_text).strip()
        # labels may or may not carry a trailing colon ('Primary Contact' has none)
        if stripped.endswith(":"):
            label = stripped[:-1].strip()
        elif stripped in fields:
            label = stripped
        if label is not None:
            current = label if label in fields else None
            if current:
                rest = [str(t) for c, t in cells[1:]]
                out[current] = " ".join(rest).strip()
        elif current:
            out[current] = (out[current] + " " + " ".join(str(t) for _, t in cells)).strip()
    for f in fields:
        if f not in out:
            missing.append(f)
    return out, missing


# ------------------------------------------------------------- driver

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def process_document(doc, common, data_dir):
    key = doc["key"]
    result = {
        "key": key, "fiscal_year": doc["fiscal_year"], "report_status": doc["report_status"],
        "source": {"url": doc["url"], "file": doc["file"], "sha256_pin": doc["sha256"],
                   "bytes_pin": doc["bytes"], "sheet_name_pin": doc["sheet_name"],
                   "retrieved_utc": doc["retrieved_utc"]},
        "flags": [], "status": "REVIEW",
    }
    path = data_dir / doc["file"]
    if not path.exists():
        result["flags"].append(flag("pin_mismatch", f"file missing: {path}"))
        result["status"] = "FAIL"
        result["error"] = "missing_file"
        return result, None
    actual_sha = sha256_file(path)
    actual_bytes = path.stat().st_size
    result["source"]["sha256_observed"] = actual_sha
    result["source"]["bytes_observed"] = actual_bytes
    if actual_sha != doc["sha256"] or actual_bytes != doc["bytes"]:
        result["flags"].append(flag("pin_mismatch", f"observed {actual_sha}/{actual_bytes}"))
        result["status"] = "FAIL"
        return result, None
    result["pin_verified"] = True

    region1_rows = []
    xlsx = Xlsx(path)
    try:
        sheet = doc["sheet_name"]
        if sheet not in xlsx.sheets:
            result["flags"].append(flag("sheet_name_mismatch",
                                        f"pinned {sheet!r} not in {sorted(xlsx.sheets)}"))
            result["status"] = "FAIL"
            return result, None
        result["source"]["sheet_name_observed"] = sheet
        result["source"]["sheets_present"] = sorted(xlsx.sheets)
        grid = xlsx.grid(sheet)
        header_rows = common["header_block_rows"]
        col_map = {int(c): v for c, v in common["column_map"].items()}

        # title rows observed + drift check
        title_rows = {}
        for r in common["title_rows"]:
            texts = [str(grid[(r, c)]).strip() for c in range(0, 8) if (r, c) in grid and str(grid[(r, c)]).strip()]
            if texts:
                title_rows[str(r)] = " | ".join(texts)
        result["title_rows_observed"] = title_rows
        title_text = " ".join(title_rows.values())
        fy_token = f"FY {doc['fiscal_year']}"
        if fy_token.lower() not in title_text.lower():
            result["flags"].append(flag("title_drift", f"expected {fy_token!r} in title rows: {title_text!r}"))
            result["status"] = "FAIL"
            return result, None
        if doc["report_status"].lower() not in title_text.lower():
            result["flags"].append(flag("title_drift",
                                        f"expected status {doc['report_status']!r} in title rows: {title_text!r}"))
            result["status"] = "FAIL"
            return result, None
        unit_cell = common["unit_label_cell"]
        m = CELL_REF.match(unit_cell)
        unit_label = grid.get((int(m.group(2)), col_to_index(m.group(1))))
        result["unit_label_observed"] = unit_label

        # header keyword validation (schema pin)
        header_paths = {}
        drift = []
        for c, spec in sorted(col_map.items()):
            hp = header_path(xlsx, sheet, header_rows, c)
            header_paths[spec["key"]] = {"column": index_to_col(c), "path": hp}
            if spec["header_contains"].lower() not in hp.lower():
                drift.append((spec["key"], spec["header_contains"], hp))
        result["header_paths"] = header_paths
        if drift:
            for key, kw, hp in drift[:10]:
                result["flags"].append(flag("header_keyword_drift", f"{key}: expected {kw!r} in path {hp!r}"))
            result["status"] = "FAIL"
            return result, None

        # row classification
        data_start = common["data_start_row"]
        vocab = set(common["lgu_type_vocabulary"])
        max_row = max((r for r, _ in grid), default=0)
        lgu_rows = []
        excluded = []
        for r in range(data_start, max_row + 1):
            region = grid.get((r, 1))
            province = grid.get((r, 2))
            name = grid.get((r, 3))
            ltype = grid.get((r, 4))
            vals = [region, province, name, ltype]
            if all(v is None or str(v).strip() == "" for v in vals):
                continue
            if all(v is not None and str(v).strip() for v in vals) and str(ltype).strip() in vocab:
                lgu_rows.append(r)
            else:
                excluded.append({"row": r, "reason": "incomplete or out-of-vocabulary identity cells",
                                 "observed": [str(v)[:40] if v is not None else None for v in vals]})
        result["lgu_row_count"] = len(lgu_rows)
        result["excluded_row_count"] = len(excluded)
        if excluded:
            result["flags"].append(flag("excluded_rows_observed",
                                        f"{len(excluded)} non-LGU rows excluded (footnotes/notes); first: {excluded[0]}"))
            result["excluded_rows_sample"] = excluded[:5]

        # scope: exact 4-field match, exactly one row
        scope = common["scope"]
        hits = [r for r in lgu_rows
                if str(grid.get((r, 3), "")).strip() == scope["lgu_name"]
                and str(grid.get((r, 2), "")).strip() == scope["province"]
                and str(grid.get((r, 1), "")).strip() == scope["region"]
                and str(grid.get((r, 4), "")).strip() == scope["lgu_type"]]
        if len(hits) == 0:
            result["flags"].append(flag("scope_row_not_found", f"scope {scope} matched 0 rows"))
            result["status"] = "FAIL"
            return result, None
        if len(hits) > 1:
            result["flags"].append(flag("scope_row_ambiguous", f"scope {scope} matched rows {hits}"))
            result["status"] = "FAIL"
            return result, None
        scope_row = hits[0]
        result["scope_row"] = {"row": scope_row, "region": scope["region"], "province": scope["province"],
                               "lgu_name": scope["lgu_name"], "lgu_type": scope["lgu_type"]}

        # scope row fields with provenance
        fields = {}
        field_provenance = {}
        money_cols = [c for c in col_map if c >= 5]
        for c in money_cols:
            spec = col_map[c]
            raw = grid.get((scope_row, c))
            value, rounded_str, codes = parse_money(raw)
            fields[spec["key"]] = value
            fp = {"column": index_to_col(c), "raw": (None if raw is None else str(raw)),
                  "value": rounded_str, "header_path": header_paths[spec["key"]]["path"]}
            if codes:
                fp["codes"] = codes
                for code in codes:
                    result["flags"].append(flag(code, f"{spec['key']} col {index_to_col(c)} raw={raw!r}"))
            field_provenance[spec["key"]] = fp
        result["scope_fields"] = field_provenance

        # gated identities on the scope row
        idents = evaluate_identities(fields)
        result["identities"] = idents
        for name, iv in idents.items():
            if iv["status"] == "fail":
                result["flags"].append(flag("identity_failed", f"{name}: {iv['detail']} diff={iv.get('diff')}"))
            elif iv["status"] == "not_verifiable":
                result["flags"].append(flag("identity_not_verifiable", f"{name}: {iv['detail']}"))

        # all-row scan (extract-local observation, not gated)
        scan = {name: {"pass": 0, "fail": 0, "not_verifiable": 0} for name, _, _ in IDENTITIES}
        withheld_cells = []
        for r in lgu_rows:
            row_fields = {}
            for c in money_cols:
                spec = col_map[c]
                raw = grid.get((r, c))
                value, _, codes = parse_money(raw)
                row_fields[spec["key"]] = value
                if value is None and codes and codes != ["blank_cell_not_zero"]:
                    withheld_cells.append({
                        "row": r,
                        "lgu_name": str(grid.get((r, 3), "")).strip(),
                        "lgu_type": str(grid.get((r, 4), "")).strip(),
                        "column": spec["key"], "column_letter": index_to_col(c),
                        "raw": None if raw is None else str(raw), "codes": codes,
                    })
            ev = evaluate_identities(row_fields)
            for name, iv in ev.items():
                scan[name][iv["status"]] += 1
        result["all_row_identity_scan"] = {
            "note": ("extract-local observation over this workbook's LGU rows only; not a universal claim. "
                     "Withheld cells are named so a human reviewer can adjudicate them (corrections/errata input); "
                     "the pipeline does not auto-resolve them."),
            "lgu_rows_scanned": len(lgu_rows),
            "identities": scan,
            "withheld_cell_count": len(withheld_cells),
            "withheld_cells": withheld_cells[:50],
        }

        # Region I NTA sums by LGU type (cross-provider input)
        region_sums = {}
        for r in lgu_rows:
            if str(grid.get((r, 1), "")).strip() == "Region I":
                t = str(grid.get((r, 4), "")).strip()
                v, _, _ = parse_money(grid.get((r, 17)))
                if t in ("Province", "City", "Municipality"):
                    entry = region_sums.setdefault(t, {"sum": Decimal(0), "count": 0, "withheld": 0})
                    if v is None:
                        entry["withheld"] += 1
                    else:
                        entry["sum"] += v
                        entry["count"] += 1
                    region1_rows.append({
                        "lgu_type": t,
                        "province": str(grid.get((r, 2), "")).strip(),
                        "lgu_name": str(grid.get((r, 3), "")).strip(),
                        "nta": v,
                    })
        result["region1_nta_sums"] = {
            t: {"sum": str(e["sum"]), "lgu_count": e["count"], "withheld_cells": e["withheld"]}
            for t, e in sorted(region_sums.items())
        }

        # metadata
        meta, missing = extract_metadata(xlsx, common["metadata_sheet_name"], common["metadata_fields"])
        result["metadata"] = meta
        for f in missing:
            result["flags"].append(flag("metadata_field_missing", f"metadata field {f!r} not found"))

        # preliminary status forces REVIEW (honest, not hidden)
        if doc["report_status"].lower() == "preliminary":
            result["flags"].append(flag("source_preliminary",
                                        "BLGF labels this report Preliminary; figures are subject to revision"))
    finally:
        xlsx.close()

    # dedupe flags
    seen = set()
    deduped = []
    for f in result["flags"]:
        k = (f["code"], f["detail"])
        if k not in seen:
            seen.add(k)
            deduped.append(f)
    result["flags"] = deduped
    result["status"] = compute_status(result)
    return result, {"fields": fields, "grid": None, "scope_row": scope_row,
                    "region1_rows": region1_rows}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default=str(Path(__file__).with_name("blgf-sre-source-manifest.json")))
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    common = manifest["common"]

    artifact = {
        "artifact": "blgf-sre-batac",
        "generator": GENERATOR,
        "schema": manifest["schema"],
        "scope_note": (
            "Batac City scope row only (exact 4-field match), extracted from BLGF By-LGU SRE workbooks with "
            "field-level provenance (column, raw stored value, centavo-grain value, merged-cell-aware header path). "
            "Grain fact: one row per LGU at province/city/municipality level; barangay grain is NOT present in "
            "these workbooks. All-row identity scans and Region I sums are extract-local observations over these "
            "workbooks only — the FY2024 workbook itself notes some LGUs' data was not captured, so NO national "
            "or all-LGU totals are claimed. Blank cells are null, never zero. Unit label observed in the workbooks "
            "is 'In Php Million' but values are pesos — the unit determination is an INFERENCE (recorded with its "
            "basis), kept distinct from the observed label. Metadata contact phone/email are not propagated."),
        "source_characterization": {
            "originator": "Bureau of Local Government Finance (BLGF), Department of Finance",
            "submission_chain_observed": "SRE reports submitted by LGUs through local treasurers using the BLGF LIFT System (per workbook Metadata abstract)",
            "grain": "one row per LGU (Province/City/Municipality); barangay grain absent",
            "unit_label_cell": "B5 (title row)",
            "unit_label_observed": None,  # populated from the documents after processing
            "unit_determination": {
                "status": "inference",
                "value": "PHP (pesos)",
                "basis": [
                    "magnitude plausibility: Batac City NTA 792,683,507 read as millions would exceed the entire national NTA pool (1,190,509,672,000 pesos, DBM D30)",
                    "exact cross-provider match: BLGF FY2025 Region I NTA actuals equal DBM LBM 90-A FY2025 Region I shares to the peso at province/city/municipality grains (DBM values are peso-denominated)",
                    "workbook-internal consistency: all 18 accounting identities foot at centavo grain on peso-scale values",
                ],
            },
        },
        "documents": {},
        "cross_document": {},
        "status": "REVIEW",
    }

    processed = {}
    for doc in manifest["documents"]:
        print(f"[blgf] processing {doc['key']} ({doc['file']})...", file=sys.stderr)
        result, aux = process_document(doc, common, data_dir)
        artifact["documents"][doc["key"]] = result
        processed[doc["key"]] = (doc, result, aux)
        print(f"[blgf]   status={result['status']} flags={len(result['flags'])}", file=sys.stderr)
        if result.get("error") == "missing_file":
            print(f"[blgf] missing file: {data_dir / doc['file']}", file=sys.stderr)
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(artifact, indent=2) + "\n")
            return 1

    # cross-year continuity (Batac): FY2024 balance end == FY2025 cash beginning
    docs_by_year = {doc["fiscal_year"]: (doc, res, aux) for doc, res, aux in processed.values()}
    continuity = {"description": "Batac City fund/cash balance END (earlier year) == cash balance BEGINNING (later year), across two independent BLGF workbooks"}
    years = sorted(docs_by_year)
    for y1, y2 in zip(years, years[1:]):
        d1, r1, a1 = docs_by_year[y1]
        d2, r2, a2 = docs_by_year[y2]
        if not a1 or not a2:
            continuity[f"{y1}_to_{y2}"] = {"status": "not_verifiable", "detail": "scope row unavailable in one year"}
            continue
        end1 = a1["fields"].get("fund_cash_balance_end")
        beg2 = a2["fields"].get("cash_balance_beginning")
        if end1 is None or beg2 is None:
            continuity[f"{y1}_to_{y2}"] = {"status": "not_verifiable", "detail": "balance cell withheld/blank"}
            artifact["documents"][d2["key"]]["flags"].append(flag("continuity_not_verifiable", f"{y1}->{y2}"))
        else:
            diff = end1 - beg2
            continuity[f"{y1}_to_{y2}"] = {
                "status": "pass" if diff == 0 else "fail",
                "fy{}_balance_end".format(y1): str(end1),
                "fy{}_cash_beginning".format(y2): str(beg2),
                "diff": str(diff),
            }
            if diff != 0:
                artifact["documents"][d2["key"]]["flags"].append(flag("continuity_failed", f"{y1}->{y2} diff={diff}"))
    artifact["cross_document"]["fund_balance_continuity"] = continuity

    # cross-provider: BLGF Region I NTA actuals vs pinned DBM Annex A shares,
    # for every fiscal year with a pinned expectation (D31 FY2025; D33 FY2024).
    # Grain rule (declared in the manifest): diffs are recorded exactly at
    # centavo grain; diff == 0 -> pass; 0 < |diff| < 1.00 PHP -> grain_difference
    # (sub-peso, within the whole-peso grain of the DBM publication; informational);
    # |diff| >= 1.00 PHP -> fail (material mismatch; FAIL code). Withheld cells
    # in a sum -> not_verifiable, never a pass.
    xp_raw = manifest.get("cross_provider_expectations")
    xps = xp_raw if isinstance(xp_raw, list) else ([xp_raw] if xp_raw else [])
    grain_rule = manifest.get("cross_provider_grain_rule", {})
    sub_peso = Decimal(grain_rule.get("sub_peso_threshold_php", "1.00"))
    pinned_years = set()
    for xp in xps:
        target_year = xp["fiscal_year"]
        pinned_years.add(target_year)
        if target_year not in docs_by_year:
            continue
        doc, res, aux = docs_by_year[target_year]
        sums = res.get("region1_nta_sums", {})
        checks = {}
        for ltype, expected in xp["expectations"].items():
            entry = sums.get(ltype)
            if entry is None or entry["withheld_cells"]:
                checks[ltype] = {"status": "not_verifiable", "detail": "sum unavailable or has withheld cells"}
                res["flags"].append(flag("cross_provider_not_verifiable", f"FY{target_year} {ltype}"))
                continue
            diff = Decimal(entry["sum"]) - Decimal(expected)
            if diff == 0:
                status = "pass"
            elif abs(diff) < sub_peso:
                status = "grain_difference"
                res["flags"].append(flag("cross_provider_grain_difference",
                                         f"FY{target_year} {ltype}: sub-peso diff {diff} (DBM annexes are whole-peso; exact diff recorded)"))
            else:
                status = "fail"
                res["flags"].append(flag("cross_provider_mismatch", f"FY{target_year} {ltype}: diff={diff}"))
            checks[ltype] = {
                "status": status,
                "blgf_actuals_sum": entry["sum"],
                "lgu_count": entry["lgu_count"],
                "dbm_share_pinned": expected,
                "diff": str(diff),
            }
        artifact["cross_document"].setdefault("cross_provider_nta", {})[str(target_year)] = {
            "description": (f"BLGF FY{target_year} Region I NTA actuals (summed by LGU type from the scope workbook) vs "
                            f"pinned DBM shares ({xp['source_document']}). Barangays: no BLGF row "
                            "grain — not compared (grain fact). Grain rule: exact diff recorded; "
                            "sub-peso diffs classified grain_difference (informational); |diff| >= 1 PHP is a material mismatch (FAIL)."),
            "fiscal_year": target_year,
            "region": xp["region"],
            "dbm_source": {"artifact": xp["source_artifact"], "document": xp["source_document"]},
            "checks": checks,
        }
    # sums for years without a DBM pin remain extract-local observations
    for year, (doc, res, aux) in docs_by_year.items():
        if year not in pinned_years and res.get("region1_nta_sums"):
            artifact["cross_document"].setdefault("region1_nta_sums_observation", {})[str(year)] = {
                "note": "extract-local observation; no DBM counterpart pinned for this year",
                "sums": res["region1_nta_sums"],
            }

    # year-over-year NTA growth outlier scan (extract-local observation over
    # Region I rows only; an outlier is a REVIEW TARGET, not proof — per-LGU
    # DBM shares are not published, so outliers cannot be confirmed against
    # the DBM side from posted data)
    yoy_cfg = manifest.get("yoy_nta_growth_scan")
    if yoy_cfg and len(docs_by_year) >= 2:
        years = sorted(docs_by_year)
        y1, y2 = years[0], years[-1]
        rows1 = { (r["lgu_type"], r["province"], r["lgu_name"]): r["nta"]
                  for r in (docs_by_year[y1][2] or {}).get("region1_rows", []) }
        rows2 = { (r["lgu_type"], r["province"], r["lgu_name"]): r["nta"]
                  for r in (docs_by_year[y2][2] or {}).get("region1_rows", []) }
        band = Decimal(yoy_cfg.get("band_percentage_points", "2.0"))
        min_n = int(yoy_cfg.get("min_matched_lgus_per_type", 5))
        scan = {
            "description": yoy_cfg.get("description"),
            "region": yoy_cfg.get("region"),
            "years": [y1, y2],
            "band_percentage_points": str(band),
            "method": ("per-LGU NTA growth (later - earlier)/earlier*100 matched on exact "
                       "(lgu_type, province, lgu_name); per-type median over matched LGUs; "
                       "outliers are LGUs whose growth deviates from the median by more than the band"),
            "per_type": {},
        }
        for ltype in yoy_cfg.get("lgu_types", []):
            growths = {}
            unmatched = 0
            for k in set(rows1) | set(rows2):
                if k[0] != ltype:
                    continue
                v1, v2 = rows1.get(k), rows2.get(k)
                if v1 is None or v2 is None or v1 == 0:
                    unmatched += 1
                    continue
                growths[k] = (v2 - v1) / v1 * 100
            tname = ltype
            if len(growths) < min_n:
                scan["per_type"][tname] = {"status": "not_verifiable",
                                           "detail": f"only {len(growths)} matched LGUs (< {min_n})"}
                continue
            vals = sorted(growths.values())
            median = vals[len(vals) // 2] if len(vals) % 2 == 1 else (vals[len(vals)//2 - 1] + vals[len(vals)//2]) / 2
            outliers = []
            for k, g in sorted(growths.items()):
                if abs(g - median) > band:
                    outliers.append({
                        "lgu_name": k[2], "province": k[1], "lgu_type": k[0],
                        "nta_earlier": str(rows1[k]), "nta_later": str(rows2[k]),
                        "growth_pct": f"{g:.4f}", "deviation_from_median_pp": f"{g - median:.4f}",
                    })
                    artifact["documents"][docs_by_year[y2][0]["key"]]["flags"].append(
                        flag("yoy_growth_outlier",
                             f"{ltype} {k[2]} ({k[1]}): NTA growth {g:.2f}% vs {ltype} median {median:.2f}% (FY{y1}->FY{y2}); review target, not proof"))
            scan["per_type"][tname] = {
                "status": "pass" if not outliers else "outliers_present",
                "matched_lgus": len(growths),
                "unmatched_or_withheld": unmatched,
                "median_growth_pct": f"{median:.4f}",
                "min_growth_pct": f"{vals[0]:.4f}",
                "max_growth_pct": f"{vals[-1]:.4f}",
                "outliers": outliers,
            }
        artifact["cross_document"]["yoy_nta_growth_scan"] = scan

    # populate the observed unit label(s) from the documents themselves
    observed_labels = sorted({str(d.get("unit_label_observed")).strip()
                              for d in artifact["documents"].values() if d.get("unit_label_observed")})
    artifact["source_characterization"]["unit_label_observed"] = observed_labels

    # re-apply the status arbiter now that cross-document flags are present
    for k in artifact["documents"]:
        artifact["documents"][k]["status"] = compute_status(artifact["documents"][k])

    order = {"PASS": 0, "REVIEW": 1, "FAIL": 2}
    worst = max((artifact["documents"][k]["status"] for k in artifact["documents"]),
                key=lambda s: order[s], default="REVIEW")
    artifact["status"] = worst
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(artifact, indent=2) + "\n")
    print(f"[blgf] artifact status={worst} -> {out_path}", file=sys.stderr)
    return 0 if worst == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
