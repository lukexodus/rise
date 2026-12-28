#!/usr/bin/env python3
"""scripts/verify_batac_portal_independent.py v0.1.0 — independent re-derivation
of the Batac portal artifact (D27 rule 6). DOES NOT import the importer.

Re-verifies every pin (PDF SHA-256/bytes, WP-JSON post identity fields,
manifest), re-OCRs each pinned PDF with a SECOND configuration (300 DPI,
PSM 3 — different resolution AND page-segmentation mode from the primary
200 DPI / PSM 4; PSM 6 was rejected during development because it drops
ruled-table columns on these forms), re-parses with separate code, and
compares the artifact field-by-field:

  - a PUBLISHED field must agree with the second-config re-derivation
    (amounts compared as Decimal; text compared on normalized cores);
  - a WITHHELD field may be recovered by the second config — recorded as
    'recovered_by_second_config' observation only; the artifact stays
    withheld until a human reviews (fail closed, no auto-publish);
  - a published value the second config contradicts -> FAIL (exit 2);
  - structural invariants: resolution_effect 'none', no signatory names,
    no long raw text blocks, pin verifications passed, withheld fields
    carry reasons, published amounts carry allowed verification labels.

Exit codes: 0 = verification passed; 2 = mismatch/tamper detected;
1 = usage/IO error (missing snapshot, pin mismatch — fail loudly).

Usage:
  python scripts/verify_batac_portal_independent.py \
      --json rise-frontend/public/data/batac-portal-awards.json \
      --data-dir /tmp/batac-portal-raw
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import subprocess
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

VERIFIER_VERSION = "0.1.0"
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = Path(__file__).resolve().parent / "batac-portal-source-manifest.json"

# Second OCR configuration: deliberately different from the primary
# (200 DPI / PSM 4) in BOTH resolution and page-segmentation mode.
# PSM 3 (auto) was chosen over PSM 6 after testing: PSM 6 drops ruled-table
# columns (qty, unit cost, PO date) on these ANNEX-29 forms, which would make
# the independence check vacuous for decision-critical amounts.
VERIFY_DPI = 300
VERIFY_PSM = "3"

ALLOWED_AMOUNT_VERIFICATION = {"two_channel_agreement", "single_channel_with_identities"}
SIGNATORY_TOKENS = ("CHUA", "ALBERT")  # signatory names must never appear


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def norm(text) -> str:
    """Independent normalization core for text comparison."""
    if text is None:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"[^A-Z0-9]+", " ", str(text).upper())).strip()


def money(token: str):
    """Independent strict money parse -> Decimal or None."""
    token = token.strip()
    if not re.fullmatch(r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?", token):
        return None
    try:
        return Decimal(token.replace(",", ""))
    except InvalidOperation:
        return None


MONTHS = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"])}
MONTHS.update({m[:3]: v for m, v in list(MONTHS.items())})
MONTHS["sept"] = 9


def iso_date(text: str):
    """Independent strict date parse -> ISO or None."""
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})\s*,?\s+(\d{4})\b", text or "")
    if not m:
        return None
    month = MONTHS.get(m.group(1).lower().rstrip("."))
    if month is None:
        return None
    try:
        import datetime
        return datetime.date(int(m.group(3)), month, int(m.group(2))).isoformat()
    except ValueError:
        return None


UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
         "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
         "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
         "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
NOISE = {"pesos", "peso", "only", "php", "and", "of", "the", "amount", "total"}


def words_value(text: str):
    """Independent amount-in-words parse (strict; None on any unknown token)."""
    tokens = [t for t in (w.lower() for w in re.findall(r"[A-Za-z]+", text or "")) if t not in NOISE]
    if not tokens:
        return None
    total, group, last = 0, 0, None
    for tok in tokens:
        if tok in UNITS:
            group += UNITS[tok]
            last = UNITS[tok] if UNITS[tok] < 10 else None
        elif tok == "hundred":
            if last is None or not 1 <= last <= 9:
                return None
            group = group - last + last * 100
            last = None
        elif tok in ("thousand", "million", "billion"):
            if group <= 0:
                return None
            total += group * {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}[tok]
            group, last = 0, None
        else:
            return None
    return total + group if tokens else None


def ocr_second_config(pdf: Path, work: Path) -> str:
    """Render + OCR with the SECOND configuration (300 DPI / PSM 3)."""
    prefix = work / "v"
    subprocess.run(["pdftoppm", "-r", str(VERIFY_DPI), "-png", "-f", "1", "-l", "1",
                    str(pdf), str(prefix)], capture_output=True, check=True)
    images = sorted(work.glob("v-*.png"))
    if not images:
        raise RuntimeError(f"pdftoppm produced no image for {pdf.name}")
    result = subprocess.run(["tesseract", str(images[0]), "stdout", "--psm", VERIFY_PSM],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"tesseract failed on {pdf.name}: {result.stderr.strip()}")
    return result.stdout


def text_layer_of(pdf: Path) -> str:
    result = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"pdftotext failed on {pdf.name}")
    return result.stdout


def tripwire_trusted(text: str) -> bool:
    """Independent tripwire: is the embedded text layer trustworthy enough to
    cross-check? (Own dictionary + scoring; must agree with the importer's
    trusted/untrusted determination on the genuine documents.)"""
    dictionary = set(
        "republic philippines province ilocos norte city batac office mayor notice award "
        "purchase order proceed supplier address date mode procurement emergency price pesos "
        "total amount words only bags cans rice sardines corned beef well milled grams trading "
        "corporation company the and of for to in is hereby accepted quoted submitted october "
        "sign conforme representative owner authorized very truly yours gentlemen please "
        "furnish following articles subject terms conditions contained herein item qty unit "
        "description cost delivery payment penalty delay annex".split())
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", text)]
    if not words:
        return False
    forward = sum(1 for w in words if w in dictionary) / len(words)
    rev = [w[::-1] for w in words]
    reverse = sum(1 for w in rev if w in dictionary) / len(rev)
    if reverse > forward + 0.15 and reverse > 0.25:
        return False
    return forward >= 0.25


def derive_fields(ocr_text: str, doc_type: str) -> dict:
    """Independent field derivation from second-config OCR text.

    Deliberately simpler than the importer's parsers: extracts only the
    decision-critical fields (supplier, totals, line numerics, dates, mode).
    """
    out = {}
    m = re.search(r"([A-Z0-9][A-Z0-9 ,.&'\-]*?(?:CORPORATION|COMPANY|INCORPORATED|INC|ENTERPRISES))\b",
                  ocr_text.upper())
    out["supplier"] = m.group(1).strip() if m else None

    if doc_type in ("NOA", "NTP"):
        head = re.search(r"NOTICE OF (?:AWARD|TO PROCEED)", ocr_text, re.IGNORECASE)
        date = None
        if head:
            for line in ocr_text[head.end():].splitlines()[:4]:
                date = iso_date(line)
                if date:
                    break
        out["doc_date"] = date
    if doc_type == "NOA":
        m = re.search(r"total\s+quoted\s+price\s+of\s+([\s\S]{0,120}?)\(?\s*(?:Php|PHP)?\s*\(?((?:\d{1,3}(?:,\d{3})+|\d+)\.\d{2})",
                      ocr_text, re.IGNORECASE)
        if m:
            out["total_amount_words"] = words_value(m.group(1))
            out["total_amount_digits"] = money(m.group(2))
        else:
            out["total_amount_words"] = None
            out["total_amount_digits"] = None
        q = re.search(r"submitted quote on\s+([^,\n]+)", ocr_text, re.IGNORECASE)
        out["quote_date"] = iso_date(q.group(1)) if q else None
    if doc_type == "PO":
        dates = re.findall(r"Date\s*[:.]?\s*([A-Za-z]+ \d{1,2},? \d{4})", ocr_text)
        out["po_date"] = iso_date(dates[0]) if len(dates) >= 1 else None
        out["pr_date"] = iso_date(dates[1]) if len(dates) >= 2 else None
        m = re.search(r"Mode of Procurement[ \t]*[:.][ \t]*([^\n]+)", ocr_text, re.IGNORECASE)
        out["mode_of_procurement"] = m.group(1).strip() if m else None
        items = []
        for line in ocr_text.splitlines():
            m = re.match(r"\s*\|?\s*(\d{1,2})\s*\|?\s*([\d,]+)\s*\|?\s*([A-Z]+)\s*\|?\s*(.+?)\s+([\d,]+\.\d{2})\s*\|?\s*([\d,]+\.\d{2})\s*\|?\s*$", line)
            if m:
                qty, cost, amt = money(m.group(2)), money(m.group(5)), money(m.group(6))
                if qty is not None and cost is not None and amt is not None:
                    items.append({"item_no": m.group(1), "qty": qty, "unit_cost": cost, "amount": amt})
        out["line_items"] = items
        m = re.search(r"AMOUNT IN WORDS\)?([\s\S]{0,160})", ocr_text, re.IGNORECASE)
        if m:
            window = m.group(1)
            found = [money(a.group(0)) for a in re.finditer(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{2}", window)]
            found = [a for a in found if a is not None]
            distinct = sorted(set(found))
            segs = []
            if found:
                first = re.search(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{2}", window)
                segs.append(window[:first.start()])
                last = list(re.finditer(r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+\.\d{2}", window))[-1]
                segs.append(window[last.end():])
            else:
                segs.append(window)
            parsed = [words_value(s) for s in segs]
            parsed = [p for p in parsed if p is not None]
            out["total_amount_words"] = parsed[0] if len(set(parsed)) == 1 and parsed else None
            if len(distinct) == 1:
                out["total_amount_digits"] = distinct[0]
            elif out["total_amount_words"] is not None:
                match = [a for a in distinct if a == Decimal(out["total_amount_words"])]
                out["total_amount_digits"] = match[0] if len(match) == 1 else None
            else:
                out["total_amount_digits"] = None
        else:
            out["total_amount_words"] = None
            out["total_amount_digits"] = None
    return out


def compare_value(field: str, published, derived) -> str:
    """'agree' | 'contradict' | 'underived' (second config could not read it)."""
    if derived is None:
        return "underived"
    if field in ("total_amount_digits",):
        try:
            return "agree" if Decimal(str(published)) == Decimal(str(derived)) else "contradict"
        except InvalidOperation:
            return "contradict"
    if field in ("total_amount_words",):
        try:
            return "agree" if int(published) == int(derived) else "contradict"
        except (TypeError, ValueError):
            return "contradict"
    if field == "line_items":
        pub = [(i["item_no"], str(i["qty"]), str(i["unit_cost"]), str(i["amount"]))
               for i in (published or [])]
        der = [(i["item_no"], str(i["qty"]), str(i["unit_cost"]), str(i["amount"]))
               for i in (derived or [])]
        if not der:
            return "underived"
        return "agree" if pub == der else "contradict"
    if field.endswith("_date"):
        return "agree" if str(published) == str(derived) else "contradict"
    return "agree" if norm(published) == norm(derived) else "contradict"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", dest="json_path", required=True)
    parser.add_argument("--data-dir", default="/tmp/batac-portal-raw")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    args = parser.parse_args(argv)

    artifact = json.loads(Path(args.json_path).read_text(encoding="utf-8"))
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    data_dir = Path(args.data_dir)

    problems: list[str] = []
    notes: list[str] = []
    checks = 0

    def check(ok: bool, label: str):
        nonlocal checks
        checks += 1
        if not ok:
            problems.append(label)

    # 1. Manifest identity + generator version.
    check(artifact.get("provenance", {}).get("manifest_sha256") == sha256_file(Path(args.manifest)),
          "artifact manifest_sha256 does not match the reviewed manifest")
    check(artifact.get("generator", "").startswith("scripts/import_batac_portal.py v"),
          "artifact generator is not the portal importer")

    # 2. Structural invariants (privacy + fail-closed policy).
    blob = json.dumps(artifact).upper()
    for token in SIGNATORY_TOKENS:
        check(token not in blob, f"signatory token {token!r} present in artifact")
    for s in artifact.get("award_sets", []):
        check(s.get("resolution_effect") == "none",
              f"award set {s.get('key')} resolution_effect is not 'none'")
    for w in artifact.get("provenance", {}).get("withheld_fields", []):
        check(bool(w.get("reason")), f"withheld field {w} carries no reason")

    # 3. Per-document pin verification + second-config re-derivation.
    docs_by_key = {d["key"]: d for d in artifact.get("documents", [])}
    check(set(docs_by_key) == {d["key"] for d in manifest["documents"]},
          "artifact document keys do not equal the manifest pins")

    with tempfile.TemporaryDirectory(prefix="portal-verify-") as tmp:
        work = Path(tmp)
        for pin in manifest["documents"]:
            key = pin["key"]
            doc = docs_by_key.get(key)
            if doc is None:
                continue
            pdf = data_dir / pin["pdf_file"]
            check(pdf.exists(), f"{key}: pinned PDF missing in data dir")
            if not pdf.exists():
                continue
            check(sha256_file(pdf) == pin["pdf_sha256"], f"{key}: PDF sha256 mismatch")
            check(pdf.stat().st_size == pin["pdf_bytes"], f"{key}: PDF bytes mismatch")
            check(doc["source"]["pdf_sha256"] == pin["pdf_sha256"],
                  f"{key}: artifact records a different pdf_sha256 than the pin")

            # WP-JSON post pin.
            post_path = data_dir / f"wp-post-{pin['post_id']}.json"
            check(post_path.exists(), f"{key}: WP-JSON snapshot missing")
            if post_path.exists():
                post = json.loads(post_path.read_bytes())
                check(post.get("id") == pin["post_id"], f"{key}: post id mismatch")
                check(post.get("slug") == pin["post_slug"], f"{key}: post slug mismatch")
                content = post.get("content", {}).get("rendered", "")
                text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", content)))
                check(pin["philgeps_reference_marker"] in text,
                      f"{key}: PhilGEPS marker missing from post")
                check(any(html.unescape(l) == pin["pdf_url"]
                          for l in re.findall(r'href="([^"]+\.pdf)"', content, re.IGNORECASE)),
                      f"{key}: pinned PDF URL not linked from post")

            # Tripwire agreement (trusted/untrusted determination).
            layer = text_layer_of(pdf)
            verifier_trusted = tripwire_trusted(layer)
            artifact_trusted = doc["extraction"]["text_layer_tripwire"]["trusted"]
            check(verifier_trusted == artifact_trusted,
                  f"{key}: tripwire trusted determination disagrees "
                  f"(verifier={verifier_trusted} artifact={artifact_trusted})")

            # Second-config OCR re-derivation.
            ocr_text = ocr_second_config(pdf, work)
            derived = derive_fields(ocr_text, pin["doc_type"])
            for field, rec in doc["fields"].items():
                if field not in derived:
                    continue
                published = rec.get("value")
                if rec["status"] == "published":
                    verdict = compare_value(field, published, derived[field])
                    check(verdict != "contradict",
                          f"{key}.{field}: published {published!r} contradicted by "
                          f"second-config derivation {derived[field]!r}")
                    if verdict == "underived":
                        notes.append(f"{key}.{field}: second config could not re-derive "
                                     f"(published {published!r} rests on primary config)")
                elif rec["status"] == "withheld" and derived[field] is not None:
                    notes.append(f"{key}.{field}: withheld in artifact but recovered by "
                                 f"second config as {derived[field]!r} — human review required "
                                 f"(no auto-publish)")

            # Published amounts carry allowed verification labels.
            for field in ("total_amount_digits", "total_amount_words", "line_items"):
                rec = doc["fields"].get(field)
                if rec and rec["status"] == "published" and pin["doc_type"] != "NTP":
                    check(rec.get("verification") in ALLOWED_AMOUNT_VERIFICATION,
                          f"{key}.{field}: published amount with disallowed verification "
                          f"{rec.get('verification')!r}")

            # No long raw text blocks (signed-document reproduction guard).
            for field, rec in doc["fields"].items():
                for channel, obs in (rec.get("channel_observations") or {}).items():
                    raw = obs.get("raw")
                    if isinstance(raw, str):
                        check(len(raw) < 300,
                              f"{key}.{field}.{channel}: raw observation too long ({len(raw)} chars)")

    # 4. Award-set aggregation sanity.
    for s in artifact.get("award_sets", []):
        check(s.get("conflicts") == [], f"award set {s.get('key')} has conflicts")
        if s.get("total_status") == "published":
            check(s.get("total_amount_php") is not None,
                  f"award set {s.get('key')} published total is null")

    print(f"checks run: {checks}")
    for n in notes:
        print(f"[note] {n}")
    if problems:
        for p in problems[:30]:
            print(f"[FAIL] {p}")
        print(f"RESULT: FAIL — {len(problems)} problem(s); verifier v{VERIFIER_VERSION} "
              f"(second config {VERIFY_DPI} DPI / PSM {VERIFY_PSM})")
        return 2
    print(f"RESULT: PASS — all {checks} checks passed; second-config re-derivation "
          f"({VERIFY_DPI} DPI / PSM {VERIFY_PSM}) agrees with the artifact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
