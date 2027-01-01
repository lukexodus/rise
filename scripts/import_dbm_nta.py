#!/usr/bin/env python3
"""import_dbm_nta.py v0.10.0 — DBM Local Budget Memorandum NTA/IRA Annex A importer (D30, D33, D35, D44, D45, D46, D48, D49).

SOURCE CHARACTERIZATION (verified 2026-12-28, recorded in the manifest): the
posted DBM LBM PDFs are SCANNER PRODUCTS (Producer: Kodak Capture Pro
Software; landscape pages ~853.65 x 592.4 pt). The embedded text layer is the
scanner's own OCR and is UNTRUSTWORTHY — peso-sign/leading-one artifacts
('NTAP1,034,...', 'NTA PI,190,...', 'NTA Pl.190,...') and separator artifacts
('11.266.846,178', '239,045,960.732') were observed across all four documents.
Ground truth is the page image.

D33 EXTENSION (v0.3.0): the chain now includes LBM No. 87-A (FY2024 FINAL NTA
shares, 2023-12-28), a PURE IMAGE SCAN with no embedded text layer. Per-document
channel configuration ("channels" in the manifest) selects the two independent
renderings: ["text","ocr"] (default; embedded scanner-OCR layer + fresh 300-dpi
tesseract) or ["ocr","ocr_b"] (pure-image scans; two fresh tesseract renderings
at 300 dpi psm 3 and 400 dpi psm 6 — same engine, REDUCED independence, recorded
on the artifact; identities and visual-review pins arbitrate, conflicts are
withheld). Manifest "visual_review_pins" carry an independent direct visual read
of the page render (agent read, not a second human reviewer); every pinned cell
is re-checked against the resolved extraction and any disagreement or withheld
cell fails closed with a verification flag.

D35 EXTENSION (v0.4.0/v0.5.0): LBM No. 87 (FY2024 INDICATIVE, 2023-06-09) joins the
chain, completing indicative→final pairs for all three fiscal years. Memo pins
generalized: a pin may declare "total_prose_regex" when the memo states the pool
total in prose instead of a table TOTAL row (LBM 87 p.3), and the increase
statement's percentage accepts comma-decimal OCR artifacts ('6,23%' for the
image-verified '6.23%') with explicit normalization. When no prior-FY document
exists, the cross-document increase check records the implied prior-FY pool
total as a LABELED DERIVED OBSERVATION (never an official total).

D48 EXTENSION (v0.9.0): LBM No. 80-A (FY2021 FINAL IRA, 2020-12-11) joins the
chain, completing the FY2021 indicative→final pair. Pool total invariant with
LBM 80 indicative at 695,492,749,000. The FY2022 increase check baseline
shifts from LBM 80 (indicative) to LBM 80-A (final) — the last document in
manifest order per FY takes precedence. Chain: 12 documents, FY2021–FY2026.
LBM 80-A annex GRAND TOTAL row fully resolved (all 5 cells); 7 regional cells
withheld from scanner artifacts. No memo_control_pins (same IRA memo structure
as LBM 80).

D46 EXTENSION (v0.8.0): LBM No. 80 (FY2021 INDICATIVE IRA, 2020-05-18) joins
the chain as the earliest fiscal year — a PRE-MANDANAS source shape using
"IRA" (Internal Revenue Allotment, BIR-only certification on FY2018 internal
revenue taxes) terminology instead of "NTA". Its annex GRAND TOTAL overall
(695,492,749,000) EXACTLY equals the implied FY2021 pool previously derived
from LBM 82's memo-stated increase (959,041,250,000 − 263,548,501,000).
The FY2022 increase check now passes cross-document (baseline: LBM 80).
The chain spans FY2021–FY2026 (6 fiscal years, 11 documents) with EVERY
consecutive-FY pool diff memo-corroborated — no remaining implied/derived
pool observations. Format generalizations (explicit named rules):
  (1) IRA header rules (ira_direct_P, ira_direct_clean) for the pre-Mandanas
      "IRA P" prefix — LBM 80 header reads "IRA P695,492,749000" (scanner
      dropped the comma in the last group; comma-stripping + re-grouping
      handles it, identity (d) arbitrates);
  (2) header line filter accepts both "NTA" and "IRA" terminology.
LBM 80 has NO memo_control_pins — its memo structure is fundamentally
different (page 2, BIR-only certification, no BOC/Other source table).
Source quality is significantly worse than NTA-era documents: 13 withheld
cells from severe scanner artifacts (mixed separators, garbled region names
like 'RANGSAMORO AUTONC>MOUS'). This degradation is recorded as a
shape-coverage finding, not silently normalized.

D45 EXTENSION (v0.7.0): LBM No. 82 (FY2022 INDICATIVE, 2021-06-14) and LBM
No. 82-A (FY2022 ADJUSTED, 2021-08-19, 2020 Census adoption) join the chain
as the earliest fiscal year. Both state the FY2022 pool total at
959,041,250,000 — EXACTLY the implied value previously derived from LBM 85's
memo-stated decrease (820,268,928,000 + 138,772,322,000). The FY2023 decrease
check now passes cross-document (baseline: LBM 82-A). Three format
generalizations, each an explicit named rule (never silent normalization):
  (1) ".00" zero-centavos suffix (LBM 82/82-A render every amount with
      explicit ".00»; STRICT_GROUPED_CENTS / PLAIN_DIGITS_CENTS parse rules,
      flagged cents_suffix_dot00; non-zero decimals still withheld);
  (2) per-document memo line regex overrides (LBM 82 p.3 renders "BOC" as
      "BOG» — scanner-OCR C→G confusion, image-verified; explicit manifest
      pin memo_line_rx_overrides, flagged memo_line_rx_override_applied);
  (3) INCREASE_RX accepts an optional "Php" prefix (LBM 82 omits it:
      "NTA level is 263,548,501,000 or 37.89% higher").
The chain now spans FY2022–FY2026 (5 fiscal years, 10 documents); every
consecutive-FY pool diff is memo-corroborated. Only FY2021 remains as an
implied derived observation (695,492,749,000).

D44 EXTENSION (v0.6.0): LBM No. 85 (FY2023 INDICATIVE, 2022-06-15) joins the
chain as the earliest fiscal year. Its annex GRAND TOTAL overall
(820,268,928,000) EXACTLY equals the implied FY2023 pool total previously
derived from LBM 87's memo-stated increase (871,375,199,000 − 51,106,271,000),
converting that labeled derived observation to a primary-source-verified value.
The FY2024 memo-stated increase check now passes cross-document (baseline:
LBM 85). The INCREASE_RX pattern now accepts both "higher" and "lower"
phrasing — LBM 85 states a DECREASE of 138,772,322,000 (14.47% lower) vs
FY2022, recorded as a negative increase_stated_php; the implied FY2022 pool
(959,041,250,000) is a labeled derived observation (no FY2022 document pinned).

v0.5.0 FAIL-CLOSED HARDENING (D35): an identity FAIL proves at least one
resolved value is wrong. Single-channel cells inside the failing rows/columns
are now WITHHELD (null, never zero; raw channel reads preserved on the cell),
identities are recomputed, and the original failure is preserved
(identities_before_withholding + identity_failed_original flag) — so no wrong
value is ever presented as resolved data. Dual-channel-corroborated cells stay
resolved; if the failure implicates only those, the document keeps FAIL
(document-level conflict). Observed on LBM 87 p.14: fresh OCR inserted a
leading 1 into REGION VIII cities (18,708,595,528 for the image-verified
8,708,595,528 — the scan carries a stray mark before the digit); the row and
column identities failed by exactly 10^10 and the suspect cell is now withheld.

EXTRACTION — two independent renderings of the page image, position-aware:
  text channel: pdftotext -bbox word boxes from the embedded (scanner OCR) layer
  ocr channel:  pdftoppm 300-dpi render + tesseract TSV word boxes (fresh OCR)
Columns are assigned by word x-center clustering into the 5 numeric bands
(PROVINCES, CITIES, MUNICIPALITIES, BARANGAYS, GRAND TOTAL), never by token
order — so single-space OCR lines are handled and column shifts are detected.
A channel is TRUSTED only if its row count equals len(expected_regions)+1 and
its column bands are clean; an untrusted channel's cells are all withheld
(fail closed). Cells where trusted channels conflict, or where no trusted
channel yields a strictly parseable number, are WITHHELD and flagged.

NUMBER PARSING is strict: '1,234,567' ok; bare digits ok (flagged); any
mixed/bad separator form ('11.266.846,178', '8,5610,443,296') is an artifact
and is withheld, never auto-normalized. The header stated total is parsed by
explicit named rules for the observed peso artifacts; an unrecognized header
is withheld. Identity (d) is the arbiter: a wrong normalization fails loudly.

IDENTITIES (Decimal, exact; a not-verifiable identity is never counted as pass):
  (a) row:   provinces+cities+municipalities+barangays == grand total (per region)
  (b) col:   sum over regions == GRAND TOTAL cell (per column)
  (c) grand: sum of GRAND TOTAL row cells == overall cell
  (d) header stated total == GRAND TOTAL overall cell
  (e) memo control table (pinned page, LBM 92 §2.2.1): BIR+BOC+Other == TOTAL,
      TOTAL == annex GRAND TOTAL overall, and annex FY2026 GT minus annex
      FY2025 GT == memo-stated increase (re-extracted from the memo page and
      compared against the manifest pins; disagreement => not_verifiable).
STATUS per document: FAIL if any identity fails with all its cells resolved;
REVIEW if any cell is withheld, any identity is not verifiable, or any
verification-severity flag is present; PASS otherwise. Artifact status is the
worst document status. Exit 0 only if every document PASSes, else 2 (gated).

ACCEPTANCE CRITERIA (what "right" means for this slice):
  1. every source pin verifies (SHA-256 + bytes) before any extraction;
  2. every published cell traces to >=1 trusted channel with a strict parse,
     and dual-channel cells agree exactly;
  3. every verifiable identity foots to diff 0 (Decimal);
  4. not-verifiable identities and withheld cells are listed explicitly,
     never counted as pass, never rendered as zero;
  5. cross-document chain is internally consistent (FY2026 pool invariance
     across 92/92A/92B grand-total rows; memo-stated increase == annex diff);
  6. no signatory names, no per-LGU claims: the posted annexes carry
     regional x LGU-level AGGREGATES only (open item: per-LGU shares are not
     published in these documents; DBM RO/FOI follow-up is authorization-gated).

Usage:
  python3 scripts/import_dbm_nta.py --data-dir /tmp/dbm-nta-raw \
      --out rise-frontend/public/data/dbm-nta-regional.json [--skip-ocr] [--doc KEY]
OCR word boxes are cached in the data dir (ocr-cache-<key>.tsv) for iteration.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

GENERATOR = "import_dbm_nta.py v0.10.0"
COLUMNS = ["provinces", "cities", "municipalities", "barangays", "grand_total"]
GRAND_TOTAL = "GRAND TOTAL"
OCR_DPI = 300

# OCR rendering channels: name -> (dpi, tesseract psm, cache filename template).
# "ocr"   = fresh 300-dpi render, psm 3 (automatic page segmentation)
# "ocr_b" = fresh 400-dpi render, psm 6 (single uniform block) — a different
#           rasterization AND segmentation of the same page image; used as the
#           second channel for pure-image scans that have no text layer.
OCR_CHANNELS = {
    "ocr": (300, "3", "ocr-cache-{key}.tsv"),
    "ocr_b": (400, "6", "ocr-b-cache-{key}.tsv"),
}
DEFAULT_CHANNELS = ["text", "ocr"]

# flag severities: 'verification' forces REVIEW; 'informational' does not
FLAG_SEVERITY = {
    "pin_mismatch": "verification",
    "header_unparsed": "verification",
    "header_channel_conflict": "verification",
    "peso_leading_one_normalized": "verification",
    "row_count_mismatch": "verification",
    "column_band_anomaly": "verification",
    "channel_position_unvalidated": "verification",
    "row_name_positional_inferred": "verification",
    "row_name_conflict": "verification",
    "row_name_unresolved": "verification",
    "row_missing_in_channel": "verification",
    "cell_missing_in_channel": "verification",
    "cell_ambiguous_in_channel": "verification",
    "separator_artifact_withheld": "verification",
    "bad_grouping_artifact_withheld": "verification",
    "unparseable_token_withheld": "verification",
    "cents_suffix_dot00": "informational",
    "memo_line_rx_override_applied": "informational",
    "channel_conflict_cell_withheld": "verification",
    "single_channel_cell": "verification",
    "identity_not_verifiable": "verification",
    "identity_failed": "verification",
    "memo_pin_disagreement": "verification",
    "memo_reextraction_failed": "verification",
    "cross_doc_grand_total_differs": "verification",
    "visual_pin_disagreement": "verification",
    "visual_pin_not_verifiable": "verification",
    "identity_failed_cell_withheld": "verification",
    "identity_failed_original": "verification",
    "identity_attribution_recorded": "informational",
    "separators_missing": "informational",
    "memo_pin_corroborated": "informational",
    "ocr_cache_used": "informational",
    "visual_pin_corroborated": "informational",
    "text_layer_absent": "informational",
    "ocr_dual_render_reduced_independence": "informational",
}

NUMERICISH = re.compile(r"^[\d.,]+$")
STRICT_GROUPED = re.compile(r"^\d{1,3}(,\d{3})+$")
PLAIN_DIGITS = re.compile(r"^\d+$")
# D45: LBM 82 / 82-A render every amount with an explicit ".00" centavos
# suffix (e.g. "759,095,759.00"). NTA shares are always whole pesos — the
# ".00" is an unambiguous zero-centavos formatting choice by the document
# producer, not a data artifact. This is an EXPLICIT named parse rule (like
# the header stated-total rules), never a silent normalization: any non-zero
# decimal (".50", ".25", …) remains a mixed-separator artifact and is
# withheld. The rule is recorded on each parsed cell's provenance.
STRICT_GROUPED_CENTS = re.compile(r"^\d{1,3}(,\d{3})+\.00$")
PLAIN_DIGITS_CENTS = re.compile(r"^\d+\.00$")


def flag(code, detail):
    return {"code": code, "severity": FLAG_SEVERITY.get(code, "verification"), "detail": detail}


# ---------------------------------------------------------------- numbers

def parse_number(raw):
    """Strict number parsing. Returns (Decimal|None, status, [flag codes]).

    Artifact forms are withheld, never auto-normalized (fail closed).
    D45: explicit ".00" zero-centavos suffix rules added for LBM 82/82-A
    (named rule, recorded on the cell — not a silent normalization)."""
    raw = raw.strip()
    if STRICT_GROUPED.match(raw):
        return Decimal(raw.replace(",", "")), "strict", []
    if PLAIN_DIGITS.match(raw):
        return Decimal(raw), "plain_no_separators", ["separators_missing"]
    # D45: explicit ".00" zero-centavos suffix (LBM 82/82-A format variant)
    if STRICT_GROUPED_CENTS.match(raw):
        return Decimal(raw.replace(",", "")[:-3]), "strict_cents_suffix", ["cents_suffix_dot00"]
    if PLAIN_DIGITS_CENTS.match(raw):
        return Decimal(raw[:-3]), "plain_cents_suffix", ["cents_suffix_dot00", "separators_missing"]
    if NUMERICISH.match(raw) and any(ch.isdigit() for ch in raw):
        if "." in raw and "," in raw:
            return None, "mixed_separator_artifact", ["separator_artifact_withheld"]
        if "," in raw:
            return None, "bad_grouping_artifact", ["bad_grouping_artifact_withheld"]
        return None, "period_artifact", ["separator_artifact_withheld"]
    return None, "unparseable", ["unparseable_token_withheld"]


def format_grouped(d):
    s = str(int(d))
    out = []
    while s:
        out.append(s[-3:])
        s = s[:-3]
    return ",".join(reversed(out))


# ------------------------------------------------------- header stated total

HEADER_RULES = [
    # (regex, rule name, prepend leading '1'?) — ordered; first match wins
    (re.compile(r"NTA\s*P\s*(\d[\d,]*)$"), "direct_P", False),
    (re.compile(r"NTA\s*PI\s*,?\s*(\d[\d,]*)$"), "leading_one_as_capital_I", True),
    (re.compile(r"NTA\s*Pl\.\s*(\d[\d,]*)$"), "leading_one_as_lowercase_l", True),
    (re.compile(r"NTA\s*₱\s*(\d[\d,]*)$"), "direct_peso_sign", False),
    (re.compile(r"NTA\s+(\d[\d,]*)$"), "direct_clean", False),
    # D46: LBM 80 (FY2021) uses the PRE-MANDANAS "IRA" (Internal Revenue
    # Allotment) terminology, not "NTA". The header reads "IRA P695,492,749000"
    # (note: scanner dropped the comma in the last group — "749000" for
    # "749,000"). Comma-stripping + re-grouping handles this correctly; the
    # header-stated identity (d) arbitrates against the GRAND TOTAL cell.
    (re.compile(r"IRA\s*P\s*(\d[\d,]*)$"), "ira_direct_P", False),
    (re.compile(r"IRA\s+(\d[\d,]*)$"), "ira_direct_clean", False),
]


def parse_header_stated_total(line):
    """Parse the annex header stated total with explicit named rules.

    Returns (Decimal|None, rule, raw_line, [flag codes]). Unknown forms are
    withheld; identity (d) arbitrates any normalization."""
    line = line.strip()
    for rx, rule, prepend in HEADER_RULES:
        m = rx.search(line)
        if not m:
            continue
        captured = m.group(1)
        digits = captured.replace(",", "")
        if prepend:
            digits = "1" + digits
            codes = ["peso_leading_one_normalized"]
        else:
            codes = []
        if not PLAIN_DIGITS.match(digits):
            return None, rule, line, ["header_unparsed"]
        value = Decimal(digits)
        # sanity: re-grouped form must be strictly parseable
        if not STRICT_GROUPED.match(format_grouped(value)):
            return None, rule, line, ["header_unparsed"]
        return value, rule, line, codes
    return None, None, line, ["header_unparsed"]


# ------------------------------------------------------------ word extraction

def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"command failed ({p.returncode}): {' '.join(cmd)}\n{p.stderr[-500:]}")
    return p.stdout


def pdfinfo_meta(pdf_path):
    out = run(["pdfinfo", str(pdf_path)])
    meta = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return {
        "producer": meta.get("Producer", ""),
        "creator": meta.get("Creator", ""),
        "creation_date": meta.get("CreationDate", ""),
        "pages": meta.get("Pages", ""),
        "page_size": meta.get("Page size", ""),
    }


WORD_RX = re.compile(
    r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</word>'
)


def extract_text_channel_words(pdf_path, page):
    """Embedded text layer word boxes (scanner OCR — untrusted in principle)."""
    html = run(["pdftotext", "-f", str(page), "-l", str(page), "-bbox", str(pdf_path), "-"])
    words = []
    for m in WORD_RX.finditer(html):
        x0, y0, x1, y1, text = m.groups()
        words.append({
            "x0": float(x0), "y0": float(y0), "x1": float(x1), "y1": float(y1),
            "text": text,
        })
    return words


def extract_ocr_channel_words(pdf_path, page, cache_path, dpi=OCR_DPI, psm="3"):
    """Fresh tesseract OCR word boxes (TSV) at the given rasterization/segmentation.

    Cached for iteration. dpi and psm define the rendering, so two channels with
    different (dpi, psm) are independent renderings of the same page image."""
    if cache_path.exists():
        words = parse_tsv(cache_path.read_text(), dpi=dpi)
        return words, True
    with subprocess.Popen(["pdftoppm", "-f", str(page), "-l", str(page),
                           "-r", str(dpi), "-png", "-singlefile",
                           str(pdf_path), str(cache_path.with_suffix(""))],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as p:
        p.wait()
        if p.returncode != 0:
            raise RuntimeError("pdftoppm failed")
    png_path = cache_path.with_suffix(".png")
    tsv = run(["tesseract", str(png_path), "stdout", "--psm", str(psm), "tsv"])
    cache_path.write_text(tsv)
    png_path.unlink(missing_ok=True)
    return parse_tsv(tsv, dpi=dpi), False


def parse_tsv(tsv_text, dpi=OCR_DPI):
    words = []
    for line in tsv_text.splitlines():
        parts = line.split("\t")
        if len(parts) != 12 or parts[0] != "5":
            continue
        text = parts[11].strip()
        if not text:
            continue
        left, top, width, height = (float(parts[6]), float(parts[7]),
                                    float(parts[8]), float(parts[9]))
        # normalize to PDF-point scale (72 dpi) so all channels share geometry
        scale = 72.0 / dpi
        words.append({
            "x0": left * scale, "y0": top * scale,
            "x1": (left + width) * scale, "y1": (top + height) * scale,
            "text": text,
        })
    return words


# --------------------------------------------------------------- clustering

def ycenter(w):
    return (w["y0"] + w["y1"]) / 2.0


def xcenter(w):
    return (w["x0"] + w["x1"]) / 2.0


def is_numericish(text):
    return bool(NUMERICISH.match(text)) and any(ch.isdigit() for ch in text)


def is_cell_numeric(text):
    """A token that can be a table CELL value. Region-name digits ('REGION 1'
    for 'REGION I') are single/double digits with no separator and must NOT be
    treated as cell values — they would hijack column clustering (observed on
    LBM 92A's text layer). Cell values in these annexes are >= 4 digits or
    carry a thousands separator."""
    if not is_numericish(text):
        return False
    digits = sum(ch.isdigit() for ch in text)
    return digits >= 4 or "," in text or "." in text


def cluster_rows(words):
    """Group words into visual rows by y-center (greedy, tolerance from median height)."""
    if not words:
        return []
    heights = sorted(w["y1"] - w["y0"] for w in words)
    median_h = heights[len(heights) // 2]
    tol = max(2.0, 0.6 * median_h)
    groups = []
    for w in sorted(words, key=ycenter):
        if groups and ycenter(w) - groups[-1]["mean_y"] <= tol:
            g = groups[-1]
            g["words"].append(w)
            g["mean_y"] = sum(ycenter(x) for x in g["words"]) / len(g["words"])
        else:
            groups.append({"mean_y": ycenter(w), "words": [w]})
    return [g["words"] for g in groups]


def cluster_columns(row_words_list, n_cols=5):
    """Derive n_cols column bands from x-centers of numeric words in data rows.

    Returns (bands, anomaly_detail_or_None). Bands are (lo, hi) x-center ranges,
    ordered left to right. Boundaries sit at the midpoints of the n_cols-1
    largest gaps between consecutive sorted x-centers."""
    xs = sorted(xcenter(w) for row in row_words_list for w in row if is_cell_numeric(w["text"]))
    if len(xs) < n_cols:
        return None, f"too few numeric words ({len(xs)}) to derive {n_cols} columns"
    gaps = [(xs[i + 1] - xs[i], i) for i in range(len(xs) - 1)]
    gaps.sort(reverse=True)
    cut_idx = sorted(i for _, i in gaps[: n_cols - 1])
    bounds = [(xs[i] + xs[i + 1]) / 2.0 for i in cut_idx]
    bands = []
    lo = float("-inf")
    for b in bounds:
        bands.append((lo, b))
        lo = b
    bands.append((lo, float("inf")))
    # anomaly check: each band should hold ~one word per data row
    n_rows = len(row_words_list)
    counts = [0] * n_cols
    for row in row_words_list:
        for w in row:
            if not is_cell_numeric(w["text"]):
                continue
            xc = xcenter(w)
            for ci, (lo, hi) in enumerate(bands):
                if lo <= xc < hi:
                    counts[ci] += 1
                    break
    anomaly = None
    for ci, c in enumerate(counts):
        if abs(c - n_rows) > 2:
            anomaly = f"column {COLUMNS[ci]} band holds {c} words for {n_rows} data rows"
            break
    return bands, anomaly


def band_index(bands, xc):
    for ci, (lo, hi) in enumerate(bands):
        if lo <= xc < hi:
            return ci
    return None


# --------------------------------------------------------- table assembly

def canon_name(raw):
    return re.sub(r"\s+", " ", raw.upper()).strip()


def assemble_channel_table(words, expected_regions):
    """Assemble rows from one channel's word boxes.

    Returns dict with rows (list of {name_raw, name_canonical, name_match,
    cells: [ {raw, value, status, codes} x5 ]}), header_lines (top-area lines),
    trusted (bool), flags."""
    flags = []
    rows_words = cluster_rows(words)
    # candidate data rows: >=4 numeric words
    cand = [r for r in rows_words if sum(1 for w in r if is_cell_numeric(w["text"])) >= 4]
    expected_rows = len(expected_regions) + 1
    trusted = True
    if len(cand) != expected_rows:
        trusted = False
        flags.append(flag("row_count_mismatch",
                          f"channel produced {len(cand)} candidate data rows, expected {expected_rows}"))
    bands, anomaly = cluster_columns(cand) if cand else (None, "no candidate rows")
    if bands is not None:
        # band 0's lower bound must be the left edge of the cell area, not
        # -inf: a name-area stray digit ('REGION 1' for 'REGION I') sits far
        # left of the first column and must not fall inside band 0
        cell_x0 = min(w["x0"] for r in cand for w in r if is_cell_numeric(w["text"]))
        bands[0] = (cell_x0 - 2.0, bands[0][1])
    if bands is None:
        trusted = False
        flags.append(flag("column_band_anomaly", anomaly))
    elif anomaly:
        trusted = False
        flags.append(flag("column_band_anomaly", anomaly))

    # header lines: rows above the first candidate data row
    header_lines = []
    if cand:
        first_y = min(ycenter(w) for w in cand[0])
        for r in rows_words:
            if max(ycenter(w) for w in r) < first_y - 1.0:
                header_lines.append(" ".join(w["text"] for w in sorted(r, key=xcenter)))

    rows = []
    if bands is not None:
        for ri, r in enumerate(cand):
            # name = words left of the first numeric band
            first_band_lo = bands[0][1] if bands[0][0] == float("-inf") else bands[0][0]
            name_words = [w for w in r if xcenter(w) < first_band_lo and not is_cell_numeric(w["text"])]
            name_raw = " ".join(w["text"] for w in sorted(name_words, key=xcenter))
            cells = []
            for ci in range(5):
                lo, hi = bands[ci]
                # collect ALL numericish words in the band (not just cell-numeric
                # ones): an OCR split number ('25,436,442' + '454') must register
                # as ambiguous, never as a clean truncated value
                in_band = [w for w in r if is_numericish(w["text"]) and lo <= xcenter(w) < hi]
                if len(in_band) == 1:
                    raw = in_band[0]["text"]
                    value, status, codes = parse_number(raw)
                    cells.append({"raw": raw, "value": value, "status": status, "codes": codes})
                elif len(in_band) == 0:
                    cells.append({"raw": None, "value": None, "status": "missing",
                                  "codes": ["cell_missing_in_channel"]})
                else:
                    cells.append({"raw": " ".join(w["text"] for w in in_band), "value": None,
                                  "status": "ambiguous",
                                  "codes": ["cell_ambiguous_in_channel"]})
            rows.append({"name_raw": name_raw, "cells": cells, "position": ri})

    # name canonicalization. When the channel's row count validates, assignment is
    # POSITION-PRIMARY (the annex region order is pinned in the manifest) and the
    # observed name is a cross-check: exact agreement confirms, a non-matching
    # name is positional-inferred (flagged), and an observed name that
    # exact-matches a DIFFERENT canonical row means the channel's row order is
    # unreliable -> that row is withheld from the channel (fail closed). Without
    # count validation no positional assignment is made at all.
    canonical = list(expected_regions) + [GRAND_TOTAL]
    for ri, row in enumerate(rows):
        name = canon_name(row["name_raw"])
        row["name_canonical"] = None
        row["name_match"] = "unassigned"
        if not trusted:
            continue
        target = canonical[ri] if ri < len(canonical) else None
        is_gt = "GRAND" in name and "TOTAL" in name
        if target is None:
            flags.append(flag("row_name_unresolved", f"row {ri}: more rows than expected"))
        elif is_gt and target == GRAND_TOTAL:
            row["name_canonical"] = GRAND_TOTAL
            row["name_match"] = "fuzzy_grand_total"
        elif name == target:
            row["name_canonical"] = target
            row["name_match"] = "exact_confirmed"
        elif name in canonical:
            row["name_match"] = "conflict_withheld"
            flags.append(flag("row_name_conflict",
                              f"row {ri}: observed {row['name_raw']!r} exact-matches {name!r} but position implies {target!r}; row withheld from this channel"))
        else:
            row["name_canonical"] = target
            row["name_match"] = "positional_inferred"
            flags.append(flag("row_name_positional_inferred",
                              f"row {ri}: observed name {row['name_raw']!r} assigned positionally to {target!r}"))
    if not trusted:
        flags.append(flag("channel_position_unvalidated",
                          "channel row/column structure failed validation; all its cells withheld"))
    return {
        "rows": rows,
        "header_lines": header_lines,
        "trusted": trusted,
        "flags": flags,
        "candidate_row_count": len(cand),
        "expected_row_count": expected_rows,
    }


# ------------------------------------------------- identity-failure hardening

def find_identity_failures(dec_rows, expected_regions):
    """Recompute row/column/grand diffs programmatically. Returns
    (row_diffs, col_diffs, grand_diff): {name: diff} / {col_index: diff} /
    diff-or-None, where diff = computed_sum - stated_cell (positive means the
    computed sum EXCEEDS the stated cell). Rows/columns with withheld cells are
    skipped (not_verifiable, not fail)."""
    row_diffs = {}
    for n in expected_regions:
        if n not in dec_rows:
            continue
        vals = [c["value"] for c in dec_rows[n]]
        if any(v is None for v in vals):
            continue
        d = sum(vals[:4]) - vals[4]
        if d != 0:
            row_diffs[n] = d
    gt = dec_rows.get(GRAND_TOTAL)
    col_diffs = {}
    grand_diff = None
    if gt and all(c["value"] is not None for c in gt):
        gd = sum(c["value"] for c in gt[:4]) - gt[4]["value"]
        if gd != 0:
            grand_diff = gd
        for ci in range(5):
            vals = [dec_rows[n][ci]["value"] for n in expected_regions if n in dec_rows]
            if len(vals) == len(expected_regions) and all(v is not None for v in vals):
                d = sum(vals) - gt[ci]["value"]
                if d != 0:
                    col_diffs[ci] = d
    return row_diffs, col_diffs, grand_diff


def withhold_identity_suspects(result, rows_by_name, dec_rows, expected_regions, idents, header_stated):
    """D35 fail-closed hardening with diff-attribution. An identity FAIL proves
    at least one resolved value is wrong. Candidate suspects are SINGLE-channel
    resolved cells inside the failing rows/columns (dual-channel-corroborated
    cells stay resolved — if the failure implicates only those, the document
    keeps FAIL as a document-level conflict). Attribution: a candidate is the
    culprit iff adjusting it by the implicated diff (all implicated diffs must
    agree on one delta, and the adjusted value must stay positive) makes ALL
    identities foot. Exactly one culprit -> withhold only it; several ->
    withhold all attributed; none -> conservative fallback withholds all
    candidates. Withheld cells are null, never zero; raw channel reads stay on
    the cell; the original failure is preserved (identities_before_withholding
    + identity_failed_original flag) so no wrong value is presented as resolved
    data and the finding remains visible for adjudication."""
    row_diffs, col_diffs, grand_diff = find_identity_failures(dec_rows, expected_regions)
    if not (row_diffs or col_diffs or grand_diff is not None):
        return idents
    result["identities_before_withholding"] = idents
    result["flags"].append(flag("identity_failed_original",
                                f"row failures: { {k: str(v) for k, v in row_diffs.items()} }; "
                                f"column failures: { {COLUMNS[k]: str(v) for k, v in col_diffs.items()} }; "
                                f"grand row diff: {grand_diff}"))
    candidates = set()
    for n in row_diffs:
        if n not in rows_by_name:
            continue
        for ci in range(5):
            cell = rows_by_name[n]["cells"][ci]
            if cell["value"] is not None and str(cell["provenance"]).startswith("single_channel"):
                candidates.add((n, ci))
    for ci in col_diffs:
        for n in list(expected_regions) + [GRAND_TOTAL]:
            if n not in rows_by_name:
                continue
            cell = rows_by_name[n]["cells"][ci]
            if cell["value"] is not None and str(cell["provenance"]).startswith("single_channel"):
                candidates.add((n, ci))
    if grand_diff is not None and GRAND_TOTAL in rows_by_name:
        for ci in range(5):
            cell = rows_by_name[GRAND_TOTAL]["cells"][ci]
            if cell["value"] is not None and str(cell["provenance"]).startswith("single_channel"):
                candidates.add((GRAND_TOTAL, ci))
    attributed = []
    for (n, ci) in sorted(candidates):
        deltas = set()
        if n in row_diffs:
            deltas.add(row_diffs[n])
        if ci in col_diffs:
            deltas.add(col_diffs[ci])
        if n == GRAND_TOTAL and grand_diff is not None:
            deltas.add(grand_diff)
        if len(deltas) != 1:
            continue  # implicated diffs disagree -> cannot attribute cleanly
        delta = next(iter(deltas))
        v = dec_rows[n][ci]["value"]
        v2 = v - delta
        if v2 <= 0:
            continue  # implausible adjustment
        saved = dec_rows[n][ci]["value"]
        dec_rows[n][ci]["value"] = v2
        r2, c2, g2 = find_identity_failures(dec_rows, expected_regions)
        dec_rows[n][ci]["value"] = saved
        if not (r2 or c2 or g2 is not None):
            attributed.append((n, ci, delta, v2))
    if len(attributed) == 1:
        n, ci, delta, v2 = attributed[0]
        suspects = {(n, ci)}
        result["flags"].append(flag("identity_attribution_recorded",
                                    f"{n}.{COLUMNS[ci]}: diff-attribution identifies this single-channel cell as the "
                                    f"culprit (adjusting by {delta} makes all identities foot; implied value {v2} — "
                                    f"DERIVED ARITHMETIC, not an official value; image reads are pinned separately)"))
    elif len(attributed) > 1:
        suspects = {(n, ci) for n, ci, _, _ in attributed}
    else:
        suspects = candidates  # no clean attribution -> conservative fallback
    for n, ci in sorted(suspects):
        cell = rows_by_name[n]["cells"][ci]
        raw = cell["raw_by_channel"]
        cell["value"] = None
        cell["codes"] = sorted(set(cell["codes"]) | {"identity_failed_cell_withheld"})
        dec_rows[n][ci]["value"] = None
        result["flags"].append(flag("identity_failed_cell_withheld",
                                    f"{n}.{COLUMNS[ci]}: single-channel resolved value withheld after identity "
                                    f"failure; raw channel reads preserved for adjudication: {raw}"))
    if suspects:
        return compute_identities(dec_rows, expected_regions, header_stated)
    return idents


# ------------------------------------------------------------- identities

def identity(status, detail, diff=None):
    return {"status": status, "detail": detail, "diff": (str(diff) if diff is not None else None)}


def compute_identities(rows_by_name, expected_regions, header_stated):
    """rows_by_name: canonical name -> list of 5 cell dicts with 'value' (Decimal|None).
    Returns dict of identities; not-verifiable is never counted as pass."""
    idents = {}
    region_rows = [n for n in expected_regions if n in rows_by_name]
    missing = [n for n in expected_regions if n not in rows_by_name]
    if missing:
        idents["rows_present"] = identity("not_verifiable", f"missing region rows: {missing}")
    else:
        idents["rows_present"] = identity("pass", f"all {len(expected_regions)} region rows present")

    # (a) row identities
    row_fail, row_nv, row_ok = [], [], 0
    for n in expected_regions:
        if n not in rows_by_name:
            continue
        cells = rows_by_name[n]
        vals = [c["value"] for c in cells]
        if any(v is None for v in vals):
            row_nv.append(n)
            continue
        diff = sum(vals[:4]) - vals[4]
        if diff == 0:
            row_ok += 1
        else:
            row_fail.append((n, diff))
    if row_fail:
        idents["row_identities"] = identity("fail", f"{len(row_fail)} rows do not foot: {row_fail[:3]}")
    elif row_nv:
        idents["row_identities"] = identity("not_verifiable",
                                            f"{row_ok} rows foot; {len(row_nv)} not verifiable (withheld cells): {row_nv[:5]}")
    else:
        idents["row_identities"] = identity("pass", f"all {row_ok} region rows foot exactly")

    # (b) column identities + (c) grand row identity
    gt = rows_by_name.get(GRAND_TOTAL)
    if gt is None:
        idents["column_identities"] = identity("not_verifiable", "GRAND TOTAL row missing")
        idents["grand_row_identity"] = identity("not_verifiable", "GRAND TOTAL row missing")
    else:
        col_fail, col_nv, col_ok = [], [], 0
        for ci in range(5):
            vals = [rows_by_name[n][ci]["value"] for n in expected_regions if n in rows_by_name]
            gtv = gt[ci]["value"]
            if gtv is None or any(v is None for v in vals) or len(vals) != len(expected_regions):
                col_nv.append(COLUMNS[ci])
                continue
            diff = sum(vals) - gtv
            if diff == 0:
                col_ok += 1
            else:
                col_fail.append((COLUMNS[ci], diff))
        if col_fail:
            idents["column_identities"] = identity("fail", f"columns do not foot: {col_fail}")
        elif col_nv:
            idents["column_identities"] = identity("not_verifiable",
                                                  f"{col_ok} columns foot; not verifiable: {col_nv}")
        else:
            idents["column_identities"] = identity("pass", f"all {col_ok} columns foot exactly")
        gvals = [c["value"] for c in gt]
        if any(v is None for v in gvals):
            idents["grand_row_identity"] = identity("not_verifiable", "GRAND TOTAL row has withheld cells")
        else:
            diff = sum(gvals[:4]) - gvals[4]
            idents["grand_row_identity"] = (identity("pass", "GRAND TOTAL row foots exactly") if diff == 0
                                            else identity("fail", f"GRAND TOTAL row diff {diff}", diff))
        # (d) header stated total
        if header_stated is None:
            idents["header_stated_identity"] = identity("not_verifiable", "header stated total unparsed/withheld")
        elif gvals[4] is None:
            idents["header_stated_identity"] = identity("not_verifiable", "GRAND TOTAL overall cell withheld")
        else:
            diff = header_stated - gvals[4]
            idents["header_stated_identity"] = (identity("pass", f"header stated {format_grouped(header_stated)} == GRAND TOTAL overall")
                                                if diff == 0 else
                                                identity("fail", f"header stated {format_grouped(header_stated)} != GRAND TOTAL overall {format_grouped(gvals[4])}", diff))
    return idents


# ----------------------------------------------------------- memo control

MEMO_LINE_RX = {
    "bir": re.compile(r"^BIR\s+([\d.,]+)\s*$"),
    "boc": re.compile(r"^BOC\s+([\d.,]+)\s*$"),
    "other_agencies_btr": re.compile(r"^Other agencies.*?\s+([\d.,]+)\s*$"),
    "total": re.compile(r"^TOTAL\s+([\d.,]+)\s*$"),
}
# D49: generalized to accept both "NTA level" (FY2022+) and "IRA level"
# (FY2021 and earlier, pre-Mandanas terminology). LBM 80 p.2 states:
# "The FY 2021 IRA level is Php46,571,503,000 or 7.18% higher than the
# FY 2020 IRA level." The terminology transition (IRA→NTA) is a recorded
# shape-coverage finding (D46); the increase-statement structure is otherwise
# identical across the transition.
INCREASE_RX = re.compile(r"(?:NTA|IRA) level is (?:Php\s*)?([\d.,]+)\s*or\s*([\d.,]+)%\s*(higher|lower)")


def norm_pct(raw):
    """Normalize a captured percentage string: scanner OCR sometimes renders
    the decimal period as a comma ('6,23%' for '6.23%' — observed on LBM 87
    p.3; the page image shows the period). Comma-decimal is normalized, never
    silently dropped."""
    return raw.replace(",", ".")


def verify_memo_control(pdf_path, pin, annex_gt_overall, fy2025_gt_overall):
    """Re-extract the pinned memo control table from the memo page text layer
    and check it against the pins and the annex-derived values. Fail closed:
    any disagreement or parse failure => not_verifiable, never a silent pass."""
    out = {"identities": {}, "flags": [], "reextracted": {}}
    try:
        words = extract_text_channel_words(pdf_path, pin["page"])
    except Exception as e:  # noqa: BLE001
        out["identities"]["memo_control_table"] = identity("not_verifiable", f"memo page extraction failed: {e}")
        out["flags"].append(flag("memo_reextraction_failed", str(e)))
        return out
    lines = [" ".join(w["text"] for w in sorted(r, key=xcenter)) for r in cluster_rows(words)]
    found = {}
    prose_total_rx = re.compile(pin["total_prose_regex"]) if pin.get("total_prose_regex") else None
    # D49: pins may declare a source_table (NTA-era BIR/BOC/Other certification
    # table) or be prose-only (IRA-era memo, e.g. LBM 80 p.2: pool total stated
    # in prose + level-of-LGU breakdown table, no collecting-agency source
    # table). Prose-only pins skip MEMO_LINE_RX matching entirely — the
    # level-of-LGU table's TOTAL row must not be mistaken for a source-table
    # TOTAL row.
    has_source_table = pin.get("source_table") is not None
    if has_source_table:
        # D45: per-document memo line regex overrides for scanner-OCR label variants
        # (e.g. LBM 82 p.3 renders "BOC" as "BOG"). Overrides are EXPLICIT pins in
        # the manifest — auditable, never a silent fuzzy match. Any line that
        # matches neither the default nor the override pattern is not re-extracted
        # and the identity is not_verifiable (fail closed).
        line_rx = dict(MEMO_LINE_RX)
        for key, pattern in pin.get("memo_line_rx_overrides", {}).items():
            line_rx[key] = re.compile(pattern)
            out["flags"].append(flag("memo_line_rx_override_applied",
                                      f"{key}: override pattern {pattern!r} (scanner-OCR label variant, explicit pin)"))
        for line in lines:
            for key, rx in line_rx.items():
                if key == "total" and prose_total_rx is not None:
                    continue  # total is declared to come from prose, not a table row
                m = rx.match(line.strip())
                if m:
                    val, status, codes = parse_number(m.group(1))
                    found[key] = {"raw": m.group(1), "value": val, "status": status}
    if prose_total_rx is not None:
        # some memos state the pool total in prose rather than as a table TOTAL
        # row (observed on LBM 87 p.3: '... shall be Php 871,375,199,000');
        # the pin declares the exact prose pattern, re-extraction stays strict
        for line in lines:
            m = prose_total_rx.search(line.strip())
            if m:
                val, status, codes = parse_number(m.group(1))
                found["total"] = {"raw": m.group(1), "value": val, "status": status, "source": "prose"}
                break
    out["reextracted"] = {k: (str(v["value"]) if v["value"] is not None else None) for k, v in found.items()}
    if has_source_table:
        pins = pin["source_table"]
        problems = []
        for key, pinned in pins.items():
            if key not in found or found[key]["value"] is None:
                problems.append(f"{key}: not re-extracted (raw={found.get(key, {}).get('raw')!r})")
            elif found[key]["value"] != Decimal(pinned):
                problems.append(f"{key}: re-extracted {found[key]['value']} != pin {pinned}")
        if problems:
            out["identities"]["memo_control_table"] = identity("not_verifiable", "; ".join(problems))
            out["flags"].append(flag("memo_pin_disagreement", "; ".join(problems)))
            return out
        bir, boc, other, total = (found[k]["value"] for k in ("bir", "boc", "other_agencies_btr", "total"))
        diff = bir + boc + other - total
        out["identities"]["memo_source_table_foots"] = (identity("pass", "BIR+BOC+Other == TOTAL (memo p.%d)" % pin["page"])
                                                        if diff == 0 else identity("fail", f"memo source table diff {diff}", diff))
        if annex_gt_overall is not None:
            d2 = total - annex_gt_overall
            out["identities"]["memo_total_eq_annex_gt"] = (identity("pass", "memo TOTAL == annex GRAND TOTAL overall")
                                                           if d2 == 0 else identity("fail", f"memo TOTAL != annex GT: diff {d2}", d2))
    else:
        # D49: prose-only pin (IRA-era memo structure, e.g. LBM 80 p.2).
        # The pool total is stated in prose; there is no collecting-agency
        # source table. The prose total is arbitrated against the annex GT.
        total = found.get("total", {}).get("value")
        if total is None:
            out["identities"]["memo_control_table"] = identity("not_verifiable", "prose total not re-extracted")
            out["flags"].append(flag("memo_reextraction_failed", "prose total not found on memo page"))
            return out
        if annex_gt_overall is not None:
            d2 = total - annex_gt_overall
            out["identities"]["memo_total_eq_annex_gt"] = (identity("pass", "memo prose TOTAL == annex GRAND TOTAL overall")
                                                           if d2 == 0 else identity("fail", f"memo prose TOTAL != annex GT: diff {d2}", d2))
        out["flags"].append(flag("memo_prose_only_pin",
                                  "pin declares prose total + increase statement only (no source_table); IRA-era memo structure (D49)"))
    # increase statement
    inc_php = inc_pct = None
    for line in lines:
        m = INCREASE_RX.search(line)
        if m:
            v1, s1, _ = parse_number(m.group(1))
            direction = m.group(3)  # "higher" or "lower"
            # A "lower" statement is a DECREASE: the signed change is negative.
            # The pin's increase_stated_php carries the same sign convention.
            inc_php = v1 if (v1 is None or direction == "higher") else -v1
            inc_pct = norm_pct(m.group(2))
            break
    if inc_php is None:
        out["identities"]["memo_increase_statement"] = identity("not_verifiable", "increase statement not re-extracted")
        out["flags"].append(flag("memo_reextraction_failed", "increase statement not found on memo page"))
    else:
        if inc_php != Decimal(pin["increase_stated_php"]):
            out["identities"]["memo_increase_statement"] = identity(
                "not_verifiable", f"re-extracted increase {inc_php} != pin {pin['increase_stated_php']}")
            out["flags"].append(flag("memo_pin_disagreement", "increase statement differs from pin"))
        elif fy2025_gt_overall is not None and annex_gt_overall is not None:
            computed = annex_gt_overall - fy2025_gt_overall
            d3 = computed - inc_php
            pct_ok = abs((computed / fy2025_gt_overall * 100) - Decimal(pin["increase_stated_pct"])) < Decimal("0.005")
            out["identities"]["memo_increase_eq_annex_diff"] = (
                identity("pass", f"annex FY2026-FY2025 diff {format_grouped(computed)} == memo-stated increase; pct {'matches' if pct_ok else 'DIFFERS'} ({pin['increase_stated_pct']}%)")
                if d3 == 0 and pct_ok else
                identity("fail" if d3 != 0 else "not_verifiable",
                         f"annex diff {format_grouped(computed)} vs memo-stated {format_grouped(inc_php)} (diff {d3}); pct match={pct_ok}", d3))
            out["flags"].append(flag("memo_pin_corroborated", "memo pins re-extracted and corroborated by annex diff"))
        else:
            # FY2025 annex grand total is only known after all documents are
            # processed; the diff identity is emitted in cross_document
            # (memo_stated_increase_check). Record the re-extracted statement.
            out["reextracted"]["increase_stated_php"] = str(inc_php)
            out["reextracted"]["increase_stated_pct"] = inc_pct
    return out


# ----------------------------------------------------------- visual pins

def verify_visual_pins(doc_key, manifest, dec_rows, header_stated):
    """Re-check resolved cells against the manifest's independent visual-review
    pins (a direct visual read of the page render, independent of all OCR
    channels). Fail closed: any disagreement or withheld pinned cell raises a
    verification flag; full agreement is recorded as corroborated. Returns
    (out_dict, flags)."""
    pins = manifest.get("visual_review_pins", {}).get(doc_key)
    if not pins:
        return {"checked": False}, []
    flags = []
    comparisons = []
    all_ok = True
    for row_name, row_pins in pins.get("rows", {}).items():
        cells = dec_rows.get(row_name)
        for ci, col in enumerate(COLUMNS):
            pinned = row_pins.get(col)
            if pinned is None:
                continue
            resolved = cells[ci]["value"] if cells else None
            if resolved is None:
                status = "not_verifiable"
                flags.append(flag("visual_pin_not_verifiable",
                                  f"{row_name}.{col}: cell withheld; visual pin {pinned} cannot be corroborated"))
                all_ok = False
            elif resolved != Decimal(pinned):
                status = "disagreement"
                flags.append(flag("visual_pin_disagreement",
                                  f"{row_name}.{col}: resolved {resolved} != visual pin {pinned}"))
                all_ok = False
            else:
                status = "corroborated"
            comparisons.append({"row": row_name, "column": col, "pinned": str(pinned),
                                "resolved": (str(resolved) if resolved is not None else None),
                                "status": status})
    hp = pins.get("header_stated_total")
    if hp is not None:
        if header_stated is None:
            comparisons.append({"row": "HEADER", "column": "stated_total", "pinned": str(hp),
                                "resolved": None, "status": "not_verifiable"})
            flags.append(flag("visual_pin_not_verifiable",
                              f"header stated total withheld; visual pin {hp} cannot be corroborated"))
            all_ok = False
        elif header_stated != Decimal(hp):
            comparisons.append({"row": "HEADER", "column": "stated_total", "pinned": str(hp),
                                "resolved": str(header_stated), "status": "disagreement"})
            flags.append(flag("visual_pin_disagreement",
                              f"header stated {header_stated} != visual pin {hp}"))
            all_ok = False
        else:
            comparisons.append({"row": "HEADER", "column": "stated_total", "pinned": str(hp),
                                "resolved": str(header_stated), "status": "corroborated"})
    if all_ok:
        flags.append(flag("visual_pin_corroborated",
                          f"all {len(comparisons)} pinned cells match the independent visual read of the page render"))
    out = {"checked": True, "method": pins.get("method"), "reviewed_utc": pins.get("reviewed_utc"),
           "all_corroborated": all_ok, "comparisons": comparisons}
    return out, flags


# ------------------------------------------------------------------ driver

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def process_document(doc, manifest, data_dir, skip_ocr):
    key = doc["key"]
    pdf_path = data_dir / doc["file"]
    result = {
        "key": key, "lbm_number": doc["lbm_number"], "role": doc["role"],
        "fiscal_year": doc["fiscal_year"], "memo_date": doc["memo_date"],
        "source": {"article_url": doc["article_url"], "pdf_url": doc["pdf_url"],
                   "file": doc["file"], "sha256_pin": doc["sha256"], "bytes_pin": doc["bytes"],
                   "annex_page": doc["annex_page"], "retrieved_utc": doc["retrieved_utc"]},
        "flags": [], "status": "REVIEW",
    }
    if not pdf_path.exists():
        result["flags"].append(flag("pin_mismatch", f"file missing: {pdf_path}"))
        result["status"] = "FAIL"
        return result, None
    actual_sha = sha256_file(pdf_path)
    actual_bytes = pdf_path.stat().st_size
    result["source"]["sha256_observed"] = actual_sha
    result["source"]["bytes_observed"] = actual_bytes
    if actual_sha != doc["sha256"] or actual_bytes != doc["bytes"]:
        result["flags"].append(flag("pin_mismatch",
                                    f"sha256/bytes mismatch: observed {actual_sha}/{actual_bytes}"))
        result["status"] = "FAIL"
        return result, None
    result["pin_verified"] = True
    result["pdf_metadata"] = pdfinfo_meta(pdf_path)

    expected_regions = manifest[doc["expected_regions"]]
    page = doc["annex_page"]

    # per-document channel configuration (D33): default ["text","ocr"];
    # pure-image scans configure ["ocr","ocr_b"] (two tesseract renderings).
    channel_names = list(doc.get("channels") or DEFAULT_CHANNELS)
    channels = {}
    for cname in channel_names:
        if cname == "text":
            words = extract_text_channel_words(pdf_path, page)
            channels["text"] = assemble_channel_table(words, expected_regions)
        elif cname in OCR_CHANNELS:
            if skip_ocr:
                continue
            dpi, psm, cache_tmpl = OCR_CHANNELS[cname]
            cache = data_dir / cache_tmpl.format(key=key)
            words, cached = extract_ocr_channel_words(pdf_path, page, cache, dpi=dpi, psm=psm)
            if cached:
                result["flags"].append(flag("ocr_cache_used", str(cache.name)))
            channels[cname] = assemble_channel_table(words, expected_regions)
        else:
            result["flags"].append(flag("pin_mismatch", f"unknown channel {cname!r} configured for {key}"))
            result["status"] = "FAIL"
            return result, None
    if not channels:
        result["flags"].append(flag("pin_mismatch", f"no channels available for {key} (skip_ocr with OCR-only config)"))
        result["status"] = "FAIL"
        return result, None
    if "text" not in channels:
        result["flags"].append(flag("text_layer_absent",
                                    "no embedded text layer channel configured/available (pure image scan); extraction relies on OCR renderings only"))
        ocr_only = [c for c in channels if c in OCR_CHANNELS]
        if len(ocr_only) >= 2:
            result["flags"].append(flag("ocr_dual_render_reduced_independence",
                                        f"channels {ocr_only} are both tesseract renderings (same engine, different dpi/psm); independence reduced vs text-layer+OCR — see source_characterization.channel_independence_note"))
    result["channels_configured"] = channel_names
    for cname, table in channels.items():
        for f in table["flags"]:
            result["flags"].append(flag(f["code"], f"[{cname}] {f['detail']}"))

    # header stated total from each channel's header lines (try every NTA line;
    # prefer a line that yields a value)
    header_parsed = {}
    for cname, table in channels.items():
        attempts = []
        for line in table["header_lines"]:
            # D46: accept both NTA (post-Mandanas) and IRA (pre-Mandanas,
            # LBM 80 FY2021) terminology in the header line filter
            if "NTA" not in line.upper() and "IRA" not in line.upper():
                continue
            value, rule, raw, codes = parse_header_stated_total(line)
            attempts.append({"value": value, "rule": rule, "raw": raw, "codes": codes})
        ok = [a for a in attempts if a["value"] is not None]
        if ok:
            header_parsed[cname] = ok[0]
        elif attempts:
            header_parsed[cname] = attempts[0]
    header_stated, header_rule, header_raw, header_codes = None, None, None, []
    header_conflict = False
    resolved_headers = [(c, a) for c, a in header_parsed.items() if a["value"] is not None]
    if len(resolved_headers) >= 2:
        values = {a["value"] for _, a in resolved_headers}
        if len(values) == 1:
            first_c, first = resolved_headers[0]
            header_stated, header_rule, header_raw = first["value"], first["rule"], first["raw"]
            codes = set()
            for _, a in resolved_headers:
                codes.update(a["codes"])
            header_codes = sorted(codes)
        else:
            header_conflict = True
            detail = "; ".join(f"{c} {a['value']} (raw {a['raw']!r})" for c, a in resolved_headers)
            result["flags"].append(flag("header_channel_conflict", detail))
    elif len(resolved_headers) == 1:
        c, pick = resolved_headers[0]
        header_stated, header_rule, header_raw, header_codes = pick["value"], pick["rule"], pick["raw"], pick["codes"]
        result["flags"].append(flag("single_channel_cell", f"header stated total resolved from one channel only ({c})"))
    if header_stated is None and not header_conflict:
        result["flags"].append(flag("header_unparsed",
                                    f"no channel parsed a stated total; text header lines: {channels['text']['header_lines'][:4]}"))
    for code in header_codes:
        result["flags"].append(flag(code, f"header raw: {header_raw!r} rule: {header_rule}"))
    result["header"] = {"raw_line": header_raw,
                        "stated_total": (str(header_stated) if header_stated is not None else None),
                        "parse_rule": header_rule}

    # cell resolution across trusted channels
    trusted = {c: t for c, t in channels.items() if t["trusted"]}
    rows_by_name = {}
    all_names = list(expected_regions) + [GRAND_TOTAL]
    for name in all_names:
        per_channel = {}
        for cname, table in trusted.items():
            for row in table["rows"]:
                if row["name_canonical"] == name:
                    per_channel[cname] = row
                    break
        cells = []
        for ci in range(5):
            vals = {}
            for cname, row in per_channel.items():
                cell = row["cells"][ci]
                vals[cname] = cell
            resolved, provenance, codes, raws = None, None, [], {}
            present = {c: v for c, v in vals.items() if v["value"] is not None}
            if len(present) >= 2:
                values = {c: v["value"] for c, v in present.items()}
                if len(set(values.values())) == 1:
                    resolved = next(iter(values.values()))
                    provenance = "dual_channel_agreement"
                    raws = {c: v["raw"] for c, v in present.items()}
                    for c, v in present.items():
                        codes.extend(v["codes"])
                else:
                    codes.append("channel_conflict_cell_withheld")
                    raws = {c: v["raw"] for c, v in vals.items()}
            elif len(present) == 1:
                cname, cell = next(iter(present.items()))
                resolved = cell["value"]
                provenance = f"single_channel_{cname}"
                codes.append("single_channel_cell")
                codes.extend(cell["codes"])
                raws = {cname: cell["raw"]}
                # record why the other channel(s) did not resolve
                for c, v in vals.items():
                    if c not in present:
                        codes.extend(v["codes"])
                        raws[c] = v["raw"]
            else:
                codes.append("unparseable_token_withheld")
                for c, v in vals.items():
                    codes.extend(v["codes"])
                    raws[c] = v["raw"]
            cells.append({"column": COLUMNS[ci], "value": (str(resolved) if resolved is not None else None),
                          "provenance": provenance, "raw_by_channel": raws, "codes": sorted(set(codes))})
        rows_by_name[name] = {"cells": cells,
                              "present_in": sorted(per_channel.keys()),
                              "name_observed": {c: r["name_raw"] for c, r in per_channel.items()}}
        if len(per_channel) < len(trusted):
            missing_in = sorted(set(trusted.keys()) - set(per_channel.keys()))
            result["flags"].append(flag("row_missing_in_channel", f"{name}: missing in {missing_in}"))

    # decimal view for identities
    dec_rows = {n: [{"value": (Decimal(c["value"]) if c["value"] is not None else None)} for c in r["cells"]]
                for n, r in rows_by_name.items()}
    idents = compute_identities(dec_rows, expected_regions, header_stated)
    # D35 fail-closed hardening: withhold suspect single-channel cells inside
    # identity-failing rows/columns, recompute, preserve the original failure
    idents = withhold_identity_suspects(result, rows_by_name, dec_rows, expected_regions, idents, header_stated)
    result["identities"] = idents
    result["rows"] = [{"region": n, **rows_by_name[n]} for n in all_names if n in rows_by_name]

    # independent visual-review pins (D33): re-check resolved cells against the
    # manifest's direct visual read of the page render; fail closed on any
    # disagreement or withheld pinned cell
    visual_out, visual_flags = verify_visual_pins(key, manifest, dec_rows, header_stated)
    if visual_out.get("checked"):
        result["visual_review"] = visual_out
        for f in visual_flags:
            result["flags"].append(f)

    # memo control (pinned docs only)
    memo_out = None
    if key in manifest.get("memo_control_pins", {}):
        pin = manifest["memo_control_pins"][key]
        gt_overall = None
        if GRAND_TOTAL in dec_rows and dec_rows[GRAND_TOTAL][4]["value"] is not None:
            gt_overall = dec_rows[GRAND_TOTAL][4]["value"]
        memo_out = verify_memo_control(pdf_path, pin, gt_overall, None)  # fy2025 diff done cross-doc
        result["memo_control"] = memo_out
        for f in memo_out["flags"]:
            result["flags"].append(f)
        for iname, iv in memo_out["identities"].items():
            result["identities"]["memo:" + iname] = iv

    # status (flags deduped by (code, detail) first)
    seen = set()
    deduped = []
    for f in result["flags"]:
        k = (f["code"], f["detail"])
        if k not in seen:
            seen.add(k)
            deduped.append(f)
    result["flags"] = deduped
    statuses = [iv["status"] for iv in result["identities"].values()]
    verif_flags = [f for f in result["flags"] if f["severity"] == "verification"]
    withheld = sum(1 for n in all_names if n in rows_by_name
                   for c in rows_by_name[n]["cells"] if c["value"] is None)
    result["withheld_cell_count"] = withheld
    if "fail" in statuses:
        result["status"] = "FAIL"
    elif withheld or "not_verifiable" in statuses or verif_flags:
        result["status"] = "REVIEW"
    else:
        result["status"] = "PASS"
    return result, dec_rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default=str(Path(__file__).with_name("dbm-nta-source-manifest.json")))
    ap.add_argument("--skip-ocr", action="store_true")
    ap.add_argument("--doc", default=None, help="process a single document key (dev)")
    args = ap.parse_args()

    data_dir = Path(args.data_dir)
    manifest = json.loads(Path(args.manifest).read_text())
    docs = manifest["documents"]
    if args.doc:
        docs = [d for d in docs if d["key"] == args.doc]
        if not docs:
            print(f"unknown doc key {args.doc}", file=sys.stderr)
            return 2

    artifact = {
        "artifact": "dbm-nta-regional-shares",
        "generator": GENERATOR,
        "scope_note": ("Posted DBM LBM Annex A tables carry region x LGU-level AGGREGATES only; "
                       "per-LGU shares are NOT published in these documents (open item D30). "
                       "No cross-LGU comparison is made or implied. Values are observations from "
                       "scanner-product PDFs extracted via dual-channel position-aware OCR with "
                       "strict parsing and identity arbiters; withheld cells are null, never zero."),
        "source_characterization": manifest["source_characterization"],
        "documents": {},
        "cross_document": {},
        "status": "REVIEW",
    }
    dec_by_doc = {}
    for doc in docs:
        print(f"[dbm-nta] processing {doc['key']} (annex page {doc['annex_page']})...", file=sys.stderr)
        result, dec_rows = process_document(doc, manifest, data_dir, args.skip_ocr)
        artifact["documents"][doc["key"]] = result
        dec_by_doc[doc["key"]] = dec_rows
        print(f"[dbm-nta]   status={result['status']} withheld={result.get('withheld_cell_count')} "
              f"flags={len(result['flags'])}", file=sys.stderr)

    # ---- cross-document checks
    cross = {}
    fy2026_keys = [d["key"] for d in manifest["documents"] if d["fiscal_year"] == 2026 and d["key"] in dec_by_doc]
    gt_rows = {}
    for k in fy2026_keys:
        rows = dec_by_doc[k]
        if rows and GRAND_TOTAL in rows and all(c["value"] is not None for c in rows[GRAND_TOTAL]):
            gt_rows[k] = [c["value"] for c in rows[GRAND_TOTAL]]
    if len(gt_rows) >= 2:
        base_key = next(iter(gt_rows))
        base = gt_rows[base_key]
        diffs = {k: [str(a - b) for a, b in zip(vals, base)] for k, vals in gt_rows.items() if vals != base}
        cross["fy2026_grand_total_row_invariance"] = {
            "status": "pass" if not diffs else "fail",
            "detail": (f"GRAND TOTAL rows identical across {sorted(gt_rows)}" if not diffs
                       else f"GRAND TOTAL row diffs vs {base_key}: {diffs}"),
            "grand_total_rows": {k: [str(v) for v in vals] for k, vals in gt_rows.items()},
        }
        if diffs:
            artifact["documents"][base_key]["flags"].append(
                flag("cross_doc_grand_total_differs", str(diffs)))
    # Region I cities chain (Batac is a Region I city; regional aggregate only)
    chain = {}
    for d in manifest["documents"]:
        k = d["key"]
        if k not in artifact["documents"]:
            continue
        for row in artifact["documents"][k].get("rows", []):
            if row["region"] == "REGION I":
                cell = row["cells"][1]
                chain[k] = {"fiscal_year": d["fiscal_year"], "role": d["role"],
                            "region1_cities": cell["value"], "provenance": cell["provenance"]}
    cross["region1_cities_chain"] = chain
    # Region I full-row chain (all five columns; regional aggregates only)
    row_chain = {}
    for d in manifest["documents"]:
        k = d["key"]
        if k not in artifact["documents"]:
            continue
        for row in artifact["documents"][k].get("rows", []):
            if row["region"] == "REGION I":
                row_chain[k] = {"fiscal_year": d["fiscal_year"], "role": d["role"],
                                "cells": {c["column"]: {"value": c["value"], "provenance": c["provenance"]}
                                          for c in row["cells"]}}
    cross["region1_row_chain"] = row_chain
    # consecutive-fiscal-year GRAND TOTAL pool diffs (observation). For each
    # fiscal year the LAST document in manifest order with a resolved GT overall
    # cell is taken as that year's final shares; diffs between consecutive years
    # are recorded exactly. No memo-stated increase pin exists for these pairs
    # (memo_control_pins covers only the pairs it names), so these are
    # observations, never silent passes.
    gt_by_fy = {}
    for d in manifest["documents"]:
        k = d["key"]
        rows = dec_by_doc.get(k)
        if rows and GRAND_TOTAL in rows and rows[GRAND_TOTAL][4]["value"] is not None:
            gt_by_fy[d["fiscal_year"]] = (k, rows[GRAND_TOTAL][4]["value"])
    pool_diffs = {}
    fys = sorted(gt_by_fy)
    memo_increases = {str(pin.get("increase_stated_php")): k
                      for k, pin in manifest.get("memo_control_pins", {}).items()
                      if pin.get("increase_stated_php") is not None}
    for y1, y2 in zip(fys, fys[1:]):
        k1, v1 = gt_by_fy[y1]
        k2, v2 = gt_by_fy[y2]
        diff = v2 - v1
        entry = {
            "status": "observation",
            "from_document": k1, "to_document": k2,
            "gt_overall_from": str(v1), "gt_overall_to": str(v2),
            "diff": str(diff),
        }
        if str(diff) in memo_increases:
            entry["memo_corroborated"] = (f"diff equals the memo-stated increase pinned under "
                                          f"{memo_increases[str(diff)]} (see memo_stated_increase_check)")
        else:
            entry["note"] = ("annex-derived grand-total pool diff between consecutive fiscal years' "
                             "final shares; no memo-stated increase pin declared for this pair")
        pool_diffs[f"{y1}_to_{y2}"] = entry
    if pool_diffs:
        cross["consecutive_fy_pool_diffs"] = pool_diffs
    # final-per-FY grand totals: the LAST document in manifest order per fiscal
    # year with a resolved GT overall cell is that year's FINAL shares document
    final_gt_by_fy = {}
    for d in manifest["documents"]:
        k = d["key"]
        rows = dec_by_doc.get(k)
        if rows and GRAND_TOTAL in rows and rows[GRAND_TOTAL][4]["value"] is not None:
            final_gt_by_fy[d["fiscal_year"]] = (k, rows[GRAND_TOTAL][4]["value"])
    # FY2026 documents minus FY2025 final GT (backward-compatible key)
    if 2025 in final_gt_by_fy and gt_rows:
        k25, gt25 = final_gt_by_fy[2025]
        for k, vals in gt_rows.items():
            diff = vals[4] - gt25
            cross.setdefault("fy2026_minus_fy2025_pool_diff", {})[k] = str(diff)
    # generalized memo-stated increase checks (D33): for every memo_control_pin
    # carrying an increase statement, computed = pin document's annex GT overall
    # minus the PREVIOUS fiscal year's final GT overall. Fail closed: an
    # unresolved side is not_verifiable, never a silent pass.
    increase_checks = {}
    for k, pin in manifest.get("memo_control_pins", {}).items():
        if pin.get("increase_stated_php") is None:
            continue
        doc = next((d for d in manifest["documents"] if d["key"] == k), None)
        if doc is None:
            continue
        fy = doc["fiscal_year"]
        rows = dec_by_doc.get(k)
        gt_k = rows[GRAND_TOTAL][4]["value"] if (rows and GRAND_TOTAL in rows) else None
        prev = final_gt_by_fy.get(fy - 1)
        entry = {"pin_document": k, "fiscal_year": fy,
                 "memo_stated": str(pin["increase_stated_php"])}
        if gt_k is None:
            entry["status"] = "not_verifiable"
            entry["detail"] = "pin document annex GT overall unresolved"
        elif prev is None:
            entry["status"] = "not_verifiable"
            entry["detail"] = f"no resolved final GT overall for FY{fy - 1}"
            # derived observation (labeled): the memo-stated increase implies a
            # prior-FY pool total; a future FY{fy-1} document can be checked
            # against it. Never presented as an official total of that year.
            entry["implied_prior_fy_gt_overall"] = str(gt_k - Decimal(pin["increase_stated_php"]))
            entry["implied_note"] = (f"derived observation: pin document GT overall minus the memo-stated increase; "
                                     f"a future FY{fy - 1} document can be checked against this value — "
                                     f"not an official FY{fy - 1} total")
        else:
            kprev, gt_prev = prev
            computed = gt_k - gt_prev
            entry.update({"baseline_document": kprev, "baseline_fiscal_year": fy - 1,
                          "computed_annex_diff": str(computed),
                          "status": "pass" if computed == Decimal(pin["increase_stated_php"]) else "fail"})
        increase_checks[k] = entry
    if increase_checks:
        cross["memo_stated_increase_checks_by_document"] = increase_checks
        # backward-compatible singular key: the FY2026 pin entry
        for k, entry in increase_checks.items():
            if entry.get("fiscal_year") == 2026 and "computed_annex_diff" in entry:
                cross["memo_stated_increase_check"] = {
                    "computed_annex_diff": entry["computed_annex_diff"],
                    "memo_stated": entry["memo_stated"],
                    "status": entry["status"],
                }
    artifact["cross_document"] = cross

    order = {"PASS": 0, "REVIEW": 1, "FAIL": 2}
    worst = max((artifact["documents"][k]["status"] for k in artifact["documents"]), key=lambda s: order[s], default="REVIEW")
    artifact["status"] = worst
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(artifact, indent=2) + "\n")
    print(f"[dbm-nta] artifact status={worst} -> {out_path}", file=sys.stderr)
    return 0 if worst == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
