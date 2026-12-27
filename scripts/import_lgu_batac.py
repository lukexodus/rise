#!/usr/bin/env python3
"""
RISE — Batac City LGU own-funds import (pilot data).

Reads the City of Batac's own published financial documents plus BLGF's
By-LGU Statement of Receipts and Expenditures (SRE) files, and emits ONE JSON
(`lgu-batac.json`) with provenance and reconciliation checks.

Sources (all public; URLs recorded in output provenance):
  - Batac City transparency portal (batac.gov.ph/transparency):
      * BATAC-ANNUAL-BUDGET-2026.xlsx     (LBP Form 2; expenditures filled,
        receipts side is an unfilled template with stale 2019/2021 labels)
      * ANNUAL-BUDGET-REPORT-ANNUAL-2025.xlsx / ...-CY-2024.xlsx (prior years)
      * STATEMENT-OF-RECEIPTS-AND-EXPENDITURES-Q1-2026.xls (BLGF SRE format:
        FY2026 income targets + Q1 2026 actuals)
      * 20-OF-THE-NATIONAL-TAX-ALLOTMENT-UTILIZATION-Q1-2026.xlsx (FDP Form 7:
        20% Development Fund program, project level)
  - BLGF By-LGU SRE files (blgf.gov.ph/lgu-fiscal-data):
      * By-LGU-SRE-2025.xlsx (FY2025 Preliminary), By-LGU-SRE-2024.xlsx
        (downloaded via browser context — BLGF's WAF returns empty bodies to
        plain curl; label says "In Php Million" but values are PESOS,
        cross-checked against Batac's own SRE)

Reconciliation checks (each recorded in output; overall status PASS only if
all pass):
  1. BLGF continuity: SRE-2024 fund balance END == SRE-2025 cash balance BEGINNING.
  2. Quarterly NTA release: Batac SRE Q1-2026 NTA received x 4 == FY2026 NTA target
     (tolerance PHP 100 — rounding).
  3. 20% Development Fund ratio: FDP Form 7 program total / FY2026 NTA target
     within [19%, 21%].
  4. Budget vs SRE: LBP grand total appropriations vs SRE total income target
     (informational — different concepts; recorded with diff, not gated).

Exit codes: 0 = all gated checks PASS, 2 = any gated check FAIL.
"""
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

SCRIPT_VERSION = "0.1.0"
DATA_DIR = Path("/tmp/lgu")
OUT_DEFAULT = "rise-frontend/public/data/lgu-batac.json"

SOURCES = [
    ("sre_q1_2026", "batac-sre-q1-2026.xls",
     "https://batac.gov.ph/wp-content/uploads/2026/06/STATEMENT-OF-RECEIPTS-AND-EXPENDITURES-Q1-2026.xls",
     "BLGF SRE format; FY2026 income targets + Q1 2026 actuals; LGU: Batac City, Ilocos Norte"),
    ("budget_2026", "batac-budget-2026.xlsx",
     "https://batac.gov.ph/wp-content/uploads/2026/03/BATAC-ANNUAL-BUDGET-2026.xlsx",
     "LBP Form 2; expenditures side filled (GRAND TOTAL row 4110); receipts side unfilled template with stale 2019/2021 labels; prepared 2025-10-14"),
    ("budget_2025", "batac-budget-2025.xlsx",
     "https://batac.gov.ph/wp-content/uploads/2025/04/ANNUAL-BUDGET-REPORT-ANNUAL-2025.xlsx",
     "LBP Form 2 consolidation; stale header labels; totals row labels kept verbatim"),
    ("budget_2024", "batac-budget-2024.xlsx",
     "https://batac.gov.ph/wp-content/uploads/2024/07/ANNUAL-BUDGET-REPORT-ANNUAL-CY-2024.xlsx",
     "Consolidated office budget; GRAND TOTAL row 3970 with built-in zero-difference check cell"),
    ("nta20_q1_2026", "batac-nta20-q1-2026.xlsx",
     "https://batac.gov.ph/wp-content/uploads/2026/06/20-OF-THE-NATIONAL-TAX-ALLOTMENT-UTILIZATION-Q1-2026.xlsx",
     "FDP Form 7 — Utilization of the 20% of the NTA, CY2026 Q1; City of Batac, Ilocos Norte, Region I"),
    ("blgf_sre_2025", "blgf-sre-2025.xlsx",
     "https://blgf.gov.ph/wp-content/uploads/2026/05/By-LGU-SRE-2025.xlsx",
     "BLGF By-LGU SRE FY2025 (Preliminary); downloaded via browser context (WAF blocks plain curl); 'In Php Million' label is stale — values are pesos"),
    ("blgf_sre_2024", "blgf-sre-2024.xlsx",
     "https://blgf.gov.ph/wp-content/uploads/2026/01/By-LGU-SRE-2024.xlsx",
     "BLGF By-LGU SRE FY2024; downloaded via browser context (WAF blocks plain curl)"),
]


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
    """Parse numbers that may be strings with commas (SRE .xls stores them as text)."""
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return None


