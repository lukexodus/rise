#!/usr/bin/env python3
"""
RISE — PhilGEPS procurement import for the Batac pilot.

Reads the public PhilGEPS Open Data quarterly CSV/TSV extracts and emits one
aggregated JSON for the frontend. The import is deliberately notice-level:
source files contain one row per line item, so Approved Budget of the Contract
(ABC) and Contract Amount must never be summed across rows.

Scopes are kept separate:
  * city_lgu: exact normalized Procuring Entity == CITY OF BATAC, ILOCOS NORTE
  * location_context: City/Municipality == Batac, including hospitals, SUCs,
    national agencies and barangays. This is NOT LGU own-funds spending.

The importer supports the current comma-separated 47-column schema and the
legacy tab-separated 2025 layout. The legacy file has a `Calendar Type` header
that is not present in the row layout; its positional mapping is explicit and
validated instead of silently shifting columns.

Usage (raw files are not committed):
  python scripts/import_philgeps.py \
    --data-dir /tmp --out rise-frontend/public/data/philgeps-batac.json

Exit codes: 0 = all gated checks PASS; 2 = source/schema/check failure. A JSON
with FAIL checks is still written when aggregation completes, for auditability.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

SCRIPT_VERSION = "0.6.8"
SOURCE_PAGE = "https://philgeps.gov.ph/CmsHomePages/open-data#datasets"
CITY_PE = "city of batac, ilocos norte"
CITY_NAME = "batac"
OUT_DEFAULT = "rise-frontend/public/data/philgeps-batac.json"

# Public download links are recorded here so the generated JSON is reproducible
# and auditable. Downloaded CSV/TSV files themselves stay outside the repo.
SOURCES = [
    {"key": "2025-q1", "period": "2025-Q1", "system": "PhilGEPS 1.5", "file": "philgeps-2025-q1.csv", "id": "1bmgOnlLeP0MO3IHzXSTmu9NSM7cAQL8x"},
    {"key": "2025-q2", "period": "2025-Q2", "system": "PhilGEPS 1.5", "file": "philgeps-2025-q2.csv", "id": "1CCL2BhNg88rqHZmYvaFLuHBHF-GML6lX"},
    {"key": "2025-q3", "period": "2025-Q3", "system": "PhilGEPS 1.5", "file": "philgeps-2025-q3.csv", "id": "1WEgvYwaVEZei1Mf0s9BdQk3G1OtTVYvg"},
    {"key": "2025-q4", "period": "2025-Q4", "system": "PhilGEPS 1.5", "file": "philgeps-2025-q4.csv", "id": "1UGxG0X6CB2Z7Zi3r5zJOwwpRq2CTQx0o"},
    {"key": "2026-q1", "period": "2026-Q1", "system": "PhilGEPS 1.5", "file": "philgeps-2026-q1.csv", "id": "1Rk-4nFLpfioQKAS0gBXXY9MwdS-1P9yE"},
    {"key": "2026-q2", "period": "2026-Q2", "system": "PhilGEPS 1.5", "file": "philgeps-2026-q2.csv", "id": "1uh4sS9PH76A583ZHwT5SrEC6XpIf4QPm"},
    {"key": "2026-q3", "period": "2026-Q3", "system": "PhilGEPS 1.5", "file": "philgeps-2026-q3.csv", "id": "1enMAqo1VWFwnf01iHPPw9sjNnwjlTWbt"},
]
for _source in SOURCES:
    _source["url"] = f"https://drive.google.com/uc?export=download&id={_source['id']}"
    _source["download_url"] = f"https://drive.usercontent.google.com/download?id={_source['id']}&export=download&confirm=t"

# Curated primary-source checks for identity ambiguities found during review.
# These document evidence; they do not override the grouping algorithm.
IDENTITY_EVIDENCE = [
    {
        "references": ["12353011", "12353557"],
        "notice_ids": ["philgeps-03bc2207552638f0564ba39d", "philgeps-5ae8fbc82e65861636afacc5"],
        "amount_provenance": "philgeps_notice_review",
        "pe": "MARIANO MARCOS STATE UNIVERSITY",
        "checked_at_utc": "2026-12-27",
        "urls": [
            "https://notices.philgeps.gov.ph/GEPSNONPILOT/Tender/PrintableBidNoticeAbstractUI.aspx?refid=12353011",
            "https://notices.philgeps.gov.ph/GEPSNONPILOT/Tender/PrintableBidNoticeAbstractUI.aspx?refid=12353557",
        ],
        "observation": "Same title/date/ABC (PHP 370,000), but different solicitation numbers: 2025-06-181(06207512) versus 2025-06-166(07308603).",
        "conclusion": "Distinct notices; different real bid references are not merged by metadata alone.",
        "resolution": "resolved_distinct",
    },
    {
        "references": ["5303156", "5303164", "5322924", "5301351", "5303037"],
        "amount_provenance": "signed_lgu_documents",
        "pe": "CITY OF BATAC, ILOCOS NORTE",
        "checked_at_utc": "2026-12-27",
        "notice_ids": [
            "philgeps-b3abb0196605a1dfc9727015", "philgeps-cec3f3ccee3037339ddb924d",
            "philgeps-c81ba58ba5b4448ccbe2bbfe", "philgeps-2f2520c8c073e9495ac434bc",
        ],
        "urls": [
            "https://procurement.batac.gov.ph/bids-and-awards/2024/noa-purchase-of-food-assistance-for-affected-families-during-calamities-well-milled-rice/",
            "https://procurement.batac.gov.ph/bids-and-awards/2024/po-purchase-of-food-assistance-for-affected-families-during-calamities-well-milled-rice/",
            "https://procurement.batac.gov.ph/bids-and-awards/2024/noa-purchase-of-food-assistance-for-affected-families-during-calamities-canned-goods/",
            "https://procurement.batac.gov.ph/bids-and-awards/2024/po-purchase-of-food-assistance-for-affected-families-during-calamities-canned-goods/",
        ],
        "documents": [
            {"label": "NOA — Well-Milled Rice (2 Oct 2024)", "url": "https://procurement.batac.gov.ph/wp-content/uploads/2024/12/NOA-Emergency-Purchase-of-Food-Assistance-for-Affected-Families-During-Calamities-Well-Milled-Rice.pdf", "sha256": "59bb52c33db23174b7aadc9d346e4d62037904172cf8234abd107c2028815213"},
            {"label": "PO — Well-Milled Rice (2 Oct 2024)", "url": "https://procurement.batac.gov.ph/wp-content/uploads/2024/12/PO-Emergency-Purchase-of-Food-Assistance-for-Affected-Families-During-Calamities-Well-Milled-Rice.pdf", "sha256": "53483038e10f004990a3afb2ca3c74c93b4b2f515a85e1771544f70b188956cb"},
            {"label": "NTP — Well-Milled Rice (2 Oct 2024)", "url": "https://procurement.batac.gov.ph/wp-content/uploads/2024/12/NTP-Emergency-Purchase-of-Food-Assistance-for-Affected-Families-During-Calamities-Well-Milled-Rice.pdf", "sha256": "ff83b8946710fbb45777064a7f7f8457116d9faec2a38c212db3b3dfd78bf488"},
            {"label": "NOA — Canned Goods (2 Oct 2024)", "url": "https://procurement.batac.gov.ph/wp-content/uploads/2024/12/NOA-Emergency-Purchase-of-Food-Assistance-for-Affected-Families-During-Calamities-Canned-Goods.pdf", "sha256": "3f2377d40332dbd2f80fbd31132a5a7c45b580b1d24d677e020d5c390622d0c2"},
            {"label": "PO — Canned Goods (2 Oct 2024)", "url": "https://procurement.batac.gov.ph/wp-content/uploads/2024/12/PO-Emergency-Purchase-of-Food-Assistance-for-Affected-Families-During-Calamities-Canned-Goods.pdf", "sha256": "67637ecf5938eeb5af9b79d8a3f81171598c8715ef4b3ee89d9e101ae24b6bf9"},
            {"label": "NTP — Canned Goods (2 Oct 2024)", "url": "https://procurement.batac.gov.ph/wp-content/uploads/2024/12/NTP-Emergency-Purchase-of-Food-Assistance-for-Affected-Families-During-Calamities-Canned-Goods.pdf", "sha256": "bd8f4eb6f6fe01f2dd6ba53c524ec36becacb69ae1658f72fe410051b56b2965"},
        ],
        "observation": "Signed LGU documents dated 2 Oct 2024 show exactly two emergency purchases. (1) Well-Milled Rice: NOA/PO/NTP to COUNTRY RICEMILL AND TRADING CORPORATION, Vintar Road, Laoag City — 21,000 bags of 10kg rice at PHP 530.00, total PHP 11,130,000.00, PO dated October 2 2024, mode NP-Emergency Purchase. (2) Canned Goods: NOA/PO/NTP to NEW JAVIER TRADING CORPORATION, Bantay, Ilocos Sur — 126,000 cans sardines 155g at PHP 23.00 (PHP 2,898,000.00) plus 63,000 cans corned beef 175g at PHP 44.00 (PHP 2,772,000.00), total PHP 5,670,000.00. Both quotes are dated October 1 2024 and the posts state 'PhilGEPS Reference No.: Emergency'. Signed PDFs are referenced by public URL and SHA-256, not committed to this repository.",
        "conclusion": "The five PhilGEPS award records 5303156/5303164/5322924 (rice, PHP 11,130,000 each) and 5301351/5303037 (canned goods, PHP 5,670,000 each) cannot be five independent purchases: the LGU documents show one rice award and one canned-goods award. Record 5303156 names New Javier for rice at PHP 11,130,000, conflicting with the signed documents (Country Ricemill for rice; New Javier for canned goods). The records stay gated and totals withheld until the LGU/BAC confirms which PhilGEPS records are erroneous; no adjusted total is inferred from these documents.",
        "effect": "Evidence only. No gate is overridden, no record is merged or deleted, and no amount is changed. Cross-title amount-signature findings were added because same-title matching missed the canned-goods pair.",
        "resolution": "unresolved",
    },
]

NULL_VALUES = {"", "NULL", "null", "None", "N/A", "NA", "-"}
CANONICAL_FIELDS = [
    "pe", "region", "province", "city", "government_branch", "org_type", "org_group",
    "bid_ref", "solicitation_no", "title", "classification", "procurement_mode",
    "category", "source_of_funds", "funding_instrument", "procurement_rules", "abc",
    "published_date", "closing_date", "delivery_location", "delivery_period",
    "line_item_no", "item_name", "item_description", "quantity", "uom", "item_budget",
    "bid_status", "award_ref", "award_title", "unspsc_code", "unspsc_description",
    "award_published_date", "award_date", "contract_amount", "award_status",
    "notice_to_proceed_date", "contract_effectivity_date", "contract_end_date",
    "awardee_org_id", "awardee", "awardee_country", "awardee_region",
    "awardee_province", "awardee_city", "awardee_size", "awardee_joint_venture",
]
ALIASES = {
    "pe": ["Procuring Entity (PE)"],
    "region": ["Region"], "province": ["Province"], "city": ["City/Municipality"],
    "government_branch": ["Government Branch"], "org_type": ["PE Organization Type"],
    "org_group": ["PE Organization Type (Grouped)"], "bid_ref": ["Bid Reference No."],
    "solicitation_no": ["Solicitation No."], "title": ["Notice Title"],
    "classification": ["Classification"], "procurement_mode": ["Procurement Mode"],
    "category": ["Procurement Category", "Business Category"],
    "source_of_funds": ["Source of Funds", "Funding Source"],
    "funding_instrument": ["Funding Instrument"],
    "procurement_rules": ["Applicable Procurement Rules", "Trade Agreement"],
    "abc": ["Approved Budget of the Contract"], "published_date": ["Published Date"],
    "closing_date": ["Closing Date"],
    "delivery_location": ["Area of Delivery/Project Location", "Area of Delivery"],
    "delivery_period": ["Delivery Period", "Contract Duration"],
    "line_item_no": ["Line Item No"], "item_name": ["Item Name"],
    "item_description": ["Item Description"], "quantity": ["Quantity"], "uom": ["UOM"],
    "item_budget": ["Item Budget"], "bid_status": ["Bid Notice Status"],
    "award_ref": ["Award Reference No."], "award_title": ["Award Title"],
    "unspsc_code": ["UNSPSC Code"], "unspsc_description": ["UNSPSC Description"],
    "award_published_date": ["Published Date(Award)"], "award_date": ["Award Date"],
    "contract_amount": ["Contract Amount"], "award_status": ["Award Notice Status"],
    "notice_to_proceed_date": ["Notice to Proceed Date"],
    "contract_effectivity_date": ["Contract Effectivity Date"],
    "contract_end_date": ["Contract End Date"], "awardee_org_id": ["Awardee OrgID"],
    "awardee": ["Awardee Organization Name"], "awardee_country": ["Country of Awardee"],
    "awardee_region": ["Region of Awardee"], "awardee_province": ["Province of Awardee"],
    "awardee_city": ["City/Municipality of Awardee"], "awardee_size": ["Awardee Size"],
    "awardee_joint_venture": ["Awardee Joint Venture"],
}
REQUIRED_FIELDS = ["pe", "city", "bid_ref", "title", "abc", "published_date", "line_item_no", "item_name", "item_budget", "bid_status"]
# Observed 2025 TSV row layout: the header contains Calendar Type, but rows do
# not carry that value; the final empty cell is ignored. Do not use header-name
# lookup for this file, or every field after Contract Duration shifts by one.
LEGACY_TSV_FIELDS = [
    "pe", "region", "province", "city", "government_branch", "org_type", "org_group",
    "bid_ref", "title", "classification", "procurement_mode", "category", "source_of_funds",
    "funding_instrument", "procurement_rules", "abc", "published_date", "closing_date",
    "delivery_location", "delivery_period", "line_item_no", "item_name", "item_description",
    "quantity", "uom", "item_budget", "bid_status", "award_ref", "award_title", "unspsc_code",
    "unspsc_description", "award_published_date", "award_date", "contract_amount", "award_status",
    "notice_to_proceed_date", "contract_effectivity_date", "contract_end_date", "awardee",
    "awardee_country", "awardee_region", "awardee_province", "awardee_city", "awardee_size",
    "awardee_joint_venture",
]
KNOWN_STATUSES = {"active", "awarded", "closed", "cancelled", "failed", "shortlisted"}


class SourceError(RuntimeError):
    pass


def log(*args: Any) -> None:
    print(*args)
    sys.stdout.flush()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def clean(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text in NULL_VALUES else text


def norm(value: Any) -> str:
    return re.sub(r"\s+", " ", clean(value)).casefold()


def decimal_value(value: Any) -> Decimal | None:
    text = clean(value).replace(",", "").replace("₱", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def json_number(value: Decimal | None) -> int | float | None:
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def decimal_sum(values) -> Decimal:
    total = Decimal(0)
    for value in values:
        if value is not None:
            total += value
    return total


def source_url(source: dict[str, Any]) -> str:
    return str(source["url"])


def layout_vote(row: list[str]) -> bool | None:
    """Detect the legacy shifted layout from status position, if decisive."""
    if len(row) <= 26:
        return None
    at26 = norm(row[26])
    at27 = norm(row[27]) if len(row) > 27 else ""
    status26 = at26 in KNOWN_STATUSES
    status27 = at27 in KNOWN_STATUSES
    if status26 and not status27:
        return True
    if status27 and not status26:
        return False
    return None


def read_source(source: dict[str, Any], data_dir: Path) -> dict[str, Any]:
    path = data_dir / source["file"]
    if not path.exists():
        raise SourceError(f"missing source file: {path}; download {source['download_url']}")
    selected_rows: list[dict[str, Any]] = []
    rows_total = rows_city = rows_location = 0
    with open(path, "r", newline="", encoding="utf-8-sig", errors="replace") as f:
        first = f.readline()
        f.seek(0)
        delimiter = "\t" if first.count("\t") > first.count(",") else ","
        reader = csv.reader(f, delimiter=delimiter)
        try:
            header = next(reader)
        except StopIteration as exc:
            raise SourceError(f"empty source: {path}") from exc
        legacy_header = "Calendar Type" in header and "Solicitation No." not in header
        legacy = False
        if legacy_header:
            # Do not infer layout from the delimiter. Sample decisive rows,
            # then rewind and validate every row using the selected layout.
            votes: list[bool] = []
            for sample_row in reader:
                vote = layout_vote(sample_row)
                if vote is not None:
                    votes.append(vote)
                if len(votes) >= 100:
                    break
            if not votes:
                raise SourceError(f"ambiguous legacy layout in {path}: no decisive status tripwire in sample")
            if any(votes) and not all(votes):
                raise SourceError(f"mixed legacy/current row layouts in {path}")
            legacy = votes[0]
            f.seek(0)
            reader = csv.reader(f, delimiter=delimiter)
            header = next(reader)
        indices: dict[str, int] = {}
        if legacy:
            if len(header) < len(LEGACY_TSV_FIELDS):
                raise SourceError(f"legacy header too short in {path}: {len(header)} columns")
            schema = "legacy-tsv-2025-positional" if delimiter == "\t" else "legacy-csv-2025-positional"
            pe_index, city_index = 0, 3
            status_index, budget_index = 26, 25
        else:
            schema = "current-header-aliases"
            lookup = {norm(name): i for i, name in enumerate(header)}
            for field in CANONICAL_FIELDS:
                for alias in ALIASES.get(field, []):
                    if norm(alias) in lookup:
                        indices[field] = lookup[norm(alias)]
                        break
            missing = [field for field in REQUIRED_FIELDS if field not in indices]
            if missing:
                raise SourceError(f"required columns missing in {path}: {missing}; found {header}")
            pe_index, city_index = indices["pe"], indices["city"]
            status_index, budget_index = indices["bid_status"], indices["item_budget"]
        for row_number, row in enumerate(reader, start=2):
            rows_total += 1
            if legacy:
                if len(row) < len(LEGACY_TSV_FIELDS):
                    row = row + [""] * (len(LEGACY_TSV_FIELDS) - len(row))
                if any(value.strip() and value.strip() not in NULL_VALUES for value in row[len(LEGACY_TSV_FIELDS):]):
                    raise SourceError(f"unexpected extra legacy values at {path}:{row_number}")
            else:
                if len(row) > len(header):
                    raise SourceError(f"malformed row {path}:{row_number}: expected at most {len(header)} columns, got {len(row)}")
                if len(row) < len(header):
                    row = row + [""] * (len(header) - len(row))
            # Status and numeric-budget tripwires run on every row in both
            # layouts, so a shifted comma file cannot look plausibly valid.
            status_value = row[status_index].strip()
            if status_value and norm(status_value) not in KNOWN_STATUSES:
                raise SourceError(f"status validation failed at {path}:{row_number}: {status_value!r}")
            budget_value = row[budget_index].strip()
            if budget_value and norm(budget_value) and decimal_value(budget_value) is None:
                raise SourceError(f"numeric item-budget validation failed at {path}:{row_number}: {budget_value!r}")
            pe_folded = row[pe_index].strip().casefold()
            city_folded = row[city_index].strip().casefold()
            is_city = pe_folded == CITY_PE or ("batac" in pe_folded and norm(row[pe_index]) == CITY_PE)
            is_location = city_folded == CITY_NAME or ("batac" in city_folded and norm(row[city_index]) == CITY_NAME)
            if is_city:
                rows_city += 1
            if is_location:
                rows_location += 1
            # National files contain hundreds of thousands of irrelevant rows.
            # Only materialize the full canonical record for the two pilot scopes.
            if not (is_city or is_location):
                continue
            if legacy:
                row_dict = {field: clean(row[i]) for i, field in enumerate(LEGACY_TSV_FIELDS)}
            else:
                row_dict = {field: clean(row[i]) for field, i in indices.items()}
            for field in CANONICAL_FIELDS:
                row_dict.setdefault(field, "")
            row_dict["_source_key"] = source["key"]
            row_dict["_period"] = source["period"]
            row_dict["_periods"] = {source["period"]}
            row_dict["_row_number"] = row_number
            selected_rows.append(row_dict)
    return {
        "source": source, "path": path, "sha256": sha256_file(path), "bytes": path.stat().st_size,
        "delimiter": delimiter, "schema": schema, "rows_total": rows_total,
        "rows_city_lgu": rows_city, "rows_location": rows_location, "selected_rows": selected_rows,
    }


def date_aliases(value: Any) -> set[str]:
    """Return raw and unambiguous ISO interpretations of a source date.

    Ambiguous day/month values deliberately retain multiple aliases for the
    duplicate gate; they are not silently assigned one interpretation.
    """
    raw = norm(value)
    if not raw:
        return set()
    aliases = {raw}
    match = re.fullmatch(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})", raw)
    if not match:
        return aliases
    first, second, third = match.groups()
    candidates: list[tuple[int, int, int]] = []
    if len(first) == 4:
        candidates.append((int(first), int(second), int(third)))
    elif len(third) == 4:
        year = int(third)
        a, b = int(first), int(second)
        if 1 <= a <= 12 and 1 <= b <= 31:
            candidates.append((year, a, b))  # month/day/year
        if 1 <= b <= 12 and 1 <= a <= 31:
            candidates.append((year, b, a))  # day/month/year
    for year, month, day in candidates:
        try:
            aliases.add(date(year, month, day).isoformat())
        except ValueError:
            pass
    return aliases


def date_identity(value: Any) -> str:
    """Use an ISO identity only when the source date has one valid interpretation."""
    aliases = date_aliases(value)
    iso = sorted(alias for alias in aliases if re.fullmatch(r"\d{4}-\d{2}-\d{2}", alias))
    return iso[0] if len(iso) == 1 else "raw:" + norm(value)


def notice_key_info(row: dict[str, Any]) -> tuple[bool, str, bool]:
    """Return (usable key, key, used award fallback) for one source row."""
    pe = norm(row["pe"])
    ref = clean(row["bid_ref"])
    if ref and ref != "0":
        return True, "ref|" + pe + "|" + ref, False
    complete = bool(clean(row["title"]) and clean(row["published_date"]))
    award_ref = clean(row["award_ref"])
    if not complete and award_ref:
        return True, "award|" + pe + "|" + award_ref, True
    key = "composite|" + "|".join([
        pe, norm(row["solicitation_no"]), norm(row["title"]), date_identity(row["published_date"]),
    ])
    return complete, key, False


def notice_key(row: dict[str, Any]) -> tuple[bool, str]:
    """Compatibility wrapper returning (usable key, key)."""
    usable, key, _ = notice_key_info(row)
    return usable, key


def row_identifiers(row: dict[str, Any]) -> list[str]:
    """Strong identifiers used to union rows belonging to one notice.

    A real bid reference and award reference are strong identity evidence.
    Metadata is used only with a normalized date identity; ambiguous dates stay
    raw and are checked by the cross-group duplicate gate instead of guessed.
    """
    pe = norm(row["pe"])
    identifiers: list[str] = []
    ref = clean(row["bid_ref"])
    if ref and ref != "0":
        identifiers.append("ref|" + pe + "|" + ref)
    award_ref = clean(row["award_ref"])
    if award_ref:
        identifiers.append("award|" + pe + "|" + award_ref)
    if clean(row["title"]) and clean(row["published_date"]):
        identity = date_identity(row["published_date"])
        if clean(row["solicitation_no"]):
            identifiers.append("meta|" + "|".join([pe, norm(row["solicitation_no"]), norm(row["title"]), identity]))
        else:
            # Legacy extracts have no solicitation column. Add delivery and ABC
            # to reduce the chance of merging same-title/same-date notices.
            identifiers.append("legacy|" + "|".join([pe, norm(row["title"]), identity, norm(row["delivery_location"]), clean(row["abc"])]))
    return identifiers


def row_fingerprint(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(clean(row.get(field)) for field in CANONICAL_FIELDS)


def component_identity(group_rows: list[dict[str, Any]]) -> tuple[str, str]:
    identifiers = sorted({identifier for row in group_rows for identifier in row_identifiers(row)})
    bases = sorted(notice_key_info(row)[1] for row in group_rows)
    if not identifiers:
        identifiers = ["fingerprint|" + "|".join(row_fingerprint(row)) for row in group_rows]
    digest = hashlib.sha256("\n".join(identifiers + bases).encode()).hexdigest()[:24]
    base = bases[0] if bases else "unknown"
    return base + "#" + digest, "philgeps-" + digest


def line_amount_award_signature(row: dict[str, Any]) -> tuple[Any, ...] | None:
    """Evidence for a possible duplicate across different publication dates.

    Item names and award references are intentionally excluded: spelling
    corrections and reposted award IDs must not hide an otherwise exact match.
    """
    required = [row["line_item_no"], row["abc"], row["item_budget"], row["contract_amount"], row["award_date"]]
    if not all(clean(value) for value in required):
        return None
    return (
        norm(row["pe"]), norm(row["title"]), clean(row["line_item_no"]),
        norm(row["quantity"]), norm(row["uom"]), decimal_value(row["abc"]),
        decimal_value(row["item_budget"]), decimal_value(row["contract_amount"]),
        date_identity(row["award_date"]),
    )


def amount_award_signature(row: dict[str, Any]) -> tuple[Any, ...] | None:
    """Cross-title duplicate evidence: same supplier, award date and amounts.

    Title and award reference are excluded so a reposted record with an edited
    title cannot hide an otherwise identical award. Item name is included to
    reduce false positives across genuinely different procurements. This
    signature is only used to FLAG pairs for reconciliation; it never merges
    components or changes an amount by itself.
    """
    required = [row["award_date"], row["awardee"], row["abc"], row["item_budget"],
                row["quantity"], row["uom"], row["line_item_no"], row["item_name"]]
    if not all(clean(value) for value in required):
        return None
    return (
        norm(row["pe"]), date_identity(row["award_date"]), norm(row["awardee"]),
        decimal_value(row["abc"]), decimal_value(row["item_budget"]),
        decimal_value(row["contract_amount"]), norm(row["quantity"]), norm(row["uom"]),
        clean(row["line_item_no"]), norm(row["item_name"]),
    )


def title_relation(left: str, right: str) -> str:
    """Classify how two normalized titles differ, strongest match first."""
    if not left or not right:
        return "missing"
    if left == right:
        return "same"
    if left in right or right in left:
        return "substring"
    left_tokens, right_tokens = set(left.split()), set(right.split())
    union = left_tokens | right_tokens
    if union and len(left_tokens & right_tokens) / len(union) >= 0.6:
        return "similar"
    return "different"


TITLE_RELATION_STRENGTH = {"missing": 0, "different": 1, "similar": 2, "substring": 3, "same": 4}
# Severity used when several amount-signature components merge into one
# cross-title finding: the published top-level date_relation is the most
# severe component relation, so the merge is independently recomputable.
DATE_RELATION_SEVERITY = {"compatible": 0, "missing": 1, "unparseable": 2, "different": 3}


def distinctness_evidence(left_info: dict[str, Any], right_info: dict[str, Any]) -> list[str]:
    """Positive evidence that two components are genuinely different notices.

    Distinct real bid references ALONE are not enough: a repost can receive a
    new reference. Following the MMSU primary-source precedent, we require
    component-wide DISJOINT solicitation numbers or delivery locations — set
    inequality is not enough ({S1,S2} vs {S2,S3} shares S2). Without such
    evidence a pair stays "unresolved" and blocks complete headlines.
    """
    evidence = []
    left_solic, right_solic = left_info["solicitations"], right_info["solicitations"]
    if left_solic and right_solic and left_solic.isdisjoint(right_solic):
        evidence.append("disjoint solicitation numbers")
    left_del, right_del = left_info["deliveries"], right_info["deliveries"]
    if left_del and right_del and left_del.isdisjoint(right_del):
        evidence.append("disjoint delivery locations")
    return evidence


def signature_key(signature: tuple[Any, ...]) -> str:
    """Canonical JSON form of a line/amount signature for publication and audit."""
    return json.dumps([str(value) if isinstance(value, Decimal) else value for value in signature], ensure_ascii=False)


# Raw source fields published for every finding side so an independent auditor
# can recompute the signatures and every decisive flag itself, instead of
# trusting the importer's serialized signatures or booleans. Values are the
# cleaned canonical source strings; the auditor applies its own normalization.
# The final two fields are LOCATORS (_source_key, _row_number) so the auditor
# can re-read the exact row from the SHA-verified source CSV and confirm the
# published row is authentic rather than forged.
AUDIT_ROW_FIELDS = [
    "pe", "title", "line_item_no", "quantity", "uom", "abc", "item_budget",
    "contract_amount", "award_date", "awardee", "item_name", "published_date",
    "bid_ref", "award_ref", "solicitation_no", "delivery_location", "category",
    "classification", "procurement_mode", "_source_key", "_row_number",
]


def audit_row(row: dict[str, Any]) -> list[str]:
    return ["" if row.get(field) is None else str(row.get(field)) for field in AUDIT_ROW_FIELDS]


def audit_evidence(left_info: dict[str, Any], right_info: dict[str, Any]) -> dict[str, Any]:
    """The exact source rows behind each side of a finding (see AUDIT_ROW_FIELDS)."""
    return {
        "left_rows": [audit_row(row) for row in left_info["rows"]],
        "right_rows": [audit_row(row) for row in right_info["rows"]],
    }


def evidence_values(left_info: dict[str, Any], right_info: dict[str, Any]) -> dict[str, Any]:
    """Publish every input behind the resolution logic for independent audit.

    Includes the date aliases/unparseable flags, descriptive metadata and real
    bid references, so descriptive_conflict, date_relation and curated
    membership can be recomputed without trusting the importer's booleans.
    """
    return {
        "left_solicitations": sorted(left_info["solicitations"]),
        "right_solicitations": sorted(right_info["solicitations"]),
        "left_deliveries": sorted(left_info["deliveries"]),
        "right_deliveries": sorted(right_info["deliveries"]),
        "left_categories": sorted(left_info["categories"]),
        "right_categories": sorted(right_info["categories"]),
        "left_classifications": sorted(left_info["classifications"]),
        "right_classifications": sorted(right_info["classifications"]),
        "left_modes": sorted(left_info["modes"]),
        "right_modes": sorted(right_info["modes"]),
        "left_dates": sorted(left_info["dates"]),
        "right_dates": sorted(right_info["dates"]),
        "left_raw_dates": sorted(left_info["raw_dates"]),
        "right_raw_dates": sorted(right_info["raw_dates"]),
        "left_unparseable": left_info["unparseable"],
        "right_unparseable": right_info["unparseable"],
        "left_refs": sorted(left_info["refs"]),
        "right_refs": sorted(right_info["refs"]),
        "left_titles": sorted(left_info["titles"]),
        "right_titles": sorted(right_info["titles"]),
        "left_awards": sorted(left_info["awards"]),
        "right_awards": sorted(right_info["awards"]),
        "left_line_signatures": sorted(signature_key(signature) for signature in left_info["matches"]),
        "right_line_signatures": sorted(signature_key(signature) for signature in right_info["matches"]),
        "left_amount_signatures": sorted(signature_key(signature) for signature in left_info["amount_matches"]),
        "right_amount_signatures": sorted(signature_key(signature) for signature in right_info["amount_matches"]),
    }


def descriptive_conflict(left_info: dict[str, Any], right_info: dict[str, Any], date_relation: str) -> bool:
    """Conflicting descriptive metadata means raw location/solicitation strings
    cannot resolve a pair: a corrected repost looks exactly like that. Such
    pairs stay unresolved unless curated primary evidence says otherwise."""
    if date_relation in {"different", "unparseable"}:
        return True
    for field in ("categories", "classifications", "modes"):
        left, right = left_info[field], right_info[field]
        if left and right and left != right:
            return True
    return False


# Curated primary-source resolutions, keyed by the real bid references they
# cover. Only entries explicitly marked resolution="resolved_distinct" in
# IDENTITY_EVIDENCE qualify; evidence never overrides gates implicitly. The
# references must appear on OPPOSITE sides of the pair and, when the entry
# publishes notice_ids, the finding must be exactly the reviewed notice pair:
# curated evidence is side- and notice-bound, never a union-wide substring.
CURATED_DISTINCT_ENTRIES = [
    entry for entry in IDENTITY_EVIDENCE if entry.get("resolution") == "resolved_distinct"
]


def curated_distinct(left_info: dict[str, Any], right_info: dict[str, Any],
                     left_id: str = "", right_id: str = "") -> bool:
    notice_ids = {left_id, right_id}
    for entry in CURATED_DISTINCT_ENTRIES:
        references = set(entry["references"])
        expected_notice_ids = set(entry.get("notice_ids") or [])
        if expected_notice_ids and notice_ids != expected_notice_ids:
            continue
        left_refs, right_refs = left_info["refs"], right_info["refs"]
        # Exactly one curated reference per side, together covering the pair.
        if len(left_refs & references) == 1 and len(right_refs & references) == 1:
            if (left_refs | right_refs) & references == references:
                return True
    return False


def cross_group_findings(components: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Report every same-title split, gating exact duplicate evidence.

    Different and unparseable dates are never silently discarded. Exact
    line-item/amount/award-date matches are gated even across publication
    dates; other distinct strong identifiers remain review findings.
    """
    signatures: dict[tuple[str, str], dict[int, dict[str, Any]]] = defaultdict(
        lambda: defaultdict(lambda: {"dates": set(), "refs": set(), "awards": set(), "matches": set(), "amount_matches": set(), "titles": set(), "unparseable": False, "solicitations": set(), "deliveries": set(), "categories": set(), "classifications": set(), "modes": set(), "raw_dates": set(), "rows": []})
    )
    identities = {root: component_identity(group_rows) for root, group_rows in components.items()}
    for root, group_rows in components.items():
        for row in group_rows:
            if not clean(row["title"]):
                continue
            signature = (norm(row["pe"]), norm(row["title"]))
            info = signatures[signature][root]
            info["rows"].append(row)
            info["titles"].add(norm(row["title"]))
            raw_date = clean(row["published_date"])
            if raw_date:
                info["raw_dates"].add(raw_date)
            aliases = date_aliases(raw_date)
            info["dates"].update(aliases)
            if raw_date and not any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", alias) for alias in aliases):
                info["unparseable"] = True
            ref = clean(row["bid_ref"])
            if ref and ref != "0":
                info["refs"].add(ref)
            award = clean(row["award_ref"])
            if award:
                info["awards"].add(award)
            solicitation = clean(row["solicitation_no"])
            if solicitation:
                info["solicitations"].add(norm(solicitation))
            delivery = clean(row["delivery_location"])
            if delivery:
                info["deliveries"].add(norm(delivery))
            for field, key in (("category", "categories"), ("classification", "classifications"), ("procurement_mode", "modes")):
                value = clean(row[field])
                if value:
                    info[key].add(norm(value))
            match = line_amount_award_signature(row)
            if match is not None:
                info["matches"].add(match)
            amount_match = amount_award_signature(row)
            if amount_match is not None:
                info["amount_matches"].add(amount_match)
    findings: list[dict[str, Any]] = []
    reported_pairs: set[tuple[int, int]] = set()
    for (pe, title), by_root in signatures.items():
        roots = sorted(by_root)
        for index, left in enumerate(roots):
            for right in roots[index + 1:]:
                left_info, right_info = by_root[left], by_root[right]
                left_dates, right_dates = left_info["dates"], right_info["dates"]
                compatible = not left_dates or not right_dates or bool(left_dates & right_dates)
                exact_match = bool(left_info["matches"] & right_info["matches"])
                if not left_dates or not right_dates:
                    date_relation = "missing"
                elif compatible:
                    date_relation = "compatible"
                elif left_info["unparseable"] or right_info["unparseable"]:
                    date_relation = "unparseable"
                else:
                    date_relation = "different"
                mixed_reference = bool(left_info["refs"]) != bool(right_info["refs"])
                placeholder_without_award = not left_info["refs"] and not right_info["refs"] and (not left_info["awards"] or not right_info["awards"])
                gated = exact_match or ((mixed_reference or placeholder_without_award) and date_relation in {"compatible", "missing", "unparseable"})
                if exact_match:
                    reason = "exact line-item/amount/award-date match across components"
                elif mixed_reference:
                    reason = "mixed real/placeholder reference"
                elif placeholder_without_award:
                    reason = "placeholder rows without distinct award evidence"
                elif date_relation in {"different", "unparseable"}:
                    reason = "same title with different or unparseable dates; reconciliation required"
                else:
                    reason = "same title and compatible dates; reconciliation required"
                positive_evidence = distinctness_evidence(left_info, right_info)
                # Strong duplicate/identity-conflict evidence and conflicting
                # descriptive metadata always win over an exemption. Only
                # curated primary evidence can override an exact match.
                conflicting = exact_match or mixed_reference or placeholder_without_award
                metadata_conflict = descriptive_conflict(left_info, right_info, date_relation)
                curated = curated_distinct(left_info, right_info, identities[left][1], identities[right][1])
                resolved_distinct = curated or (bool(positive_evidence) and not conflicting and not metadata_conflict)
                if resolved_distinct:
                    gated = False
                    resolution = "resolved_distinct"
                    reason = ("curated primary-source evidence" if curated else "positive distinctness evidence (" + ", ".join(positive_evidence) + ")") + "; retained as separate notices"
                else:
                    resolution = "unresolved"
                left_key, left_id = identities[left]
                right_key, right_id = identities[right]
                findings.append({
                    "pe": pe, "title": title, "gated": gated, "reason": reason,
                    "finding_kind": "same_title",
                    "amount_signature_match": bool(left_info["amount_matches"] & right_info["amount_matches"]),
                    "date_relation": date_relation, "exact_match": exact_match,
                    "resolution": resolution, "distinctness_evidence": positive_evidence,
                    "evidence_values": evidence_values(left_info, right_info),
                    "descriptive_conflict": metadata_conflict, "curated_evidence": curated,
                    "mixed_reference": mixed_reference, "placeholder_without_award": placeholder_without_award,
                    "audit": audit_evidence(left_info, right_info),
                    "notice_ids": [left_id, right_id], "notice_keys": [left_key, right_key],
                })
                reported_pairs.add((left, right))
    # Second pass: identical supplier/award-date/amount signatures whose titles
    # differ. Primary-source review of the Batac food-assistance records showed
    # that same-title matching alone misses reposted awards with edited titles.
    amount_signatures: dict[tuple[Any, ...], dict[int, dict[str, Any]]] = defaultdict(
        lambda: defaultdict(lambda: {"titles": set(), "dates": set(), "unparseable": False, "refs": set(), "awards": set(), "matches": set(), "amount_matches": set(), "solicitations": set(), "deliveries": set(), "categories": set(), "classifications": set(), "modes": set(), "raw_dates": set(), "rows": []})
    )
    for root, group_rows in components.items():
        for row in group_rows:
            signature = amount_award_signature(row)
            if signature is None:
                continue
            info = amount_signatures[signature][root]
            info["rows"].append(row)
            info["titles"].add(norm(row["title"]))
            info["amount_matches"].add(signature)
            award = clean(row["award_ref"])
            if award:
                info["awards"].add(award)
            line_match = line_amount_award_signature(row)
            if line_match is not None:
                info["matches"].add(line_match)
            ref = clean(row["bid_ref"])
            if ref and ref != "0":
                info["refs"].add(ref)
            solicitation = clean(row["solicitation_no"])
            if solicitation:
                info["solicitations"].add(norm(solicitation))
            delivery = clean(row["delivery_location"])
            if delivery:
                info["deliveries"].add(norm(delivery))
            for field, key in (("category", "categories"), ("classification", "classifications"), ("procurement_mode", "modes")):
                value = clean(row[field])
                if value:
                    info[key].add(norm(value))
            raw_date = clean(row["published_date"])
            if raw_date:
                info["raw_dates"].add(raw_date)
            aliases = date_aliases(raw_date)
            info["dates"].update(aliases)
            if raw_date and not any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", alias) for alias in aliases):
                info["unparseable"] = True
    cross_title: dict[tuple[int, int], dict[str, Any]] = {}
    for signature, by_root in amount_signatures.items():
        roots = sorted(by_root)
        for index, left in enumerate(roots):
            for right in roots[index + 1:]:
                if (left, right) in reported_pairs:
                    continue
                left_info, right_info = by_root[left], by_root[right]
                pairs = [(lt, rt) for lt in left_info["titles"] for rt in right_info["titles"] if lt and rt and lt != rt]
                if not pairs:
                    continue
                relation = max((title_relation(lt, rt) for lt, rt in pairs), key=lambda value: TITLE_RELATION_STRENGTH[value])
                left_dates, right_dates = left_info["dates"], right_info["dates"]
                compatible = not left_dates or not right_dates or bool(left_dates & right_dates)
                if not left_dates or not right_dates:
                    date_relation = "missing"
                elif compatible:
                    date_relation = "compatible"
                elif left_info["unparseable"] or right_info["unparseable"]:
                    date_relation = "unparseable"
                else:
                    date_relation = "different"
                # Identical supplier/award-date/line/amount signatures across
                # different titles are strong duplicate evidence: descriptive
                # metadata alone never resolves them, and an initially gated
                # finding is never cleared. Only curated primary evidence can.
                # Mixed real/placeholder references always gate. Distinct real
                # references alone still leave the pair unresolved.
                distinct_real_refs = bool(left_info["refs"]) and bool(right_info["refs"]) and left_info["refs"] != right_info["refs"]
                mixed_reference = bool(left_info["refs"]) != bool(right_info["refs"])
                gated = (relation in {"substring", "similar"} and not distinct_real_refs) or mixed_reference
                curated = curated_distinct(left_info, right_info, identities[left][1], identities[right][1])
                resolved_distinct = curated
                if curated:
                    gated = False
                    reason = "curated primary-source evidence; retained as separate notices"
                elif mixed_reference:
                    reason = f"identical supplier/award-date/amount signature with {relation} titles and mixed real/placeholder bid references; reconciliation required"
                elif distinct_real_refs:
                    reason = f"identical supplier/award-date/amount signature with {relation} titles and distinct real bid references, but no positive distinctness evidence; unresolved"
                else:
                    reason = f"identical supplier/award-date/amount signature across components with {relation} titles and no distinct real bid references; reconciliation required"
                resolution = "resolved_distinct" if resolved_distinct else "unresolved"
                positive_evidence = distinctness_evidence(left_info, right_info)
                metadata_conflict = descriptive_conflict(left_info, right_info, date_relation)
                left_key, left_id = identities[left]
                right_key, right_id = identities[right]
                titles = sorted(left_info["titles"] | right_info["titles"])
                finding = {
                    "pe": signature[0], "title": " / ".join(titles), "titles": titles,
                    "finding_kind": "cross_title",
                    "gated": gated, "reason": reason,
                    "date_relation": date_relation, "exact_match": False,
                    "amount_signature_match": True, "title_relation": relation,
                    "distinct_real_references": distinct_real_refs, "mixed_reference": mixed_reference,
                    "resolution": resolution, "distinctness_evidence": positive_evidence,
                    "evidence_values": evidence_values(left_info, right_info),
                    "descriptive_conflict": metadata_conflict, "curated_evidence": curated,
                    "notice_ids": [left_id, right_id], "notice_keys": [left_key, right_key],
                }
                # Each amount-signature pair is published separately with its
                # own raw rows, so an independent auditor can recompute every
                # component and then verify the any-unresolved/any-gated merge
                # instead of trusting unioned evidence.
                finding["signature_components"] = [{
                    "gated": gated, "reason": reason, "date_relation": date_relation,
                    "title_relation": relation, "distinct_real_references": distinct_real_refs,
                    "mixed_reference": mixed_reference, "resolution": resolution,
                    "descriptive_conflict": metadata_conflict, "curated_evidence": curated,
                    "distinctness_evidence": positive_evidence,
                    "audit": audit_evidence(left_info, right_info),
                }]
                existing = cross_title.get((left, right))
                if existing is None:
                    cross_title[(left, right)] = finding
                else:
                    # Any unresolved signature keeps the pair unresolved and any
                    # gated signature keeps it gated; evidence is never discarded.
                    existing["gated"] = existing["gated"] or finding["gated"]
                    if existing["resolution"] != "resolved_distinct" or finding["resolution"] != "resolved_distinct":
                        existing["resolution"] = "unresolved"
                    existing["titles"] = sorted(set(existing["titles"]) | set(titles))
                    existing["title"] = " / ".join(existing["titles"])
                    if finding["reason"] not in existing["reason"]:
                        existing["reason"] = existing["reason"] + " | " + finding["reason"]
                    existing["distinctness_evidence"] = sorted(set(existing["distinctness_evidence"]) | set(finding["distinctness_evidence"]))
                    existing["distinct_real_references"] = existing["distinct_real_references"] or finding["distinct_real_references"]
                    existing["mixed_reference"] = existing["mixed_reference"] or finding["mixed_reference"]
                    existing["descriptive_conflict"] = existing["descriptive_conflict"] or finding["descriptive_conflict"]
                    existing["curated_evidence"] = existing["curated_evidence"] or finding["curated_evidence"]
                    if TITLE_RELATION_STRENGTH[relation] > TITLE_RELATION_STRENGTH[existing["title_relation"]]:
                        existing["title_relation"] = relation
                    if DATE_RELATION_SEVERITY[date_relation] > DATE_RELATION_SEVERITY[existing["date_relation"]]:
                        existing["date_relation"] = date_relation
                    for key, value in finding["evidence_values"].items():
                        if isinstance(value, list):
                            existing["evidence_values"][key] = sorted(set(existing["evidence_values"][key]) | set(value))
                        else:
                            existing["evidence_values"][key] = existing["evidence_values"][key] or value
                    existing["signature_components"].extend(finding["signature_components"])
    findings.extend(cross_title.values())
    return findings


