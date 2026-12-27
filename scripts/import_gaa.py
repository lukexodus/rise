#!/usr/bin/env python3
"""
RISE — GAA import pipeline (Slice 1).

Reads a DBM General Appropriations Act "by object" Excel file (local path or URL),
verifies it against its own grand-total row and the official enacted total, and
emits ONE aggregated JSON for the frontend — with full provenance.

Why this exists: an accountability app must never display a figure it cannot
reconcile. This script refuses to emit "PASS" unless the numbers tie out.

Usage:
  python scripts/import_gaa.py --input /path/to/FY2026-GAA-Byobject.xlsx \
      --out rise-frontend/public/data --fy 2026
  python scripts/import_gaa.py --input https://www.dbm.gov.ph/.../FY2026-GAA-Byobject.xlsx \
      --out rise-frontend/public/data --fy 2026

Exit codes: 0 = reconciliation PASS, 2 = reconciliation FAIL (CI-safe gate).

Data rules encoded here (learned from recon, see docs/data-sources.md):
  1. The file's LAST row can be a grand-total row (all dimensions null) — exclude it.
  2. Amounts legitimately repeat across operating units/divisions — never dedup
     on (program, object, amount).
  3. Agency names are not unique across departments — group by (department, agency).
  4. Some project rows carry no AMT (amounts on sibling rows) — kept and labelled.
  5. Source AMT is in THOUSANDS of pesos; output JSON is in PHP (x1000).
"""
import argparse
import hashlib
import json
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_VERSION = "0.1.0"
DEFAULT_SOURCE_URL = "https://www.dbm.gov.ph/wp-content/uploads/GAA/GAA2026/FY2026-GAA-Byobject.xlsx"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0 RISE-data-pipeline/" + SCRIPT_VERSION}

# Official enacted totals, in THOUSANDS of pesos (fill in per fiscal year as sourced).
OFFICIAL_TOTALS = {
    2026: {
        "total_thousand": 6_793_162_000,
        "reference": "RA 12314 (FY2026 General Appropriations Act), signed 2026-01-05; announced total PHP 6.793 trillion (PCO/PNA/Philstar)",
    },
}

DIM_COLS = [
    "DEPARTMENT", "UACS_DPT_DSC", "AGENCY", "UACS_AGY_DSC", "PREXC_FPAP_ID",
    "PREXC_LEVEL", "DSC", "OPERUNIT", "UACS_OPER_DSC", "UACS_REG_ID",
    "UACS_OPERDIV_ID", "UACS_DIV_DSC", "FUNDCD", "UACS_EXP_DSC",
    "UACS_OBJ_CD", "UACS_OBJ_DSC",
]
USECOLS = DIM_COLS + ["AMT"]
TEXT_COLS = ["UACS_DPT_DSC", "UACS_AGY_DSC", "DSC", "UACS_OPER_DSC", "UACS_DIV_DSC", "UACS_OBJ_DSC"]

CAVEATS = [
    "Grand-total row (all dimensions null) excluded from all aggregates; naive full-file sum is exactly 2x the budget.",
    "Amounts legitimately repeat across operating units/divisions; rows are NOT deduplicated.",
    "Agency names are not unique across departments; always group by (department, agency).",
    "Some project-description rows carry no amount (amounts may sit on sibling rows); they are listed separately as 'projects_without_amount_on_row'.",
    "Source AMT column is in thousands of pesos; all amounts in this JSON are PHP (x1000).",
    "Figures are only as current as the source file; check provenance.accessed_at_utc and file_sha256.",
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


def py(v):
    """Convert pandas/numpy scalars to JSON-safe Python values (NaN -> None)."""
    import pandas as pd
    if v is None:
        return None
    if not isinstance(v, (list, dict)):
        try:
            if pd.isna(v):
                return None
        except (TypeError, ValueError):
            pass
    if hasattr(v, "item"):
        try:
            return py(v.item())
        except Exception:
            pass
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, (str, int, float, bool)):
        return v
    return str(v)


def php(thousand) -> int:
    """Source AMT is thousands of pesos -> PHP."""
    return int(round(float(thousand) * 1000))


