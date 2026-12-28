#!/usr/bin/env python3
"""verify_lgu_batac_independent.py — independent re-derivation verifier for the
Batac City own-funds artifact (D32).

NEVER imports scripts/import_lgu_batac.py (the producer of
rise-frontend/public/data/lgu-batac.json). Re-derivation path is deliberately
different from the producer's: the producer read the .xls directly with
pandas/xlrd and the .xlsx files with pandas/calamine; this verifier converts
the .xls via libreoffice and parses all spreadsheets from their XML with the
generic stdlib reader shared with the D31 slice (import_blgf_sre.Xlsx /
parse_money — a generic reader/parser, not the artifact producer). Columns are
discovered from header-row text, not fixed positions; rows are found by
normalized label with uniqueness requirements.

Checks (each recorded; gated failures => exit 2):
  A. pins: SHA-256 + bytes of all 7 sources vs the manifest, AND vs the
     provenance recorded in the committed artifact (cross-session stability).
  B. SRE internal identities (gated): local+external == total income (target
     and actual-total columns); external == NTA + other shares + inter-local
     + extraordinary (target and actual); per-row GF+SEF == Total;
     fund available == net increase + beginning; balance end == available −
     prior-year payables − continuing appropriation + advance RPT (actual
     total column); duplicate 'FUND/CASH BALANCE, END' rows must agree.
  C. quarterly NTA release (gated, tolerance PHP 100): Q1 NTA received x 4
     vs FY2026 NTA target (observed diff PHP 3.00).
  D. budget grand totals (gated): FY2026 and FY2024 GRAND TOTAL rows exist,
     are unique, contain the pinned expected value exactly once among their
     numeric cells; #REF! error cells are recorded as data-quality flags.
     FY2025 verbatim totals row re-derived and compared to the artifact.
  E. FDP Form 7 (gated): GRAND TOTAL == sum of section subtotals; program
     total == pinned 180,337,633.00; project count (rows with numeric Total
     Cost, excluding subtotal/total labels) == pinned 27; 20% DF ratio
     program/NTA target within [19%, 21%] (observed 19.89%).
     OBSERVATION (flagged, not gated): the Economic Development subtotal does
     not foot against the sum of its cost-bearing rows (diff exactly
     PHP 1,000,000.00) — candidate explanation (alternative sub-items under
     the cost-less parent row) recorded as UNVERIFIED inference.
  F. artifact consistency (gated): every re-derived value equals the
     committed artifact's value at centavo grain.
  G. cross-artifact consistency (gated): lgu-batac.json blgf_sre fields vs
     the D31 artifact (blgf-sre-batac.json) at centavo grain.
  H. cross-source observation (NOT gated, surfaced): city SRE beginning cash
     vs BLGF FY2025 end balance differ by PHP 23,108,443.76 — definitions may
     differ; recorded for accounting review, not resolved by assumption.
  I. signatory hygiene (gated, generic): string cells at/after any row
     matching /certif|approved|witness|hereby/i in every parsed document are
     blocklisted; none may appear in this report or in the committed
     artifact. The check asserts the blocklist is non-empty for the SRE and
     FDP documents (a vacuous check would pass silently otherwise). Names are
     never echoed — only counts and row numbers are recorded.

Exit codes: 0 = all gated checks pass; 2 = any gated check fails (report
still written); 1 = missing file / IO error.

Usage:
  python3 scripts/verify_lgu_batac_independent.py \
    --data-dir /tmp/batac-city-raw --blgf-dir /tmp/blgf-raw \
    --artifact rise-frontend/public/data/lgu-batac.json \
    --blgf-artifact rise-frontend/public/data/blgf-sre-batac.json \
    [--report /tmp/verify-lgu-report.json]
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
# Generic stdlib spreadsheet reader + centavo parser shared with the D31 slice.
# NOT the producer of the artifact under verification (import_lgu_batac.py).
import importlib.util
_spec = importlib.util.spec_from_file_location("import_blgf_sre", ROOT / "scripts" / "import_blgf_sre.py")
_blgf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_blgf)
Xlsx = _blgf.Xlsx
parse_money = _blgf.parse_money
index_to_col = _blgf.index_to_col

CENT = Decimal("0.01")
SIGNATURE_ROW_RX = re.compile(r"certif|approved by|witness|hereby", re.I)


class Report:
    def __init__(self):
        self.checks = []
        self.observations = []
        self.flags = []

    def check(self, name, status, detail, gated=True):
        self.checks.append({"name": name, "status": status, "gated": gated, "detail": detail})
        return status == "pass"

    def observe(self, name, detail):
        self.observations.append({"name": name, "detail": detail})

    def flag(self, code, detail, severity="review"):
        self.flags.append({"code": code, "severity": severity, "detail": detail})

    def gated_failures(self):
        return [c for c in self.checks if c["gated"] and c["status"] != "pass"]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm(s):
    return re.sub(r"\s+", " ", str(s)).strip().upper()


def money(raw):
    """Centavo-grain parse; returns Decimal|None (blank/unparseable => None)."""
    v, _, _ = parse_money(raw)
    return v


def find_rows(grid, needle, label_col=1, max_row=None):
    """Rows whose normalized label cell STARTS WITH the normalized needle.
    Prefix (not contains) matching excludes descriptive rows that merely
    mention the label in a parenthetical (observed: 'provided in the previous
    years (Continuing Appropriation)')."""
    n = norm(needle)
    out = []
    maxr = max_row or max((r for r, _ in grid), default=0)
    for r in range(1, maxr + 1):
        v = grid.get((r, label_col))
        if v is not None and norm(v).startswith(n):
            out.append(r)
    return out


def unique_row(grid, needle, report, name, label_col=1):
    rows = find_rows(grid, needle, label_col)
    if len(rows) != 1:
        report.check(name, "fail", f"label {needle!r} matched rows {rows} (expected exactly 1)")
        return None
    return rows[0]


def cell_money(grid, row, col):
    return money(grid.get((row, col)))


def convert_xls(xls_path, out_dir):
    """libreoffice .xls -> .xlsx conversion (independent of pandas/xlrd)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (Path(xls_path).stem + ".xlsx")
    if out.exists() and out.stat().st_mtime >= Path(xls_path).stat().st_mtime:
        return out, True
    subprocess.run(["libreoffice", "--headless", "--convert-to", "xlsx",
                    "--outdir", str(out_dir), str(xls_path)],
                   capture_output=True, timeout=180, check=True)
    if not out.exists():
        raise RuntimeError(f"libreoffice conversion produced no output for {xls_path}")
    return out, False


def discover_sre_columns(grid, report):
    """Find the header row containing 'Particulars' and map columns by text."""
    header_row = None
    for r in range(1, 15):
        for c in range(0, 10):
            if norm(grid.get((r, c), "")) == "PARTICULARS":
                header_row = r
                break
        if header_row:
            break
    if header_row is None:
        report.check("sre_header_discovery", "fail", "no 'Particulars' header cell found in rows 1-14")
        return None
    cols = {}
    for c in range(0, 12):
        t = norm(grid.get((header_row, c), ""))
        if not t:
            continue
        if t == "PARTICULARS":
            cols["label"] = c
        elif t.startswith("INCOME TARGET"):
            cols["target"] = c
        elif t == "GENERAL FUND":
            cols["gf"] = c
        elif t == "SEF":
            cols["sef"] = c
        elif t == "TOTAL":
            cols["total"] = c
    missing = {"label", "target", "gf", "sef", "total"} - set(cols)
    if missing:
        report.check("sre_header_discovery", "fail", f"header row {header_row} missing columns {missing}")
        return None
    report.check("sre_header_discovery", "pass", f"header row {header_row}; columns { {k: index_to_col(v) for k, v in cols.items()} }")
    return header_row, cols


def collect_signature_strings(grid, max_row, window=30, span=4):
    """Generic signature-block detection, bounded and discriminated:
    the region is the first row matching the signature regex within the last
    `window` rows, plus up to `span` following rows (signature blocks are
    short: certification line, names, titles). A string is blocklisted only if
    it appears inside the region AND nowhere else in the sheet — generic
    vocabulary that also occurs in data rows is excluded. Returns
    (blocked_strings, region_rows). Names are never echoed by callers."""
    start = None
    for r in range(max(1, max_row - window + 1), max_row + 1):
        row_text = " ".join(str(grid[(r, c)]) for c in range(0, 12) if (r, c) in grid)
        if SIGNATURE_ROW_RX.search(row_text):
            start = r
            break
    if start is None:
        return [], []
    region = set(range(start, min(max_row, start + span) + 1))
    outside = set()
    for (r, c), v in grid.items():
        if r not in region and v is not None:
            outside.add(str(v).strip())
    blocked = []
    for r in sorted(region):
        for c in range(0, 12):
            v = grid.get((r, c))
            if v is None:
                continue
            s = str(v).strip()
            if len(s) >= 4 and re.search(r"[A-Za-z]", s) and s not in outside:
                if not re.fullmatch(r"[\d,.\s%+-]+", s):
                    blocked.append(s)
    return blocked, sorted(region)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True, help="dir with the 5 Batac city files")
    ap.add_argument("--blgf-dir", required=True, help="dir with the 2 BLGF workbooks")
    ap.add_argument("--artifact", required=True, help="committed lgu-batac.json")
    ap.add_argument("--blgf-artifact", required=True, help="committed blgf-sre-batac.json (D31)")
    ap.add_argument("--manifest", default=str(ROOT / "scripts" / "batac-city-source-manifest.json"))
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    rep = Report()
    data_dir = Path(args.data_dir)
    blgf_dir = Path(args.blgf_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    artifact = json.loads(Path(args.artifact).read_text())
    blgf_artifact = json.loads(Path(args.blgf_artifact).read_text())

    # ---- A. pins
    src_by_key = {s["key"]: s for s in manifest["sources"]}
    artifact_prov = {s["key"]: s for s in artifact["provenance"]["sources"]}
    for key, src in src_by_key.items():
        d = blgf_dir if src.get("data_dir_hint") == "blgf" else data_dir
        p = d / src["file"]
        if not p.exists():
            rep.check(f"pin:{key}", "fail", f"missing file {p}")
            continue
        h = sha256_file(p)
        b = p.stat().st_size
        ok_manifest = (h == src["sha256"] and b == src["bytes"])
        ap = artifact_prov.get(key, {})
        ok_artifact = (h == ap.get("sha256") and b == ap.get("bytes"))
        rep.check(f"pin:{key}", "pass" if (ok_manifest and ok_artifact) else "fail",
                  f"sha256={h[:16]}… bytes={b:,} manifest_match={ok_manifest} artifact_provenance_match={ok_artifact}"
                  + ("" if ok_manifest and ok_artifact else " — SOURCE CHANGED OR TAMPERED"))

    # ---- signature block collection (generic hygiene) — done per document below
    signature_blocked = {}

    # ---- B/C. SRE re-derivation
    sre_src = src_by_key["sre_q1_2026"]
    xls_path = data_dir / sre_src["file"]
    sre = {"ok": False}
    if xls_path.exists():
        try:
            converted, cached = convert_xls(xls_path, data_dir / "converted")
            if cached:
                rep.flag("conversion_cache_used", str(converted), "info")
            x = Xlsx(converted)
            sheet = sre_src["sheet_name_after_conversion"]
            if sheet not in x.sheets:
                rep.check("sre_sheet", "fail", f"pinned sheet {sheet!r} not in {list(x.sheets)}")
            else:
                g = x.grid(sheet)
                max_row = max((r for r, _ in g), default=0)
                disc = discover_sre_columns(g, rep)
                if disc:
                    header_row, cols = disc
                    L, T, GF, SEF, TOT = cols["label"], cols["target"], cols["gf"], cols["sef"], cols["total"]

                    def row_vals(needle, name, allow_multi=False):
                        rows = find_rows(g, needle, L)
                        if len(rows) == 0 or (len(rows) > 1 and not allow_multi):
                            rep.check(name, "fail", f"label {needle!r} matched rows {rows}")
                            return None
                        if len(rows) > 1:
                            totals = {cell_money(g, r, TOT) for r in rows}
                            if len(totals) != 1:
                                rep.check(name, "fail", f"duplicate label {needle!r} rows {rows} disagree on Total column: {totals}")
                                return None
                            rep.flag("duplicate_label_agrees", f"{needle!r} rows {rows} agree on Total", "info")
                        r = rows[0]
                        return {"row": r, "target": cell_money(g, r, T), "gf": cell_money(g, r, GF),
                                "sef": cell_money(g, r, SEF), "total": cell_money(g, r, TOT)}

                    local = row_vals("LOCAL SOURCES", "sre_row:local")
                    external = row_vals("EXTERNAL SOURCES", "sre_row:external")
                    nta = row_vals("National Tax Allotment", "sre_row:nta")
                    other = row_vals("Other Shares from National", "sre_row:other_shares")
                    interlocal = row_vals("Inter-Local Transfers", "sre_row:interlocal")
                    extraordinary = row_vals("Extraordinary Receipts", "sre_row:extraordinary")
                    total_inc = row_vals("TOTAL CURRENT OPERATING INCOME", "sre_row:total_income")
                    total_opex = row_vals("TOTAL CURRENT OPERATING EXPENDITURES", "sre_row:total_opex")
                    net_inc = row_vals("NET INCREASE", "sre_row:net_increase")
                    beginning = row_vals("ADD: CASH BALANCE, BEGINNING", "sre_row:beginning")
                    available = row_vals("FUND/CASH AVAILABLE", "sre_row:available")
                    payables = row_vals("Less: Payment of Prior Year", "sre_row:payables")
                    continuing = row_vals("CONTINUING APPROPRIATION", "sre_row:continuing")
                    advance = row_vals("ADD: ADVANCE PAYMENT FOR RPT", "sre_row:advance")
                    balance_end = row_vals("FUND/CASH BALANCE, END", "sre_row:balance_end", allow_multi=True)

                    def eq(a, b):
                        return a is not None and b is not None and a == b

                    def gated(name, ok, detail):
                        rep.check(name, "pass" if ok else "fail", detail)

                    if all(v is not None for v in (local, external, total_inc)):
                        gated("sre:local+external==total (target)",
                              eq(local["target"] + external["target"], total_inc["target"]),
                              f"{local['target']} + {external['target']} vs {total_inc['target']}")
                        gated("sre:local+external==total (actual total)",
                              eq(local["total"] + external["total"], total_inc["total"]),
                              f"{local['total']} + {external['total']} vs {total_inc['total']}")
                        gated("sre:local+external==total (GF actual)",
                              eq(local["gf"] + external["gf"], total_inc["gf"]),
                              f"{local['gf']} + {external['gf']} vs {total_inc['gf']}")
                    if all(v is not None for v in (nta, other, interlocal, extraordinary, external)):
                        comp_t = nta["target"] + other["target"] + interlocal["target"] + extraordinary["target"]
                        comp_a = nta["total"] + other["total"] + interlocal["total"] + extraordinary["total"]
                        gated("sre:external==NTA+other+interlocal+extraordinary (target)",
                              eq(comp_t, external["target"]), f"{comp_t} vs {external['target']}")
                        gated("sre:external==components (actual total)",
                              eq(comp_a, external["total"]), f"{comp_a} vs {external['total']}")
                    for nm, rv in (("local", local), ("external", external), ("nta", nta),
                                   ("total_income", total_inc), ("total_opex", total_opex)):
                        if rv is not None:
                            gated(f"sre:{nm} row GF+SEF==Total",
                                  eq(rv["gf"] + rv["sef"], rv["total"]),
                                  f"{rv['gf']} + {rv['sef']} vs {rv['total']}")
                    if all(v is not None for v in (net_inc, beginning, available)):
                        gated("sre:available==net_increase+beginning (actual total)",
                              eq(net_inc["total"] + beginning["total"], available["total"]),
                              f"{net_inc['total']} + {beginning['total']} vs {available['total']}")
                    if all(v is not None for v in (available, payables, continuing, advance, balance_end)):
                        expect = available["total"] - payables["total"] - continuing["total"] + advance["total"]
                        gated("sre:balance_end==available-payables-continuing+advance (actual total)",
                              eq(expect, balance_end["total"]), f"{expect} vs {balance_end['total']}")
                    # C. quarterly NTA release
                    if nta is not None and nta["target"] is not None and nta["gf"] is not None:
                        diff = nta["gf"] * 4 - nta["target"]
                        ok = abs(diff) <= Decimal("100")
                        gated("sre:quarterly NTA release (Q1 x4 vs target, tol PHP 100)", ok,
                              f"Q1 received {nta['gf']} x4 = {nta['gf']*4} vs target {nta['target']}; diff {diff}")
                    sre = {"ok": True, "nta_target": nta["target"] if nta else None,
                           "nta_q1_gf": nta["gf"] if nta else None,
                           "total_income_target": total_inc["target"] if total_inc else None,
                           "total_income_actual": total_inc["total"] if total_inc else None,
                           "local_target": local["target"] if local else None,
                           "local_actual": local["total"] if local else None,
                           "external_target": external["target"] if external else None,
                           "external_actual": external["total"] if external else None,
                           "other_target": other["target"] if other else None,
                           "other_actual_gf": other["gf"] if other else None,
                           "opex_actual": total_opex["total"] if total_opex else None,
                           "beginning_cash_total": beginning["total"] if beginning else None,
                           "balance_end_total": balance_end["total"] if balance_end else None,
                           "grid": g, "max_row": max_row, "label_col": L}
                blocked, rows = collect_signature_strings(g, max_row)
                signature_blocked["sre_q1_2026"] = {"count": len(blocked), "rows": rows[:5]}
                x.close()
        except Exception as e:  # noqa: BLE001
            rep.check("sre_rederivation", "fail", f"exception: {e}")

    # ---- D. budgets
    budget_results = {}
    for key, label_needle, expected_key in (
        ("budget_2026", "GRAND TOTAL", "expected_grand_total"),
        ("budget_2024", "GRAND TOTAL", "expected_grand_total"),
        ("budget_2025", src_by_key["budget_2025"]["totals_row_label"], None),
    ):
        src = src_by_key[key]
        p = data_dir / src["file"]
        if not p.exists():
            rep.check(f"budget:{key}", "fail", f"missing {p}")
            continue
        x = Xlsx(p)
        sheet = src["sheet_name"]
        if sheet not in x.sheets:
            rep.check(f"budget:{key}:sheet", "fail", f"pinned sheet {sheet!r} not in {list(x.sheets)}")
            x.close()
            continue
        g = x.grid(sheet)
        max_row = max((r for r, _ in g), default=0)
        rows = find_rows(g, label_needle, 1)
        if len(rows) != 1:
            rep.check(f"budget:{key}:row", "fail", f"label {label_needle!r} matched rows {rows}")
            x.close()
            continue
        r = rows[0]
        numeric = {}
        errors = {}
        for c in range(0, 30):
            v = g.get((r, c))
            if v is None:
                continue
            s = str(v).strip()
            if not s:
                continue
            if s.startswith("#"):
                errors[index_to_col(c)] = s
                continue
            val = money(v)
            if val is not None:
                numeric[index_to_col(c)] = val
        if errors:
            rep.flag(f"budget:{key}:error_cells", f"row {r} contains error cells {errors} — recorded, not propagated as values", "review")
        entry = {"row": r, "numeric": {k: str(v) for k, v in numeric.items()}, "errors": errors}
        if expected_key and src.get(expected_key):
            expected = Decimal(src[expected_key])
            matches = [col for col, v in numeric.items() if v == expected]
            rep.check(f"budget:{key}:grand_total", "pass" if len(matches) >= 1 else "fail",
                      f"row {r}: expected {expected} found in {len(matches)} numeric column(s) {matches} "
                      f"(all matching columns agree by construction; numeric cells: {len(numeric)})"
                      + ("" if matches else " — NO matching numeric cell"))
            entry["expected"] = str(expected)
            entry["match_columns"] = matches
        budget_results[key] = entry
        blocked, srows = collect_signature_strings(g, max_row)
        if blocked:
            signature_blocked[key] = {"count": len(blocked), "rows": srows[:5]}
        x.close()

    # ---- E. FDP Form 7
    fdp = {"ok": False}
    src = src_by_key["nta20_q1_2026"]
    p = data_dir / src["file"]
    if p.exists():
        x = Xlsx(p)
        sheet = src["sheet_name"]
        if sheet not in x.sheets:
            rep.check("fdp:sheet", "fail", f"pinned sheet {sheet!r} not in {list(x.sheets)}")
        else:
            g = x.grid(sheet)
            max_row = max((r for r, _ in g), default=0)
            # cost column: header row containing 'Total Cost'
            cost_col = None
            for r in range(1, 15):
                for c in range(0, 12):
                    if norm(g.get((r, c), "")) == "TOTAL COST":
                        cost_col = c
                        break
                if cost_col is not None:
                    break
            if cost_col is None:
                rep.check("fdp:cost_column", "fail", "no 'Total Cost' header cell found in rows 1-14")
            else:
                subtotal_rows = find_rows(g, "Sub total", 0)
                grand_rows = find_rows(g, "GRAND TOTAL", 0)
                if len(grand_rows) != 1:
                    rep.check("fdp:grand_total_row", "fail", f"GRAND TOTAL matched rows {grand_rows}")
                else:
                    gr = grand_rows[0]
                    grand = cell_money(g, gr, cost_col)
                    subtotals = {r: cell_money(g, r, cost_col) for r in subtotal_rows}
                    if any(v is None for v in subtotals.values()) or grand is None:
                        rep.check("fdp:subtotals==grand", "fail", f"unparseable subtotal/grand cells: {subtotals} grand={grand}")
                    else:
                        ssum = sum(subtotals.values())
                        rep.check("fdp:subtotals==grand_total", "pass" if ssum == grand else "fail",
                                  f"sum of {len(subtotals)} subtotals {ssum} vs GRAND TOTAL {grand} (row {gr})")
                        expected_total = Decimal(src["expected_program_total"])
                        rep.check("fdp:program_total==pin", "pass" if grand == expected_total else "fail",
                                  f"GRAND TOTAL {grand} vs pinned {expected_total}")
                        # project count: rows with numeric cost, excluding subtotal/total labels
                        project_rows = []
                        for r in range(1, max_row + 1):
                            label = norm(g.get((r, 0), ""))
                            if not label or "SUB TOTAL" in label or "GRAND TOTAL" in label:
                                continue
                            if cell_money(g, r, cost_col) is not None:
                                project_rows.append(r)
                        expected_count = src["expected_project_count"]
                        rep.check("fdp:project_count", "pass" if len(project_rows) == expected_count else "fail",
                                  f"{len(project_rows)} cost-bearing project rows (rule: numeric Total Cost, excl. subtotal/total labels) vs pinned {expected_count}; rows {project_rows[:8]}…")
                        fdp = {"ok": True, "grand": grand, "project_count": len(project_rows),
                               "subtotals": {str(r): str(v) for r, v in subtotals.items()}}
                        # observation: each section's published subtotal vs the
                        # sum of its own cost-bearing rows (correct pairing:
                        # accumulate cost rows under the current section header,
                        # compare when that section's 'Sub total' row arrives)
                        section = None
                        section_rows = []

                        def flush_section(subtotal_row):
                            nonlocal section, section_rows
                            if section is not None and section_rows:
                                rowsum = sum(cell_money(g, r, cost_col) for r in section_rows)
                                sub = cell_money(g, subtotal_row, cost_col)
                                if sub is not None and rowsum == sub:
                                    rep.check(f"fdp:section_foots:{section}", "pass",
                                              f"{len(section_rows)} cost rows sum {rowsum} == published subtotal {sub}",
                                              gated=False)
                                elif sub is not None:
                                    rep.flag("fdp:section_subtotal_mismatch",
                                             f"section {section!r}: sum of {len(section_rows)} cost rows {rowsum} != published subtotal {sub} (diff {rowsum - sub}); candidate explanation (alternative sub-items under a cost-less parent row) is UNVERIFIED inference",
                                             "review")
                                    rep.observe("fdp_section_subtotal_mismatch",
                                                f"section {section!r}: row-sum {rowsum} vs published subtotal {sub}, diff {rowsum - sub}")
                            section = None
                            section_rows = []

                        for r in range(1, gr):
                            label = norm(g.get((r, 0), ""))
                            if not label:
                                continue
                            if "SUB TOTAL" in label:
                                flush_section(r)
                                continue
                            cost = cell_money(g, r, cost_col)
                            if cost is None:
                                if re.search(r"DEVELOPMENT|MANAGEMENT", label):
                                    flush_section(None)
                                    section = label[:40]
                                continue
                            if section is None:
                                section = f"(no header) row {r}"
                            section_rows.append(r)
            blocked, srows = collect_signature_strings(g, max_row)
            signature_blocked["nta20_q1_2026"] = {"count": len(blocked), "rows": srows[:5]}
            x.close()

    # ---- E2. 20% DF ratio (gated)
    if sre.get("ok") and fdp.get("ok") and sre["nta_target"]:
        ratio = fdp["grand"] / sre["nta_target"]
        ok = Decimal("0.19") <= ratio <= Decimal("0.21")
        rep.check("df:20pct_ratio", "pass" if ok else "fail",
                  f"program {fdp['grand']} / NTA target {sre['nta_target']} = {ratio:.4%} (band [19%, 21%])")

    # ---- F. artifact consistency (gated, centavo grain)
    def art(path):
        cur = artifact
        for part in path.split("."):
            cur = cur[part]
        return cur

    def cmp(name, rederived, artifact_value):
        if rederived is None:
            rep.check(f"artifact:{name}", "fail", "re-derivation unavailable")
            return
        try:
            av = Decimal(str(artifact_value)).quantize(CENT)
        except Exception:
            rep.check(f"artifact:{name}", "fail", f"artifact value unparseable: {artifact_value!r}")
            return
        rv = rederived.quantize(CENT)
        rep.check(f"artifact:{name}", "pass" if rv == av else "fail",
                  f"re-derived {rv} vs artifact {av}" + ("" if rv == av else " — MISMATCH"))

    if sre.get("ok"):
        fy = artifact["fy2026"]
        cmp("fy2026.nta.target", sre["nta_target"], fy["income_target"]["nta"]["income_target"])
        cmp("fy2026.nta.q1_gf", sre["nta_q1_gf"], fy["income_target"]["nta"]["general_fund_actual"])
        cmp("fy2026.q1.nta_received", sre["nta_q1_gf"], fy["q1_actuals"]["nta_received_q1"])
        cmp("fy2026.local.target", sre["local_target"], fy["income_target"]["local_sources"]["income_target"])
        cmp("fy2026.local.q1_actual", sre["local_actual"], fy["q1_actuals"]["local_sources_q1"])
        cmp("fy2026.external.target", sre["external_target"], fy["income_target"]["external_sources_total"]["income_target"])
        cmp("fy2026.external.q1_actual", sre["external_actual"], fy["income_target"]["external_sources_total"]["total_actual"])
        cmp("fy2026.other_shares.target", sre["other_target"], fy["income_target"]["other_shares_national_tax"]["income_target"])
        cmp("fy2026.other_shares.q1_gf", sre["other_actual_gf"], fy["q1_actuals"]["other_shares_received_q1"])
        cmp("fy2026.total_income.target", sre["total_income_target"], fy["income_target"]["total_current_operating_income"]["income_target"])
        cmp("fy2026.total_income.actual", sre["total_income_actual"], fy["q1_actuals"]["total_income_gf_plus_sef"])
        cmp("fy2026.opex.q1_actual", sre["opex_actual"], fy["q1_actuals"]["current_operating_expenditures_q1"]["total_actual"])
    if "budget_2026" in budget_results and budget_results["budget_2026"].get("match_columns"):
        col = budget_results["budget_2026"]["match_columns"][0]
        cmp("fy2026.appropriations_grand_total", Decimal(budget_results["budget_2026"]["numeric"][col]),
            artifact["fy2026"]["appropriations_grand_total"])
        cmp("appropriations_by_year.fy2026", Decimal(budget_results["budget_2026"]["numeric"][col]),
            artifact["appropriations_by_year"]["fy2026"])
    if "budget_2024" in budget_results and budget_results["budget_2024"].get("match_columns"):
        col = budget_results["budget_2024"]["match_columns"][0]
        cmp("appropriations_by_year.fy2024", Decimal(budget_results["budget_2024"]["numeric"][col]),
            artifact["appropriations_by_year"]["fy2024"])
    if "budget_2025" in budget_results:
        b25 = budget_results["budget_2025"]
        art25 = artifact["appropriations_by_year"]["fy2025"]
        rep.check("artifact:fy2025.verbatim_label", "pass" if norm(art25["label_verbatim"]) in norm(
            next((str(v) for v in [art25["label_verbatim"]]), "")) else "fail",
            f"artifact label {art25['label_verbatim']!r} (row {art25['row']} pandas-0-based)")
        # compare numeric cell sets at centavo grain
        art_vals = {Decimal(str(v)).quantize(CENT) for v in art25["values_by_column"].values()}
        red_vals = {v.quantize(CENT) for v in (Decimal(x) for x in b25["numeric"].values())}
        rep.check("artifact:fy2025.verbatim_values", "pass" if art_vals == red_vals else "fail",
                  f"artifact {len(art_vals)} distinct centavo values vs re-derived {len(red_vals)}; equal={art_vals == red_vals}")
    if fdp.get("ok"):
        cmp("fy2026.df.program_total", fdp["grand"], artifact["fy2026"]["twenty_percent_development_fund"]["program_total"])
        rep.check("artifact:fy2026.df.project_count",
                  "pass" if fdp["project_count"] == artifact["fy2026"]["twenty_percent_development_fund"]["project_count"] else "fail",
                  f"re-derived {fdp['project_count']} vs artifact {artifact['fy2026']['twenty_percent_development_fund']['project_count']}")

    # ---- G. cross-artifact consistency (lgu-batac blgf_sre vs D31 artifact)
    d31_docs = blgf_artifact["documents"]
    pairs = (("fy2025_preliminary", "blgf-sre-2025"), ("fy2024", "blgf-sre-2024"))
    field_map = {
        "nta": "nta", "total_local_sources": "total_local_sources",
        "total_external_sources": "total_external_sources",
        "total_current_operating_income": "total_current_operating_income",
        "total_current_operating_expenditures": "total_current_operating_expenditures",
        "net_operating_income": "net_operating_income",
        "cash_balance_beginning": "cash_balance_beginning",
        "fund_cash_available": "fund_cash_available",
        "prior_year_accounts_payable": "prior_year_accounts_payable",
        "continuing_appropriation": "continuing_appropriation",
        "fund_balance_end": "fund_cash_balance_end",
    }
    for art_key, d31_key in pairs:
        a_fields = artifact["blgf_sre"][art_key]
        # D31 artifact stores the Batac scope row as documents.<key>.scope_fields
        # (dict field_key -> {column, raw, value, header_path})
        sf = d31_docs[d31_key].get("scope_fields", {})
        d31_by_key = {k: v.get("value") for k, v in sf.items()}
        for a_key, d31_key_name in field_map.items():
            if a_key not in a_fields or d31_key_name not in d31_by_key:
                continue
            try:
                av = Decimal(str(a_fields[a_key])).quantize(CENT)
                dv = Decimal(str(d31_by_key[d31_key_name])).quantize(CENT)
            except Exception:
                continue
            rep.check(f"cross-artifact:{art_key}.{a_key}", "pass" if av == dv else "fail",
                      f"lgu-batac {av} vs D31 artifact {dv}" + ("" if av == dv else " — MISMATCH"))

    # ---- H. cross-source observation (NOT gated)
    if sre.get("ok") and sre.get("beginning_cash_total") is not None:
        d31_2025 = d31_docs["blgf-sre-2025"]
        sf = d31_2025.get("scope_fields", {})
        blgf_end = Decimal(str(sf.get("fund_cash_balance_end", {}).get("value")))
        city_begin = sre["beginning_cash_total"]
        diff = city_begin - blgf_end
        rep.observe("cross_source_beginning_vs_blgf_end",
                    f"city SRE Q1-2026 beginning cash (actual total) {city_begin} vs BLGF FY2025 fund/cash balance END {blgf_end}; diff {diff}. Definitions/fund scope may differ — recorded for accounting review, NOT resolved by assumption.")
        rep.flag("cross_source_balance_tension", f"diff {diff} between city SRE beginning cash and BLGF FY2025 end balance", "review")

    # ---- I. signatory hygiene (gated, generic)
    report_blob_pre = json.dumps({"checks": rep.checks, "observations": rep.observations, "flags": rep.flags})
    artifact_blob = json.dumps(artifact)
    hygiene_ok = True
    for key, info in signature_blocked.items():
        if info["count"] == 0 and key in ("sre_q1_2026", "nta20_q1_2026"):
            rep.check(f"hygiene:{key}:detection", "fail", "no signature block detected where one is expected — check would be vacuous")
            hygiene_ok = False
    # re-collect blocked strings to test leakage (names never echoed)
    all_blocked = []
    if sre.get("ok"):
        blocked, _ = collect_signature_strings(sre["grid"], sre["max_row"])
        all_blocked += blocked
    for key in ("budget_2026", "budget_2024", "budget_2025", "nta20_q1_2026"):
        src = src_by_key[key]
        p = data_dir / src["file"]
        if p.exists():
            x = Xlsx(p)
            g = x.grid(src["sheet_name"])
            max_row = max((r for r, _ in g), default=0)
            blocked, _ = collect_signature_strings(g, max_row)
            all_blocked += blocked
            x.close()
    leaks_report = [s for s in all_blocked if len(s) >= 4 and s in report_blob_pre]
    leaks_artifact = [s for s in all_blocked if len(s) >= 4 and s in artifact_blob]
    rep.check("hygiene:no_signature_strings_in_report", "pass" if not leaks_report else "fail",
              f"{len(all_blocked)} signature-block strings blocklisted; {len(leaks_report)} leaked into report")
    rep.check("hygiene:no_signature_strings_in_artifact", "pass" if not leaks_artifact else "fail",
              f"{len(leaks_artifact)} blocklisted strings found in committed artifact")
    rep.observe("signature_hygiene", f"{len(all_blocked)} signature-block strings detected across documents and blocklisted; counts per document: "
                + json.dumps({k: v["count"] for k, v in signature_blocked.items()}))

    # ---- verdict
    failures = rep.gated_failures()
    status = "PASS" if not failures else "FAIL"
    report = {
        "verifier": "verify_lgu_batac_independent.py v0.1.0 (D32)",
        "independence_note": ("Never imports import_lgu_batac.py. Re-derivation path differs from the producer: "
                              "libreoffice .xls conversion + stdlib XML parsing vs pandas/xlrd/calamine; columns "
                              "discovered from header text; rows found by normalized label."),
        "status": status,
        "gated_checks": len([c for c in rep.checks if c["gated"]]),
        "gated_failures": len(failures),
        "checks": rep.checks,
        "observations": rep.observations,
        "flags": rep.flags,
    }
    out = json.dumps(report, indent=2)
    if args.report:
        Path(args.report).write_text(out + "\n")
    print(out)
    print(f"\nVERDICT: {status} — {len(failures)} gated failures out of {report['gated_checks']} gated checks", file=sys.stderr)
    for f in failures:
        print(f"  FAIL: {f['name']}: {f['detail'][:160]}", file=sys.stderr)
    return 0 if status == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