def cell(df, row, col):
    try:
        return df.iloc[row, col]
    except Exception:
        return None


def find_row(df, needle, col=1, exact_contains=True):
    for i in range(len(df)):
        v = df.iloc[i, col] if col < df.shape[1] else None
        if pd.notna(v) and needle.lower() in str(v).lower():
            return i
    return None


def main():
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(OUT_DEFAULT)
    accessed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    files = {}
    provenance_sources = []
    for key, fname, url, note in SOURCES:
        p = DATA_DIR / fname
        if not p.exists():
            sys.exit(f"missing source file: {p} (download from {url})")
        files[key] = p
        provenance_sources.append({
            "key": key, "file": fname, "url": url, "sha256": sha256_file(p),
            "bytes": p.stat().st_size, "note": note,
        })
        log(f"[src] {key}: {fname} ({p.stat().st_size:,} B) sha256={provenance_sources[-1]['sha256'][:16]}…")

    # ---------------- Batac SRE Q1 2026 (BLGF format) ----------------
    sre = pd.read_excel(files["sre_q1_2026"], engine="xlrd", header=None)
    log(f"[sre] shape={sre.shape}")
    # columns: 1=particulars, 3=Income Target/Budget Appropriation, 4=General Fund,
    #          5=SEF, 6=Total, 7=% of GF+SEF
    def sre_row(needle):
        i = find_row(sre, needle, col=1)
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
    def budget_grand_total(key, row_hint=None):
        df = pd.read_excel(files[key], engine="calamine", header=None)
        i = find_row(df, "GRAND TOTAL", col=1)
        if i is None:
            return None, df
        row = df.iloc[i]
        vals = {str(j): num(v) for j, v in row.items() if num(v) is not None}
        return {"row": int(i), "label": str(row.iloc[1]).strip(), "values_by_column": vals}, df

    b2026, df2026 = budget_grand_total("budget_2026")
    b2024, df2024 = budget_grand_total("budget_2024")
    # FY2026 file: GRAND TOTAL at row 4110, columns 13 and 15 (budget-year funds)
    approp_2026 = None
    if b2026:
        vals = b2026["values_by_column"]
        approp_2026 = vals.get("13") or vals.get("15") or max(vals.values())
    # FY2024 file: GRAND TOTAL row 3970; column 8 is the budget-year column
    # (cross-checked: equals the 'past year actual' carried into the FY2025/FY2026 files)
    approp_2024 = None
    if b2024:
        vals = b2024["values_by_column"]
        approp_2024 = vals.get("8") or max(vals.values())
    # FY2025 file: no clean GRAND TOTAL label; keep the verbatim totals row
    df2025 = pd.read_excel(files["budget_2025"], engine="calamine", header=None)
    i2025 = find_row(df2025, "TOTAL GENERAL & ECONOMIC", col=1)
    approp_2025 = None
    if i2025 is not None:
        row = df2025.iloc[i2025]
        approp_2025 = {
            "row": int(i2025),
            "label_verbatim": str(row.iloc[1]).strip(),
            "values_by_column": {str(j): num(v) for j, v in row.items() if num(v) is not None},
            "note": "no clean GRAND TOTAL label in this file; values kept verbatim with row label — interpret with care (stale multi-fund column headers)",
        }
    log(f"[budget] FY2026 grand total: {approp_2026:,.2f}" if approp_2026 else "[budget] FY2026 grand total: n/a")
    log(f"[budget] FY2024 grand total: {approp_2024:,.2f}" if approp_2024 else "[budget] FY2024 grand total: n/a")

    # ---------------- 20% Development Fund program (FDP Form 7) ----------------
    fdp = pd.read_excel(files["nta20_q1_2026"], engine="calamine", header=None)
    i_gt = find_row(fdp, "GRAND TOTAL", col=0)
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
        df = xl.parse(sheet, header=None)
        mask = df.apply(lambda r: r.astype(str).str.contains("batac", case=False, na=False).any(), axis=1)
        hits = df[mask]
        if len(hits) != 1:
            sys.exit(f"[blgf] {key}: expected exactly 1 Batac row, found {len(hits)}")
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

    # ---------------- reconciliation checks ----------------
    checks = []

    def check(name, passed, detail, gated=True):
        checks.append({"name": name, "status": "PASS" if passed else "FAIL", "detail": detail, "gated": gated})
        log(f"[check] {'PASS' if passed else 'FAIL'} — {name}: {detail}")

    nta_target = (fy2026_income["nta"] or {}).get("income_target")
    nta_q1 = q1_actuals["nta_received_q1"]
    check(
        "blgf_balance_continuity",
        abs((blgf2024["fund_balance_end"] or 0) - (blgf2025["cash_balance_beginning"] or 0)) <= 1,
        f"SRE-2024 fund balance END {blgf2024['fund_balance_end']:,.2f} == SRE-2025 cash balance BEGINNING {blgf2025['cash_balance_beginning']:,.2f}",
    )
    if nta_target and nta_q1:
        check(
            "nta_quarterly_release",
            abs(nta_q1 * 4 - nta_target) <= 100,
            f"Q1-2026 NTA received {nta_q1:,.2f} x 4 = {nta_q1*4:,.2f} vs FY2026 NTA target {nta_target:,.2f} (diff {nta_q1*4 - nta_target:,.2f})",
        )
    if df_total and nta_target:
        ratio = df_total / nta_target
        check(
            "twenty_percent_df_ratio",
            0.19 <= ratio <= 0.21,
            f"20% DF program {df_total:,.2f} / NTA target {nta_target:,.2f} = {ratio:.4%} (expected ~20%)",
        )
    if approp_2026 and (fy2026_income["total_current_operating_income"] or {}).get("income_target"):
        target = fy2026_income["total_current_operating_income"]["income_target"]
        check(
            "budget_vs_sre_income_target",
            True,  # informational: appropriations vs income target are different concepts
            f"LBP grand total appropriations {approp_2026:,.2f} vs SRE total income target {target:,.2f} (diff {approp_2026 - target:,.2f}; informational, not gated)",
            gated=False,
        )

    gated = [c for c in checks if c["gated"]]
    status = "PASS" if all(c["status"] == "PASS" for c in gated) else "FAIL"

    # ---------------- emit ----------------
    out = {
        "provenance": {
            "generator": f"scripts/import_lgu_batac.py v{SCRIPT_VERSION}",
            "accessed_at_utc": accessed,
            "lgu": "City of Batac, Ilocos Norte, Region I",
            "sources": provenance_sources,
            "download_note": "BLGF files retrieved via browser request context (BLGF WAF returns empty bodies to plain curl); Batac City files via direct HTTPS",
            "checks": checks,
            "status": status,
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

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(out, f, separators=(",", ":"), default=str)
    log(f"[out] {out_path} ({out_path.stat().st_size:,} bytes)")
    log(f"[done] checks status: {status}")
    sys.exit(0 if status == "PASS" else 2)


if __name__ == "__main__":
    main()
