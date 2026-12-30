#!/usr/bin/env python3
"""
RISE — Batac City LGU own-funds import (pilot data), v0.2.0 (D39 hardened).

Reads the City of Batac's own published financial documents plus BLGF's
By-LGU Statement of Receipts and Expenditures (SRE) files, and emits ONE JSON
(`lgu-batac.json`) with provenance and reconciliation checks.

Environment (pandas engine is DELIBERATE — it keeps this producer's code path
independent from scripts/verify_lgu_batac_independent.py, which re-derives
everything with a stdlib XML reader + libreoffice conversion; shared code
would mean shared bugs):
  python3 -m venv .venv
  .venv/bin/pip install pandas xlrd python-calamine openpyxl
  .venv/bin/python scripts/import_lgu_batac.py [--data-dir DIR] [--blgf-dir DIR] [--out PATH]

Sources (all public; canonical pins in scripts/batac-city-source-manifest.json):
  - Batac City transparency portal (batac.gov.ph): annual budgets FY2024–FY2026
    (LBP Form 2), SRE Q1 2026 (BLGF format), 20% NTA utilization Q1 2026
    (FDP Form 7).
  - BLGF By-LGU SRE files (blgf.gov.ph): FY2025 (Preliminary), FY2024.

v0.2.0 hardening (D39) — the v0.1.0 producer computed input hashes but never
CHECKED them, used hardcoded /tmp/lgu paths with stale filenames, treated
null as zero in gated checks (`or 0`), took the first row match without a
uniqueness requirement, silently dropped Excel error cells, and had no
hygiene scan and no test suite. v0.2.0 adds, without changing any parsed
value on genuine data (proven by diff against the committed artifact):
  1. MANIFEST-PINNED INPUTS, fail-closed: every input file must exist and
     match the committed manifest's SHA-256 + bytes exactly, or the producer
     refuses to run (exit 1, NO artifact written). File names and data-dir
     routing (data_dir_hint) come from the manifest, not from hardcoding.
  2. NULL IS NEVER ZERO: all `or 0` patterns removed; a gated check whose
     inputs are null is recorded NOT_VERIFIABLE (never PASS) and the overall
     status cannot be PASS (PASS / REVIEW / FAIL vocabulary; exit 0 only on
     PASS, else 2).
  3. UNIQUE ROW LOOKUPS: every label lookup must match exactly one row;
     zero or multiple matches yield null + a recorded flag, never a silent
     first-match.
  4. ERROR CELLS RECORDED, NEVER SILENTLY DROPPED: Excel error tokens
     (#REF!, #VALUE!, ...) are collected per file into provenance.error_cells
     with row/column context; the value stays null and is never propagated.
  5. HYGIENE SCAN before write: blocklisted signatory names, email addresses
     and phone numbers in the serialized output refuse the write (exit 2,
     no artifact) — signed documents of real people are never republished.
  6. Column-choice transparency: which GRAND TOTAL column supplied each
     appropriations figure is recorded; heuristic fallbacks are flagged as
     inferred, never presented as verified reads.

Reconciliation checks (each recorded in output; overall status PASS only if
all gated checks PASS):
  1. BLGF continuity: SRE-2024 fund balance END == SRE-2025 cash balance BEGINNING.
  2. Quarterly NTA release: Batac SRE Q1-2026 NTA received x 4 == FY2026 NTA target
     (tolerance PHP 100 — rounding).
  3. 20% Development Fund ratio: FDP Form 7 program total / FY2026 NTA target
     within [19%, 21%].
  4. Budget vs SRE: LBP grand total appropriations vs SRE total income target
     (informational — different concepts; recorded with diff, not gated).

Exit codes: 0 = all gated checks PASS (artifact written);
2 = REVIEW/FAIL status or hygiene refusal (artifact written only for
REVIEW/FAIL; hygiene refusal writes NOTHING); 1 = usage/IO/pin error
(fail loudly, no artifact written).
"""
import argparse
import hashlib
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SCRIPT_VERSION = "0.2.0"
ROOT = Path(__file__).resolve().parent.parent
OUT_DEFAULT = ROOT / "rise-frontend" / "public" / "data" / "lgu-batac.json"
MANIFEST_DEFAULT = ROOT / "scripts" / "batac-city-source-manifest.json"

