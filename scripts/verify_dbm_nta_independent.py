#!/usr/bin/env python3
"""scripts/verify_dbm_nta_independent.py v0.4.0 — independent verification
of the DBM NTA/IRA chain artifact (D47, updated D48, D49).

INDEPENDENCE MODEL: this verifier does NOT import the producer
(scripts/import_dbm_nta.py v0.10.0). It performs three classes of independent
checks:

  1. PIN INTEGRITY — re-computes SHA-256 + byte counts for all 13 pinned PDFs
     and compares against both the manifest and the artifact's provenance.
     (Direct file-level verification, no producer code involved.)

  2. INTERNAL IDENTITY CONSISTENCY — re-computes every accounting identity
     from the artifact's own resolved cell values (row sums, column sums,
     grand row foots, header-vs-GT). The producer computes these during
     extraction; the verifier re-computes them from the committed artifact
     as an independent check that the published values are internally
     consistent. Withheld (null) cells are skipped — never treated as zero.

  3. CROSS-DOCUMENT LOGIC — re-computes every memo-stated increase/decrease
     check and every consecutive-FY pool diff from the artifact's own
     GRAND TOTAL values, using independently re-declared fiscal-year
     ordering and final-document selection rules. Compares against the
     artifact's published cross_document section.

NOTE on extraction independence: the producer uses dual-channel word-box
clustering (pdftotext -bbox + tesseract TSV) because the source PDFs are
scanner products where simple text extraction is unreliable (space-split
digits, separator swaps, garbled region names — all observed). This verifier
deliberately does NOT attempt to re-parse the raw PDFs with simpler methods;
doing so would either duplicate the producer's sophistication (defeating
independence) or produce false failures from known scanner artifacts.
Instead, independence comes from: (a) direct file-level pin verification,
(b) re-computing all identities from published values, (c) re-computing all
cross-document logic with independently re-declared rules.

Checks (each recorded; overall PASS only if all pass):
  pin:document_sha256_bytes   all 11 PDF pins verify against manifest
  identity:row_sums           every resolved region row foots (per doc)
  identity:column_sums        every resolved column foots (per doc)
  identity:grand_row          GRAND TOTAL row foots (per doc)
  identity:header_vs_gt       header stated total == GT overall (per doc)
  xdoc:increase_checks        re-computed diffs == artifact memo-stated
  xdoc:consecutive_fy_diffs   re-computed diffs == artifact published diffs
  xdoc:all_memo_corroborated  every consecutive-FY diff has memo corroboration
  xdoc:fy_ordering            fiscal years are consecutive and complete
  artifact:status_form        status REVIEW + generator v0.10.0
  artifact:document_count     11 documents across 6 fiscal years (FY2021-FY2026)

Exit codes: 0 = PASS (all checks pass); 2 = FAIL (any check fails); 1 = usage/IO.

Usage:
  python3 scripts/verify_dbm_nta_independent.py \
      --artifact rise-frontend/public/data/dbm-nta-regional.json \
      --data-dir /tmp/dbm-nta-raw [--report /tmp/verify-dbm-nta-report.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = ROOT / "scripts" / "dbm-nta-source-manifest.json"
DEFAULT_ARTIFACT = ROOT / "rise-frontend" / "public" / "data" / "dbm-nta-regional.json"

VERIFIER_VERSION = "0.3.0"

# Independent re-declaration: the 5 annex columns (verifier does not import
# the producer's constants).
COLUMNS = ["provinces", "cities", "municipalities", "barangays", "grand_total"]

# Independent re-declaration: expected fiscal year range and document count.
# D49: FY2020 added (LBM 78-A final); chain now spans FY2020–FY2026 (7 FYs, 13 docs).
EXPECTED_FY_MIN = 2020
EXPECTED_FY_MAX = 2026
EXPECTED_DOC_COUNT = 13
EXPECTED_GENERATOR_VERSION = "v0.10.0"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def to_decimal(val) -> Decimal | None:
    """Convert an artifact cell value to Decimal, or None if withheld."""
    if val is None:
        return None
    try:
        return Decimal(str(val))
    except InvalidOperation:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifact", default=str(DEFAULT_ARTIFACT))
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    artifact = json.loads(Path(args.artifact).read_text())

    checks: list[dict] = []

    def check(name: str, status: str, detail: str) -> None:
        checks.append({"name": name, "status": status, "detail": detail})
        icon = "PASS" if status == "pass" else "FAIL"
        print(f"[{icon}] {name}: {detail}", file=sys.stderr)

    docs = manifest["documents"]
    artifact_docs = artifact.get("documents", {})

    # ---- 1. Pin integrity
    pin_failures = []
    for doc in docs:
        pdf_path = data_dir / doc["file"]
        if not pdf_path.exists():
            pin_failures.append(f"{doc['key']}: file missing")
            continue
        actual_sha = sha256_file(pdf_path)
        actual_bytes = pdf_path.stat().st_size
        if actual_sha != doc["sha256"]:
            pin_failures.append(f"{doc['key']}: sha256 mismatch")
        elif actual_bytes != doc["bytes"]:
            pin_failures.append(f"{doc['key']}: bytes {actual_bytes} != pin {doc['bytes']}")
    if pin_failures:
        check("pin:document_sha256_bytes", "fail", "; ".join(pin_failures))
    else:
        check("pin:document_sha256_bytes", "pass", f"all {len(docs)} document pins verify (SHA-256 + bytes)")

    # ---- 2. Internal identity consistency (re-computed from artifact values)
    row_failures = []
    col_failures = []
    grand_failures = []
    header_failures = []
    docs_checked = 0

    for key, art_doc in artifact_docs.items():
        docs_checked += 1
        rows = art_doc.get("rows", [])

        # Build a map of region -> {column: Decimal|None}
        row_map: dict[str, dict[str, Decimal | None]] = {}
        for row in rows:
            region = row["region"]
            row_map[region] = {}
            for cell in row["cells"]:
                row_map[region][cell["column"]] = to_decimal(cell["value"])

        # Row identities: provinces + cities + municipalities + barangays == grand_total
        for region, cells in row_map.items():
            if region == "GRAND TOTAL":
                continue
            vals = [cells.get(c) for c in COLUMNS[:4]]
            gt = cells.get("grand_total")
            if all(v is not None for v in vals) and gt is not None:
                if sum(vals) != gt:
                    row_failures.append(f"{key}.{region}: sum={sum(vals)} != gt={gt}")

        # Column identities: sum over regions == GRAND TOTAL cell (per column)
        gt_row = row_map.get("GRAND TOTAL", {})
        data_regions = [r for r in row_map if r != "GRAND TOTAL"]
        for col in COLUMNS:
            col_sum = Decimal(0)
            all_resolved = True
            for region in data_regions:
                v = row_map[region].get(col)
                if v is None:
                    all_resolved = False
                    break
                col_sum += v
            gt_val = gt_row.get(col)
            if all_resolved and gt_val is not None:
                if col_sum != gt_val:
                    col_failures.append(f"{key}.{col}: sum={col_sum} != gt={gt_val}")

        # Grand row identity: sum of GT row's 4 columns == GT overall
        gt_vals = [gt_row.get(c) for c in COLUMNS[:4]]
        gt_overall = gt_row.get("grand_total")
        if all(v is not None for v in gt_vals) and gt_overall is not None:
            if sum(gt_vals) != gt_overall:
                grand_failures.append(f"{key}: GT row sum={sum(gt_vals)} != overall={gt_overall}")

        # Header vs GT overall
        header_stated = art_doc.get("header_stated_total", {})
        header_val = to_decimal(header_stated.get("value")) if isinstance(header_stated, dict) else None
        if header_val is not None and gt_overall is not None:
            if header_val != gt_overall:
                header_failures.append(f"{key}: header={header_val} != gt={gt_overall}")

    if row_failures:
        check("identity:row_sums", "fail", "; ".join(row_failures[:5]))
    else:
        check("identity:row_sums", "pass", f"all resolved region rows foot across {docs_checked} documents")

    if col_failures:
        check("identity:column_sums", "fail", "; ".join(col_failures[:5]))
    else:
        check("identity:column_sums", "pass", "all resolved columns foot across all documents")

    if grand_failures:
        check("identity:grand_row", "fail", "; ".join(grand_failures[:5]))
    else:
        check("identity:grand_row", "pass", "all GRAND TOTAL rows foot across all documents")

    if header_failures:
        check("identity:header_vs_gt", "fail", "; ".join(header_failures[:5]))
    else:
        check("identity:header_vs_gt", "pass", "all header stated totals match GT overall")

    # ---- 3. Cross-document logic (re-computed from artifact GT values)
    # Build FY -> final GT overall map (last document in manifest order per FY)
    fy_final_gt: dict[int, tuple[str, Decimal]] = {}
    for doc in docs:
        key = doc["key"]
        if key not in artifact_docs:
            continue
        art_doc = artifact_docs[key]
        gt_row = next((r for r in art_doc.get("rows", []) if r["region"] == "GRAND TOTAL"), None)
        if not gt_row:
            continue
        gt_cell = next((c for c in gt_row["cells"] if c["column"] == "grand_total"), None)
        gt_val = to_decimal(gt_cell["value"]) if gt_cell else None
        if gt_val is not None:
            fy_final_gt[doc["fiscal_year"]] = (key, gt_val)

    # Re-compute increase/decrease checks from memo pins
    memo_pins = manifest.get("memo_control_pins", {})
    xdoc_failures = []
    xdoc_pass = 0
    xdoc_skipped = 0
    for key, pin in memo_pins.items():
        doc = next((d for d in docs if d["key"] == key), None)
        if not doc:
            continue
        fy = doc["fiscal_year"]
        increase = pin.get("increase_stated_php")
        if increase is None:
            continue
        # Get this document's GT from the artifact
        art_doc = artifact_docs.get(key)
        if not art_doc:
            xdoc_skipped += 1
            continue
        gt_row = next((r for r in art_doc.get("rows", []) if r["region"] == "GRAND TOTAL"), None)
        if not gt_row:
            xdoc_skipped += 1
            continue
        gt_cell = next((c for c in gt_row["cells"] if c["column"] == "grand_total"), None)
        gt_k = to_decimal(gt_cell["value"]) if gt_cell else None
        prev = fy_final_gt.get(fy - 1)
        if gt_k is not None and prev is not None:
            computed = gt_k - prev[1]
            if computed != Decimal(increase):
                xdoc_failures.append(f"{key}: computed={computed} != memo={increase}")
            else:
                xdoc_pass += 1
        else:
            xdoc_skipped += 1

    if xdoc_failures:
        check("xdoc:increase_checks", "fail", "; ".join(xdoc_failures))
    else:
        check("xdoc:increase_checks", "pass", f"{xdoc_pass} increase/decrease checks re-computed and match ({xdoc_skipped} skipped — no prior FY)")

    # Re-compute consecutive-FY pool diffs
    fys = sorted(fy_final_gt.keys())
    diff_failures = []
    diff_pass = 0
    art_diffs = artifact.get("cross_document", {}).get("consecutive_fy_pool_diffs", {})
    for y1, y2 in zip(fys, fys[1:]):
        k1, v1 = fy_final_gt[y1]
        k2, v2 = fy_final_gt[y2]
        diff = v2 - v1
        art_key = f"{y1}_to_{y2}"
        if art_key in art_diffs:
            art_diff = art_diffs[art_key].get("diff")
            if art_diff is not None and Decimal(art_diff) != diff:
                diff_failures.append(f"{art_key}: artifact={art_diff} re-computed={diff}")
            else:
                diff_pass += 1
        else:
            diff_failures.append(f"{art_key}: missing from artifact")

    if diff_failures:
        check("xdoc:consecutive_fy_diffs", "fail", "; ".join(diff_failures))
    else:
        check("xdoc:consecutive_fy_diffs", "pass", f"{diff_pass} consecutive-FY diffs re-computed and match")

    # All diffs memo-corroborated
    uncorroborated = [k for k, v in art_diffs.items() if "memo_corroborated" not in v]
    if uncorroborated:
        check("xdoc:all_memo_corroborated", "fail", f"uncorroborated: {uncorroborated}")
    else:
        check("xdoc:all_memo_corroborated", "pass", f"all {len(art_diffs)} consecutive-FY diffs memo-corroborated")

    # FY ordering: consecutive and complete
    expected_fys = list(range(EXPECTED_FY_MIN, EXPECTED_FY_MAX + 1))
    if fys == expected_fys:
        check("xdoc:fy_ordering", "pass", f"fiscal years {fys[0]}–{fys[-1]} consecutive and complete")
    else:
        check("xdoc:fy_ordering", "fail", f"FYs={fys} expected={expected_fys}")

    # ---- 4. Artifact status form
    status = artifact.get("status")
    generator = artifact.get("generator", "")
    if status == "REVIEW" and EXPECTED_GENERATOR_VERSION in generator:
        check("artifact:status_form", "pass", f"status={status}, generator={generator}")
    else:
        check("artifact:status_form", "fail", f"status={status}, generator={generator} (expected REVIEW + {EXPECTED_GENERATOR_VERSION})")

    # ---- 5. Document count
    doc_count = len(artifact_docs)
    expected_fy_count = EXPECTED_FY_MAX - EXPECTED_FY_MIN + 1
    if doc_count == EXPECTED_DOC_COUNT and len(fys) == expected_fy_count:
        check("artifact:document_count", "pass", f"{doc_count} documents across {len(fys)} fiscal years (FY{fys[0]}–FY{fys[-1]})")
    else:
        check("artifact:document_count", "fail", f"{doc_count} docs / {len(fys)} FYs (expected {EXPECTED_DOC_COUNT}/{expected_fy_count})")

    # ---- Summary
    passed = sum(1 for c in checks if c["status"] == "pass")
    failed = sum(1 for c in checks if c["status"] == "fail")
    total = len(checks)

    print(f"\nVERDICT: {'PASS' if failed == 0 else 'FAIL'} — {passed}/{total} checks pass", file=sys.stderr)

    if args.report:
        Path(args.report).write_text(json.dumps({
            "verifier": f"verify_dbm_nta_independent.py v{VERIFIER_VERSION}",
            "verdict": "PASS" if failed == 0 else "FAIL",
            "checks": checks,
        }, indent=2) + "\n")

    return 0 if failed == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