def cross_group_duplicates(components: dict[int, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Compatibility wrapper returning only gated suspicious splits."""
    return [finding for finding in cross_group_findings(components) if finding["gated"]]


def first_value(rows: list[dict[str, Any]], field: str) -> str:
    for row in rows:
        if clean(row.get(field)):
            return clean(row[field])
    return ""


def distinct_values(rows: list[dict[str, Any]], field: str) -> list[str]:
    return sorted({clean(row.get(field)) for row in rows if clean(row.get(field))})


def numeric_values(rows: list[dict[str, Any]], field: str) -> list[Decimal]:
    values = {decimal_value(row.get(field)) for row in rows}
    return sorted(value for value in values if value is not None)


def build_notices(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Union strong identities, then aggregate without hiding conflicts."""
    parent = list(range(len(rows)))
    component_refs = [
        {clean(row["bid_ref"])} if clean(row["bid_ref"]) and clean(row["bid_ref"]) != "0" else set()
        for row in rows
    ]

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root == right_root:
            return
        left_refs, right_refs = component_refs[left_root], component_refs[right_root]
        # A real bid reference is stronger identity evidence than shared title
        # metadata. Never merge two different real references into one notice.
        if left_refs and right_refs and left_refs != right_refs:
            return
        parent[right_root] = left_root
        component_refs[left_root].update(component_refs[right_root])

    seen: dict[str, int] = {}
    incomplete_keys = 0
    award_fallback_rows = 0
    for index, row in enumerate(rows):
        usable, _, fallback = notice_key_info(row)
        if not usable:
            incomplete_keys += 1
        if fallback:
            award_fallback_rows += 1
        for identifier in row_identifiers(row):
            if identifier in seen:
                union(index, seen[identifier])
            else:
                seen[identifier] = index
    components: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for index, row in enumerate(rows):
        components[find(index)].append(row)
    group_findings = cross_group_findings(components)
    duplicate_groups = [finding for finding in group_findings if finding["gated"]]

    notices: list[dict[str, Any]] = []
    duplicate_rows = 0
    line_variant_count = 0
    metadata_conflicts = 0
    line_item_conflicts = 0
    identifier_conflicts = 0
    multi_award_components = 0
    award_grain_conflicts = 0
    anonymous_line_conflicts = 0
    delivery_variants = 0
    mixed_reference_components = 0
    mixed_reference_samples: list[dict[str, Any]] = []
    for group_rows in components.values():
        key, notice_id = component_identity(group_rows)
        # Dedup line items by line identity + award identity. The latest period
        # is retained for corrected rows; all differing fields are recorded.
        group_duplicate_rows = 0
        group_variant_count = 0
        line_groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
        for row in group_rows:
            line_no = clean(row["line_item_no"])
            # Line number is the base identity when present. Name spelling and
            # award-reference variants must not create a fresh, countable line.
            line_key = ("line", line_no) if line_no else ("anonymous", row_fingerprint(row))
            line_groups[line_key].append(row)
        # Without a line number there is no stable line identity: two different
        # fingerprints may be two genuine lines or one corrected line. Fail
        # closed instead of summing incompatible representatives. Rows that
        # carry NO line-item content (empty name/description/quantity/UOM/
        # budget) are award/metadata rows, not line identities, so they cannot
        # create a conflict by themselves.
        def has_line_content(row: dict[str, Any]) -> bool:
            return any(clean(row.get(field)) for field in ["line_item_no", "item_name", "item_description", "quantity", "uom", "item_budget"])

        anonymous_content_keys = {
            key for key, items in line_groups.items()
            if key[0] == "anonymous" and any(has_line_content(row) for row in items)
        }
        anonymous_line_conflict = len(anonymous_content_keys) > 1
        if anonymous_line_conflict:
            anonymous_line_conflicts += 1
        rows_unique: list[dict[str, Any]] = []
        variants_by_line: list[list[dict[str, Any]]] = []
        line_conflict_fields: set[str] = set()

        def latest(variant_items: list[dict[str, Any]]) -> dict[str, Any]:
            variant = dict(max(variant_items, key=lambda row: (row["_period"], row["_source_key"], row["_row_number"])))
            variant["_source_keys"] = sorted({source for item in variant_items for source in item.get("_source_keys", [item["_source_key"]])})
            variant["_periods"] = sorted({period for item in variant_items for period in item.get("_periods", {item["_period"]})})
            variant["_source_row_count"] = len(variant_items)
            return variant

        for items in line_groups.values():
            variant_groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
            for row in items:
                variant_groups[row_fingerprint(row)].append(row)
            ordered_variants = sorted(
                variant_groups.values(),
                key=lambda variants: max((row["_period"], row["_source_key"], row["_row_number"]) for row in variants),
            )
            # The latest-period variant is the representative; every other
            # variant is preserved on the line item instead of being summed or
            # silently dropped. Line number is the base identity, so spelling
            # corrections and reposted award IDs cannot create a fresh line.
            representative = latest(ordered_variants[-1])
            for field in CANONICAL_FIELDS:
                if len({norm(item.get(field)) for item in items}) > 1:
                    line_conflict_fields.add(field)
            rows_unique.append(representative)
            variants_by_line.append([latest(variant_items) for variant_items in ordered_variants])
            group_duplicate_rows += len(items) - len(variant_groups)
            group_variant_count += len(variant_groups) - 1
        if anonymous_line_conflict:
            line_conflict_fields.add("line_item_no")
        if line_conflict_fields:
            line_item_conflicts += 1
        duplicate_rows += group_duplicate_rows
        line_variant_count += group_variant_count

        # Numeric and metadata checks use all source rows, so dedup cannot hide
        # a corrected/conflicting value from the gates.
        abc_values = numeric_values(group_rows, "abc")
        contract_values = numeric_values(group_rows, "contract_amount")
        abc_status = "ok" if len(abc_values) == 1 else "missing" if not abc_values else "conflict"
        contract_status = "ok" if len(contract_values) == 1 else "missing" if not contract_values else "conflict"
        statuses = distinct_values(group_rows, "bid_status")
        status = statuses[0] if len(statuses) == 1 else "Mixed" if statuses else "Unknown"
        award_fields = ["award_ref", "award_title", "contract_amount", "award_date", "awardee"]
        award_present = any(clean(row.get(field)) for row in group_rows for field in award_fields)
        award_refs = distinct_values(group_rows, "award_ref")
        multi_award = len(award_refs) > 1
        if multi_award:
            multi_award_components += 1
            if contract_status == "ok":
                # Several awards under one notice make a single repeated
                # Contract Amount ambiguous (per-award versus notice total).
                # Keep the source values visible but withhold the headline.
                contract_status = "multi_award"
        award_grain_status = "no_award_data" if not award_present else "multi_award" if multi_award else "single_award"
        metadata_fields = ["title", "solicitation_no", "published_date", "classification", "procurement_mode"]
        def metadata_value(row: dict[str, Any], field: str) -> str:
            return date_identity(row.get(field)) if field == "published_date" else norm(row.get(field))
        conflict_fields = [field for field in metadata_fields if len({metadata_value(row, field) for row in group_rows}) > 1]
        if conflict_fields:
            metadata_conflicts += 1
        delivery_locations = distinct_values(group_rows, "delivery_location")
        if len(delivery_locations) > 1:
            delivery_variants += 1
        valid_refs = sorted({clean(row["bid_ref"]) for row in group_rows if clean(row["bid_ref"]) and clean(row["bid_ref"]) != "0"})
        if len(valid_refs) > 1:
            identifier_conflicts += 1
        placeholder_reference = any(not clean(row["bid_ref"]) or clean(row["bid_ref"]) == "0" for row in group_rows)
        # Metadata/legacy identifiers must not silently merge different award
        # references without consistent real-reference evidence. This covers
        # both no-real-reference merges and real+placeholder mixtures (R1/A-1
        # with 0/A-2), which previously escaped the gate whenever one real
        # reference existed.
        award_grain_conflict = multi_award and (not valid_refs or placeholder_reference)
        if not valid_refs and multi_award:
            award_grain_conflict_reason = "multiple award references with no real bid reference"
        elif multi_award and placeholder_reference:
            award_grain_conflict_reason = "multiple award references mixed across real and placeholder bid references"
        else:
            award_grain_conflict_reason = ""
        if award_grain_conflict:
            award_grain_conflicts += 1
        if valid_refs and placeholder_reference:
            mixed_reference_components += 1
            if len(mixed_reference_samples) < 5:
                mixed_reference_samples.append({"pe": first_value(group_rows, "pe"), "title": first_value(group_rows, "title"), "bid_reference_nos": valid_refs})
        ref = valid_refs[0] if valid_refs else first_value(rows_unique, "bid_ref")
        periods = sorted({period for row in group_rows for period in row.get("_periods", {row["_period"]})})
        source_keys = sorted({source for row in group_rows for source in row.get("_source_keys", [row["_source_key"]])})
        def line_item_payload(row: dict[str, Any]) -> dict[str, Any]:
            return {
                "line_item_no": row["line_item_no"], "item_name": row["item_name"],
                "item_description": row["item_description"], "quantity": row["quantity"],
                "uom": row["uom"], "item_budget_php": json_number(decimal_value(row["item_budget"])),
                "award_ref": row["award_ref"], "contract_amount_php": json_number(decimal_value(row["contract_amount"])),
                "bid_status": row["bid_status"], "published_date_raw": row["published_date"],
                "periods": sorted(row.get("_periods", {row["_period"]})),
                "source_keys": sorted(row.get("_source_keys", [row["_source_key"]])),
                "source_row_count": row.get("_source_row_count", 1),
            }

        line_items = []
        for row, variants in zip(rows_unique, variants_by_line):
            payload = line_item_payload(row)
            payload["variant_count"] = len(variants)
            payload["variants"] = [line_item_payload(variant) for variant in variants]
            line_items.append(payload)
        line_items.sort(key=lambda item: (decimal_value(item["line_item_no"]) is None, decimal_value(item["line_item_no"]) or Decimal(0), item["item_name"], item["award_ref"]))
        budget_values = [decimal_value(row["item_budget"]) for row in rows_unique]
        item_budget_available_total = decimal_sum(budget_values)
        if line_conflict_fields:
            item_budget_total, item_budget_total_status = None, "conflict"
        elif not budget_values or all(value is None for value in budget_values):
            item_budget_total, item_budget_total_status = None, "missing"
        elif any(value is None for value in budget_values):
            item_budget_total, item_budget_total_status = None, "incomplete"
        else:
            item_budget_total, item_budget_total_status = json_number(item_budget_available_total), "ok"
        notices.append({
            "id": notice_id, "notice_key": key,
            "pe": first_value(rows_unique, "pe"), "region": first_value(rows_unique, "region"),
            "province": first_value(rows_unique, "province"), "city": first_value(rows_unique, "city"),
            "bid_reference_no": ref, "bid_reference_nos": valid_refs, "has_placeholder_reference": placeholder_reference,
            "solicitation_no": first_value(rows_unique, "solicitation_no"),
            "title": first_value(rows_unique, "title"), "classification": first_value(rows_unique, "classification"),
            "procurement_mode": first_value(rows_unique, "procurement_mode"), "category": first_value(rows_unique, "category"),
            "source_of_funds": first_value(rows_unique, "source_of_funds"),
            "funding_instrument": first_value(rows_unique, "funding_instrument"),
            "delivery_location": first_value(rows_unique, "delivery_location"),
            "delivery_locations": delivery_locations,
            "published_date_raw": first_value(rows_unique, "published_date"),
            "closing_date_raw": first_value(rows_unique, "closing_date"),
            "period": periods[-1] if periods else "", "periods": periods, "source_keys": source_keys,
            "bid_notice_status": status, "bid_notice_statuses": statuses,
            "abc_php": json_number(abc_values[0] if abc_status == "ok" else None), "abc_status": abc_status,
            "abc_conflict_values_php": [json_number(value) for value in abc_values] if abc_status == "conflict" else [],
            "contract_amount_php": json_number(contract_values[0] if contract_status == "ok" else None),
            "contract_status": contract_status,
            "contract_conflict_values_php": [json_number(value) for value in contract_values] if contract_status == "conflict" else [],
            "award_data_present": award_present,
            "award_reference_nos": award_refs,
            "award_grain_status": award_grain_status,
            "award_grain_conflict": award_grain_conflict,
            "award_grain_conflict_reason": award_grain_conflict_reason,
            "award_titles": distinct_values(group_rows, "award_title"),
            "awardees": distinct_values(group_rows, "awardee"),
            "award_dates_raw": distinct_values(group_rows, "award_date"),
            "award_statuses": distinct_values(group_rows, "award_status"),
            "line_item_count": len(line_items), "source_row_count": len(group_rows),
            "duplicate_row_count": group_duplicate_rows,
            "line_variant_count": group_variant_count,
            "item_budget_total_php": item_budget_total,
            "item_budget_total_status": item_budget_total_status,
            "item_budget_available_total_php": None if anonymous_line_conflict else json_number(item_budget_available_total),
            "anonymous_line_conflict": anonymous_line_conflict,
            "item_budget_row_count": sum(decimal_value(row["item_budget"]) is not None for row in rows_unique),
            "metadata_conflict_fields": conflict_fields,
            "line_item_conflict_fields": sorted(line_conflict_fields), "line_items": line_items,
        })
    notices.sort(key=lambda notice: (notice["period"], notice["title"], notice["id"]))
    ids = [notice["id"] for notice in notices]
    # Every notice carries its reconciliation state. "unresolved" blocks any
    # complete headline; "resolved_distinct" means positive evidence (different
    # solicitation numbers or disjoint delivery locations) supports counting
    # both notices; "clear" means no suspect pair was found.
    findings_by_notice: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for finding in group_findings:
        for notice_id in finding["notice_ids"]:
            findings_by_notice[notice_id].append(finding)
    for notice in notices:
        linked = findings_by_notice.get(notice["id"], [])
        notice["reconciliation_findings"] = [
            {
                "reason": finding["reason"], "gated": finding["gated"],
                "resolution": finding["resolution"], "date_relation": finding["date_relation"],
                "notice_ids": finding["notice_ids"],
                "amount_signature_match": finding.get("amount_signature_match", False),
                "title_relation": finding.get("title_relation"),
            }
            for finding in linked
        ]
        if any(finding["resolution"] == "unresolved" for finding in linked):
            notice["reconciliation_status"] = "unresolved"
        elif linked:
            notice["reconciliation_status"] = "resolved_distinct"
        else:
            notice["reconciliation_status"] = "clear"
    stats = {
        "incomplete_keys": incomplete_keys, "award_fallback_rows": award_fallback_rows,
        "duplicate_rows": duplicate_rows, "metadata_conflicts": metadata_conflicts,
        "line_item_conflicts": line_item_conflicts, "line_variant_count": line_variant_count,
        "identifier_conflicts": identifier_conflicts,
        "multi_award_components": multi_award_components, "award_grain_conflicts": award_grain_conflicts,
        "mixed_reference_components": mixed_reference_components, "mixed_reference_samples": mixed_reference_samples,
        "delivery_variants": delivery_variants,
        "cross_group_duplicates": len(duplicate_groups),
        "cross_group_review": sum(not finding["gated"] and finding["resolution"] == "unresolved" for finding in group_findings),
        "cross_group_resolved_distinct": sum(finding["resolution"] == "resolved_distinct" for finding in group_findings),
        "unresolved_notices": sum(notice["reconciliation_status"] == "unresolved" for notice in notices),
        "resolved_distinct_notices": sum(notice["reconciliation_status"] == "resolved_distinct" for notice in notices),
        "anonymous_line_conflicts": anonymous_line_conflicts,
        "cross_group_samples": group_findings[:5],
        "cross_group_findings": group_findings,
        "id_collisions": len(ids) - len(set(ids)),
    }
    return notices, stats


def slim_notice(notice: dict[str, Any]) -> dict[str, Any]:
    keys = ["id", "pe", "title", "period", "published_date_raw", "bid_notice_status", "abc_php", "abc_status", "contract_amount_php", "contract_status", "award_data_present", "award_grain_status", "reconciliation_status", "awardees", "source_keys"]
    return {key: notice[key] for key in keys}


def aggregate(notices: list[dict[str, Any]], include_notices: bool) -> dict[str, Any]:
    abc_missing_count = sum(notice["abc_status"] == "missing" for notice in notices)
    abc_conflict_count = sum(notice["abc_status"] == "conflict" for notice in notices)
    abc_available_total = decimal_sum(decimal_value(notice["abc_php"]) for notice in notices if notice["abc_status"] == "ok")
    # A complete headline requires more than consistent ABC values: any notice
    # in an unresolved reconciliation pair blocks it. Review-only suspects can
    # no longer be summed into a total labeled "complete".
    abc_unresolved_count = sum(notice.get("reconciliation_status") == "unresolved" for notice in notices)
    abc_complete = bool(notices) and abc_missing_count == 0 and abc_conflict_count == 0 and abc_unresolved_count == 0
    award_data_count = sum(notice["award_data_present"] for notice in notices)
    contract_values = [decimal_value(notice["contract_amount_php"]) for notice in notices if notice["contract_status"] == "ok"]
    contract_available_total = decimal_sum(contract_values) if contract_values else None
    contract_conflict_count = sum(notice["contract_status"] == "conflict" for notice in notices)
    contract_missing_count = sum(notice["award_data_present"] and notice["contract_status"] == "missing" for notice in notices)
    contract_multi_award_count = sum(notice["contract_status"] == "multi_award" for notice in notices)
    contract_complete = bool(award_data_count) and contract_conflict_count == 0 and contract_missing_count == 0 and contract_multi_award_count == 0 and abc_unresolved_count == 0 and len(contract_values) == award_data_count

    def abc_for(items: list[dict[str, Any]]) -> tuple[int | float | None, int | float | None, bool]:
        available = decimal_sum(decimal_value(notice["abc_php"]) for notice in items if notice["abc_status"] == "ok")
        complete = bool(items) and all(notice["abc_status"] == "ok" and notice.get("reconciliation_status") != "unresolved" for notice in items)
        return json_number(available) if complete else None, json_number(available), complete

    def grouped(field: str) -> list[dict[str, Any]]:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for notice in notices:
            groups[clean(notice.get(field)) or "(unspecified)"].append(notice)
        result = []
        for name, items in groups.items():
            abc_php, abc_available_php, complete = abc_for(items)
            result.append({
                "name": name, "notice_count": len(items), "abc_php": abc_php,
                "abc_available_php": abc_available_php, "abc_complete": complete,
                "abc_withheld": False,
            })
        return sorted(result, key=lambda item: (-(item["abc_available_php"] or 0), item["name"]))

    by_period = []
    for period in sorted({notice["period"] for notice in notices}):
        items = [notice for notice in notices if notice["period"] == period]
        abc_php, abc_available_php, complete = abc_for(items)
        by_period.append({
            "period": period, "notice_count": len(items), "abc_php": abc_php,
            "abc_available_php": abc_available_php, "abc_complete": complete,
            "abc_withheld": False,
        })
    result = {
        "notice_count": len(notices),
        "source_row_count": sum(notice["source_row_count"] for notice in notices),
        "line_item_count": sum(notice["line_item_count"] for notice in notices),
        "duplicate_row_count": sum(notice["duplicate_row_count"] for notice in notices),
        "line_variant_count": sum(notice["line_variant_count"] for notice in notices),
        "abc_total_php": json_number(abc_available_total) if abc_complete else None,
        "abc_available_total_php": json_number(abc_available_total),
        "abc_total_status": "complete" if abc_complete else "no_data" if not notices else "incomplete",
        "abc_basis": "One source-reported Approved Budget of the Contract per notice. Headline abc_total_php is null unless every notice has one consistent ABC AND no notice sits in an unresolved reconciliation pair. abc_available_total_php is audit-only: it excludes missing/conflicting notices, and it can still include unresolved duplicate records, so it is never a reconciled or official total. Never actual spending, payments, or an official control total.",
        "abc_with_amount_count": sum(notice["abc_status"] == "ok" for notice in notices),
        "abc_missing_count": abc_missing_count,
        "abc_conflict_count": abc_conflict_count,
        "abc_unresolved_count": abc_unresolved_count,
        "contract_total_php": json_number(contract_available_total) if contract_complete else None,
        "contract_available_total_php": json_number(contract_available_total),
        "contract_total_status": "complete" if contract_complete else "no_award_data" if not award_data_count else "incomplete",
        "contract_basis": "Headline contract_total_php is null unless every notice with award data has one consistent Contract Amount. Available amounts and conflict/missing counts remain visible for audit; null is not zero. Multi-award notices have an ambiguous contract grain and are excluded from the available total. When a gate fails, available amounts can include unresolved duplicate records and are not reconciled totals.",
        "contract_with_amount_count": len(contract_values),
        "contract_missing_count": contract_missing_count,
        "contract_conflict_count": contract_conflict_count,
        "contract_multi_award_count": contract_multi_award_count,
        "award_data_notice_count": award_data_count,
        "status_counts": [{"name": name, "count": count} for name, count in Counter(notice["bid_notice_status"] for notice in notices).most_common()],
        "by_period": by_period, "by_classification": grouped("classification"),
        "by_procurement_mode": grouped("procurement_mode"), "by_source_of_funds": grouped("source_of_funds"),
        "by_procuring_entity": grouped("pe"),
        "top_notices": [slim_notice(n) for n in sorted(notices, key=lambda n: (decimal_value(n["abc_php"]) or Decimal(-1)), reverse=True)[:15]],
        "top_notices_withheld": False,
    }
    # Presence-aware invariant (review turn 11): the "notices" key is ALWAYS
    # present. City publishes the full notice list; location_context deliberately
    # publishes an explicit null (the superset scope's notices are not shipped to
    # the browser). Omitting the key would make deletion of the field
    # undetectable and let an amount-bearing payload be injected unnoticed, so
    # verifiers require presence + the exact expected value.
    result["notices"] = notices if include_notices else None
    return result


def scope_failures(stats: dict[str, Any], aggregate: dict[str, Any]) -> list[str]:
    """Return gated failure reasons for one independent data scope."""
    failures = []
    for key, label in [
        ("incomplete_keys", "incomplete notice keys"),
        ("cross_group_duplicates", "cross-group duplicate suspects"),
        ("id_collisions", "notice ID collisions"),
        ("identifier_conflicts", "multiple real bid references"),
        ("metadata_conflicts", "core metadata conflicts"),
        ("award_grain_conflicts", "multi-award components without consistent real bid references"),
        ("anonymous_line_conflicts", "anonymous line-item identity conflicts"),
    ]:
        if stats.get(key, 0):
            failures.append(label)
    if aggregate["abc_missing_count"] or aggregate["abc_conflict_count"]:
        failures.append("missing or conflicting ABC")
    return failures


def withhold_totals(aggregate: dict[str, Any]) -> None:
    """Fail closed: keep audit amounts, but remove all aggregate headlines."""
    aggregate["abc_total_php"] = None
    aggregate["abc_total_status"] = "withheld"
    aggregate["contract_total_php"] = None
    aggregate["contract_total_status"] = "withheld"
    for field in ["by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity"]:
        for row in aggregate.get(field, []):
            row["abc_php"] = None
            row["abc_complete"] = False
            row["abc_withheld"] = True
    # Rankings derived from withheld totals must not look authoritative.
    aggregate["top_notices"] = []
    aggregate["top_notices_withheld"] = True


def output_contradictions(aggregate: dict[str, Any]) -> list[str]:
    """Detect a non-PASS scope that still presents withheld amounts as valid."""
    if aggregate.get("gate_status") == "PASS":
        return []
    problems = []
    if aggregate.get("abc_total_php") is not None or aggregate.get("abc_total_status") != "withheld":
        problems.append("ABC headline is not withheld")
    if aggregate.get("contract_total_php") is not None or aggregate.get("contract_total_status") != "withheld":
        problems.append("contract headline is not withheld")
    for field in ["by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity"]:
        for row in aggregate.get(field, []):
            if row.get("abc_php") is not None or row.get("abc_complete") or not row.get("abc_withheld"):
                problems.append(f"{field} row {row.get('name', row.get('period'))} is not marked withheld")
    if aggregate.get("top_notices") or not aggregate.get("top_notices_withheld"):
        problems.append("top-notices ranking is not withheld")
    return problems


def resolved_kind_counts(findings: list[dict[str, Any]]) -> tuple[int, int, int]:
    """(resolved_distinct total, automatic positive-evidence, curated) counts.

    Reporting must not claim every resolved pair used solicitation/delivery
    evidence: curated primary-source resolutions have empty distinctness
    evidence by design.
    """
    resolved = [finding for finding in findings if finding["resolution"] == "resolved_distinct"]
    curated = sum(1 for finding in resolved if finding.get("curated_evidence"))
    automatic = sum(1 for finding in resolved if not finding.get("curated_evidence") and finding.get("distinctness_evidence"))
    return len(resolved), automatic, curated


def gated_kind_counts(findings: list[dict[str, Any]]) -> tuple[int, int]:
    """(same_title, cross_title) counts among gated findings, for accurate reporting."""
    same = sum(1 for finding in findings if finding.get("gated") and finding.get("finding_kind") == "same_title")
    cross = sum(1 for finding in findings if finding.get("gated") and finding.get("finding_kind") == "cross_title")
    return same, cross


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="/tmp", help="directory containing the downloaded PhilGEPS CSV/TSV files")
    parser.add_argument("--out", default=OUT_DEFAULT)
    parser.add_argument("--only", help="comma-separated source keys to import (default: all configured sources)")
    args = parser.parse_args()
    selected = set(args.only.split(",")) if args.only else None
    sources = [source for source in SOURCES if selected is None or source["key"] in selected]
    if not sources:
        raise SystemExit("no sources selected")
    accessed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    loaded = []
    try:
        for source in sources:
            result = read_source(source, Path(args.data_dir))
            loaded.append(result)
            log(f"[src] {source['key']}: {result['rows_total']:,} rows; city LGU {result['rows_city_lgu']:,}; Batac location {result['rows_location']:,}; schema={result['schema']}")
    except SourceError as exc:
        log(f"[fatal] {exc}")
        return 2
    city_rows = [row for result in loaded for row in result["selected_rows"] if norm(row["pe"]) == CITY_PE]
    location_rows = [row for result in loaded for row in result["selected_rows"] if norm(row["city"]) == CITY_NAME]
    city_notices, city_stats = build_notices(city_rows)
    location_notices, location_stats = build_notices(location_rows)
    city = aggregate(city_notices, include_notices=True)
    location = aggregate(location_notices, include_notices=False)
    location["scope_caveat"] = "All procuring entities whose City/Municipality field is Batac, including the City LGU itself plus national agencies, hospital, SUC, and barangays. This is a superset of city_lgu; never add the two scopes or subtract one from the other without a separate reconciliation."
    city["scope_caveat"] = "Exact Procuring Entity match for City of Batac, Ilocos Norte; excludes other entities merely located in Batac."
    conflict_count = city["abc_conflict_count"] + location["abc_conflict_count"]
    missing_abc_count = city["abc_missing_count"] + location["abc_missing_count"]
    incomplete_count = city_stats["incomplete_keys"] + location_stats["incomplete_keys"]
    metadata_conflicts = city_stats["metadata_conflicts"] + location_stats["metadata_conflicts"]
    cross_group_count = city_stats["cross_group_duplicates"] + location_stats["cross_group_duplicates"]
    cross_group_review = city_stats["cross_group_review"] + location_stats["cross_group_review"]
    id_collisions = city_stats["id_collisions"] + location_stats["id_collisions"]
    identifier_conflicts = city_stats["identifier_conflicts"] + location_stats["identifier_conflicts"]
    mixed_reference_components = city_stats["mixed_reference_components"] + location_stats["mixed_reference_components"]
    line_item_conflicts = city_stats["line_item_conflicts"] + location_stats["line_item_conflicts"]
    delivery_variants = city_stats["delivery_variants"] + location_stats["delivery_variants"]
    fallback_rows = city_stats["award_fallback_rows"] + location_stats["award_fallback_rows"]
    award_grain_conflicts = city_stats["award_grain_conflicts"] + location_stats["award_grain_conflicts"]
    multi_award_components = city_stats["multi_award_components"] + location_stats["multi_award_components"]
    line_variant_count = city_stats["line_variant_count"] + location_stats["line_variant_count"]

    cross_group_resolved = city_stats["cross_group_resolved_distinct"] + location_stats["cross_group_resolved_distinct"]
    anonymous_line_conflict_count = city_stats["anonymous_line_conflicts"] + location_stats["anonymous_line_conflicts"]

    # Gate and withhold FIRST. Every check below is computed from the final
    # output state so a non-PASS file can never contradict itself.
    city_failures = scope_failures(city_stats, city)
    location_failures = scope_failures(location_stats, location)
    city_unresolved = city["abc_unresolved_count"]
    location_unresolved = location["abc_unresolved_count"]

    def gate_for(failures: list[str], unresolved: int) -> str:
        # FAIL: strong duplicate/identity evidence. REVIEW: only unresolved
        # pairs remain; they still block complete headlines and exit non-zero.
        return "FAIL" if failures else "REVIEW" if unresolved else "PASS"

    city["gate_status"] = gate_for(city_failures, city_unresolved)
    location["gate_status"] = gate_for(location_failures, location_unresolved)
    city["gate_failures"] = city_failures
    location["gate_failures"] = location_failures
    city["gate_reviews"] = [f"{city_unresolved} notices in unresolved reconciliation pairs; complete headlines blocked"] if city_unresolved else []
    location["gate_reviews"] = [f"{location_unresolved} notices in unresolved reconciliation pairs; complete headlines blocked"] if location_unresolved else []
    if city["gate_status"] != "PASS":
        withhold_totals(city)
    if location["gate_status"] != "PASS":
        withhold_totals(location)
    city["reconciliation_findings"] = city_stats["cross_group_findings"]
    location["reconciliation_findings"] = location_stats["cross_group_findings"]
    contradictions = [f"city_lgu: {problem}" for problem in output_contradictions(city)]
    contradictions += [f"location_context: {problem}" for problem in output_contradictions(location)]
    gate_statuses = {city["gate_status"], location["gate_status"]}
    if contradictions or "FAIL" in gate_statuses:
        status = "FAIL"
    elif "REVIEW" in gate_statuses:
        status = "REVIEW"
    else:
        status = "PASS"

    gated = [
        {"name": "source_schema_and_rows", "status": "PASS", "gated": True, "detail": f"{len(loaded)} source files read with explicit schema validation; {sum(r['rows_total'] for r in loaded):,} total rows streamed."},
        {"name": "notice_keys_and_grouping", "status": "PASS" if incomplete_count == 0 else "FAIL", "gated": True, "detail": f"City LGU {len(city_rows):,} rows -> {len(city_notices):,} notices; location {len(location_rows):,} rows -> {len(location_notices):,} notices; incomplete keys={incomplete_count}; award-reference fallback rows={fallback_rows}; bid reference 0 is never an ID."},
        {"name": "cross_group_duplicates", "status": "PASS" if cross_group_count == 0 else "FAIL", "gated": True, "detail": f"Gated reconciliation findings: city={city_stats['cross_group_duplicates']} (same-title {gated_kind_counts(city_stats['cross_group_findings'])[0]}, cross-title {gated_kind_counts(city_stats['cross_group_findings'])[1]}), location={location_stats['cross_group_duplicates']} (same-title {gated_kind_counts(location_stats['cross_group_findings'])[0]}, cross-title {gated_kind_counts(location_stats['cross_group_findings'])[1]}). Exact line-item/amount/award-date matches and cross-title amount-signature matches are gated even across different or unparseable publication dates; other suspects fail closed. Full findings with stable notice IDs are published in reconciliation_findings."},
        {"name": "notice_id_uniqueness", "status": "PASS" if id_collisions == 0 else "FAIL", "gated": True, "detail": f"Duplicate generated notice IDs: city={city_stats['id_collisions']}, location={location_stats['id_collisions']}. IDs hash the full component identity, not a sanitized reference."},
        {"name": "identifier_consistency", "status": "PASS" if identifier_conflicts == 0 else "FAIL", "gated": True, "detail": f"Components containing multiple distinct real bid references: city={city_stats['identifier_conflicts']}, location={location_stats['identifier_conflicts']}."},
        {"name": "abc_consistency", "status": "PASS" if conflict_count == 0 and missing_abc_count == 0 else "FAIL", "gated": True, "detail": f"ABC conflicts: city={city['abc_conflict_count']}, location={location['abc_conflict_count']}; missing ABC: city={city['abc_missing_count']}, location={location['abc_missing_count']}. ABC counted once per notice, never summed across line-item rows."},
        {"name": "metadata_consistency", "status": "PASS" if metadata_conflicts == 0 else "FAIL", "gated": True, "detail": f"Notices with conflicting title/solicitation/date/classification/mode metadata: {metadata_conflicts}. Delivery-location variants are preserved separately as review data."},
        {"name": "award_grain_consistency", "status": "PASS" if award_grain_conflicts == 0 else "FAIL", "gated": True, "detail": f"Multi-award components without consistent real bid references (including real+placeholder mixtures): city={city_stats['award_grain_conflicts']}, location={location_stats['award_grain_conflicts']} (all multi-award components: {multi_award_components}). Metadata alone never silently merges different award references; affected scopes are withheld."},
        {"name": "anonymous_line_identity", "status": "PASS" if anonymous_line_conflict_count == 0 else "FAIL", "gated": True, "detail": f"Notices whose unnumbered line items have incompatible fingerprints and therefore no stable line identity: city={city_stats['anonymous_line_conflicts']}, location={location_stats['anonymous_line_conflicts']}. Their item-budget totals and available totals are null instead of summed."},
        {"name": "headline_completeness", "status": "PASS" if status == "PASS" else "FAIL" if status == "FAIL" else "REVIEW", "gated": True, "detail": f"Complete headlines require consistent ABC AND zero notices in unresolved reconciliation pairs. Unresolved notices: city={city_unresolved}, location={location_unresolved}; resolved-distinct pairs: city={resolved_kind_counts(city_stats['cross_group_findings'])[0]} (automatic positive evidence {resolved_kind_counts(city_stats['cross_group_findings'])[1]}, curated primary evidence {resolved_kind_counts(city_stats['cross_group_findings'])[2]}), location={resolved_kind_counts(location_stats['cross_group_findings'])[0]} (automatic {resolved_kind_counts(location_stats['cross_group_findings'])[1]}, curated {resolved_kind_counts(location_stats['cross_group_findings'])[2]}); gate statuses: city={city['gate_status']}, location={location['gate_status']}. Review-only suspects can no longer enter a complete total."},
        {"name": "withheld_output_consistency", "status": "PASS" if not contradictions else "FAIL", "gated": True, "detail": "Non-PASS output must not present withheld totals as valid. " + ("No contradictions: headline, grouped, period and ranking amounts are withheld wherever a scope is not PASS." if not contradictions else "Contradictions: " + "; ".join(contradictions[:10]))},
    ]
    review = [
        {"name": "mixed_reference_components", "status": "PASS" if mixed_reference_components == 0 else "REVIEW", "gated": False, "detail": f"Components containing both real and placeholder bid references: city={city_stats['mixed_reference_components']}, location={location_stats['mixed_reference_components']}. They are retained with both identifiers visible for review; ABC/metadata conflicts remain gated."},
        {"name": "cross_group_review", "status": "PASS" if cross_group_review == 0 else "REVIEW", "gated": False, "detail": f"Unresolved suspect pairs retained for reconciliation (not automatically duplicates, but they block complete headlines): city={city_stats['cross_group_review']}, location={location_stats['cross_group_review']}. Pairs resolved as distinct: city={resolved_kind_counts(city_stats['cross_group_findings'])[0]} (automatic disjoint solicitation/delivery evidence {resolved_kind_counts(city_stats['cross_group_findings'])[1]}, curated primary evidence {resolved_kind_counts(city_stats['cross_group_findings'])[2]}), location={resolved_kind_counts(location_stats['cross_group_findings'])[0]} (automatic {resolved_kind_counts(location_stats['cross_group_findings'])[1]}, curated {resolved_kind_counts(location_stats['cross_group_findings'])[2]}). Distinct real bid references alone do not resolve a pair."},
        {"name": "award_field_coverage", "status": "PASS" if city["award_data_notice_count"] == city["notice_count"] else "REVIEW", "gated": False, "detail": f"City LGU notices with any award reference/contract/awardee data: {city['award_data_notice_count']} of {city['notice_count']}. Bid Notice Status is source-reported and is not proof of award, payment, or completion."},
        {"name": "contract_coverage", "status": "PASS" if city["contract_total_status"] == "complete" and location["contract_total_status"] == "complete" else "FAIL" if "FAIL" in {city["gate_status"], location["gate_status"]} else "REVIEW", "gated": False, "detail": f"Final contract total status after withholding: city={city['contract_total_status']} (conflicts={city['contract_conflict_count']}, missing={city['contract_missing_count']}, multi-award={city['contract_multi_award_count']}); location={location['contract_total_status']} (conflicts={location['contract_conflict_count']}, missing={location['contract_missing_count']}, multi-award={location['contract_multi_award_count']}). Headline contract totals are null when coverage is incomplete or withheld; null is not zero."},
        {"name": "line_item_consistency", "status": "PASS" if line_item_conflicts == 0 else "REVIEW", "gated": False, "detail": f"Notices with corrected/conflicting line-item fields: city={city_stats['line_item_conflicts']}, location={location_stats['line_item_conflicts']}; preserved line variants: {line_variant_count}; anonymous-line identity conflicts (gated separately): {anonymous_line_conflict_count}. Latest-period representatives are retained, every variant keeps its source periods/keys, and affected item-budget totals are null rather than summed."},
        {"name": "delivery_location_variants", "status": "PASS" if delivery_variants == 0 else "REVIEW", "gated": False, "detail": f"Notices with multiple delivery locations preserved: city={city_stats['delivery_variants']}, location={location_stats['delivery_variants']}. Multiple locations are not treated as core metadata conflicts."},
        {"name": "line_item_budget_coverage", "status": "REVIEW", "gated": False, "detail": f"City LGU line items with numeric Item Budget: {sum(n['item_budget_row_count'] for n in city_notices)} of {city['line_item_count']}; item budgets are not used as the notice total."},
        {"name": "external_reconciliation", "status": "REVIEW", "gated": False, "detail": "No independent PhilGEPS control total is published with these extracts. Headline totals are null when coverage is incomplete or a gate fails; available amounts are audit-only aggregations of source-reported notice values, not externally reconciled official totals."},
    ]
    checks = gated + review
    provenance_sources = []
    for result in loaded:
        source = result["source"]
        provenance_sources.append({
            "key": source["key"], "period": source["period"], "system": source["system"],
            "file": source["file"], "url": source_url(source), "download_url": source["download_url"],
            "sha256": result["sha256"], "bytes": result["bytes"], "delimiter": result["delimiter"],
            "schema": result["schema"], "rows_total": result["rows_total"],
            "rows_city_lgu": result["rows_city_lgu"], "rows_location": result["rows_location"],
        })
    output = {
        "provenance": {
            "generator": f"scripts/import_philgeps.py v{SCRIPT_VERSION}", "accessed_at_utc": accessed,
            "source_page": SOURCE_PAGE, "source_page_data_as_of": "not automatically verified; re-check the source page on every import",
            "sources": provenance_sources, "checks": checks, "status": status,
            "review_required": status != "PASS" or any(check["status"] == "REVIEW" for check in review),
            "identity_evidence": IDENTITY_EVIDENCE,
            "audit_row_fields": AUDIT_ROW_FIELDS,
            "grouping_audit": {
                "city_lgu": {key: value for key, value in city_stats.items() if key != "cross_group_samples"},
                "location_context": {key: value for key, value in location_stats.items() if key != "cross_group_samples"},
            },
            "caveats": [
                "PhilGEPS extracts are line-item rows. ABC and Contract Amount repeat across rows; this importer counts each notice once and never sums row-level ABC.",
                "Bid Reference No. = 0 is a placeholder. Rows are unioned by real bid/award references and normalized notice metadata; incomplete date-less award rows use a real award reference as fallback, and suspicious remaining splits are gated.",
                "City LGU and Batac location context are separate scopes; location context is a superset that includes the City LGU and other entities, so never add or subtract the scopes without reconciliation.",
                "Award and contract fields are frequently NULL in the extracts. A source status of Awarded is not independently verified here and does not prove payment or project completion.",
                "Raw dates and labels are preserved as source text. Only unambiguous date identities are used for grouping; ambiguous day/month values retain multiple aliases for review and are never guessed.",
                f"Coverage is limited to the configured quarterly extracts. Q4 2026 {'is included' if any(source['period'] == '2026-Q4' for source in sources) else 'is not included'}; do not read this as a full-year total unless all four quarters are present.",
                "The legacy 2025 layout (TSV or CSV) is detected by header shape plus status/numeric-budget tripwires and mapped positionally; validation runs on every row.",
                "Amounts are PHP as published. No independent external control total is available for these extracts; see the external_reconciliation review check.",
                "Line items are grouped by line number within a notice. The latest-period variant is the representative; all differing variants are preserved on the line item, and any conflicting field makes the notice item-budget total null instead of a summed value.",
                "Multi-award notices are flagged with award_grain_status. A repeated Contract Amount across several award references is ambiguous, so those contract headlines are withheld; multi-award components lacking a shared real bid reference fail the scope gate.",
                "reconciliation_findings lists every suspect pair with stable notice IDs/keys, the date relation, and a resolution. resolved_distinct requires positive distinctness evidence (disjoint solicitation numbers or disjoint delivery locations) OR curated primary-source evidence (IDENTITY_EVIDENCE with resolution='resolved_distinct', bound to opposite-side references and the reviewed notice IDs); distinct real bid references alone are insufficient. Every unresolved pair blocks complete headlines: gate_status REVIEW means no strong duplicate proof but totals are still withheld, and exit code is non-zero unless every scope is PASS.",
            ],
        },
        "coverage": {"periods": [source["period"] for source in sources], "source_count": len(sources), "q4_2026_included": any(source["period"] == "2026-Q4" for source in sources)},
        "city_lgu": city,
        "location_context": location,
    }
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"[out] {out_path} ({out_path.stat().st_size:,} bytes) status={status}")
    log(f"[city] notices={city['notice_count']:,} ABC={city['abc_total_php']} award_data={city['award_data_notice_count']}")
    log(f"[location] notices={location['notice_count']:,} ABC={location['abc_total_php']} (separate scope)")
    for check in checks:
        log(f"[check] {check['status']:6} {check['name']}: {check['detail']}")
    return 0 if status == "PASS" else 2


if __name__ == "__main__":
    sys.exit(main())