# Hygiene blocklist (same vocabulary as scripts/build_errata_queue.py):
# signatory names of real officials must never be republished.
BLOCKLIST_NAMES = ["PANGANDAMAN", "TOLEDO"]
EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RX = re.compile(r"(\+63|0)\s?9\d{2}[\s-]?\d{3}[\s-]?\d{4}|\(0\d{2}\)\s?\d{3,4}[\s-]?\d{4}")

# Excel error tokens — recorded with context, value stays null, never propagated.
ERROR_TOKENS = {"#REF!", "#VALUE!", "#DIV/0!", "#N/A", "#NAME?", "#NULL!", "#NUM!", "#GETTING_DATA"}

_XLSX_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_XLSX_RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _col_to_num(ref):
    """0-based column index from an A1-style cell reference."""
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return n - 1


def scan_xlsx_error_cells(path: Path, source_key: str):
    """D39 rule 4 (raw-material scan): every cell the spreadsheet itself marks
    as an error (t="e") in an .xlsx, read from the raw XML with stdlib only.

    Required because parsing engines hide errors: calamine converts error
    cells to NaN, so a DataFrame-level scan sees nothing (the FY2026 budget
    workbook carries 197 #REF! cells that pandas cannot see). Values stay
    null in parsed output and are never propagated."""
    found = []
    with zipfile.ZipFile(path) as z:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        rel_map = {rel.get("Id"): rel.get("Target") for rel in rels}
        sheets = wb.find(_XLSX_NS + "sheets")
        if sheets is None:
            return found
        for sh in sheets:
            name = sh.get("name")
            target = rel_map.get(sh.get(_XLSX_RID), "")
            if not target.startswith("xl/"):
                target = "xl/" + target.lstrip("/")
            root = ET.fromstring(z.read(target))
            for c in root.iter(_XLSX_NS + "c"):
                if c.get("t") == "e":
                    ref = c.get("r", "")
                    v = c.find(_XLSX_NS + "v")
                    row0 = int("".join(ch for ch in ref if ch.isdigit()) or 0) - 1
                    found.append({
                        "source": source_key, "sheet": name, "cell": ref,
                        "row": row0, "column": _col_to_num(ref),
                        "value": (v.text if v is not None else None),
                    })
    return found


def scan_xls_error_cells(path: Path, source_key: str):
    """Same for legacy .xls (BIFF8): xlrd exposes error cells via ctype."""
    import xlrd
    found = []
    book = xlrd.open_workbook(str(path))
    for si in range(book.nsheets):
        sh = book.sheet_by_index(si)
        for r in range(sh.nrows):
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype == xlrd.XL_CELL_ERROR:
                    found.append({
                        "source": source_key, "sheet": sh.name,
                        "cell": f"r{r}c{c}", "row": r, "column": c,
                        "value": xlrd.biffh.error_text_from_code.get(cell.value, str(cell.value)),
                    })
    return found


def scan_error_cells(path: Path, source_key: str):
    """Dispatch on extension: raw-XML scan for .xlsx, xlrd ctype scan for .xls."""
    if path.suffix.lower() == ".xlsx":
        return scan_xlsx_error_cells(path, source_key)
    return scan_xls_error_cells(path, source_key)