def load_df(path: Path):
    import pandas as pd
    engine = "calamine"
    try:
        import python_calamine  # noqa: F401
    except ImportError:
        engine = "openpyxl"
    log(f"[load] engine={engine} (calamine is ~5x faster on large GAA files; install python-calamine)")
    df = pd.read_excel(path, engine=engine, usecols=USECOLS)
    df["AMT_NUM"] = pd.to_numeric(df["AMT"], errors="coerce")
    log(f"[load] {len(df):,} rows x {len(df.columns)} cols")
    return df


def group_sum(df, col, top=None):
    g = df.groupby(df[col].fillna("(unspecified)"))["AMT_NUM"].sum().sort_values(ascending=False)
    if top:
        g = g.head(top)
    return [{"name": str(k), "amount_php": php(v)} for k, v in g.items()]


def mention_mask(df, term):
    import pandas as pd
    mask = pd.Series(False, index=df.index)
    for c in TEXT_COLS:
        if c in df.columns:
            mask |= df[c].astype(str).str.contains(term, case=False, na=False)
    return mask


def line_items(df):
    cols = [
        ("department", "UACS_DPT_DSC"), ("agency", "UACS_AGY_DSC"), ("program", "DSC"),
        ("operating_unit", "UACS_OPER_DSC"), ("division", "UACS_DIV_DSC"),
        ("region_id", "UACS_REG_ID"), ("expenditure_class", "UACS_EXP_DSC"),
        ("object_code", "UACS_OBJ_CD"), ("object", "UACS_OBJ_DSC"),
    ]
    items = []
    sub = df.sort_values("AMT_NUM", ascending=False)
    for row in sub[[c for _, c in cols] + ["AMT_NUM"]].itertuples(index=False, name=None):
        rec = {k: py(v) for (k, _), v in zip(cols, row[:-1])}
        rec["amount_php"] = php(row[-1])
        items.append(rec)
    return items


