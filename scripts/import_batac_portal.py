#!/usr/bin/env python3
"""scripts/import_batac_portal.py v0.2.0 — Batac procurement portal thin slice.

Reads immutable local snapshots (WP-JSON post JSON + signed PDFs) pinned in
scripts/batac-portal-source-manifest.json, verifies every SHA-256/byte pin,
extracts structured fields with page-image OCR as the PRIMARY channel and the
embedded PDF text layer as a tripwire-gated cross-check, validates accounting
identities, and emits a fail-closed JSON artifact.

Implements the binding design rules of docs/decisions.md D27:
(1) immutable snapshots + reviewed manifest pins, exact match required;
(2) image OCR primary, embedded text layer cross-check only, gated by a
    mirror/garble dictionary-score tripwire;
(3) an AMOUNT publishes only on two-channel agreement, or on single-channel
    OCR validated by accounting identities (words == digits, qty x unit ==
    line amount, sum of lines == total) with the tripwire state recorded —
    anything else is null with an actionable reason;
(4) observation vs inference kept distinct; this artifact NEVER resolves,
    merges, or re-opens any PhilGEPS reconciliation gate;
(5) the artifact carries structured derived fields + URL/hash provenance
    only — never PDFs, page images, signatory names, or full page text;
(6) independent re-derivation via a second OCR configuration is the job of
    scripts/verify_batac_portal_independent.py (must agree, else fail).

Field publication policy (per field, per trusted channel parse results):
  - two trusted channels, same normalized value  -> published
    "two_channel_agreement"
  - two trusted channels, different values        -> WITHHELD "channel_conflict"
  - two trusted channels, one fails to parse       -> published from the parsing
    channel as "single_channel_observation" with review_flag
    "channel_parse_asymmetry" and the failed raw recorded (amounts are the
    exception: asymmetry on an amount -> WITHHELD "channel_parse_asymmetry")
  - one trusted channel (other untrusted/none)    -> published
    "single_channel_observation"; amounts additionally require identities ->
    "single_channel_with_identities", else WITHHELD
  - no trusted channel parses                     -> WITHHELD
    "unparseable_in_all_channels"
  - handwritten fields (PO numbers, conforme dates) are never OCR-parsed ->
    WITHHELD "handwritten_field_illegible"

Exit codes: 0 = PASS (nothing withheld, no review flags, no conflicts);
2 = REVIEW/FAIL (artifact still written; every withheld field named with its
reason and recorded channel values); 1 = usage/IO/pin error (fail loudly, no
artifact written).

Usage:
  python scripts/import_batac_portal.py --data-dir /tmp/batac-portal-raw \
      --out rise-frontend/public/data/batac-portal-awards.json
  python scripts/import_batac_portal.py --data-dir /tmp/batac-portal-raw \
      --out /tmp/portal.json --skip-ocr   # re-use cached OCR text in data dir
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

SCRIPT_VERSION = "0.2.0"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = Path(__file__).resolve().parent / "batac-portal-source-manifest.json"
DEFAULT_OUT = ROOT / "rise-frontend" / "public" / "data" / "batac-portal-awards.json"

# Primary OCR configuration (proven on the genuine documents, D27).
OCR_DPI = 200
OCR_PSM = "4"

# Tripwire thresholds (D27 probing): forward dictionary score below this, or a
# reversed score beating the forward score by this margin, marks the embedded
# text layer UNTRUSTED (mirrored/garbled) and excludes it from cross-checks.
TRIPWIRE_MIN_FORWARD = 0.25
TRIPWIRE_REVERSE_MARGIN = 0.15

DICTIONARY = set(
    "republic philippines province ilocos norte city batac office mayor notice award "
    "purchase order proceed supplier address date mode procurement emergency price pesos "
    "total amount words only bags cans rice sardines corned beef well milled grams trading "
    "corporation company the and of for to in is hereby accepted quoted submitted october "
    "sign conforme representative owner authorized very truly yours gentlemen please "
    "furnish following articles subject terms conditions contained herein item qty unit "
    "description cost delivery payment penalty delay bag can sardine beef million thousand "
    "hundred eleven five six seventy annex".split()
)

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
    "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8,
    "sep": 9, "sept": 9, "oct": 10, "nov": 11, "dec": 12,
}

NUMBER_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
    "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
    "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
SCALE_WORDS = {"hundred": 100, "thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
WORDS_NOISE = {"pesos", "peso", "only", "php", "and", "of", "the", "amount", "total"}

AMOUNT_RE = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{2}")
# Legal-suffix-anchored company name. NOTE: 'TRADING' is deliberately NOT a
# suffix — it appears inside names ('NEW JAVIER TRADING CORPORATION') and
# anchoring on it would truncate the name.
COMPANY_SUFFIX_RE = re.compile(
    r"([A-Z0-9][A-Z0-9 ,.&'\-]*?(?:CORPORATION|COMPANY|INCORPORATED|INC|ENTERPRISES))\b"
)
QUOTED_TITLE_RE = re.compile(r"\"([^\"]{10,200})\"")


# ---------------------------------------------------------------------------
# Pure core: tripwire, parsers, channel reconciliation, identities.
# All functions here are pure and unit-testable without OCR subprocesses.
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def words_of(text: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[A-Za-z]{3,}", text)]


def dictionary_score(ws: list[str]) -> float:
    if not ws:
        return 0.0
    return sum(1 for w in ws if w in DICTIONARY) / len(ws)


def classify_text_layer(text: str) -> dict:
    """Mirror/garble tripwire for the embedded PDF text layer (D27 rule 2).

    Returns the tripwire state recorded in the artifact. 'ok' means the layer
    may serve as a cross-check channel; 'mirrored'/'garbled' exclude it.
    A passing score never makes a layer sufficient for amounts (D27).
    """
    fwd = words_of(text)
    rev_word = words_of(" ".join(w[::-1] for w in fwd))
    rev_line = words_of(text[::-1])
    sf = dictionary_score(fwd)
    sr = max(dictionary_score(rev_word), dictionary_score(rev_line))
    if sr > sf + TRIPWIRE_REVERSE_MARGIN and sr > TRIPWIRE_MIN_FORWARD:
        status = "mirrored"
    elif sf >= TRIPWIRE_MIN_FORWARD:
        status = "ok"
    else:
        status = "garbled"
    return {
        "status": status,
        "forward_score": round(sf, 4),
        "reverse_score": round(sr, 4),
        "trusted": status == "ok",
        "note": "dictionary-score tripwire (D27); a passing score never suffices for amounts",
    }


def parse_amount(token: str) -> Decimal | None:
    """Strict amount token -> Decimal; None when malformed.

    Accepts plain integers ('100'), comma-grouped ('21,000') and decimals
    ('530.00', '11,130,000.00'); rejects bad grouping ('11,130,00.00'),
    fractions ('1/10') and non-numeric tokens. find_amounts() still uses the
    stricter AMOUNT_RE for scanning, so stray integers (years, item numbers)
    are never picked up as amounts.
    """
    token = token.strip()
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?", token):
        return None
    try:
        return Decimal(token.replace(",", ""))
    except InvalidOperation:
        return None


def find_amounts(text: str) -> list[Decimal]:
    out = []
    for m in AMOUNT_RE.finditer(text):
        value = parse_amount(m.group(0))
        if value is not None:
            out.append(value)
    return out


def words_to_number(text: str) -> int | None:
    """Strict English amount-in-words -> int; None on any unknown/ambiguous token.

    Accepts e.g. 'ELEVEN MILLION ONE HUNDRED THIRTY THOUSAND PESOS' and
    'Five Million Six Hundred Seventy Thousand Pesos Only'. Rejects garbled
    OCR ('Fin MiNion Sill Hundr.d ...') — fail closed.
    """
    tokens = [t.lower() for t in re.findall(r"[A-Za-z]+", text)]
    tokens = [t for t in tokens if t not in WORDS_NOISE]
    if not tokens:
        return None
    total = 0
    group = 0
    last_digit: int | None = None
    seen_any = False
    for tok in tokens:
        if tok in NUMBER_WORDS:
            value = NUMBER_WORDS[tok]
            if value >= 20 and last_digit is not None and 1 <= last_digit <= 9 and group == last_digit:
                # 'twenty one' style: group currently holds the tens word
                group = group + value
            else:
                group = group + value
            last_digit = value if value < 10 else None
            seen_any = True
        elif tok == "hundred":
            if last_digit is None or not (1 <= last_digit <= 9):
                return None
            group = (group - last_digit) + last_digit * 100
            last_digit = None
            seen_any = True
        elif tok in ("thousand", "million", "billion"):
            if group <= 0:
                return None
            total += group * SCALE_WORDS[tok]
            group = 0
            last_digit = None
            seen_any = True
        else:
            return None  # unknown token -> fail closed
    if not seen_any:
        return None
    return total + group


def parse_date(text: str) -> str | None:
    """Strict date parse -> ISO 'YYYY-MM-DD'; None when ambiguous/garbled.

    Accepts 'OCT 02 2024', 'October 2, 2024', 'October 1 2024'.
    Rejects 'OCT O 2 2014' (ambiguous day token), 'October 2, 202'' (truncated
    year), 'orT 02 202' (garbled month/year) — fail closed.
    """
    m = re.search(
        r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*,?\s+(\d{4})\b", text)
    if not m:
        return None
    month_raw, day_raw, year_raw = m.group(1).lower().rstrip("."), m.group(2), m.group(3)
    month = MONTHS.get(month_raw)
    if month is None:
        return None
    day = int(day_raw)
    year = int(year_raw)
    if not (1 <= day <= 31 and 1900 <= year <= 2100):
        return None
    try:
        import datetime
        return datetime.date(year, month, day).isoformat()
    except ValueError:
        return None


def normalize_text(value: str) -> str:
    """Normalization core for cross-channel comparison of text fields."""
    value = value.upper()
    value = re.sub(r"[^A-Z0-9]+", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def strip_trailing_annotation(description: str) -> str:
    """Remove trailing handwritten-annotation garbage after ' - ' or '•'.

    The removed raw text is always recorded in channel observations; this
    normalization is named in the field metadata (transparent inference).
    """
    for sep in (" - ", " • ", " •"):
        if sep in description:
            description = description.split(sep)[0]
    return description.strip(" |•\t")


def parse_company_name(text: str) -> tuple[str | None, str | None]:
    """Extract a company name ending at a legal suffix; returns (name, raw_line)."""
    for line in text.splitlines():
        m = COMPANY_SUFFIX_RE.search(line.upper())
        if m:
            return m.group(1).strip(), line.strip()
    return None, None


def parse_labeled_value(text: str, label_pattern: str, cut_pattern: str | None = None) -> tuple[str | None, str | None]:
    """Parse 'Label: value' (or 'Label. value') inline on ONE line.

    The separator (: or .) is MANDATORY and the value must contain an
    alphanumeric — a bare 'Address:' label line therefore does not match
    (and cannot capture the separator itself or the next line).
    """
    m = re.search(label_pattern + r"[ \t]*[:.][ \t]*([^\n]*[A-Za-z0-9][^\n]*)", text, re.IGNORECASE)
    if not m:
        return None, None
    raw = m.group(0).strip()
    value = m.group(1).strip()
    if cut_pattern:
        cut = re.split(cut_pattern, value, maxsplit=1, flags=re.IGNORECASE)
        value = cut[0].strip()
    return (value or None), raw


def parse_quoted_title(text: str) -> tuple[str | None, str | None]:
    m = QUOTED_TITLE_RE.search(text)
    if not m:
        return None, None
    return m.group(1).strip(), m.group(0)


def parse_date_after_heading(text: str, heading_pattern: str) -> tuple[str | None, str | None]:
    """Find the document date in up to 3 lines after a heading.

    Returns (iso_date_or_None, raw_line_or_None). The first line that parses
    strictly wins; if none parses, the raw of the first date-ish candidate
    (contains a month name or a 4-digit year) is recorded for review.
    """
    m = re.search(heading_pattern, text, re.IGNORECASE)
    if not m:
        return None, None
    rest = text[m.end():]
    lines = [ln for ln in rest.splitlines()[:4]]
    candidates = [ln.strip() for ln in lines if ln.strip()]
    first_raw = None
    for cand in candidates[:3]:
        parsed = parse_date(cand)
        if parsed:
            return parsed, cand
        if first_raw is None and (re.search(r"\d{4}", cand) or
                                  any(mn in cand.lower() for mn in MONTHS)):
            first_raw = cand
    return None, first_raw


def parse_noa(text: str) -> dict:
    """Parse a Notice of Award OCR text into raw field candidates."""
    fields: dict[str, tuple[str | None, str | None]] = {}
    date_value, date_raw = parse_date_after_heading(text, r"NOTICE OF AWARD")
    fields["doc_date"] = (date_value, date_raw)
    supplier, supplier_raw = parse_company_name(text)
    fields["supplier"] = (supplier, supplier_raw)
    # Address: all-caps lines immediately after the supplier line.
    address = None
    address_raw = None
    if supplier_raw:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == supplier_raw and i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if nxt and re.fullmatch(r"[A-Z0-9 ,.&'\-]+", nxt) and "CORPORATION" not in nxt.upper():
                    address, address_raw = nxt, nxt
                break
    fields["supplier_address"] = (address, address_raw)
    # Quote date: 'submitted quote on <date>'.
    q = re.search(r"submitted quote on\s+([^,\n]+)", text, re.IGNORECASE)
    quote_raw = q.group(1).strip() if q else None
    fields["quote_date"] = (parse_date(quote_raw) if quote_raw else None, quote_raw)
    title, title_raw = parse_quoted_title(text)
    fields["program_title"] = (title, title_raw)
    # Total: digits near 'total quoted price', words before '(Php'.
    digits = None
    digits_raw = None
    m = re.search(r"total\s+quoted\s+price\s+of\s+(.+?)\(?(?:Php|PHP)?\s*\(?((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})\)?", text, re.IGNORECASE | re.DOTALL)
    if m:
        words_raw = m.group(1).strip()
        digits_raw = m.group(2)
        digits = parse_amount(digits_raw)
        fields["total_amount_words"] = (words_to_number(words_raw), words_raw)
    else:
        fields["total_amount_words"] = (None, None)
    fields["total_amount_digits"] = (digits, digits_raw)
    return fields


def parse_po(text: str) -> dict:
    """Parse a Purchase Order (ANNEX 29) OCR text into raw field candidates."""
    fields: dict[str, tuple[str | None, str | None]] = {}
    supplier, supplier_raw = parse_company_name(text)
    fields["supplier"] = (supplier, supplier_raw)
    address, address_raw = parse_labeled_value(text, r"Address", r"\s+Date\s*[:.]")
    if address is None and supplier_raw:
        # Text-layer layout: value lines precede the labels.
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == supplier_raw and i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if nxt and re.fullmatch(r"[A-Z0-9 ,.&'\-]+", nxt):
                    address, address_raw = nxt, nxt
                break
    fields["supplier_address"] = (address, address_raw)
    # PO date: first 'Date:' after the supplier/address block; PR date: second.
    date_matches = list(re.finditer(r"Date\s*[:.]?\s*([A-Za-z]+ \d{1,2},? \d{4})", text))
    po_date_raw = date_matches[0].group(1) if len(date_matches) >= 1 else None
    pr_date_raw = date_matches[1].group(1) if len(date_matches) >= 2 else None
    fields["po_date"] = (parse_date(po_date_raw) if po_date_raw else None, po_date_raw)
    fields["pr_date"] = (parse_date(pr_date_raw) if pr_date_raw else None, pr_date_raw)
    mode, mode_raw = parse_labeled_value(text, r"Mode of Procurement")
    fields["mode_of_procurement"] = (mode, mode_raw)
    # po_number is handwritten on the genuine documents: never OCR-parsed.
    fields["po_number"] = (None, None)
    # Line items: 'item_no qty UNIT description unit_cost amount', tolerating
    # pipe table artifacts ('|') between columns as OCR'd from ruled tables.
    items = []
    for line in text.splitlines():
        m = re.match(
            r"\s*\|?\s*(\d{1,2})\s*\|?\s*([\d,]+)\s*\|?\s*([A-Z]+)\s*\|?\s*(.+?)\s+([\d,]+\.\d{2})\s*\|?\s*([\d,]+\.\d{2})\s*\|?\s*$",
            line)
        if m:
            qty = parse_amount(m.group(2))
            unit_cost = parse_amount(m.group(5))
            amount = parse_amount(m.group(6))
            if qty is None or unit_cost is None or amount is None:
                continue
            items.append({
                "item_no": m.group(1),
                "qty": qty,
                "unit": m.group(3),
                "description_raw": m.group(4).strip(),
                "unit_cost": unit_cost,
                "amount": amount,
                "raw_line": line.strip(),
            })
    fields["line_items"] = (items, None)
    # Total: anchor on 'AMOUNT IN WORDS' (the genuine text layer garbles the
    # word TOTAL to 'TOTAi.'), then read a window of following text. The words
    # may precede the digits (image OCR layout) or follow them (text-layer
    # column layout): try the segments before the first amount and after the
    # last amount; exactly one parsing segment wins, two agreeing segments
    # win, two differing segments are ambiguous -> None (fail closed).
    total_digits = None
    total_digits_raw = None
    total_words_value = None
    total_words_raw = None
    m = re.search(r"AMOUNT IN WORDS\)?([\s\S]{0,160})", text, re.IGNORECASE)
    if m:
        window = m.group(1)
        amounts = list(AMOUNT_RE.finditer(window))
        segments = []
        if amounts:
            segments.append(window[:amounts[0].start()])
            segments.append(window[amounts[-1].end():])
        else:
            segments.append(window)
        parsed_segments = []
        for seg in segments:
            value = words_to_number(seg)
            if value is not None:
                parsed_segments.append((value, re.sub(r"\s+", " ", seg).strip(" :-\t\n")))
        distinct_words = sorted({v for v, _ in parsed_segments})
        if len(distinct_words) == 1:
            total_words_value = distinct_words[0]
            total_words_raw = next(raw for v, raw in parsed_segments if v == total_words_value)
        # else: zero or conflicting word segments -> None (fail closed)
        found = [parse_amount(a.group(0)) for a in amounts]
        found = [a for a in found if a is not None]
        distinct = sorted(set(found))
        if len(distinct) == 1:
            total_digits = distinct[0]
            total_digits_raw = str(distinct[0])
        elif len(distinct) > 1 and total_words_value is not None:
            matches = [a for a in distinct if a == Decimal(total_words_value)]
            if len(matches) == 1:
                total_digits = matches[0]
                total_digits_raw = str(matches[0])
            # multiple distinct amounts with no words anchor -> ambiguous: None
    fields["total_amount_digits"] = (total_digits, total_digits_raw)
    fields["total_amount_words"] = (total_words_value, total_words_raw)
    return fields


def parse_ntp(text: str) -> dict:
    """Parse a Notice to Proceed OCR text into raw field candidates."""
    fields: dict[str, tuple[str | None, str | None]] = {}
    date_value, date_raw = parse_date_after_heading(text, r"NOTICE TO PROCEED")
    fields["doc_date"] = (date_value, date_raw)
    supplier, supplier_raw = parse_company_name(text)
    fields["supplier"] = (supplier, supplier_raw)
    address = None
    address_raw = None
    if supplier_raw:
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == supplier_raw and i + 1 < len(lines):
                nxt = lines[i + 1].strip()
                if nxt and re.fullmatch(r"[A-Z0-9 ,.&'\-]+", nxt) and "CORPORATION" not in nxt.upper():
                    address, address_raw = nxt, nxt
                break
    fields["supplier_address"] = (address, address_raw)
    title, title_raw = parse_quoted_title(text)
    fields["program_title"] = (title, title_raw)
    return fields


PARSERS = {"NOA": parse_noa, "PO": parse_po, "NTP": parse_ntp}

# Fields that are amounts (decision-critical numerics) vs text/date fields.
AMOUNT_FIELDS = {"total_amount_digits", "total_amount_words", "line_items"}
HANDWRITTEN_FIELDS = {"po_number"}


def reconcile_field(field: str, channel_results: dict[str, dict], tripwire: dict) -> dict:
    """Apply the publication policy to one field across trusted channels.

    channel_results: {channel_name: {"value": ..., "raw": ..., "parsed": bool}}
    Only trusted channels appear here (untrusted text layer is excluded upstream
    and recorded in the document's extraction block).
    """
    channels = list(channel_results.keys())
    parsed = {c: r for c, r in channel_results.items() if r.get("parsed")}
    failed = {c: r for c, r in channel_results.items() if not r.get("parsed")}

    if field in HANDWRITTEN_FIELDS:
        return {"status": "withheld", "value": None, "reason": "handwritten_field_illegible",
                "verification": None, "channel_observations": channel_results}

    if len(parsed) >= 2:
        values = [normalize_text(str(r["value"])) if not isinstance(r["value"], (int, float, Decimal)) else str(r["value"])
                  for r in parsed.values()]
        if len(set(values)) == 1:
            only = next(iter(parsed.values()))
            return {"status": "published", "value": only["value"], "reason": None,
                    "verification": "two_channel_agreement", "review_flag": None,
                    "channel_observations": channel_results}
        return {"status": "withheld", "value": None, "reason": "channel_conflict",
                "verification": None, "review_flag": None,
                "channel_observations": channel_results}

    if len(parsed) == 1:
        only_channel = next(iter(parsed))
        only = parsed[only_channel]
        if failed:
            # A trusted channel failed to parse this field. For AMOUNT fields
            # this is provisional: the identity gate in extract_document
            # upgrades to 'single_channel_with_identities' or withholds
            # (D27 rule 3). Text/date fields publish with a review flag.
            return {"status": "published", "value": only["value"], "reason": None,
                    "verification": "single_channel_observation",
                    "review_flag": "channel_parse_asymmetry",
                    "channel_observations": channel_results}
        return {"status": "published", "value": only["value"], "reason": None,
                "verification": "single_channel_observation", "review_flag": None,
                "channel_observations": channel_results}

    return {"status": "withheld", "value": None, "reason": "unparseable_in_all_channels",
            "verification": None, "review_flag": None,
            "channel_observations": channel_results}


def validate_po_identities(items: list[dict], total_digits: Decimal | None,
                           total_words: int | None) -> dict:
    """Accounting identities for a PO (D27 rule 3). All must hold to publish
    single-channel amounts."""
    checks = {}
    line_ok = True
    for item in items:
        expected = item["qty"] * item["unit_cost"]
        ok = expected == item["amount"]
        line_ok = line_ok and ok
        checks[f"line_{item['item_no']}_qty_x_unit_equals_amount"] = {
            "expected": str(expected), "actual": str(item["amount"]), "holds": ok}
    checks["all_lines_qty_x_unit_equals_amount"] = {"holds": line_ok if items else None,
                                                     "note": None if items else "no items parsed"}
    if items and total_digits is not None:
        summed = sum((i["amount"] for i in items), Decimal(0))
        ok = summed == total_digits
        checks["sum_of_lines_equals_total"] = {
            "expected": str(summed), "actual": str(total_digits), "holds": ok}
    else:
        checks["sum_of_lines_equals_total"] = {"holds": None, "note": "not computable"}
    if total_words is not None and total_digits is not None:
        ok = Decimal(total_words) == total_digits
        checks["words_equal_digits"] = {
            "words": total_words, "digits": str(total_digits), "holds": ok}
    else:
        checks["words_equal_digits"] = {"holds": None, "note": "not computable"}
    return checks


def identity_gate(checks: dict) -> bool:
    """True when every computable identity holds and at least one ran."""
    ran = [c for c in checks.values() if c.get("holds") is not None]
    if not ran:
        return False
    return all(c["holds"] for c in ran)


# ---------------------------------------------------------------------------
# OCR shell (subprocess) and orchestration.
# ---------------------------------------------------------------------------

def run_pdftotext(pdf: Path) -> str:
    result = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"pdftotext failed on {pdf.name}: {result.stderr.strip()}")
    return result.stdout


def run_image_ocr(pdf: Path, work_dir: Path, dpi: int = OCR_DPI, psm: str = OCR_PSM) -> str:
    """Render page 1 and OCR it. Page images stay in the local work dir only."""
    prefix = work_dir / "page"
    subprocess.run(["pdftoppm", "-r", str(dpi), "-png", "-f", "1", "-l", "1", str(pdf), str(prefix)],
                   capture_output=True, check=True)
    images = sorted(work_dir.glob("page-*.png"))
    if not images:
        raise RuntimeError(f"pdftoppm produced no image for {pdf.name}")
    result = subprocess.run(["tesseract", str(images[0]), "stdout", "--psm", psm],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"tesseract failed on {pdf.name}: {result.stderr.strip()}")
    return result.stdout


def load_manifest(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data.get("documents"), list) or not data["documents"]:
        raise ValueError("manifest has no documents list")
    if not isinstance(data.get("award_sets"), list) or not data["award_sets"]:
        raise ValueError("manifest has no award_sets list")
    return data


def verify_post_snapshot(data_dir: Path, doc: dict) -> dict:
    """Verify the WP-JSON post snapshot against the pinned identity fields.

    v0.2.0 (D38): when the manifest pins the snapshot BYTES (wp_json_sha256 /
    wp_json_bytes, manifest v2+), they are enforced fail-closed — any byte
    drift (e.g. a WordPress serialization change on the live site) refuses the
    import instead of being silently accepted. The 2026-12-28 -> 2026-12-30
    drift (+45 bytes on all six posts, identity fields unchanged) is recorded
    in the manifest's wp_json_*_superseded fields and the errata queue.
    """
    path = data_dir / f"wp-post-{doc['post_id']}.json"
    if not path.exists():
        raise RuntimeError(f"missing WP-JSON snapshot for post {doc['post_id']}: {path}")
    raw = path.read_bytes()
    post = json.loads(raw)
    problems = []
    if post.get("id") != doc["post_id"]:
        problems.append(f"post id {post.get('id')} != pinned {doc['post_id']}")
    if post.get("slug") != doc["post_slug"]:
        problems.append("post slug mismatch")
    if not str(post.get("date", "")).startswith(doc["post_date"]):
        problems.append(f"post date {post.get('date')} != pinned {doc['post_date']}")
    content = post.get("content", {}).get("rendered", "")
    import html as html_mod
    text = html_mod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", content)))
    marker = re.search(r"PhilGEPS Reference No\.?\s*:?\s*([A-Za-z0-9-]+)", text)
    if not marker or marker.group(1) != doc["philgeps_reference_marker"]:
        problems.append("PhilGEPS reference marker mismatch")
    links = re.findall(r'href="([^"]+\.pdf)"', content, re.IGNORECASE)
    if not any(html_mod.unescape(link) == doc["pdf_url"] for link in links):
        problems.append("pinned PDF URL not linked from the post")
    if "wp_json_sha256" in doc:
        actual_sha = hashlib.sha256(raw).hexdigest()
        if actual_sha != doc["wp_json_sha256"]:
            problems.append(
                f"WP-JSON snapshot bytes drifted: sha256 {actual_sha[:16]}... != pinned "
                f"{doc['wp_json_sha256'][:16]}... (identity fields may still verify; "
                f"byte drift is fail-closed — human review required, see manifest "
                f"wp_json_sha256_superseded and the errata queue)")
        if "wp_json_bytes" in doc and len(raw) != doc["wp_json_bytes"]:
            problems.append(
                f"WP-JSON snapshot byte count {len(raw)} != pinned {doc['wp_json_bytes']}")
    if problems:
        raise RuntimeError(f"post {doc['post_id']} snapshot failed pin verification: "
                           + "; ".join(problems))
    return {
        "post_id": doc["post_id"],
        "post_date": doc["post_date"],
        "post_slug": doc["post_slug"],
        "philgeps_reference_marker": doc["philgeps_reference_marker"],
        "wp_json_sha256": hashlib.sha256(raw).hexdigest(),
        "wp_json_bytes": len(raw),
        "wp_json_bytes_pin_enforced": "wp_json_sha256" in doc,
        "pin_verification": "passed",
    }


def reconcile_line_items(ocr_items: list[dict], text_items: list[dict] | None) -> dict:
    """Structural cross-channel reconciliation of PO line items.

    Compares item count and per-item numerics (qty, unit_cost, amount) and
    normalized description cores. Numerics differing across trusted channels
    is a conflict -> withheld; a channel that parsed no items is a parse
    failure (provisional single-channel; the identity gate decides).
    """
    def core(items):
        return [
            (i["item_no"], str(i["qty"]), i["unit"],
             normalize_text(strip_trailing_annotation(i["description_raw"])),
             str(i["unit_cost"]), str(i["amount"]))
            for i in items
        ]

    channel_results = {"image_ocr": {"value": ocr_items, "raw": None, "parsed": bool(ocr_items)}}
    if text_items is not None:
        channel_results["text_layer"] = {"value": text_items, "raw": None, "parsed": bool(text_items)}

    if text_items is None:
        return {"status": "published" if ocr_items else "withheld",
                "value": ocr_items if ocr_items else None,
                "reason": None if ocr_items else "unparseable_in_all_channels",
                "verification": "single_channel_observation" if ocr_items else None,
                "review_flag": None, "channel_observations": channel_results}
    if not ocr_items and not text_items:
        return {"status": "withheld", "value": None, "reason": "unparseable_in_all_channels",
                "verification": None, "review_flag": None, "channel_observations": channel_results}
    if not ocr_items or not text_items:
        only = ocr_items or text_items
        return {"status": "published", "value": only, "reason": None,
                "verification": "single_channel_observation",
                "review_flag": "channel_parse_asymmetry",
                "channel_observations": channel_results}
    if core(ocr_items) == core(text_items):
        return {"status": "published", "value": ocr_items, "reason": None,
                "verification": "two_channel_agreement", "review_flag": None,
                "channel_observations": channel_results}
    return {"status": "withheld", "value": None, "reason": "channel_conflict",
            "verification": None, "review_flag": None, "channel_observations": channel_results}


def extract_document(data_dir: Path, doc: dict, work_dir: Path, skip_ocr: bool) -> dict:
    """Extract one pinned document through both channels and reconcile."""
    pdf_path = data_dir / doc["pdf_file"]
    if not pdf_path.exists():
        raise RuntimeError(f"missing pinned PDF: {pdf_path}")
    actual_sha = sha256_file(pdf_path)
    actual_bytes = pdf_path.stat().st_size
    if actual_sha != doc["pdf_sha256"] or actual_bytes != doc["pdf_bytes"]:
        raise RuntimeError(
            f"PDF pin mismatch for {doc['key']}: sha256 {actual_sha[:12]}…/{actual_bytes} "
            f"vs pinned {doc['pdf_sha256'][:12]}…/{doc['pdf_bytes']} — fail loudly")

    text_layer = run_pdftotext(pdf_path)
    tripwire = classify_text_layer(text_layer)

    if skip_ocr:
        cache = data_dir / f"ocr-cache-{doc['key']}.txt"
        if not cache.exists():
            raise RuntimeError(f"--skip-ocr requires cached OCR text: {cache}")
        ocr_text = cache.read_text(encoding="utf-8")
    else:
        ocr_text = run_image_ocr(pdf_path, work_dir)
        (data_dir / f"ocr-cache-{doc['key']}.txt").write_text(ocr_text, encoding="utf-8")

    parser = PARSERS[doc["doc_type"]]
    ocr_fields = parser(ocr_text)
    text_fields = parser(text_layer) if tripwire["trusted"] else None

    # Build per-field channel results (trusted channels only).
    field_names = [f for f in ocr_fields if not f.endswith("_raw") or f == "total_amount_words"]
    reconciled: dict[str, dict] = {}
    for field in field_names:
        if field == "line_items":
            reconciled[field] = reconcile_line_items(ocr_fields["line_items"][0],
                                                     text_fields["line_items"][0] if text_fields else None)
            continue
        channel_results = {}
        ocr_value, ocr_raw = ocr_fields.get(field, (None, None))
        channel_results["image_ocr"] = {
            "value": ocr_value, "raw": ocr_raw, "parsed": ocr_value is not None}
        if text_fields is not None:
            text_value, text_raw = text_fields.get(field, (None, None))
            channel_results["text_layer"] = {
                "value": text_value, "raw": text_raw, "parsed": text_value is not None}
        reconciled[field] = reconcile_field(field, channel_results, tripwire)

    # Amount identity gate (D27 rule 3): provisional single-channel amounts
    # publish only when accounting identities validate them; two-channel
    # amounts are already confirmed by agreement.
    identities: dict = {}
    if doc["doc_type"] == "PO":
        items = ocr_fields["line_items"][0]
        total_digits = ocr_fields["total_amount_digits"][0]
        total_words = ocr_fields["total_amount_words"][0]
        identities = validate_po_identities(items, total_digits, total_words)
        gate_fields = ("total_amount_digits", "total_amount_words", "line_items")
    elif doc["doc_type"] == "NOA":
        digits = ocr_fields["total_amount_digits"][0]
        words = ocr_fields["total_amount_words"][0]
        identities = {"words_equal_digits": {
            "words": words, "digits": str(digits) if digits is not None else None,
            "holds": (Decimal(words) == digits)
            if words is not None and digits is not None else None}}
        gate_fields = ("total_amount_digits", "total_amount_words")
    else:
        gate_fields = ()
    for field in gate_fields:
        rec = reconciled.get(field)
        if rec and rec["status"] == "published" and rec["verification"] == "single_channel_observation":
            if identity_gate(identities):
                rec["verification"] = "single_channel_with_identities"
            else:
                rec["status"] = "withheld"
                rec["value"] = None
                rec["reason"] = "identity_violation_or_unverifiable"
                rec["verification"] = None

    # Serialize fields (Decimals -> strings; line items structured).
    fields_out: dict[str, dict] = {}
    for field, rec in reconciled.items():
        out = dict(rec)
        value = out.get("value")
        if isinstance(value, Decimal):
            out["value"] = str(value)
        elif field == "line_items" and isinstance(value, list):
            out["value"] = [
                {**item, "qty": str(item["qty"]), "unit_cost": str(item["unit_cost"]),
                 "amount": str(item["amount"]),
                 "description": strip_trailing_annotation(item["description_raw"]),
                 "description_normalization": "strip_trailing_annotation (raw preserved)"}
                for item in value]
        # Channel observations: Decimals -> strings, keep raws.
        obs = {}
        for channel, result in (out.get("channel_observations") or {}).items():
            entry = dict(result)
            if isinstance(entry.get("value"), Decimal):
                entry["value"] = str(entry["value"])
            if field == "line_items" and isinstance(entry.get("value"), list):
                entry["value"] = [
                    {**item, "qty": str(item["qty"]), "unit_cost": str(item["unit_cost"]),
                     "amount": str(item["amount"])} for item in entry["value"]]
            obs[channel] = entry
        out["channel_observations"] = obs
        fields_out[field] = out

    return {
        "key": doc["key"],
        "doc_type": doc["doc_type"],
        "award_set": doc["award_set"],
        "source": {
            "pdf_url": doc["pdf_url"],
            "pdf_sha256": actual_sha,
            "pdf_bytes": actual_bytes,
            "pin_verification": "passed",
            "post": verify_post_snapshot(data_dir, doc),
        },
        "extraction": {
            "primary_channel": "page_image_ocr",
            "ocr_config": {"dpi": OCR_DPI, "psm": OCR_PSM, "engine": "tesseract"},
            "text_layer_tripwire": tripwire,
            "text_layer_used_as_cross_check": tripwire["trusted"],
            "note": "OCR text and page images are never committed; structured fields only (D27 rule 5)",
        },
        "fields": fields_out,
        "identities": identities,
    }


def aggregate_award_set(set_pin: dict, documents: list[dict]) -> dict:
    """Aggregate one reviewed award set; conflicts fail closed."""
    by_key = {d["key"]: d for d in documents}
    missing = [k for k in set_pin["document_keys"] if k not in by_key]
    if missing:
        raise RuntimeError(f"award set {set_pin['key']} missing documents: {missing}")

    suppliers = {}
    totals = {}
    withheld = []
    review_flags = []
    for key in set_pin["document_keys"]:
        doc = by_key[key]
        for field, rec in doc["fields"].items():
            if rec["status"] == "withheld":
                withheld.append({"document": key, "field": field, "reason": rec["reason"]})
            if rec.get("review_flag"):
                review_flags.append({"document": key, "field": field, "flag": rec["review_flag"]})
        supplier = doc["fields"].get("supplier", {})
        if supplier.get("status") == "published" and supplier.get("value"):
            suppliers[key] = normalize_text(str(supplier["value"]))
        total = doc["fields"].get("total_amount_digits", {})
        if total.get("status") == "published" and total.get("value") is not None:
            totals[key] = str(total["value"])

    conflicts = []
    if len(set(suppliers.values())) > 1:
        conflicts.append({"field": "supplier", "values": suppliers})
    if len(set(totals.values())) > 1:
        conflicts.append({"field": "total_amount_digits", "values": totals})

    if conflicts:
        status = "conflict"
    elif withheld or review_flags:
        status = "review"
    else:
        status = "consistent"

    published_supplier = next(iter(suppliers.values())) if suppliers and not conflicts else None
    published_total = next(iter(totals.values())) if totals and not conflicts else None
    return {
        "key": set_pin["key"],
        "program_title": set_pin["program_title"],
        "item_summary": set_pin["item_summary"],
        "document_keys": set_pin["document_keys"],
        "status": status,
        "supplier_normalized": published_supplier,
        "total_amount_php": published_total,
        "total_status": "published" if published_total else "withheld",
        "conflicts": conflicts,
        "withheld_fields": withheld,
        "review_flags": review_flags,
        "philgeps_record_refs": set_pin["philgeps_record_refs"],
        "resolution_effect": set_pin["resolution_effect"],
        "curated_observation": set_pin["curated_observation"],
        "note": ("Observation only: this set aggregates the reviewed signed documents. "
                 "It does not resolve, merge, or re-open any PhilGEPS reconciliation gate."),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", default="/tmp/batac-portal-raw",
                        help="directory with the immutable snapshots (WP-JSON + PDFs)")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--skip-ocr", action="store_true",
                        help="reuse cached OCR text (ocr-cache-<key>.txt) instead of running tesseract")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    manifest = load_manifest(Path(args.manifest))

    documents = []
    with tempfile.TemporaryDirectory(prefix="portal-ocr-") as work:
        work_dir = Path(work)
        for doc in manifest["documents"]:
            documents.append(extract_document(data_dir, doc, work_dir, args.skip_ocr))

    sets = [aggregate_award_set(s, documents) for s in manifest["award_sets"]]

    all_withheld = [w for s in sets for w in s["withheld_fields"]]
    all_flags = [f for s in sets for f in s["review_flags"]]
    any_conflict = any(s["status"] == "conflict" for s in sets)
    if any_conflict:
        status = "FAIL"
    elif all_withheld or all_flags:
        status = "REVIEW"
    else:
        status = "PASS"

    artifact = {
        "artifact": "batac-portal-awards",
        "artifact_version": 1,
        "generator": f"scripts/import_batac_portal.py v{SCRIPT_VERSION}",
        "provenance": {
            "status": status,
            "review_required": status != "PASS",
            "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "manifest": str(Path(args.manifest).name),
            "manifest_sha256": sha256_file(Path(args.manifest)),
            "data_dir": str(data_dir),
            "portal": manifest["portal"],
            "policy": {
                "amounts": "published only on two-channel agreement or single-channel OCR validated by accounting identities (D27 rule 3)",
                "text_layer": "cross-check only, gated by dictionary-score mirror/garble tripwire (D27 rule 2)",
                "handwritten_fields": "never OCR-parsed; withheld with reason",
                "philgeps_gates": "never resolved, merged, or re-opened by this artifact (D27 rule 4)",
                "signed_documents": "referenced by public URL + SHA-256 only; PDFs, page images, OCR text and signatory names are never committed (D27 rule 5)",
            },
            "withheld_fields": all_withheld,
            "review_flags": all_flags,
        },
        "award_sets": sets,
        "documents": documents,
    }

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(artifact, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"[out] {out_path} ({out_path.stat().st_size} bytes) status={status}")
    for s in sets:
        print(f"[set] {s['key']}: status={s['status']} supplier={s['supplier_normalized']} "
              f"total={s['total_amount_php']} withheld={len(s['withheld_fields'])} flags={len(s['review_flags'])}")
    for w in all_withheld:
        print(f"[withheld] {w['document']}.{w['field']}: {w['reason']}")
    for f in all_flags:
        print(f"[flag] {f['document']}.{f['field']}: {f['flag']}")
    print(f"IMPORT_EXIT={0 if status == 'PASS' else 2}")
    return 0 if status == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