def log(*a):
    print(*a)
    sys.stdout.flush()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def num(v):
    """Parse numbers that may be strings with commas (SRE .xls stores them as text).
    Returns None for anything unparseable — null is never coerced to zero."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def find_rows(df, needle, col=1):
    """ALL rows whose cell in `col` contains `needle` (case-insensitive)."""
    hits = []
    for i in range(len(df)):
        v = df.iloc[i, col] if col < df.shape[1] else None
        if pd.notna(v) and needle.lower() in str(v).lower():
            hits.append(i)
    return hits


def find_row_unique(df, needle, col, flags, context):
    """D39 rule 3: exactly one match required. Zero or multiple matches yield
    (None, flag recorded) — never a silent first-match."""
    hits = find_rows(df, needle, col)
    if len(hits) == 1:
        return hits[0]
    flags.append({
        "flag": "row_lookup_not_unique",
        "context": context,
        "needle": needle,
        "column": col,
        "matches": [int(h) for h in hits],
        "effect": "value withheld (null); fail closed",
    })
    log(f"[flag] row_lookup_not_unique: {context} needle={needle!r} matches={hits} — withheld")
    return None


def pick_column(vals, preferred, key, flags):
    """D39 rule 6: explicit None-checks (a legitimate 0.0 must not fall
    through), record which column supplied the figure, flag heuristics."""
    for col in preferred:
        if vals.get(col) is not None:
            return vals[col], col, "pinned_column"
    if vals:
        col = max(vals, key=lambda c: vals[c])
        flags.append({
            "flag": "appropriations_column_heuristic",
            "context": key,
            "effect": f"no preferred column present; used max-value column {col} — INFERRED, not a verified read",
        })
        return vals[col], col, "heuristic_max_inferred"
    return None, None, "withheld"


def load_and_verify_pins(manifest_path: Path, data_dir: Path, blgf_dir: Path):
    """D39 rule 1: manifest-pinned inputs, fail-closed.
    Returns (files_by_key, provenance_sources, manifest_sha). Exits 1 with no
    artifact on any missing/mismatched pin."""
    if not manifest_path.exists():
        sys.exit(f"FAIL-CLOSED: manifest missing: {manifest_path}")
    manifest_sha = sha256_file(manifest_path)
    manifest = json.loads(manifest_path.read_text())
    sources = manifest.get("sources")
    if not isinstance(sources, list) or not sources:
        sys.exit(f"FAIL-CLOSED: manifest {manifest_path} has no sources list")
    files = {}
    provenance_sources = []
    for src in sources:
        key = src["key"]
        d = blgf_dir if src.get("data_dir_hint") == "blgf" else data_dir
        p = d / src["file"]
        if not p.exists():
            sys.exit(f"FAIL-CLOSED: pinned source missing: {p} (key {key}); "
                     f"re-provision with: python3 scripts/reprovision_sources.py --data-root /tmp")
        h = sha256_file(p)
        b = p.stat().st_size
        if h != src["sha256"] or b != src["bytes"]:
            sys.exit(f"FAIL-CLOSED: pin mismatch for {key} ({p.name}): "
                     f"sha256 {h[:16]}… vs pinned {src['sha256'][:16]}…, bytes {b:,} vs {src['bytes']:,}. "
                     f"Source changed or tampered — human review required; do NOT re-pin automatically.")
        files[key] = p
        provenance_sources.append({
            "key": key, "file": src["file"], "url": src["url"],
            "sha256": h, "bytes": b,
            "note": src.get("role", ""),
            "pin_verified": True,
        })
        log(f"[pin] {key}: {src['file']} ({b:,} B) sha256={h[:16]}… VERIFIED against manifest")
    return files, provenance_sources, manifest_sha, manifest


def hygiene_scan(text):
    """D39 rule 5: refuse to write output containing signatory names, emails,
    or phone numbers (same vocabulary as the errata queue)."""
    hits = []
    upper = text.upper()
    for name in BLOCKLIST_NAMES:
        if name in upper:
            hits.append(f"blocklisted name: {name}")
    for m in EMAIL_RX.finditer(text):
        hits.append(f"email address: {m.group(0)}")
    for m in PHONE_RX.finditer(text):
        hits.append(f"phone number: {m.group(0)}")
    return hits


# ---------------------------------------------------------------------------
# Reconciliation checks as pure functions (D39 rule 2: null is never zero).
# Each returns (passed, detail, inputs_present). inputs_present=False means
# the check could not be evaluated — main records it NOT_VERIFIABLE, never
# PASS, and the overall status cannot be PASS.
# ---------------------------------------------------------------------------

def check_blgf_continuity(be24, cb25):
    """SRE-2024 fund balance END == SRE-2025 cash balance BEGINNING (±1).
    v0.1.0 computed abs((be24 or 0) - (cb25 or 0)) <= 1 — null treated as
    zero, which could PASS on two missing values. Now explicit."""
    if be24 is None or cb25 is None:
        return False, f"SRE-2024 fund balance END {be24} / SRE-2025 cash balance BEGINNING {cb25}", False
    return (abs(be24 - cb25) <= 1,
            f"SRE-2024 fund balance END {be24:,.2f} == SRE-2025 cash balance BEGINNING {cb25:,.2f}",
            True)


def check_nta_quarterly(nta_target, nta_q1):
    """Q1 NTA received x 4 == FY2026 NTA target (tolerance PHP 100)."""
    if nta_target is None or nta_q1 is None:
        return False, f"NTA target {nta_target} / Q1 received {nta_q1}", False
    return (abs(nta_q1 * 4 - nta_target) <= 100,
            f"Q1-2026 NTA received {nta_q1:,.2f} x 4 = {nta_q1*4:,.2f} vs FY2026 NTA target "
            f"{nta_target:,.2f} (diff {nta_q1*4 - nta_target:,.2f})",
            True)


def check_df_ratio(df_total, nta_target):
    """20% DF program total / NTA target within [19%, 21%]."""
    if df_total is None or not nta_target:
        return False, f"DF total {df_total} / NTA target {nta_target}", False
    ratio = df_total / nta_target
    return (0.19 <= ratio <= 0.21,
            f"20% DF program {df_total:,.2f} / NTA target {nta_target:,.2f} = {ratio:.4%} (expected ~20%)",
            True)


def check_budget_vs_sre(approp, total_income_target):
    """Informational (not gated): appropriations vs income target are different
    concepts; recorded with diff, never gated."""
    if approp is None or total_income_target is None:
        return True, f"appropriations {approp} / income target {total_income_target}", False
    return (True,
            f"LBP grand total appropriations {approp:,.2f} vs SRE total income target "
            f"{total_income_target:,.2f} (diff {approp - total_income_target:,.2f}; informational, not gated)",
            True)


def overall_status(checks):
    """PASS only if every gated check PASS; FAIL if any gated FAIL; REVIEW if
    any gated check is NOT_VERIFIABLE (unknown never counts as pass)."""
    gated = [c for c in checks if c["gated"]]
    if any(c["status"] == "FAIL" for c in gated):
        return "FAIL"
    if any(c["status"] == "NOT_VERIFIABLE" for c in gated):
        return "REVIEW"
    return "PASS"


def main():
    ap = argparse.ArgumentParser(description="Batac LGU own-funds import (manifest-pinned, fail-closed)")
    ap.add_argument("--data-dir", default="/tmp/batac-city-raw",
                    help="dir with the 5 Batac city files (default /tmp/batac-city-raw)")
    ap.add_argument("--blgf-dir", default="/tmp/blgf-raw",
                    help="dir with the 2 BLGF workbooks (default /tmp/blgf-raw)")
    ap.add_argument("--out", default=str(OUT_DEFAULT), help="output artifact path")
    ap.add_argument("--manifest", default=str(MANIFEST_DEFAULT), help="source manifest path")
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    blgf_dir = Path(args.blgf_dir)
    out_path = Path(args.out)
    accessed = datetime.now(timezone.utc).isoformat(timespec="seconds")

    files, provenance_sources, manifest_sha, manifest = load_and_verify_pins(
        Path(args.manifest), data_dir, blgf_dir)

    flags = []          # fail-closed flags (row ambiguity, fallbacks, etc.)
    error_cells = []    # Excel error tokens with context

    # ---------------- Batac SRE Q1 2026 (BLGF format) ----------------
    sre = pd.read_excel(files["sre_q1_2026"], engine="xlrd", header=None)
    error_cells += scan_error_cells(files["sre_q1_2026"], "sre_q1_2026")
    log(f"[sre] shape={sre.shape}")
    # columns: 1=particulars, 3=Income Target/Budget Appropriation, 4=General Fund,
    #          5=SEF, 6=Total, 7=% of GF+SEF
    def sre_row(needle):
        i = find_row_unique(sre, needle, 1, flags, f"sre_q1_2026:{needle}")
        if i is None:
            return None
        return {
            "row": int(i),
            "label": str(sre.iloc[i, 1]).strip(),
            "income_target": num(sre.iloc[i, 3]),
            "general_fund_actual": num(sre.iloc[i, 4]),
            "sef_actual": num(sre.iloc[i, 5]),
            "total_actual": num(sre.iloc[i, 6]),
        }

    fy2026_income = {
        "local_sources": sre_row("LOCAL SOURCES"),
        "nta": sre_row("National Tax Allotment"),
        "other_shares_national_tax": sre_row("Other Shares from National Tax"),
        "external_sources_total": sre_row("EXTERNAL SOURCES"),
        "total_current_operating_income": sre_row("TOTAL CURRENT OPERATING INCOME"),
    }
    q1_actuals = {
        "total_income_gf_plus_sef": (fy2026_income["total_current_operating_income"] or {}).get("total_actual"),
        "nta_received_q1": (fy2026_income["nta"] or {}).get("general_fund_actual"),
        "other_shares_received_q1": (fy2026_income["other_shares_national_tax"] or {}).get("general_fund_actual"),
        "local_sources_q1": (fy2026_income["local_sources"] or {}).get("total_actual"),
        "current_operating_expenditures_q1": sre_row("TOTAL CURRENT OPERATING EXPENDITURES"),
    }
    log(f"[sre] FY2026 NTA target: {(fy2026_income['nta'] or {}).get('income_target'):,.2f}")
    log(f"[sre] Q1 NTA received: {q1_actuals['nta_received_q1']:,.2f}")

    # ---------------- LBP budget files: appropriation grand totals ----------------
    def budget_grand_total(key, needle="GRAND TOTAL"):
        df = pd.read_excel(files[key], engine="calamine", header=None)
        error_cells.extend(scan_error_cells(files[key], key))
        i = find_row_unique(df, needle, 1, flags, f"{key}:{needle}")
        if i is None:
            return None, df
        row = df.iloc[i]
        vals = {str(j): num(v) for j, v in row.items() if num(v) is not None}
        return {"row": int(i), "label": str(row.iloc[1]).strip(), "values_by_column": vals}, df

    b2026, df2026 = budget_grand_total("budget_2026")
    b2024, df2024 = budget_grand_total("budget_2024")
    # FY2026 file: GRAND TOTAL at row 4110, columns 13 and 15 (budget-year funds)
    approp_2026, approp_2026_col, approp_2026_basis = (None, None, "withheld")
    if b2026:
        approp_2026, approp_2026_col, approp_2026_basis = pick_column(
            b2026["values_by_column"], ["13", "15"], "budget_2026", flags)
    # FY2024 file: GRAND TOTAL row 3970; column 8 is the budget-year column
    # (cross-checked: equals the 'past year actual' carried into the FY2025/FY2026 files)
    approp_2024, approp_2024_col, approp_2024_basis = (None, None, "withheld")
    if b2024:
        approp_2024, approp_2024_col, approp_2024_basis = pick_column(
            b2024["values_by_column"], ["8"], "budget_2024", flags)
    # FY2025 file: no clean GRAND TOTAL label; keep the verbatim totals row
    df2025 = pd.read_excel(files["budget_2025"], engine="calamine", header=None)
    error_cells.extend(scan_error_cells(files["budget_2025"], "budget_2025"))
    i2025 = find_row_unique(df2025, "TOTAL GENERAL & ECONOMIC", 1, flags, "budget_2025:totals_row")
    approp_2025 = None
    if i2025 is not None:
        row = df2025.iloc[i2025]
        approp_2025 = {
            "row": int(i2025),
            "label_verbatim": str(row.iloc[1]).strip(),
            "values_by_column": {str(j): num(v) for j, v in row.items() if num(v) is not None},
            "note": "no clean GRAND TOTAL label in this file; values kept verbatim with row label — interpret with care (stale multi-fund column headers)",
        }
    log(f"[budget] FY2026 grand total: {approp_2026:,.2f} (col {approp_2026_col}, {approp_2026_basis})" if approp_2026 is not None else "[budget] FY2026 grand total: withheld")
    log(f"[budget] FY2024 grand total: {approp_2024:,.2f} (col {approp_2024_col}, {approp_2024_basis})" if approp_2024 is not None else "[budget] FY2024 grand total: withheld")

    # ---------------- 20% Development Fund program (FDP Form 7) ----------------
    fdp = pd.read_excel(files["nta20_q1_2026"], engine="calamine", header=None)
    error_cells.extend(scan_error_cells(files["nta20_q1_2026"], "nta20_q1_2026"))
    i_gt = find_row_unique(fdp, "GRAND TOTAL", 0, flags, "nta20_q1_2026:grand_total")
    df_total = num(fdp.iloc[i_gt, 2]) if i_gt is not None else None
    projects = []
    subtotals = {}
    current_section = None
    for i in range(len(fdp)):
        label = fdp.iloc[i, 0]
        if pd.isna(label):
            continue
        ls = " ".join(str(label).split())  # collapse embedded newlines/whitespace
        low = ls.lower()
        cost = num(fdp.iloc[i, 2]) if fdp.shape[1] > 2 else None
        if low in ("social development", "economic development", "environmental management"):
            current_section = low.replace(" ", "_")
            continue
        if low in ("sub total", "grand total"):
            if low == "sub total" and current_section:
                subtotals[current_section] = cost
            continue
        if cost is not None and ls and not low.startswith(("program or", "% of")):
            projects.append({
                "name": ls,
                "location": str(fdp.iloc[i, 1]).strip() if pd.notna(fdp.iloc[i, 1]) else None,
                "total_cost": cost,
                "status_pct": num(fdp.iloc[i, 5]) if fdp.shape[1] > 5 else None,
                "remarks": str(fdp.iloc[i, 8]).strip() if fdp.shape[1] > 8 and pd.notna(fdp.iloc[i, 8]) else None,
            })
    projects.sort(key=lambda p: -(p["total_cost"] or 0))
    log(f"[fdp] 20% DF program total: {df_total:,.2f} | projects: {len(projects)} | subtotals: {subtotals}")

    # ---------------- BLGF By-LGU SRE (FY2025 preliminary, FY2024) ----------------
    # Column map verified from header rows 6-10 of By-LGU-SRE-2025.xlsx
    BLGF_COLS = {
        "region": 1, "province": 2, "lgu_name": 3, "lgu_type": 4,
        "total_local_sources": 16, "nta": 17, "other_shares_national_tax": 18,
        "total_external_sources": 21, "total_current_operating_income": 22,
        "general_public_services": 23, "total_social_services": 29,
        "economic_services": 30, "total_current_operating_expenditures": 32,
        "net_operating_income": 33, "total_capital_expenditures": 46,
        "total_non_operating_expenditures": 51, "net_increase_in_funds": 52,
        "cash_balance_beginning": 53, "fund_cash_available": 54,
        "prior_year_accounts_payable": 55, "continuing_appropriation": 56,
        "fund_balance_end": 57,
    }

    def blgf_batac(key):
        xl = pd.ExcelFile(files[key], engine="calamine")
        sheet = [s for s in xl.sheet_names if s.lower() != "metadata"][0]
        df = pd.read_excel(files[key], sheet_name=sheet, engine="calamine", header=None)
        error_cells.extend(scan_error_cells(files[key], key))
        mask = df.apply(lambda r: r.astype(str).str.contains("batac", case=False, na=False).any(), axis=1)
        hits = df[mask]
        if len(hits) != 1:
            # fail closed: no artifact is written (emit happens after all parsing)
            sys.exit(f"FAIL-CLOSED: [blgf] {key}: expected exactly 1 Batac row, found {len(hits)} — "
                     f"refusing to guess; human review required")
        row = hits.iloc[0]
        out = {k: (str(row.iloc[c]).strip() if k in ("region", "province", "lgu_name", "lgu_type") else num(row.iloc[c]))
               for k, c in BLGF_COLS.items()}
        out["_sheet"] = sheet
        out["_row"] = int(hits.index[0])
        return out

    blgf2025 = blgf_batac("blgf_sre_2025")
    blgf2024 = blgf_batac("blgf_sre_2024")
    log(f"[blgf] FY2025 NTA: {blgf2025['nta']:,.2f} | FY2024 NTA: {blgf2024['nta']:,.2f}")
    log(f"[blgf] FY2025 fund balance end: {blgf2025['fund_balance_end']:,.2f}")

    # ---------------- reconciliation checks (null is never zero) ----------------
    checks = []

    def check(name, passed, detail, gated=True, inputs_present=True):
        """D39 rule 2: a check whose inputs are null is NOT_VERIFIABLE — never
        PASS, never computed with zeros substituted."""
        if not inputs_present:
            status = "NOT_VERIFIABLE"
            detail = detail + " — input withheld (null); check not evaluated; fail closed"
        else:
            status = "PASS" if passed else "FAIL"
        checks.append({"name": name, "status": status, "detail": detail, "gated": gated})
        log(f"[check] {status} — {name}: {detail}")

    nta_target = (fy2026_income["nta"] or {}).get("income_target")
    nta_q1 = q1_actuals["nta_received_q1"]

    # 1. BLGF continuity — explicit None checks (v0.1.0 used `or 0`: null-as-zero)
    be24, cb25 = blgf2024["fund_balance_end"], blgf2025["cash_balance_beginning"]
    passed, detail, present = check_blgf_continuity(be24, cb25)
    check("blgf_balance_continuity", passed, detail, inputs_present=present)
    # 2. Quarterly NTA release
    passed, detail, present = check_nta_quarterly(nta_target, nta_q1)
    check("nta_quarterly_release", passed, detail, inputs_present=present)
    # 3. 20% DF ratio
    passed, detail, present = check_df_ratio(df_total, nta_target)
    check("twenty_percent_df_ratio", passed, detail, inputs_present=present)
    # 4. Budget vs SRE income target (informational, not gated)
    total_income_target = (fy2026_income["total_current_operating_income"] or {}).get("income_target")
    passed, detail, present = check_budget_vs_sre(approp_2026, total_income_target)
    check("budget_vs_sre_income_target", passed, detail, gated=False, inputs_present=present)

    status = overall_status(checks)

    # ---------------- emit (additive-only vs v0.1.0 artifact) ----------------
    error_cell_summary = {}
    for e in error_cells:
        error_cell_summary.setdefault(e["source"], {}).setdefault(e["sheet"], 0)
        error_cell_summary[e["source"]][e["sheet"]] += 1
    if error_cells:
        log(f"[errors] {len(error_cells)} spreadsheet error cells recorded (raw scan): "
            f"{ {k: sum(v.values()) for k, v in error_cell_summary.items()} } — values stay null, never propagated")

    out = {
        "status": status,  # top-level mirror (additive; provenance.status kept for compat)
        "provenance": {
            "generator": f"scripts/import_lgu_batac.py v{SCRIPT_VERSION}",
            "accessed_at_utc": accessed,
            "lgu": "City of Batac, Ilocos Norte, Region I",
            "manifest": Path(args.manifest).name,
            "manifest_sha256": manifest_sha,
            "pin_verification": "passed — every input matched the committed manifest SHA-256 + bytes before parsing",
            "sources": provenance_sources,
            "download_note": ("Raw files are re-provisioned on demand via scripts/reprovision_sources.py "
                              "(allowlist-only, pin-verified; see docs/adr/0002 L1). BLGF WAF returns empty "
                              "bodies to plain HTTP/2 curl; HTTP/1.1 GET + browser UA works."),
            "checks": checks,
            "status": status,
            "error_cells": error_cells,
            "error_cell_summary": error_cell_summary,
            "flags": flags,
            "appropriations_column_basis": {
                "fy2026": {"column": approp_2026_col, "basis": approp_2026_basis},
                "fy2024": {"column": approp_2024_col, "basis": approp_2024_basis},
            },
            "hardening_notes": [
                "v0.2.0 (D39): inputs are manifest-pinned and verified (SHA-256 + bytes) before parsing; v0.1.0 computed hashes but never checked them.",
                "v0.2.0: null is never treated as zero in gated checks (v0.1.0 used `or 0`); null inputs make a check NOT_VERIFIABLE and block PASS.",
                "v0.2.0: row lookups require exactly one match (v0.1.0 took the first match silently).",
                "v0.2.0: Excel error cells are recorded in provenance.error_cells with context (v0.1.0 dropped them silently); values stay null and are never propagated. The scan reads the RAW workbook XML (t=\"e\" cells) because parsing engines hide errors — calamine converts them to NaN; the FY2026 budget workbook carries 197 #REF! cells invisible to a DataFrame-level scan.",
                "v0.2.0: output is hygiene-scanned (signatory names / emails / phones) before write; a hit refuses the write.",
                "v0.2.0: the parsing engine (pandas/xlrd/calamine) is unchanged and deliberately differs from the D32 independent verifier's stdlib path.",
            ],
            "caveats": [
                "Batac LBP budget files carry stale template labels (e.g. 'PAST YEAR ACTUAL 2019', 'BUDGET YEAR 2021', 'Internal Revenue Allotment'); figures were cross-checked across files before use.",
                "The FY2026 LBP file's receipts side is an unfilled template (zeros); its expenditures side carries the appropriations. Use the BLGF-format SRE for income targets.",
                "BLGF By-LGU SRE files are labeled 'In Php Million' but values are in PESOS (verified by cross-check with Batac's own peso-denominated SRE).",
                "BLGF SRE FY2025 is marked Preliminary by BLGF.",
                "FY2025 LBP file has no clean GRAND TOTAL label; its totals row is kept verbatim with the row label.",
                "20% DF utilization file is the Q1 2026 report of the full-year program (all projects show 0% completion at Q1).",
            ],
        },
        "fy2026": {
            "income_target": fy2026_income,
            "q1_actuals": q1_actuals,
            "appropriations_grand_total": approp_2026,
            "twenty_percent_development_fund": {
                "program_total": df_total,
                "subtotals": subtotals,
                "project_count": len(projects),
                "top_projects": projects[:12],
                "report": "FDP Form 7, CY2026 Q1, City of Batac, Ilocos Norte, Region I",
            },
        },
        "appropriations_by_year": {
            "fy2024": approp_2024,
            "fy2025": approp_2025,
            "fy2026": approp_2026,
        },
        "blgf_sre": {
            "fy2025_preliminary": blgf2025,
            "fy2024": blgf2024,
        },
        "nta_series": [
            {"fy": 2024, "nta": blgf2024["nta"], "basis": "BLGF SRE actual"},
            {"fy": 2025, "nta": blgf2025["nta"], "basis": "BLGF SRE actual (preliminary)"},
            {"fy": 2026, "nta": nta_target, "basis": "Batac SRE income target (budget)"},
        ],
    }

    # D39 rule 5: hygiene scan BEFORE write — a hit refuses the write entirely.
    serialized = json.dumps(out, separators=(",", ":"), default=str)
    hits = hygiene_scan(serialized)
    if hits:
        for h in hits:
            log(f"[hygiene] REFUSED: {h}")
        log("[hygiene] artifact NOT written — human review required")
        sys.exit(2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(serialized)
    log(f"[out] {out_path} ({out_path.stat().st_size:,} bytes)")
    log(f"[done] checks status: {status}")
    sys.exit(0 if status == "PASS" else 2)


if __name__ == "__main__":
    main()