def main():
    ap = argparse.ArgumentParser(description="RISE GAA import pipeline (provenance + reconciliation + aggregated JSON)")
    ap.add_argument("--input", required=True, help="Local path or URL of the GAA by-object .xlsx")
    ap.add_argument("--out", required=True, help="Output directory (frontend public/data)")
    ap.add_argument("--fy", type=int, default=2026, help="Fiscal year")
    ap.add_argument("--source-url", default=DEFAULT_SOURCE_URL, help="Canonical source URL recorded in provenance")
    ap.add_argument("--expected-total-thousand", type=float, default=None,
                    help="Official enacted total in THOUSANDS of pesos (default: built-in per --fy)")
    args = ap.parse_args()

    # --- acquire file -------------------------------------------------------
    if args.input.startswith("http"):
        log(f"[fetch] {args.input}")
        req = urllib.request.Request(args.input, headers=UA)
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp.name, "wb") as f:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
        local = Path(tmp.name)
        log(f"[fetch] saved to {local} ({local.stat().st_size:,} bytes)")
    else:
        local = Path(args.input)
        if not local.exists():
            sys.exit(f"input not found: {local}")

    accessed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    digest = sha256_file(local)
    log(f"[provenance] sha256={digest}")

    # --- load ---------------------------------------------------------------
    df = load_df(local)

    # --- reconciliation -----------------------------------------------------
    dim_null = df[DIM_COLS].isna().all(axis=1)
    grand = df[dim_null & df["AMT_NUM"].notna()]
    valid = df["AMT_NUM"].notna() & ~dim_null  # amount-carrying detail rows (grand-total row excluded)
    details = df[valid]
    detail_sum = float(details["AMT_NUM"].sum())
    grand_sum = float(grand["AMT_NUM"].sum()) if len(grand) else None

    expected = args.expected_total_thousand
    official_ref = None
    if expected is None and args.fy in OFFICIAL_TOTALS:
        expected = OFFICIAL_TOTALS[args.fy]["total_thousand"]
        official_ref = OFFICIAL_TOTALS[args.fy]["reference"]

    matches_grand = grand_sum is not None and abs(detail_sum - grand_sum) <= 1
    matches_official = None if expected is None else abs(detail_sum - float(expected)) <= 1
    status = "PASS" if matches_grand and (matches_official is not False) else "FAIL"

    log("[recon] detail rows: {:,} | detail sum: {:,.0f} thousand PHP".format(len(details), detail_sum))
    log("[recon] grand-total row(s): {} | sum: {}".format(len(grand), f"{grand_sum:,.0f}" if grand_sum is not None else "n/a"))
    log("[recon] expected official: {}".format(f"{float(expected):,.0f}" if expected is not None else "not configured"))
    log(f"[recon] detail==grand: {matches_grand} | detail==official: {matches_official} | STATUS: {status}")

    # --- aggregations -------------------------------------------------------
    national = {
        "fiscal_year": args.fy,
        "total_php": php(detail_sum),
        "detail_rows": int(len(details)),
        "by_department": group_sum(details, "UACS_DPT_DSC"),
        "by_expenditure_class": group_sum(details, "UACS_EXP_DSC"),
        "by_fund_top10": group_sum(details, "FUNDCD", top=10),
    }

    batac_mask = mention_mask(df, "batac")
    batac_all = df[batac_mask]
    batac_amt = df[batac_mask & valid]
    oper_batac = batac_amt[
        batac_amt["UACS_OPER_DSC"].astype(str).str.contains("batac", case=False, na=False)
        | batac_amt["UACS_DIV_DSC"].astype(str).str.contains("batac", case=False, na=False)
    ]
    oper_groups = (
        oper_batac.groupby([oper_batac["UACS_DPT_DSC"].fillna("(unspecified)"),
                            oper_batac["UACS_OPER_DSC"].fillna("(unspecified)")])["AMT_NUM"]
        .sum().sort_values(ascending=False).head(15)
    )
    no_amt = batac_all[batac_all["AMT_NUM"].isna()]
    seen = set()
    projects_no_amt = []
    for r in no_amt[["UACS_DPT_DSC", "DSC"]].itertuples(index=False, name=None):
        key = (py(r[0]), py(r[1]))
        if key not in seen:
            seen.add(key)
            projects_no_amt.append({"department": key[0], "program": key[1]})
        if len(projects_no_amt) >= 50:
            break

    batac = {
        "mention_rows_total": int(len(batac_all)),
        "rows_with_amounts": int(len(batac_amt)),
        "total_php": php(batac_amt["AMT_NUM"].sum()),
        "by_department": group_sum(batac_amt, "UACS_DPT_DSC"),
        "operating_units": [
            {"department": str(k[0]), "operating_unit": str(k[1]), "amount_php": php(v)}
            for k, v in oper_groups.items()
        ],
        "line_items": line_items(batac_amt),
        "projects_without_amount_on_row": projects_no_amt,
    }

    r1 = details[details["UACS_REG_ID"] == 1]
    region1 = {
        "total_php": php(r1["AMT_NUM"].sum()),
        "detail_rows": int(len(r1)),
        "top_operating_units": group_sum(r1, "UACS_OPER_DSC", top=15),
        "top_divisions": group_sum(r1, "UACS_DIV_DSC", top=15),
    }

    in_mask = mention_mask(df, "ilocos norte")
    in_rows = df[in_mask & valid]
    ilocos = {"mention_rows": int(in_mask.sum()), "total_php": php(in_rows["AMT_NUM"].sum())}

    out = {
        "provenance": {
            "source_url": args.source_url,
            "input": args.input,
            "file_sha256": digest,
            "accessed_at_utc": accessed,
            "fiscal_year": args.fy,
            "units": "PHP (source AMT column is thousands of pesos; converted x1000)",
            "generator": f"scripts/import_gaa.py v{SCRIPT_VERSION}",
            "rows_total": int(len(df)),
            "rows_with_amounts": int(df["AMT_NUM"].notna().sum()),
            "grand_total_rows": int(len(grand)),
            "reconciliation": {
                "detail_sum_thousand": round(detail_sum, 3),
                "grand_total_row_thousand": None if grand_sum is None else round(grand_sum, 3),
                "expected_official_thousand": expected,
                "official_reference": official_ref,
                "detail_matches_grand_total_row": bool(matches_grand),
                "detail_matches_official": matches_official,
                "status": status,
            },
            "caveats": CAVEATS,
        },
        "national": national,
        "batac": batac,
        "region1": region1,
        "ilocos_norte": ilocos,
    }

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"gaa-fy{args.fy}.json"
    with open(out_path, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    log(f"[out] {out_path} ({out_path.stat().st_size:,} bytes)")
    log(f"[out] national total: PHP {national['total_php']:,} | batac: PHP {batac['total_php']:,} | region1: PHP {region1['total_php']:,}")
    log(f"[done] reconciliation {status}")
    sys.exit(0 if status == "PASS" else 2)


if __name__ == "__main__":
    main()
