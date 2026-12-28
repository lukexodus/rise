#!/usr/bin/env python3
"""Independent raw-CSV re-derivation verifier for the RISE PhilGEPS pipeline.

This tool proves that the reconciliation findings published in a generated
PhilGEPS artifact are COMPLETE and authentic, using only the raw source
extracts plus the artifact's own provenance claims.  It deliberately does
NOT import scripts/import_philgeps.py: every rule (layout detection,
tripwires, cleaning/normalization, date identities, row identifiers,
union-find grouping, component identity hashing and the cross-group finding
logic) is re-implemented here from the documented behaviour, so an importer
bug — or tampering with the artifact — cannot hide inside this verifier.
Deleting a finding from the artifact is detected because the full finding
set is re-derived from the raw CSVs and compared as a set.

What it checks
--------------
1. SHA-256 (and byte size) of every raw source file against
   provenance.sources.
2. Independent re-parse of every extract: delimiter sniffing, legacy
   header-shape detection ("Calendar Type" present, "Solicitation No."
   absent), status-position layout votes, the positional legacy column
   mapping, header-alias mapping for current files, and the per-row
   status / numeric-budget tripwires.  Unrecognized shapes fail loudly.
   Per-source row counts (total / city / location) are compared with the
   published provenance values.
3. Scope filters re-applied to the raw rows: city_lgu = normalized
   Procuring Entity == "city of batac, ilocos norte"; location_context =
   normalized City/Municipality == "batac".  Normalization = strip,
   collapse whitespace, casefold; "", NULL, null, None, N/A, NA and -
   count as empty (case-sensitive, as documented).
4. Notice components rebuilt with an independent union-find over the
   strong row identifiers (real bid reference != "0", award reference,
   and metadata identifiers using a normalized date identity; ambiguous
   dates keep multiple aliases and raw forms).  A component holding two
   different real bid references is never merged.  Component notice IDs
   are recomputed with the documented component_identity algorithm
   (SHA-256 over sorted identifiers + sorted bases, first 24 hex chars,
   prefix "philgeps-").
5. The COMPLETE same-title and cross-title candidate finding set is
   re-derived per the documented cross_group_findings rules and compared
   against scope.reconciliation_findings: counts per scope, the set of
   notice-ID pairs, finding_kind, resolution and gated, plus a deep
   field-by-field equality check (reasons, evidence_values, audit rows,
   signature_components, notice_keys).  Any missing (deleted), extra
   (fabricated) or mismatched finding is reported loudly and exits 2.
6. When audit rows carry _source_key/_row_number locators (v0.6.4+
   artifacts), the exact CSV rows are re-read from the SHA-verified
   sources and every published field value is compared with the cleaned
   source value; forged or mismatched rows are reported.  (Pre-locator
   artifacts are covered by check 5's deep comparison, which ties every
   published audit row to the raw re-derivation.)
7. The two published finding copies (scope.reconciliation_findings vs
   provenance.grouping_audit.<scope>.cross_group_findings) are compared
   for exact equality, and every finding must carry exactly two distinct
   notice IDs of the form philgeps-<24 hex>.
8. Notice-level amounts and gate state (Task A): for every city component
   the published notices[] entry is re-derived field-for-field — abc_status/
   abc_php and conflict values (never row sums), contract_status/
   contract_amount_php, award_data_present, award_reference_nos,
   award_grain_status/conflict, item_budget totals and statuses,
   anonymous_line_conflict, line/duplicate/variant counts,
   metadata_conflict_fields, line_item_conflict_fields and every line_items[]
   entry including variants (amounts, quantity/uom/item_name/award_ref,
   periods/source_keys) — and compared with exact notice-ID matching.
9. Aggregates (Task A): both scopes' abc/contract totals, statuses, counts,
   status_counts, every grouped row (by_period/by_classification/
   by_procurement_mode/by_source_of_funds/by_procuring_entity) and
   top_notices are re-derived from the re-derived notices, with the
   documented gate-then-withhold order applied, and compared field-for-field.
   Free-text basis/caveat strings carry no number or gate and are excluded.
10. Gates (Task B): every grouping_audit input (18 scalars plus
    mixed_reference_samples) is re-derived, the expected gate_status per scope
    is computed with the documented gate_for rule, and the published
    gate_status/gate_failures/gate_reviews, provenance.status,
    provenance.review_required and every provenance.checks name/status/gated
    triple are asserted to match (check detail strings are display text and
    are not compared; every number embedded in them is verified via the
    grouping_audit/aggregate deep comparisons).
11. Pinned source manifest (Task C, extended turn 4 Task 1): the artifact's
    provenance.sources must equal scripts/philgeps-source-manifest.json EXACTLY
    — same keys in the same order — and each COMPLETE published source object
    is presence-compared (missing / extra / mismatched reported separately)
    against the manifest's reviewed metadata pins (key, period, system, file,
    url, download_url, sha256, bytes) plus the independently re-parsed
    delimiter/schema/row-count metadata. system/url/download_url are
    UI-rendered strings verified by exact equality; urls must be HTTPS and
    embed the pinned Drive id (the artifact does not publish the id itself;
    the pin is verified transitively through the URLs and by manifest load
    validation). An artifact regenerated from a subset (importer --only) or
    with swapped sources cannot be certified. Each raw file's hash is checked
    against the actual file, the artifact and the manifest.
12. Reviewed narrative pins (turn 3 Task C, extended turn 4 Task 3): the
    artifact's provenance.identity_evidence must match the manifest pin
    EXACTLY (canonical JSON SHA-256), and every entry — pinned and published —
    must carry an amount_provenance present in the manifest's reviewed
    allowed_amount_provenance set (UI-rendered per entry since v0.6.7).
13. Publication-shape invariant (turn 4 Task 2, review turn 11): the
    location_context.notices publication shape is enforced presence-aware
    against the manifest's reviewed scope_publication_pins (the key is never
    silently deleted from the scope comparison). The pin currently reads
    "null", matching importer v0.6.8, which always emits the key
    (result["notices"] = notices if include_notices else None): a missing key
    is then a missing-field violation and any non-null value (list,
    amount-bearing payload, scalar) is a mismatch. Under an "absent" pin any
    presence of the key is an extra-field violation. City notices remain
    fully published and field-for-field verified.

Usage:
    python scripts/verify_philgeps_raw.py \
        --json /tmp/philgeps-full-v17.json --data-dir /tmp \
        --manifest scripts/philgeps-source-manifest.json

Exit codes: 0 = every check passed; 2 = a contradiction was found;
1 = usage / IO error (unreadable artifact, missing source file, ...).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
import urllib.parse
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterator

# ---------------------------------------------------------------------------
# Source-schema tables, re-declared independently from the published format.
# scripts/import_philgeps.py is never imported by this file.
# ---------------------------------------------------------------------------

# Values that count as empty.  Matching is case-SENSITIVE on the stripped
# text (so "Null" is NOT empty), exactly as documented.
NULL_TOKENS = {"", "NULL", "null", "None", "N/A", "NA", "-"}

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

# Header-name aliases for the current (header-mapped) layout.
FIELD_ALIASES = {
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

REQUIRED_FIELDS = [
    "pe", "city", "bid_ref", "title", "abc", "published_date",
    "line_item_no", "item_name", "item_budget", "bid_status",
]

# Positional mapping for the legacy shifted layout: the header contains a
# "Calendar Type" column that the rows do not carry, so every field after
# "Contract Duration" would shift by one if mapped by header name.
LEGACY_POSITIONAL_FIELDS = [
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

KNOWN_BID_STATUSES = {"active", "awarded", "closed", "cancelled", "failed", "shortlisted"}

SCOPE_CITY_PE = "city of batac, ilocos norte"
SCOPE_LOCATION_CITY = "batac"
SCOPE_NAMES = ("city_lgu", "location_context")

LOCATOR_SOURCE_FIELD = "_source_key"
LOCATOR_ROW_FIELD = "_row_number"

TITLE_RELATION_STRENGTH = {"missing": 0, "different": 1, "similar": 2, "substring": 3, "same": 4}
DATE_RELATION_SEVERITY = {"compatible": 0, "missing": 1, "unparseable": 2, "different": 3}

ISO_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
DATE_LIKE_RE = re.compile(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})")
NOTICE_ID_RE = re.compile(r"philgeps-[0-9a-f]{24}")

MAX_EXAMPLES = 12


class SourceShapeError(RuntimeError):
    """A raw extract does not match any recognized, validated layout."""


# ---------------------------------------------------------------------------
# Cleaning / normalization / hashing primitives
# ---------------------------------------------------------------------------

def cleaned(value: Any) -> str:
    """Strip; map the documented NULL tokens (case-sensitive) to empty."""
    text = "" if value is None else str(value).strip()
    return "" if text in NULL_TOKENS else text


def normalized(value: Any) -> str:
    """clean + collapse internal whitespace + casefold."""
    return re.sub(r"\s+", " ", cleaned(value)).casefold()


def decimal_or_none(value: Any) -> Decimal | None:
    text = cleaned(value).replace(",", "").replace("₱", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------
# Date identities: ambiguous day/month values keep multiple aliases and a
# raw identity; only a single valid ISO interpretation becomes an ISO identity.
# ---------------------------------------------------------------------------

def date_aliases(value: Any) -> set[str]:
    raw = normalized(value)
    if not raw:
        return set()
    aliases = {raw}
    match = DATE_LIKE_RE.fullmatch(raw)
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
    aliases = date_aliases(value)
    iso = sorted(alias for alias in aliases if ISO_DATE_RE.fullmatch(alias))
    return iso[0] if len(iso) == 1 else "raw:" + normalized(value)


# ---------------------------------------------------------------------------
# Independent raw source reader
# ---------------------------------------------------------------------------

def vote_row_layout(row: list[str]) -> bool | None:
    """Decide from the bid-status column position whether a row uses the
    legacy shifted layout (status at index 26) or the current layout
    (status at index 27).  None when the row is not decisive."""
    if len(row) <= 26:
        return None
    at26 = normalized(row[26])
    at27 = normalized(row[27]) if len(row) > 27 else ""
    status26 = at26 in KNOWN_BID_STATUSES
    status27 = at27 in KNOWN_BID_STATUSES
    if status26 and not status27:
        return True
    if status27 and not status26:
        return False
    return None


def read_source(source: dict[str, Any], data_dir: Path,
                wanted_rows: set[int] | None = None) -> dict[str, Any]:
    """Parse one raw extract with independent layout detection and tripwires.

    Returns meta (delimiter, schema, row counts, sha256, bytes), the scoped
    rows (city or location match) in file order, and the canonical records
    for any explicitly wanted row numbers (used by the audit-locator check).
    Raises SourceShapeError on any unrecognized or inconsistent shape.
    """
    wanted_rows = wanted_rows or set()
    path = data_dir / str(source["file"])
    if not path.exists():
        raise SourceShapeError(f"missing source file: {path}")
    source_key = str(source["key"])
    scoped_rows: list[dict[str, Any]] = []
    located: dict[int, dict[str, Any]] = {}
    rows_total = rows_city = rows_location = 0

    with open(path, "r", newline="", encoding="utf-8-sig", errors="replace") as handle:
        first_line = handle.readline()
        handle.seek(0)
        delimiter = "\t" if first_line.count("\t") > first_line.count(",") else ","
        reader = csv.reader(handle, delimiter=delimiter)
        header = next(reader, None)
        if header is None:
            raise SourceShapeError(f"empty source: {path}")
        legacy_header = "Calendar Type" in header and "Solicitation No." not in header
        legacy = False
        if legacy_header:
            # Do not infer the layout from the delimiter: sample decisive rows
            # via the status-position tripwire, then rewind and validate every
            # row with the selected layout.
            votes: list[bool] = []
            for sample_row in reader:
                vote = vote_row_layout(sample_row)
                if vote is not None:
                    votes.append(vote)
                if len(votes) >= 100:
                    break
            if not votes:
                raise SourceShapeError(
                    f"ambiguous legacy layout in {path}: no decisive status tripwire in sample")
            if any(votes) and not all(votes):
                raise SourceShapeError(f"mixed legacy/current row layouts in {path}")
            legacy = votes[0]
            handle.seek(0)
            reader = csv.reader(handle, delimiter=delimiter)
            header = next(reader)

        indices: dict[str, int] = {}
        if legacy:
            if len(header) < len(LEGACY_POSITIONAL_FIELDS):
                raise SourceShapeError(
                    f"legacy header too short in {path}: {len(header)} columns")
            schema = "legacy-tsv-2025-positional" if delimiter == "\t" else "legacy-csv-2025-positional"
            pe_index, city_index = 0, 3
            status_index, budget_index = 26, 25
        else:
            schema = "current-header-aliases"
            lookup = {normalized(name): i for i, name in enumerate(header)}
            for field in CANONICAL_FIELDS:
                for alias in FIELD_ALIASES.get(field, []):
                    if normalized(alias) in lookup:
                        indices[field] = lookup[normalized(alias)]
                        break
            missing = [field for field in REQUIRED_FIELDS if field not in indices]
            if missing:
                raise SourceShapeError(f"required columns missing in {path}: {missing}")
            pe_index, city_index = indices["pe"], indices["city"]
            status_index, budget_index = indices["bid_status"], indices["item_budget"]

        for row_number, row in enumerate(reader, start=2):
            rows_total += 1
            if legacy:
                if len(row) < len(LEGACY_POSITIONAL_FIELDS):
                    row = row + [""] * (len(LEGACY_POSITIONAL_FIELDS) - len(row))
                if any(value.strip() and value.strip() not in NULL_TOKENS
                       for value in row[len(LEGACY_POSITIONAL_FIELDS):]):
                    raise SourceShapeError(
                        f"unexpected extra legacy values at {path}:{row_number}")
            else:
                if len(row) > len(header):
                    raise SourceShapeError(
                        f"malformed row {path}:{row_number}: expected at most "
                        f"{len(header)} columns, got {len(row)}")
                if len(row) < len(header):
                    row = row + [""] * (len(header) - len(row))
            # Status and numeric-budget tripwires run on EVERY row in both
            # layouts, so a shifted file cannot look plausibly valid.
            status_value = row[status_index].strip()
            if status_value and normalized(status_value) not in KNOWN_BID_STATUSES:
                raise SourceShapeError(
                    f"status validation failed at {path}:{row_number}: {status_value!r}")
            budget_value = row[budget_index].strip()
            if budget_value and normalized(budget_value) and decimal_or_none(budget_value) is None:
                raise SourceShapeError(
                    f"numeric item-budget validation failed at {path}:{row_number}: {budget_value!r}")
            pe_folded = row[pe_index].strip().casefold()
            city_folded = row[city_index].strip().casefold()
            is_city = pe_folded == SCOPE_CITY_PE or (
                "batac" in pe_folded and normalized(row[pe_index]) == SCOPE_CITY_PE)
            is_location = city_folded == SCOPE_LOCATION_CITY or (
                "batac" in city_folded and normalized(row[city_index]) == SCOPE_LOCATION_CITY)
            if is_city:
                rows_city += 1
            if is_location:
                rows_location += 1
            if not (is_city or is_location or row_number in wanted_rows):
                continue
            if legacy:
                record = {field: cleaned(row[i]) for i, field in enumerate(LEGACY_POSITIONAL_FIELDS)}
            else:
                record = {field: cleaned(row[i]) for field, i in indices.items()}
            for field in CANONICAL_FIELDS:
                record.setdefault(field, "")
            record[LOCATOR_SOURCE_FIELD] = source_key
            record[LOCATOR_ROW_FIELD] = row_number
            record["_period"] = str(source.get("period", ""))
            if is_city or is_location:
                scoped_rows.append(record)
            if row_number in wanted_rows:
                located[row_number] = record

    return {
        "key": source_key,
        "path": path,
        "sha256": sha256_of(path),
        "bytes": path.stat().st_size,
        "delimiter": delimiter,
        "schema": schema,
        "rows_total": rows_total,
        "rows_city_lgu": rows_city,
        "rows_location": rows_location,
        "scoped_rows": scoped_rows,
        "located": located,
    }


# ---------------------------------------------------------------------------
# Notice identity: strong row identifiers, union-find, component identity
# ---------------------------------------------------------------------------

def notice_key_info(row: dict[str, Any]) -> tuple[bool, str, bool]:
    """(usable key, key, used award fallback) for one source row."""
    pe = normalized(row["pe"])
    ref = cleaned(row["bid_ref"])
    if ref and ref != "0":
        return True, "ref|" + pe + "|" + ref, False
    complete = bool(cleaned(row["title"]) and cleaned(row["published_date"]))
    award_ref = cleaned(row["award_ref"])
    if not complete and award_ref:
        return True, "award|" + pe + "|" + award_ref, True
    key = "composite|" + "|".join([
        pe, normalized(row["solicitation_no"]), normalized(row["title"]),
        date_identity(row["published_date"]),
    ])
    return complete, key, False


def row_identifiers(row: dict[str, Any]) -> list[str]:
    """Strong identifiers unioning rows that belong to one notice.

    A real bid reference and an award reference are strong identity evidence.
    Metadata is used only with a normalized date identity; ambiguous dates
    stay raw (multiple aliases) instead of being guessed.
    """
    pe = normalized(row["pe"])
    identifiers: list[str] = []
    ref = cleaned(row["bid_ref"])
    if ref and ref != "0":
        identifiers.append("ref|" + pe + "|" + ref)
    award_ref = cleaned(row["award_ref"])
    if award_ref:
        identifiers.append("award|" + pe + "|" + award_ref)
    if cleaned(row["title"]) and cleaned(row["published_date"]):
        identity = date_identity(row["published_date"])
        if cleaned(row["solicitation_no"]):
            identifiers.append("meta|" + "|".join([
                pe, normalized(row["solicitation_no"]), normalized(row["title"]), identity]))
        else:
            # Legacy extracts have no solicitation column; delivery location
            # and ABC are added to reduce same-title/same-date merge risk.
            identifiers.append("legacy|" + "|".join([
                pe, normalized(row["title"]), identity,
                normalized(row["delivery_location"]), cleaned(row["abc"])]))
    return identifiers


def row_fingerprint(row: dict[str, Any]) -> tuple[str, ...]:
    return tuple(cleaned(row.get(field)) for field in CANONICAL_FIELDS)


def component_identity(group_rows: list[dict[str, Any]]) -> tuple[str, str]:
    """(notice_key, notice_id) for one component.

    SHA-256 over the sorted set of row identifiers followed by the sorted
    list of per-row notice-key bases (duplicates kept), first 24 hex chars;
    the notice ID is "philgeps-" + digest.
    """
    identifiers = sorted({identifier for row in group_rows for identifier in row_identifiers(row)})
    bases = sorted(notice_key_info(row)[1] for row in group_rows)
    if not identifiers:
        identifiers = ["fingerprint|" + "|".join(row_fingerprint(row)) for row in group_rows]
    digest = hashlib.sha256("\n".join(identifiers + bases).encode()).hexdigest()[:24]
    base = bases[0] if bases else "unknown"
    return base + "#" + digest, "philgeps-" + digest


def build_components(rows: list[dict[str, Any]]) -> tuple[dict[int, list[dict[str, Any]]], dict[str, int]]:
    """Union rows into notice components with an independent union-find.

    Rows are processed in source order; each identifier unions the current
    row with the FIRST row that carried it.  Two components that both hold
    real bid references are never merged when those references differ.
    """
    parent = list(range(len(rows)))
    component_refs = [
        {cleaned(row["bid_ref"])} if cleaned(row["bid_ref"]) and cleaned(row["bid_ref"]) != "0" else set()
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
        # A real bid reference is stronger identity evidence than shared
        # metadata: never merge two different real references.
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
    components: dict[int, list[dict[str, Any]]] = {}
    for index, row in enumerate(rows):
        components.setdefault(find(index), []).append(row)
    return components, {"incomplete_keys": incomplete_keys, "award_fallback_rows": award_fallback_rows}


# ---------------------------------------------------------------------------
# Finding signatures and relations
# ---------------------------------------------------------------------------

def line_amount_award_signature(row: dict[str, Any]) -> tuple[Any, ...] | None:
    """Exact line-item/amount/award-date evidence (item names and award
    references intentionally excluded)."""
    required = [row["line_item_no"], row["abc"], row["item_budget"],
                row["contract_amount"], row["award_date"]]
    if not all(cleaned(value) for value in required):
        return None
    return (
        normalized(row["pe"]), normalized(row["title"]), cleaned(row["line_item_no"]),
        normalized(row["quantity"]), normalized(row["uom"]), decimal_or_none(row["abc"]),
        decimal_or_none(row["item_budget"]), decimal_or_none(row["contract_amount"]),
        date_identity(row["award_date"]),
    )


def amount_award_signature(row: dict[str, Any]) -> tuple[Any, ...] | None:
    """Cross-title duplicate evidence: same supplier, award date and amounts.

    Title and award reference are excluded so a reposted record with an
    edited title cannot hide an otherwise identical award; item name is
    included to reduce false positives.  Only flags pairs; never merges.
    """
    required = [row["award_date"], row["awardee"], row["abc"], row["item_budget"],
                row["quantity"], row["uom"], row["line_item_no"], row["item_name"]]
    if not all(cleaned(value) for value in required):
        return None
    return (
        normalized(row["pe"]), date_identity(row["award_date"]), normalized(row["awardee"]),
        decimal_or_none(row["abc"]), decimal_or_none(row["item_budget"]),
        decimal_or_none(row["contract_amount"]), normalized(row["quantity"]),
        normalized(row["uom"]), cleaned(row["line_item_no"]), normalized(row["item_name"]),
    )


def title_relation(left: str, right: str) -> str:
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


def signature_key(signature: tuple[Any, ...]) -> str:
    """Canonical JSON form of a signature (Decimals as their exact string)."""
    return json.dumps(
        [str(value) if isinstance(value, Decimal) else value for value in signature],
        ensure_ascii=False)


def audit_row_values(row: dict[str, Any], fields: list[str]) -> list[str]:
    return ["" if row.get(field) is None else str(row.get(field)) for field in fields]


def distinctness_evidence(left_info: dict[str, Any], right_info: dict[str, Any]) -> list[str]:
    """Positive evidence that two components are genuinely different notices:
    component-wide DISJOINT solicitation numbers or delivery locations."""
    evidence = []
    left_solic, right_solic = left_info["solicitations"], right_info["solicitations"]
    if left_solic and right_solic and left_solic.isdisjoint(right_solic):
        evidence.append("disjoint solicitation numbers")
    left_del, right_del = left_info["deliveries"], right_info["deliveries"]
    if left_del and right_del and left_del.isdisjoint(right_del):
        evidence.append("disjoint delivery locations")
    return evidence


def descriptive_conflict(left_info: dict[str, Any], right_info: dict[str, Any],
                         date_relation: str) -> bool:
    if date_relation in {"different", "unparseable"}:
        return True
    for field in ("categories", "classifications", "modes"):
        left, right = left_info[field], right_info[field]
        if left and right and left != right:
            return True
    return False


def evidence_values(left_info: dict[str, Any], right_info: dict[str, Any]) -> dict[str, Any]:
    """Publish every input behind the resolution logic for independent audit."""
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
        "left_line_signatures": sorted(signature_key(sig) for sig in left_info["matches"]),
        "right_line_signatures": sorted(signature_key(sig) for sig in right_info["matches"]),
        "left_amount_signatures": sorted(signature_key(sig) for sig in left_info["amount_matches"]),
        "right_amount_signatures": sorted(signature_key(sig) for sig in right_info["amount_matches"]),
    }


def make_curated_checker(identity_evidence: list[dict[str, Any]]):
    """Curated primary-source resolutions from the artifact's published
    provenance.identity_evidence.  Only entries explicitly marked
    resolution="resolved_distinct" qualify; references must appear on
    OPPOSITE sides and, when notice_ids are published, the finding must be
    exactly the reviewed notice pair."""
    entries = [entry for entry in identity_evidence
               if entry.get("resolution") == "resolved_distinct"]

    def curated_distinct(left_info: dict[str, Any], right_info: dict[str, Any],
                         left_id: str, right_id: str) -> bool:
        pair_ids = {left_id, right_id}
        for entry in entries:
            references = set(entry.get("references") or [])
            expected_ids = set(entry.get("notice_ids") or [])
            if expected_ids and pair_ids != expected_ids:
                continue
            left_refs, right_refs = left_info["refs"], right_info["refs"]
            if len(left_refs & references) == 1 and len(right_refs & references) == 1:
                if (left_refs | right_refs) & references == references:
                    return True
        return False

    return curated_distinct


# ---------------------------------------------------------------------------
# Cross-group finding re-derivation (same-title pass + cross-title pass)
# ---------------------------------------------------------------------------

def _new_side_info() -> dict[str, Any]:
    return {
        "dates": set(), "refs": set(), "awards": set(), "matches": set(),
        "amount_matches": set(), "titles": set(), "unparseable": False,
        "solicitations": set(), "deliveries": set(), "categories": set(),
        "classifications": set(), "modes": set(), "raw_dates": set(), "rows": [],
    }


def _accumulate_row(info: dict[str, Any], row: dict[str, Any]) -> None:
    """Per-row evidence accumulation shared by both finding passes."""
    info["rows"].append(row)
    info["titles"].add(normalized(row["title"]))
    raw_date = cleaned(row["published_date"])
    if raw_date:
        info["raw_dates"].add(raw_date)
    aliases = date_aliases(raw_date)
    info["dates"].update(aliases)
    if raw_date and not any(ISO_DATE_RE.fullmatch(alias) for alias in aliases):
        info["unparseable"] = True
    ref = cleaned(row["bid_ref"])
    if ref and ref != "0":
        info["refs"].add(ref)
    award = cleaned(row["award_ref"])
    if award:
        info["awards"].add(award)
    solicitation = cleaned(row["solicitation_no"])
    if solicitation:
        info["solicitations"].add(normalized(solicitation))
    delivery = cleaned(row["delivery_location"])
    if delivery:
        info["deliveries"].add(normalized(delivery))
    for field, key in (("category", "categories"), ("classification", "classifications"),
                       ("procurement_mode", "modes")):
        value = cleaned(row[field])
        if value:
            info[key].add(normalized(value))
    match = line_amount_award_signature(row)
    if match is not None:
        info["matches"].add(match)
    amount_match = amount_award_signature(row)
    if amount_match is not None:
        info["amount_matches"].add(amount_match)


def _date_relation(left_info: dict[str, Any], right_info: dict[str, Any]) -> str:
    left_dates, right_dates = left_info["dates"], right_info["dates"]
    if not left_dates or not right_dates:
        return "missing"
    if left_dates & right_dates:
        return "compatible"
    if left_info["unparseable"] or right_info["unparseable"]:
        return "unparseable"
    return "different"


def derive_findings(components: dict[int, list[dict[str, Any]]],
                    audit_fields: list[str],
                    curated_distinct) -> tuple[list[dict[str, Any]], dict[int, tuple[str, str]]]:
    """Re-derive the complete cross-group finding set for one scope.

    Pass 1: same normalized (pe, title) split across components.
    Pass 2: identical supplier/award-date/amount signatures across different
    titles.  Returns (findings, identities) where identities maps component
    root -> (notice_key, notice_id).
    """
    identities = {root: component_identity(group_rows)
                  for root, group_rows in components.items()}

    # ---- pass 1: same normalized (procuring entity, title) ----------------
    signatures: dict[tuple[str, str], dict[int, dict[str, Any]]] = {}
    for root, group_rows in components.items():
        for row in group_rows:
            if not cleaned(row["title"]):
                continue
            key = (normalized(row["pe"]), normalized(row["title"]))
            by_root = signatures.setdefault(key, {})
            info = by_root.setdefault(root, _new_side_info())
            _accumulate_row(info, row)

    findings: list[dict[str, Any]] = []
    reported_pairs: set[tuple[int, int]] = set()
    for (pe, title), by_root in signatures.items():
        roots = sorted(by_root)
        for position, left in enumerate(roots):
            for right in roots[position + 1:]:
                left_info, right_info = by_root[left], by_root[right]
                date_relation = _date_relation(left_info, right_info)
                exact_match = bool(left_info["matches"] & right_info["matches"])
                mixed_reference = bool(left_info["refs"]) != bool(right_info["refs"])
                placeholder_without_award = (
                    not left_info["refs"] and not right_info["refs"]
                    and (not left_info["awards"] or not right_info["awards"]))
                gated = exact_match or (
                    (mixed_reference or placeholder_without_award)
                    and date_relation in {"compatible", "missing", "unparseable"})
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
                # descriptive metadata always win over an exemption; only
                # curated primary evidence can override an exact match.
                conflicting = exact_match or mixed_reference or placeholder_without_award
                metadata_conflict = descriptive_conflict(left_info, right_info, date_relation)
                left_key, left_id = identities[left]
                right_key, right_id = identities[right]
                curated = curated_distinct(left_info, right_info, left_id, right_id)
                resolved_distinct = curated or (
                    bool(positive_evidence) and not conflicting and not metadata_conflict)
                if resolved_distinct:
                    gated = False
                    resolution = "resolved_distinct"
                    reason = ("curated primary-source evidence" if curated else
                              "positive distinctness evidence ("
                              + ", ".join(positive_evidence) + ")") + "; retained as separate notices"
                else:
                    resolution = "unresolved"
                findings.append({
                    "pe": pe, "title": title, "gated": gated, "reason": reason,
                    "finding_kind": "same_title",
                    "amount_signature_match": bool(
                        left_info["amount_matches"] & right_info["amount_matches"]),
                    "date_relation": date_relation, "exact_match": exact_match,
                    "resolution": resolution, "distinctness_evidence": positive_evidence,
                    "evidence_values": evidence_values(left_info, right_info),
                    "descriptive_conflict": metadata_conflict, "curated_evidence": curated,
                    "mixed_reference": mixed_reference,
                    "placeholder_without_award": placeholder_without_award,
                    "audit": {
                        "left_rows": [audit_row_values(row, audit_fields) for row in left_info["rows"]],
                        "right_rows": [audit_row_values(row, audit_fields) for row in right_info["rows"]],
                    },
                    "notice_ids": [left_id, right_id],
                    "notice_keys": [left_key, right_key],
                })
                reported_pairs.add((left, right))

    # ---- pass 2: identical amount signatures across different titles ------
    amount_signatures: dict[tuple[Any, ...], dict[int, dict[str, Any]]] = {}
    for root, group_rows in components.items():
        for row in group_rows:
            signature = amount_award_signature(row)
            if signature is None:
                continue
            by_root = amount_signatures.setdefault(signature, {})
            info = by_root.setdefault(root, _new_side_info())
            _accumulate_row(info, row)

    cross_title: dict[tuple[int, int], dict[str, Any]] = {}
    for signature, by_root in amount_signatures.items():
        roots = sorted(by_root)
        for position, left in enumerate(roots):
            for right in roots[position + 1:]:
                if (left, right) in reported_pairs:
                    continue
                left_info, right_info = by_root[left], by_root[right]
                title_pairs = [(lt, rt) for lt in left_info["titles"] for rt in right_info["titles"]
                               if lt and rt and lt != rt]
                if not title_pairs:
                    continue
                # The strength map is injective, so the winning relation label
                # is deterministic regardless of set iteration order.
                relation = max((title_relation(lt, rt) for lt, rt in title_pairs),
                               key=lambda value: TITLE_RELATION_STRENGTH[value])
                date_relation = _date_relation(left_info, right_info)
                # Identical supplier/award-date/line/amount signatures across
                # different titles are strong duplicate evidence: descriptive
                # metadata alone never resolves them.  Mixed real/placeholder
                # references always gate; distinct real references alone still
                # leave the pair unresolved.  Only curated evidence clears.
                distinct_real_refs = (bool(left_info["refs"]) and bool(right_info["refs"])
                                      and left_info["refs"] != right_info["refs"])
                mixed_reference = bool(left_info["refs"]) != bool(right_info["refs"])
                gated = (relation in {"substring", "similar"} and not distinct_real_refs) or mixed_reference
                left_key, left_id = identities[left]
                right_key, right_id = identities[right]
                curated = curated_distinct(left_info, right_info, left_id, right_id)
                resolved_distinct = curated
                if curated:
                    gated = False
                    reason = "curated primary-source evidence; retained as separate notices"
                elif mixed_reference:
                    reason = (f"identical supplier/award-date/amount signature with {relation} titles "
                              f"and mixed real/placeholder bid references; reconciliation required")
                elif distinct_real_refs:
                    reason = (f"identical supplier/award-date/amount signature with {relation} titles "
                              f"and distinct real bid references, but no positive distinctness evidence; "
                              f"unresolved")
                else:
                    reason = (f"identical supplier/award-date/amount signature across components with "
                              f"{relation} titles and no distinct real bid references; reconciliation required")
                resolution = "resolved_distinct" if resolved_distinct else "unresolved"
                positive_evidence = distinctness_evidence(left_info, right_info)
                metadata_conflict = descriptive_conflict(left_info, right_info, date_relation)
                titles = sorted(left_info["titles"] | right_info["titles"])
                finding = {
                    "pe": signature[0], "title": " / ".join(titles), "titles": titles,
                    "finding_kind": "cross_title",
                    "gated": gated, "reason": reason,
                    "date_relation": date_relation, "exact_match": False,
                    "amount_signature_match": True, "title_relation": relation,
                    "distinct_real_references": distinct_real_refs,
                    "mixed_reference": mixed_reference,
                    "resolution": resolution, "distinctness_evidence": positive_evidence,
                    "evidence_values": evidence_values(left_info, right_info),
                    "descriptive_conflict": metadata_conflict, "curated_evidence": curated,
                    "notice_ids": [left_id, right_id], "notice_keys": [left_key, right_key],
                    "signature_components": [{
                        "gated": gated, "reason": reason, "date_relation": date_relation,
                        "title_relation": relation,
                        "distinct_real_references": distinct_real_refs,
                        "mixed_reference": mixed_reference, "resolution": resolution,
                        "descriptive_conflict": metadata_conflict, "curated_evidence": curated,
                        "distinctness_evidence": positive_evidence,
                        "audit": {
                            "left_rows": [audit_row_values(row, audit_fields) for row in left_info["rows"]],
                            "right_rows": [audit_row_values(row, audit_fields) for row in right_info["rows"]],
                        },
                    }],
                }
                existing = cross_title.get((left, right))
                if existing is None:
                    cross_title[(left, right)] = finding
                else:
                    # Any unresolved signature keeps the pair unresolved and any
                    # gated signature keeps it gated; evidence is never discarded.
                    existing["gated"] = existing["gated"] or finding["gated"]
                    if (existing["resolution"] != "resolved_distinct"
                            or finding["resolution"] != "resolved_distinct"):
                        existing["resolution"] = "unresolved"
                    existing["titles"] = sorted(set(existing["titles"]) | set(titles))
                    existing["title"] = " / ".join(existing["titles"])
                    if finding["reason"] not in existing["reason"]:
                        existing["reason"] = existing["reason"] + " | " + finding["reason"]
                    existing["distinctness_evidence"] = sorted(
                        set(existing["distinctness_evidence"]) | set(finding["distinctness_evidence"]))
                    existing["distinct_real_references"] = (
                        existing["distinct_real_references"] or finding["distinct_real_references"])
                    existing["mixed_reference"] = existing["mixed_reference"] or finding["mixed_reference"]
                    existing["descriptive_conflict"] = (
                        existing["descriptive_conflict"] or finding["descriptive_conflict"])
                    existing["curated_evidence"] = (
                        existing["curated_evidence"] or finding["curated_evidence"])
                    if TITLE_RELATION_STRENGTH[relation] > TITLE_RELATION_STRENGTH[existing["title_relation"]]:
                        existing["title_relation"] = relation
                    if DATE_RELATION_SEVERITY[date_relation] > DATE_RELATION_SEVERITY[existing["date_relation"]]:
                        existing["date_relation"] = date_relation
                    for key, value in finding["evidence_values"].items():
                        if isinstance(value, list):
                            existing["evidence_values"][key] = sorted(
                                set(existing["evidence_values"][key]) | set(value))
                        else:
                            existing["evidence_values"][key] = existing["evidence_values"][key] or value
                    existing["signature_components"].extend(finding["signature_components"])
    findings.extend(cross_title.values())
    return findings, identities


# ---------------------------------------------------------------------------
# Notice-level and aggregate re-derivation (review Tasks A/B): independent
# implementation of the documented build_notices / aggregate / gating rules.
# ---------------------------------------------------------------------------

def json_number(value: Decimal | None) -> int | float | None:
    """Publish a Decimal as a JSON number: int when integral, else float."""
    if value is None:
        return None
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def decimal_sum_values(values) -> Decimal:
    total = Decimal(0)
    for value in values:
        if value is not None:
            total += value
    return total


def first_value(rows: list[dict[str, Any]], field: str) -> str:
    for row in rows:
        if cleaned(row.get(field)):
            return cleaned(row[field])
    return ""


def distinct_values(rows: list[dict[str, Any]], field: str) -> list[str]:
    return sorted({cleaned(row.get(field)) for row in rows if cleaned(row.get(field))})


def numeric_values(rows: list[dict[str, Any]], field: str) -> list[Decimal]:
    values = {decimal_or_none(row.get(field)) for row in rows}
    return sorted(value for value in values if value is not None)


SLIM_NOTICE_KEYS = [
    "id", "pe", "title", "period", "published_date_raw", "bid_notice_status", "abc_php",
    "abc_status", "contract_amount_php", "contract_status", "award_data_present",
    "award_grain_status", "reconciliation_status", "awardees", "source_keys",
]
AWARD_FIELDS = ["award_ref", "award_title", "contract_amount", "award_date", "awardee"]
METADATA_FIELDS = ["title", "solicitation_no", "published_date", "classification", "procurement_mode"]
LINE_CONTENT_FIELDS = ["line_item_no", "item_name", "item_description", "quantity", "uom", "item_budget"]
GROUPED_AGGREGATE_FIELDS = ["by_period", "by_classification", "by_procurement_mode",
                            "by_source_of_funds", "by_procuring_entity"]
AGGREGATE_SCALAR_FIELDS = [
    "notice_count", "source_row_count", "line_item_count", "duplicate_row_count",
    "line_variant_count", "abc_total_php", "abc_available_total_php", "abc_total_status",
    "abc_with_amount_count", "abc_missing_count", "abc_conflict_count", "abc_unresolved_count",
    "contract_total_php", "contract_available_total_php", "contract_total_status",
    "contract_with_amount_count", "contract_missing_count", "contract_conflict_count",
    "contract_multi_award_count", "award_data_notice_count", "status_counts",
    "top_notices_withheld", "gate_status", "gate_failures", "gate_reviews",
]
# Every scalar grouping_audit input (review Task B), recomputed independently.
GROUPING_AUDIT_SCALAR_STATS = [
    "incomplete_keys", "award_fallback_rows", "duplicate_rows", "metadata_conflicts",
    "line_item_conflicts", "line_variant_count", "identifier_conflicts",
    "multi_award_components", "award_grain_conflicts", "mixed_reference_components",
    "delivery_variants", "cross_group_duplicates", "cross_group_review",
    "cross_group_resolved_distinct", "unresolved_notices", "resolved_distinct_notices",
    "anonymous_line_conflicts", "id_collisions",
]


def build_scope(rows: list[dict[str, Any]], audit_fields: list[str], curated_distinct) -> dict[str, Any]:
    """Re-derive components, findings, notices and every grouping statistic for
    one scope (independent implementation of the documented build_notices).

    Notice-level ABC/contract amounts are never row sums: one source-reported
    value per notice, with conflicts surfaced instead of summed.
    """
    components, comp_stats = build_components(rows)
    findings, identities = derive_findings(components, audit_fields, curated_distinct)
    gated_findings = [f for f in findings if f["gated"]]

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

    def has_line_content(row: dict[str, Any]) -> bool:
        return any(cleaned(row.get(field)) for field in LINE_CONTENT_FIELDS)

    def latest(variant_items: list[dict[str, Any]]) -> dict[str, Any]:
        # The latest-period variant is the representative; ties broken by
        # source key then row number, first maximal row wins.
        variant = dict(max(variant_items, key=lambda row: (row["_period"], row["_source_key"], row["_row_number"])))
        variant["_source_keys"] = sorted({source for item in variant_items
                                          for source in item.get("_source_keys", [item["_source_key"]])})
        variant["_periods"] = sorted({period for item in variant_items
                                      for period in item.get("_periods", {item["_period"]})})
        variant["_source_row_count"] = len(variant_items)
        return variant

    def line_item_payload(row: dict[str, Any]) -> dict[str, Any]:
        return {
            "line_item_no": row["line_item_no"], "item_name": row["item_name"],
            "item_description": row["item_description"], "quantity": row["quantity"],
            "uom": row["uom"], "item_budget_php": json_number(decimal_or_none(row["item_budget"])),
            "award_ref": row["award_ref"],
            "contract_amount_php": json_number(decimal_or_none(row["contract_amount"])),
            "bid_status": row["bid_status"], "published_date_raw": row["published_date"],
            "periods": sorted(row.get("_periods", {row["_period"]})),
            "source_keys": sorted(row.get("_source_keys", [row["_source_key"]])),
            "source_row_count": row.get("_source_row_count", 1),
        }

    for root, group_rows in components.items():
        key, notice_id = identities[root]
        group_duplicate_rows = 0
        group_variant_count = 0
        # Line number is the base line identity when present; name spelling and
        # award-reference variants must not create a fresh, countable line.
        line_groups: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for row in group_rows:
            line_no = cleaned(row["line_item_no"])
            line_key = ("line", line_no) if line_no else ("anonymous", row_fingerprint(row))
            line_groups.setdefault(line_key, []).append(row)
        # Without a line number there is no stable line identity: fail closed
        # instead of summing incompatible representatives.
        anonymous_content_keys = {
            line_key for line_key, items in line_groups.items()
            if line_key[0] == "anonymous" and any(has_line_content(row) for row in items)
        }
        anonymous_line_conflict = len(anonymous_content_keys) > 1
        if anonymous_line_conflict:
            anonymous_line_conflicts += 1

        rows_unique: list[dict[str, Any]] = []
        variants_by_line: list[list[dict[str, Any]]] = []
        line_conflict_fields: set[str] = set()
        for items in line_groups.values():
            variant_groups: dict[tuple[str, ...], list[dict[str, Any]]] = {}
            for row in items:
                variant_groups.setdefault(row_fingerprint(row), []).append(row)
            ordered_variants = sorted(
                variant_groups.values(),
                key=lambda variants: max((row["_period"], row["_source_key"], row["_row_number"])
                                         for row in variants))
            representative = latest(ordered_variants[-1])
            for field in CANONICAL_FIELDS:
                if len({normalized(item.get(field)) for item in items}) > 1:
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

        # Numeric and metadata checks use ALL source rows, so dedup cannot hide
        # a corrected/conflicting value from the gates.
        abc_values = numeric_values(group_rows, "abc")
        contract_values = numeric_values(group_rows, "contract_amount")
        abc_status = "ok" if len(abc_values) == 1 else "missing" if not abc_values else "conflict"
        contract_status = "ok" if len(contract_values) == 1 else "missing" if not contract_values else "conflict"
        statuses = distinct_values(group_rows, "bid_status")
        status = statuses[0] if len(statuses) == 1 else "Mixed" if statuses else "Unknown"
        award_present = any(cleaned(row.get(field)) for row in group_rows for field in AWARD_FIELDS)
        award_refs = distinct_values(group_rows, "award_ref")
        multi_award = len(award_refs) > 1
        if multi_award:
            multi_award_components += 1
            if contract_status == "ok":
                # Several awards under one notice make a single repeated
                # Contract Amount ambiguous (per-award versus notice total).
                contract_status = "multi_award"
        award_grain_status = "no_award_data" if not award_present else "multi_award" if multi_award else "single_award"

        def metadata_value(row: dict[str, Any], field: str) -> str:
            return date_identity(row.get(field)) if field == "published_date" else normalized(row.get(field))

        conflict_fields = [field for field in METADATA_FIELDS
                           if len({metadata_value(row, field) for row in group_rows}) > 1]
        if conflict_fields:
            metadata_conflicts += 1
        delivery_locations = distinct_values(group_rows, "delivery_location")
        if len(delivery_locations) > 1:
            delivery_variants += 1
        valid_refs = sorted({cleaned(row["bid_ref"]) for row in group_rows
                             if cleaned(row["bid_ref"]) and cleaned(row["bid_ref"]) != "0"})
        if len(valid_refs) > 1:
            identifier_conflicts += 1
        placeholder_reference = any(not cleaned(row["bid_ref"]) or cleaned(row["bid_ref"]) == "0"
                                    for row in group_rows)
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
                mixed_reference_samples.append({
                    "pe": first_value(group_rows, "pe"),
                    "title": first_value(group_rows, "title"),
                    "bid_reference_nos": valid_refs,
                })
        ref = valid_refs[0] if valid_refs else first_value(rows_unique, "bid_ref")
        periods = sorted({period for row in group_rows for period in row.get("_periods", {row["_period"]})})
        source_keys = sorted({source for row in group_rows
                              for source in row.get("_source_keys", [row["_source_key"]])})

        line_items: list[dict[str, Any]] = []
        for row, variants in zip(rows_unique, variants_by_line):
            payload = line_item_payload(row)
            payload["variant_count"] = len(variants)
            payload["variants"] = [line_item_payload(variant) for variant in variants]
            line_items.append(payload)
        line_items.sort(key=lambda item: (decimal_or_none(item["line_item_no"]) is None,
                                          decimal_or_none(item["line_item_no"]) or Decimal(0),
                                          item["item_name"], item["award_ref"]))
        budget_values = [decimal_or_none(row["item_budget"]) for row in rows_unique]
        item_budget_available_total = decimal_sum_values(budget_values)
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
            "bid_reference_no": ref, "bid_reference_nos": valid_refs,
            "has_placeholder_reference": placeholder_reference,
            "solicitation_no": first_value(rows_unique, "solicitation_no"),
            "title": first_value(rows_unique, "title"),
            "classification": first_value(rows_unique, "classification"),
            "procurement_mode": first_value(rows_unique, "procurement_mode"),
            "category": first_value(rows_unique, "category"),
            "source_of_funds": first_value(rows_unique, "source_of_funds"),
            "funding_instrument": first_value(rows_unique, "funding_instrument"),
            "delivery_location": first_value(rows_unique, "delivery_location"),
            "delivery_locations": delivery_locations,
            "published_date_raw": first_value(rows_unique, "published_date"),
            "closing_date_raw": first_value(rows_unique, "closing_date"),
            "period": periods[-1] if periods else "", "periods": periods, "source_keys": source_keys,
            "bid_notice_status": status, "bid_notice_statuses": statuses,
            "abc_php": json_number(abc_values[0] if abc_status == "ok" else None), "abc_status": abc_status,
            "abc_conflict_values_php": ([json_number(value) for value in abc_values]
                                        if abc_status == "conflict" else []),
            "contract_amount_php": json_number(contract_values[0] if contract_status == "ok" else None),
            "contract_status": contract_status,
            "contract_conflict_values_php": ([json_number(value) for value in contract_values]
                                             if contract_status == "conflict" else []),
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
            "item_budget_available_total_php": (None if anonymous_line_conflict
                                                else json_number(item_budget_available_total)),
            "anonymous_line_conflict": anonymous_line_conflict,
            "item_budget_row_count": sum(decimal_or_none(row["item_budget"]) is not None
                                         for row in rows_unique),
            "metadata_conflict_fields": conflict_fields,
            "line_item_conflict_fields": sorted(line_conflict_fields), "line_items": line_items,
        })
    notices.sort(key=lambda notice: (notice["period"], notice["title"], notice["id"]))
    ids = [notice["id"] for notice in notices]

    # Every notice carries its reconciliation state, derived from the findings.
    findings_by_notice: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for finding in findings:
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
        "incomplete_keys": comp_stats["incomplete_keys"],
        "award_fallback_rows": comp_stats["award_fallback_rows"],
        "duplicate_rows": duplicate_rows,
        "metadata_conflicts": metadata_conflicts,
        "line_item_conflicts": line_item_conflicts,
        "line_variant_count": line_variant_count,
        "identifier_conflicts": identifier_conflicts,
        "multi_award_components": multi_award_components,
        "award_grain_conflicts": award_grain_conflicts,
        "mixed_reference_components": mixed_reference_components,
        "mixed_reference_samples": mixed_reference_samples,
        "delivery_variants": delivery_variants,
        "cross_group_duplicates": len(gated_findings),
        "cross_group_review": sum(1 for finding in findings
                                  if not finding["gated"] and finding["resolution"] == "unresolved"),
        "cross_group_resolved_distinct": sum(1 for finding in findings
                                             if finding["resolution"] == "resolved_distinct"),
        "unresolved_notices": sum(1 for notice in notices if notice["reconciliation_status"] == "unresolved"),
        "resolved_distinct_notices": sum(1 for notice in notices
                                         if notice["reconciliation_status"] == "resolved_distinct"),
        "anonymous_line_conflicts": anonymous_line_conflicts,
        "cross_group_findings": findings,
        "id_collisions": len(ids) - len(set(ids)),
    }
    return {
        "components": components, "identities": identities, "findings": findings,
        "notices": notices, "stats": stats,
    }


def slim_notice(notice: dict[str, Any]) -> dict[str, Any]:
    return {key: notice[key] for key in SLIM_NOTICE_KEYS}


def derive_aggregate(notices: list[dict[str, Any]], include_notices: bool) -> dict[str, Any]:
    """Re-derive one scope's aggregate (independent implementation of the
    documented aggregate rule). Free-text basis strings are not reproduced;
    every number, count and status is."""
    abc_missing_count = sum(1 for notice in notices if notice["abc_status"] == "missing")
    abc_conflict_count = sum(1 for notice in notices if notice["abc_status"] == "conflict")
    abc_available_total = decimal_sum_values(
        decimal_or_none(notice["abc_php"]) for notice in notices if notice["abc_status"] == "ok")
    # A complete headline requires consistent ABC AND no notice in an
    # unresolved reconciliation pair.
    abc_unresolved_count = sum(1 for notice in notices
                               if notice.get("reconciliation_status") == "unresolved")
    abc_complete = (bool(notices) and abc_missing_count == 0 and abc_conflict_count == 0
                    and abc_unresolved_count == 0)
    award_data_count = sum(1 for notice in notices if notice["award_data_present"])
    contract_values = [decimal_or_none(notice["contract_amount_php"]) for notice in notices
                       if notice["contract_status"] == "ok"]
    contract_available_total = decimal_sum_values(contract_values) if contract_values else None
    contract_conflict_count = sum(1 for notice in notices if notice["contract_status"] == "conflict")
    contract_missing_count = sum(1 for notice in notices
                                 if notice["award_data_present"] and notice["contract_status"] == "missing")
    contract_multi_award_count = sum(1 for notice in notices if notice["contract_status"] == "multi_award")
    contract_complete = (bool(award_data_count) and contract_conflict_count == 0
                         and contract_missing_count == 0 and contract_multi_award_count == 0
                         and abc_unresolved_count == 0 and len(contract_values) == award_data_count)

    def abc_for(items: list[dict[str, Any]]) -> tuple[Any, Any, bool]:
        available = decimal_sum_values(decimal_or_none(notice["abc_php"]) for notice in items
                                       if notice["abc_status"] == "ok")
        complete = bool(items) and all(
            notice["abc_status"] == "ok" and notice.get("reconciliation_status") != "unresolved"
            for notice in items)
        return json_number(available) if complete else None, json_number(available), complete

    def grouped(field: str) -> list[dict[str, Any]]:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for notice in notices:
            groups[cleaned(notice.get(field)) or "(unspecified)"].append(notice)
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
        "abc_with_amount_count": sum(1 for notice in notices if notice["abc_status"] == "ok"),
        "abc_missing_count": abc_missing_count,
        "abc_conflict_count": abc_conflict_count,
        "abc_unresolved_count": abc_unresolved_count,
        "contract_total_php": json_number(contract_available_total) if contract_complete else None,
        "contract_available_total_php": json_number(contract_available_total),
        "contract_total_status": ("complete" if contract_complete
                                  else "no_award_data" if not award_data_count else "incomplete"),
        "contract_with_amount_count": len(contract_values),
        "contract_missing_count": contract_missing_count,
        "contract_conflict_count": contract_conflict_count,
        "contract_multi_award_count": contract_multi_award_count,
        "award_data_notice_count": award_data_count,
        "status_counts": [{"name": name, "count": count}
                          for name, count in Counter(notice["bid_notice_status"]
                                                     for notice in notices).most_common()],
        "by_period": by_period,
        "by_classification": grouped("classification"),
        "by_procurement_mode": grouped("procurement_mode"),
        "by_source_of_funds": grouped("source_of_funds"),
        "by_procuring_entity": grouped("pe"),
        "top_notices": [slim_notice(notice) for notice in sorted(
            notices, key=lambda n: (decimal_or_none(n["abc_php"]) or Decimal(-1)), reverse=True)[:15]],
        "top_notices_withheld": False,
    }
    # Importer v0.6.8 (review turn 11) always emits the notices key:
    # the published list for city_lgu, null for location_context.
    result["notices"] = notices if include_notices else None
    return result


def scope_failures(stats: dict[str, Any], agg: dict[str, Any]) -> list[str]:
    """Gated failure reasons for one scope (documented scope_failures rule)."""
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
    if agg["abc_missing_count"] or agg["abc_conflict_count"]:
        failures.append("missing or conflicting ABC")
    return failures


def gate_for(failures: list[str], unresolved: int) -> str:
    """FAIL on any failure input; REVIEW when only unresolved pairs remain."""
    return "FAIL" if failures else "REVIEW" if unresolved else "PASS"


def withhold_totals(agg: dict[str, Any]) -> None:
    """Fail closed: keep audit amounts, remove all aggregate headlines."""
    agg["abc_total_php"] = None
    agg["abc_total_status"] = "withheld"
    agg["contract_total_php"] = None
    agg["contract_total_status"] = "withheld"
    for field in GROUPED_AGGREGATE_FIELDS:
        for row in agg.get(field, []):
            row["abc_php"] = None
            row["abc_complete"] = False
            row["abc_withheld"] = True
    agg["top_notices"] = []
    agg["top_notices_withheld"] = True


def output_contradictions(agg: dict[str, Any]) -> list[str]:
    """Detect a non-PASS scope that still presents withheld amounts as valid."""
    if agg.get("gate_status") == "PASS":
        return []
    problems = []
    if agg.get("abc_total_php") is not None or agg.get("abc_total_status") != "withheld":
        problems.append("ABC headline is not withheld")
    if agg.get("contract_total_php") is not None or agg.get("contract_total_status") != "withheld":
        problems.append("contract headline is not withheld")
    for field in GROUPED_AGGREGATE_FIELDS:
        for row in agg.get(field, []):
            if row.get("abc_php") is not None or row.get("abc_complete") or not row.get("abc_withheld"):
                problems.append(f"{field} row {row.get('name', row.get('period'))} is not marked withheld")
    if agg.get("top_notices") or not agg.get("top_notices_withheld"):
        problems.append("top-notices ranking is not withheld")
    return problems


def expected_check_triples(v: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """(name, status, gated) for every published provenance check, derived from
    the re-derived numbers. Detail strings are display text and not compared."""
    status = v["status"]
    return [
        ("source_schema_and_rows", "PASS", True),
        ("notice_keys_and_grouping", "PASS" if v["incomplete_count"] == 0 else "FAIL", True),
        ("cross_group_duplicates", "PASS" if v["cross_group_count"] == 0 else "FAIL", True),
        ("notice_id_uniqueness", "PASS" if v["id_collisions"] == 0 else "FAIL", True),
        ("identifier_consistency", "PASS" if v["identifier_conflicts"] == 0 else "FAIL", True),
        ("abc_consistency", "PASS" if v["conflict_count"] == 0 and v["missing_abc_count"] == 0 else "FAIL", True),
        ("metadata_consistency", "PASS" if v["metadata_conflicts"] == 0 else "FAIL", True),
        ("award_grain_consistency", "PASS" if v["award_grain_conflicts"] == 0 else "FAIL", True),
        ("anonymous_line_identity", "PASS" if v["anonymous_line_conflict_count"] == 0 else "FAIL", True),
        ("headline_completeness", "PASS" if status == "PASS" else "FAIL" if status == "FAIL" else "REVIEW", True),
        ("withheld_output_consistency", "PASS" if not v["contradictions"] else "FAIL", True),
        ("mixed_reference_components", "PASS" if v["mixed_reference_components"] == 0 else "REVIEW", False),
        ("cross_group_review", "PASS" if v["cross_group_review"] == 0 else "REVIEW", False),
        ("award_field_coverage",
         "PASS" if v["city_award_data_notice_count"] == v["city_notice_count"] else "REVIEW", False),
        ("contract_coverage",
         "PASS" if (v["city_contract_total_status"] == "complete"
                    and v["location_contract_total_status"] == "complete")
         else "FAIL" if "FAIL" in v["gate_statuses"] else "REVIEW", False),
        ("line_item_consistency", "PASS" if v["line_item_conflicts"] == 0 else "REVIEW", False),
        ("delivery_location_variants", "PASS" if v["delivery_variants"] == 0 else "REVIEW", False),
        ("line_item_budget_coverage", "REVIEW", False),
        ("external_reconciliation", "REVIEW", False),
    ]


def derive_provenance_expectations(scope_derived: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """Derive provenance.status, the withholding contradictions, the combined
    gate inputs, the expected check (name, status, gated) triples and
    review_required from per-scope re-derived results (the documented output
    assembly rule). Returns None when a scope result is missing."""
    city_d = scope_derived.get("city_lgu")
    loc_d = scope_derived.get("location_context")
    if not city_d or not loc_d:
        return None
    contradictions = [f"city_lgu: {problem}" for problem in output_contradictions(city_d["agg"])]
    contradictions += [f"location_context: {problem}" for problem in output_contradictions(loc_d["agg"])]
    gate_statuses = {city_d["gate"], loc_d["gate"]}
    if contradictions or "FAIL" in gate_statuses:
        status = "FAIL"
    elif "REVIEW" in gate_statuses:
        status = "REVIEW"
    else:
        status = "PASS"
    cs, ls = city_d["stats"], loc_d["stats"]
    ca, la = city_d["agg"], loc_d["agg"]
    combined = {
        "status": status, "contradictions": contradictions, "gate_statuses": gate_statuses,
        "incomplete_count": cs["incomplete_keys"] + ls["incomplete_keys"],
        "cross_group_count": cs["cross_group_duplicates"] + ls["cross_group_duplicates"],
        "cross_group_review": cs["cross_group_review"] + ls["cross_group_review"],
        "id_collisions": cs["id_collisions"] + ls["id_collisions"],
        "identifier_conflicts": cs["identifier_conflicts"] + ls["identifier_conflicts"],
        "conflict_count": ca["abc_conflict_count"] + la["abc_conflict_count"],
        "missing_abc_count": ca["abc_missing_count"] + la["abc_missing_count"],
        "metadata_conflicts": cs["metadata_conflicts"] + ls["metadata_conflicts"],
        "award_grain_conflicts": cs["award_grain_conflicts"] + ls["award_grain_conflicts"],
        "anonymous_line_conflict_count": cs["anonymous_line_conflicts"] + ls["anonymous_line_conflicts"],
        "mixed_reference_components": cs["mixed_reference_components"] + ls["mixed_reference_components"],
        "line_item_conflicts": cs["line_item_conflicts"] + ls["line_item_conflicts"],
        "delivery_variants": cs["delivery_variants"] + ls["delivery_variants"],
        "city_award_data_notice_count": ca["award_data_notice_count"],
        "city_notice_count": ca["notice_count"],
        "city_contract_total_status": ca["contract_total_status"],
        "location_contract_total_status": la["contract_total_status"],
    }
    triples = expected_check_triples(combined)
    review_required = (status != "PASS"
                       or any(s == "REVIEW" for (_, s, gated) in triples if not gated))
    return {
        "status": status, "contradictions": contradictions, "gate_statuses": gate_statuses,
        "combined": combined, "triples": triples, "review_required": review_required,
    }


# ---------------------------------------------------------------------------
# Rendered free text (review Task B). Every UI-rendered string is either
# pinned reviewed text (static explanatory text with no current-state claims,
# compared by exact equality) or regenerated from the re-derived numbers with
# the documented templates (compared exactly). Templates below mirror the
# documented output format of scripts/import_philgeps.py v0.6.6, including the
# resolved-distinct reporting fix that distinguishes automatic positive
# evidence from curated primary evidence.
# ---------------------------------------------------------------------------

SOURCE_PAGE_PINNED = "https://philgeps.gov.ph/CmsHomePages/open-data#datasets"
SOURCE_PAGE_DATA_AS_OF_PINNED = "not automatically verified; re-check the source page on every import"

ABC_BASIS_PINNED = ("One source-reported Approved Budget of the Contract per notice. Headline abc_total_php is "
                    "null unless every notice has one consistent ABC AND no notice sits in an unresolved "
                    "reconciliation pair. abc_available_total_php is audit-only: it excludes missing/conflicting "
                    "notices, and it can still include unresolved duplicate records, so it is never a reconciled "
                    "or official total. Never actual spending, payments, or an official control total.")

CONTRACT_BASIS_PINNED = ("Headline contract_total_php is null unless every notice with award data has one "
                         "consistent Contract Amount. Available amounts and conflict/missing counts remain "
                         "visible for audit; null is not zero. Multi-award notices have an ambiguous contract "
                         "grain and are excluded from the available total. When a gate fails, available amounts "
                         "can include unresolved duplicate records and are not reconciled totals.")

SCOPE_CAVEAT_PINNED = {
    "city_lgu": ("Exact Procuring Entity match for City of Batac, Ilocos Norte; excludes other entities "
                 "merely located in Batac."),
    "location_context": ("All procuring entities whose City/Municipality field is Batac, including the City "
                         "LGU itself plus national agencies, hospital, SUC, and barangays. This is a superset "
                         "of city_lgu; never add the two scopes or subtract one from the other without a "
                         "separate reconciliation."),
}

# Static caveat entries (no current-state claims) — pinned by exact equality.
CAVEATS_BEFORE_Q4 = [
    "PhilGEPS extracts are line-item rows. ABC and Contract Amount repeat across rows; this importer counts each notice once and never sums row-level ABC.",
    "Bid Reference No. = 0 is a placeholder. Rows are unioned by real bid/award references and normalized notice metadata; incomplete date-less award rows use a real award reference as fallback, and suspicious remaining splits are gated.",
    "City LGU and Batac location context are separate scopes; location context is a superset that includes the City LGU and other entities, so never add or subtract the scopes without reconciliation.",
    "Award and contract fields are frequently NULL in the extracts. A source status of Awarded is not independently verified here and does not prove payment or project completion.",
    "Raw dates and labels are preserved as source text. Only unambiguous date identities are used for grouping; ambiguous day/month values retain multiple aliases for review and are never guessed.",
]
CAVEAT_Q4_TEMPLATE = ("Coverage is limited to the configured quarterly extracts. Q4 2026 {q4}; do not read this "
                      "as a full-year total unless all four quarters are present.")
CAVEATS_AFTER_Q4 = [
    "The legacy 2025 layout (TSV or CSV) is detected by header shape plus status/numeric-budget tripwires and mapped positionally; validation runs on every row.",
    "Amounts are PHP as published. No independent external control total is available for these extracts; see the external_reconciliation review check.",
    "Line items are grouped by line number within a notice. The latest-period variant is the representative; all differing variants are preserved on the line item, and any conflicting field makes the notice item-budget total null instead of a summed value.",
    "Multi-award notices are flagged with award_grain_status. A repeated Contract Amount across several award references is ambiguous, so those contract headlines are withheld; multi-award components lacking a shared real bid reference fail the scope gate.",
    "reconciliation_findings lists every suspect pair with stable notice IDs/keys, the date relation, and a resolution. resolved_distinct requires positive distinctness evidence (disjoint solicitation numbers or disjoint delivery locations) OR curated primary-source evidence (IDENTITY_EVIDENCE with resolution='resolved_distinct', bound to opposite-side references and the reviewed notice IDs); distinct real bid references alone are insufficient. Every unresolved pair blocks complete headlines: gate_status REVIEW means no strong duplicate proof but totals are still withheld, and exit code is non-zero unless every scope is PASS.",
]

GENERATOR_RE = re.compile(r"scripts/import_philgeps\.py v[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?")
ACCESSED_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})")

EXTERNAL_RECONCILIATION_DETAIL_PINNED = ("No independent PhilGEPS control total is published with these extracts. "
                                         "Headline totals are null when coverage is incomplete or a gate fails; "
                                         "available amounts are audit-only aggregations of source-reported notice "
                                         "values, not externally reconciled official totals.")


def expected_caveats(q4_2026_included: bool) -> list[str]:
    """Regenerate provenance.caveats: static pinned entries plus the one
    current-state claim (Q4 2026 coverage) derived from the pinned sources."""
    q4 = "is included" if q4_2026_included else "is not included"
    return CAVEATS_BEFORE_Q4 + [CAVEAT_Q4_TEMPLATE.format(q4=q4)] + CAVEATS_AFTER_Q4


def resolved_kind_counts(findings: list[dict[str, Any]]) -> tuple[int, int, int]:
    """(resolved_distinct total, automatic positive-evidence, curated) counts.

    Mirrors the documented v0.6.6 reporting fix: curated primary-source
    resolutions have empty distinctness_evidence by design, so reporting must
    not claim every resolved pair used solicitation/delivery evidence.
    """
    resolved = [f for f in findings if f["resolution"] == "resolved_distinct"]
    curated = sum(1 for f in resolved if f.get("curated_evidence"))
    automatic = sum(1 for f in resolved
                    if not f.get("curated_evidence") and f.get("distinctness_evidence"))
    return len(resolved), automatic, curated


def gated_kind_counts(findings: list[dict[str, Any]]) -> tuple[int, int]:
    """(same_title, cross_title) counts among gated findings."""
    same = sum(1 for f in findings if f.get("gated") and f.get("finding_kind") == "same_title")
    cross = sum(1 for f in findings if f.get("gated") and f.get("finding_kind") == "cross_title")
    return same, cross


def identity_evidence_pin(entries: list[dict[str, Any]],
                          allowed_amount_provenance: list[str] | None = None) -> dict[str, Any]:
    """Canonical pin for reviewed identity_evidence narrative (review Task C),
    extended with the reviewed amount_provenance value set (turn 4 Task 3)."""
    canonical = canon(entries)
    pin = {
        "canonical_json_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        "canonicalization": "json.dumps(entries, sort_keys=True, ensure_ascii=False) encoded as UTF-8",
        "entries": entries,
    }
    if allowed_amount_provenance is not None:
        pin["allowed_amount_provenance"] = list(allowed_amount_provenance)
    return pin


def build_detail_values(scope_derived: dict[str, dict[str, Any]],
                        expectations: dict[str, Any],
                        sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Collect every derived number interpolated into the rendered check
    details (documented template inputs)."""
    city_d, loc_d = scope_derived["city_lgu"], scope_derived["location_context"]
    cs, ls = city_d["stats"], loc_d["stats"]
    ca, la = city_d["agg"], loc_d["agg"]
    cf, lf = city_d["findings"], loc_d["findings"]
    c_res = resolved_kind_counts(cf)
    l_res = resolved_kind_counts(lf)
    c_gated = gated_kind_counts(cf)
    l_gated = gated_kind_counts(lf)
    combined = expectations["combined"]
    return {
        "source_count": len(sources),
        "total_rows": sum(int(s.get("rows_total") or 0) for s in sources),
        "city_row_count": ca["source_row_count"],
        "location_row_count": la["source_row_count"],
        "city_notice_count": ca["notice_count"],
        "location_notice_count": la["notice_count"],
        "incomplete_count": combined["incomplete_count"],
        "fallback_rows": cs["award_fallback_rows"] + ls["award_fallback_rows"],
        "city_cross_group_duplicates": cs["cross_group_duplicates"],
        "location_cross_group_duplicates": ls["cross_group_duplicates"],
        "city_gated_same": c_gated[0], "city_gated_cross": c_gated[1],
        "location_gated_same": l_gated[0], "location_gated_cross": l_gated[1],
        "city_id_collisions": cs["id_collisions"], "location_id_collisions": ls["id_collisions"],
        "city_identifier_conflicts": cs["identifier_conflicts"],
        "location_identifier_conflicts": ls["identifier_conflicts"],
        "city_abc_conflict_count": ca["abc_conflict_count"],
        "location_abc_conflict_count": la["abc_conflict_count"],
        "city_abc_missing_count": ca["abc_missing_count"],
        "location_abc_missing_count": la["abc_missing_count"],
        "metadata_conflicts": combined["metadata_conflicts"],
        "city_award_grain_conflicts": cs["award_grain_conflicts"],
        "location_award_grain_conflicts": ls["award_grain_conflicts"],
        "multi_award_components": cs["multi_award_components"] + ls["multi_award_components"],
        "city_anonymous_line_conflicts": cs["anonymous_line_conflicts"],
        "location_anonymous_line_conflicts": ls["anonymous_line_conflicts"],
        "city_unresolved": ca["abc_unresolved_count"],
        "location_unresolved": la["abc_unresolved_count"],
        "city_resolved_total": c_res[0], "city_resolved_automatic": c_res[1], "city_resolved_curated": c_res[2],
        "location_resolved_total": l_res[0], "location_resolved_automatic": l_res[1],
        "location_resolved_curated": l_res[2],
        "city_gate_status": city_d["gate"], "location_gate_status": loc_d["gate"],
        "contradictions": expectations["contradictions"],
        "city_mixed_reference_components": cs["mixed_reference_components"],
        "location_mixed_reference_components": ls["mixed_reference_components"],
        "city_cross_group_review": cs["cross_group_review"],
        "location_cross_group_review": ls["cross_group_review"],
        "city_award_data_notice_count": ca["award_data_notice_count"],
        "city_contract_total_status": ca["contract_total_status"],
        "location_contract_total_status": la["contract_total_status"],
        "city_contract_conflict_count": ca["contract_conflict_count"],
        "location_contract_conflict_count": la["contract_conflict_count"],
        "city_contract_missing_count": ca["contract_missing_count"],
        "location_contract_missing_count": la["contract_missing_count"],
        "city_contract_multi_award_count": ca["contract_multi_award_count"],
        "location_contract_multi_award_count": la["contract_multi_award_count"],
        "city_line_item_conflicts": cs["line_item_conflicts"],
        "location_line_item_conflicts": ls["line_item_conflicts"],
        "line_variant_count": cs["line_variant_count"] + ls["line_variant_count"],
        "anonymous_line_conflict_count": combined["anonymous_line_conflict_count"],
        "city_delivery_variants": cs["delivery_variants"],
        "location_delivery_variants": ls["delivery_variants"],
        "city_item_budget_row_count": sum(n["item_budget_row_count"] for n in city_d["notices"]),
        "city_line_item_count": ca["line_item_count"],
    }


def expected_check_details(v: dict[str, Any]) -> dict[str, str]:
    """Regenerate every provenance.checks[].detail from the derived numbers,
    mirroring the documented v0.6.6 templates exactly."""
    contradictions = v["contradictions"]
    return {
        "source_schema_and_rows": (
            f"{v['source_count']} source files read with explicit schema validation; "
            f"{v['total_rows']:,} total rows streamed."),
        "notice_keys_and_grouping": (
            f"City LGU {v['city_row_count']:,} rows -> {v['city_notice_count']:,} notices; location "
            f"{v['location_row_count']:,} rows -> {v['location_notice_count']:,} notices; incomplete "
            f"keys={v['incomplete_count']}; award-reference fallback rows={v['fallback_rows']}; bid reference "
            f"0 is never an ID."),
        "cross_group_duplicates": (
            f"Gated reconciliation findings: city={v['city_cross_group_duplicates']} (same-title "
            f"{v['city_gated_same']}, cross-title {v['city_gated_cross']}), location="
            f"{v['location_cross_group_duplicates']} (same-title {v['location_gated_same']}, cross-title "
            f"{v['location_gated_cross']}). Exact line-item/amount/award-date matches and cross-title "
            f"amount-signature matches are gated even across different or unparseable publication dates; other "
            f"suspects fail closed. Full findings with stable notice IDs are published in reconciliation_findings."),
        "notice_id_uniqueness": (
            f"Duplicate generated notice IDs: city={v['city_id_collisions']}, "
            f"location={v['location_id_collisions']}. IDs hash the full component identity, not a sanitized "
            f"reference."),
        "identifier_consistency": (
            f"Components containing multiple distinct real bid references: city={v['city_identifier_conflicts']}, "
            f"location={v['location_identifier_conflicts']}."),
        "abc_consistency": (
            f"ABC conflicts: city={v['city_abc_conflict_count']}, location={v['location_abc_conflict_count']}; "
            f"missing ABC: city={v['city_abc_missing_count']}, location={v['location_abc_missing_count']}. ABC "
            f"counted once per notice, never summed across line-item rows."),
        "metadata_consistency": (
            f"Notices with conflicting title/solicitation/date/classification/mode metadata: "
            f"{v['metadata_conflicts']}. Delivery-location variants are preserved separately as review data."),
        "award_grain_consistency": (
            f"Multi-award components without consistent real bid references (including real+placeholder "
            f"mixtures): city={v['city_award_grain_conflicts']}, location={v['location_award_grain_conflicts']} "
            f"(all multi-award components: {v['multi_award_components']}). Metadata alone never silently merges "
            f"different award references; affected scopes are withheld."),
        "anonymous_line_identity": (
            f"Notices whose unnumbered line items have incompatible fingerprints and therefore no stable line "
            f"identity: city={v['city_anonymous_line_conflicts']}, "
            f"location={v['location_anonymous_line_conflicts']}. Their item-budget totals and available totals "
            f"are null instead of summed."),
        "headline_completeness": (
            f"Complete headlines require consistent ABC AND zero notices in unresolved reconciliation pairs. "
            f"Unresolved notices: city={v['city_unresolved']}, location={v['location_unresolved']}; "
            f"resolved-distinct pairs: city={v['city_resolved_total']} (automatic positive evidence "
            f"{v['city_resolved_automatic']}, curated primary evidence {v['city_resolved_curated']}), "
            f"location={v['location_resolved_total']} (automatic {v['location_resolved_automatic']}, curated "
            f"{v['location_resolved_curated']}); gate statuses: city={v['city_gate_status']}, "
            f"location={v['location_gate_status']}. Review-only suspects can no longer enter a complete total."),
        "withheld_output_consistency": (
            "Non-PASS output must not present withheld totals as valid. "
            + ("No contradictions: headline, grouped, period and ranking amounts are withheld wherever a scope "
               "is not PASS." if not contradictions
               else "Contradictions: " + "; ".join(contradictions[:10]))),
        "mixed_reference_components": (
            f"Components containing both real and placeholder bid references: "
            f"city={v['city_mixed_reference_components']}, "
            f"location={v['location_mixed_reference_components']}. They are retained with both identifiers "
            f"visible for review; ABC/metadata conflicts remain gated."),
        "cross_group_review": (
            f"Unresolved suspect pairs retained for reconciliation (not automatically duplicates, but they block "
            f"complete headlines): city={v['city_cross_group_review']}, "
            f"location={v['location_cross_group_review']}. Pairs resolved as distinct: "
            f"city={v['city_resolved_total']} (automatic disjoint solicitation/delivery evidence "
            f"{v['city_resolved_automatic']}, curated primary evidence {v['city_resolved_curated']}), "
            f"location={v['location_resolved_total']} (automatic {v['location_resolved_automatic']}, curated "
            f"{v['location_resolved_curated']}). Distinct real bid references alone do not resolve a pair."),
        "award_field_coverage": (
            f"City LGU notices with any award reference/contract/awardee data: "
            f"{v['city_award_data_notice_count']} of {v['city_notice_count']}. Bid Notice Status is "
            f"source-reported and is not proof of award, payment, or completion."),
        "contract_coverage": (
            f"Final contract total status after withholding: city={v['city_contract_total_status']} "
            f"(conflicts={v['city_contract_conflict_count']}, missing={v['city_contract_missing_count']}, "
            f"multi-award={v['city_contract_multi_award_count']}); location={v['location_contract_total_status']} "
            f"(conflicts={v['location_contract_conflict_count']}, missing={v['location_contract_missing_count']}, "
            f"multi-award={v['location_contract_multi_award_count']}). Headline contract totals are null when "
            f"coverage is incomplete or withheld; null is not zero."),
        "line_item_consistency": (
            f"Notices with corrected/conflicting line-item fields: city={v['city_line_item_conflicts']}, "
            f"location={v['location_line_item_conflicts']}; preserved line variants: {v['line_variant_count']}; "
            f"anonymous-line identity conflicts (gated separately): {v['anonymous_line_conflict_count']}. Latest-"
            f"period representatives are retained, every variant keeps its source periods/keys, and affected "
            f"item-budget totals are null rather than summed."),
        "delivery_location_variants": (
            f"Notices with multiple delivery locations preserved: city={v['city_delivery_variants']}, "
            f"location={v['location_delivery_variants']}. Multiple locations are not treated as core metadata "
            f"conflicts."),
        "line_item_budget_coverage": (
            f"City LGU line items with numeric Item Budget: {v['city_item_budget_row_count']} of "
            f"{v['city_line_item_count']}; item budgets are not used as the notice total."),
        "external_reconciliation": EXTERNAL_RECONCILIATION_DETAIL_PINNED,
    }


def derive_rendered_text(scope_derived: dict[str, dict[str, Any]],
                         expectations: dict[str, Any],
                         sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Regenerate every rendered free-text string from the re-derived data."""
    v = build_detail_values(scope_derived, expectations, sources)
    q4_included = any(str(s.get("period")) == "2026-Q4" for s in sources)
    return {
        "check_details": expected_check_details(v),
        "caveats": expected_caveats(q4_included),
        "abc_basis": ABC_BASIS_PINNED,
        "contract_basis": CONTRACT_BASIS_PINNED,
        "scope_caveat": dict(SCOPE_CAVEAT_PINNED),
        "source_page": SOURCE_PAGE_PINNED,
        "source_page_data_as_of": SOURCE_PAGE_DATA_AS_OF_PINNED,
    }


# ---------------------------------------------------------------------------
# Pinned source manifest (review Task C)
# ---------------------------------------------------------------------------

DEFAULT_MANIFEST_PATH = Path(__file__).resolve().parent / "philgeps-source-manifest.json"
MANIFEST_SHA_RE = re.compile(r"[0-9a-f]{64}")


MANIFEST_SOURCE_FIELDS = ("key", "period", "system", "file", "id", "url",
                          "download_url", "sha256", "bytes")
# Fields the artifact's provenance.sources objects publish that are pinned by
# the manifest (the artifact does NOT publish the Drive "id" itself; the pinned
# id is verified transitively through the pinned/published URLs).
ARTIFACT_SOURCE_PINNED_FIELDS = ("key", "period", "system", "file", "url",
                                 "download_url", "sha256", "bytes")
# Fields the artifact publishes that the verifier re-derives by independent
# parsing (values checked in the per-source parse check).
PARSE_META_FIELDS = ("delimiter", "schema", "rows_total", "rows_city_lgu", "rows_location")
LOCATION_NOTICES_PIN_VALUES = ("absent", "null")


def load_source_manifest(path: Path) -> dict[str, Any]:
    """Load and validate the pinned manifest (sources + reviewed narrative +
    publication-shape pins).

    Returns {"sources": [...] | None, "identity_evidence": {...} | None,
    "scope_publication_pins": {...} | None, "error": str | None}. Missing
    identity_evidence / scope_publication_pins sections are NOT load errors;
    verify() fails those pin checks separately (fail closed).
    """
    result: dict[str, Any] = {"sources": None, "identity_evidence": None,
                              "scope_publication_pins": None, "error": None}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        result["error"] = f"cannot read manifest {path}: {exc}"
        return result
    sources = data.get("sources") if isinstance(data, dict) else None
    if not isinstance(sources, list) or not sources:
        result["error"] = f"manifest {path} has no non-empty sources list"
        return result
    # Turn 4 Task 1: every source entry pins the COMPLETE reviewed metadata;
    # missing or extra entry fields are rejected (presence-aware on the pin).
    entries: list[dict[str, Any]] = []
    problems: list[str] = []
    for index, entry in enumerate(sources):
        if not isinstance(entry, dict):
            problems.append(f"entry #{index} is not an object")
            continue
        key = entry.get("key")
        extra = sorted(set(entry) - set(MANIFEST_SOURCE_FIELDS))
        missing = [f for f in MANIFEST_SOURCE_FIELDS if f not in entry]
        if extra:
            problems.append(f"entry {key!r}: unexpected extra fields {extra}")
            continue
        if missing:
            problems.append(f"entry {key!r}: missing pinned fields {missing}")
            continue
        if not all(isinstance(entry[f], str) and entry[f]
                   for f in ("key", "period", "system", "file", "id", "url", "download_url")):
            problems.append(f"entry {key!r}: key/period/system/file/id/url/download_url "
                            f"must be non-empty strings")
            continue
        sha, nbytes = entry["sha256"], entry["bytes"]
        if not isinstance(sha, str) or not MANIFEST_SHA_RE.fullmatch(sha):
            problems.append(f"entry {key}: sha256 is not 64 lowercase hex")
            continue
        if not isinstance(nbytes, int) or isinstance(nbytes, bool) or nbytes <= 0:
            problems.append(f"entry {key}: bytes is not a positive integer")
            continue
        # Turn 4 Task 1: HTTPS-only URLs embedding the pinned Drive id.
        if not all(urllib.parse.urlsplit(entry[f]).scheme == "https"
                   for f in ("url", "download_url")):
            problems.append(f"entry {key}: url/download_url must be HTTPS URLs")
            continue
        if (f"id={entry['id']}" not in entry["url"]
                or f"id={entry['id']}" not in entry["download_url"]):
            problems.append(f"entry {key}: pinned id {entry['id']!r} is not embedded in "
                            f"url/download_url")
            continue
        entries.append({f: entry[f] for f in MANIFEST_SOURCE_FIELDS})
    for field in ("key", "period", "file"):
        seen = [entry[field] for entry in entries]
        duplicates = sorted({x for x in seen if seen.count(x) > 1})
        if duplicates:
            problems.append(f"duplicate manifest {field}s: {duplicates}")
    if problems:
        result["error"] = "; ".join(problems)
        return result
    result["sources"] = entries
    ie = data.get("identity_evidence")
    if ie is not None:
        ie_entries = ie.get("entries") if isinstance(ie, dict) else None
        ie_sha = ie.get("canonical_json_sha256") if isinstance(ie, dict) else None
        if not isinstance(ie_entries, list):
            result["sources"] = None
            result["error"] = "manifest identity_evidence.entries is not a list"
            return result
        if not isinstance(ie_sha, str) or not MANIFEST_SHA_RE.fullmatch(ie_sha):
            result["sources"] = None
            result["error"] = "manifest identity_evidence.canonical_json_sha256 is not 64 lowercase hex"
            return result
        allowed = ie.get("allowed_amount_provenance")
        if allowed is not None and not (isinstance(allowed, list) and allowed
                                        and all(isinstance(v, str) and v for v in allowed)):
            result["sources"] = None
            result["error"] = ("manifest identity_evidence.allowed_amount_provenance is not a "
                               "non-empty list of strings")
            return result
        result["identity_evidence"] = ie
    pins = data.get("scope_publication_pins")
    if pins is not None:
        value = pins.get("location_context.notices") if isinstance(pins, dict) else None
        if value not in LOCATION_NOTICES_PIN_VALUES:
            result["sources"] = None
            result["error"] = ("manifest scope_publication_pins['location_context.notices'] "
                               "must be \"absent\" or \"null\"")
            return result
        result["scope_publication_pins"] = pins
    return result


# ---------------------------------------------------------------------------
# Deep comparison helpers for notices, aggregates and scope objects
# ---------------------------------------------------------------------------

def diff_object_fields(expected: dict[str, Any], published: dict[str, Any],
                       skip: frozenset = frozenset()) -> tuple[list[str], list[str], list[str]]:
    """Presence-aware field comparison (review Task A).

    Returns (missing, extra, mismatched): keys present in the derived object
    but absent from the artifact, keys present in the artifact but not
    derived, and keys present in both whose values differ. Key presence is
    compared SEPARATELY from values, so deleting a null-valued field (or
    adding one) can never hide inside a value comparison.
    """
    missing, extra, mismatched = [], [], []
    for key in sorted(set(expected) | set(published)):
        if key in skip:
            continue
        if key not in published:
            missing.append(key)
        elif key not in expected:
            extra.append(key)
        elif canon(expected[key]) != canon(published[key]):
            mismatched.append(key)
    return missing, extra, mismatched


def report_field_diffs(report: "Report", name: str, expected: dict[str, Any],
                       published: dict[str, Any], skip: frozenset = frozenset(),
                       noun: str = "fields") -> None:
    """Emit distinct checks for missing keys, extra keys and value mismatches."""
    missing, extra, mismatched = diff_object_fields(expected, published, skip)
    report.check(f"{name}: no derived {noun} missing from artifact", not missing,
                 (f"missing: {_examples(missing, lambda k: repr(k))}"
                  if missing else f"all {len(expected)} derived {noun} present"))
    report.check(f"{name}: no unexpected extra {noun} in artifact", not extra,
                 (f"extra: {_examples(extra, lambda k: repr(k))}" if extra else "none"))
    report.check(f"{name}: {noun} values match (canon-exact)", not mismatched,
                 (f"mismatched: {_examples(mismatched, lambda k: repr(k))}"
                  if mismatched else "all values match"))


def deep_object_diffs(expected: dict[str, Any], published: dict[str, Any],
                      skip: frozenset = frozenset()) -> list[str]:
    """Flat diff list with presence-aware categories (kept for reporting)."""
    missing, extra, mismatched = diff_object_fields(expected, published, skip)
    return ([f"field {k!r} missing from artifact" for k in missing]
            + [f"field {k!r} unexpected in artifact" for k in extra]
            + [f"field {k!r} differs" for k in mismatched])


def compare_notice_lists(expected: list[dict[str, Any]], published: list[dict[str, Any]],
                         report: "Report") -> None:
    """Deep-compare the published city notices[] against the re-derived ones,
    with key presence compared separately from values (review Task A)."""
    report.check("city_lgu: published notices[] count matches re-derived notices",
                 len(expected) == len(published),
                 f"derived {len(expected)} vs published {len(published)}")
    exp_by_id = {notice["id"]: notice for notice in expected}
    pub_by_id = {notice.get("id"): notice for notice in published if isinstance(notice, dict)}
    missing_ids = sorted(set(exp_by_id) - set(pub_by_id))
    extra_ids = sorted(set(pub_by_id) - set(exp_by_id))
    duplicates = len(published) - len(pub_by_id)
    report.check("city_lgu: notice ID set matches exactly (no missing/extra/duplicate)",
                 not missing_ids and not extra_ids and duplicates == 0,
                 (f"missing {missing_ids[:MAX_EXAMPLES]}; extra {extra_ids[:MAX_EXAMPLES]}; "
                  f"duplicate ids {duplicates}" if (missing_ids or extra_ids or duplicates)
                  else f"all {len(exp_by_id)} notice IDs match"))
    missing_fields: list[str] = []
    extra_fields: list[str] = []
    value_diffs: list[str] = []
    for notice_id in sorted(set(exp_by_id) & set(pub_by_id)):
        exp, pub = exp_by_id[notice_id], pub_by_id[notice_id]
        if canon(exp) == canon(pub):
            continue
        m, e, v = diff_object_fields(exp, pub)
        missing_fields += [f"{notice_id}: field {k!r} missing from artifact" for k in m]
        extra_fields += [f"{notice_id}: field {k!r} unexpected in artifact" for k in e]
        value_diffs += [f"{notice_id}: field {k!r} differs" for k in v]
    report.check("city_lgu: no derived notice fields missing from artifact "
                 "(null-valued deletions are visible)",
                 not missing_fields,
                 _examples(missing_fields, lambda s: s) if missing_fields
                 else f"all {len(exp_by_id)} notices carry every derived field")
    report.check("city_lgu: no unexpected extra notice fields in artifact "
                 "(null-valued additions are visible)",
                 not extra_fields,
                 _examples(extra_fields, lambda s: s) if extra_fields else "none")
    report.check("city_lgu: every published notice field value re-derived (abc/contract/award-grain/"
                 "budget/line_items incl. variants)",
                 not value_diffs,
                 (f"{len(value_diffs)} value differences"
                  + (f" [{_examples(value_diffs, lambda s: s)}]" if value_diffs else ""))
                 if value_diffs else f"all {len(exp_by_id)} notices match field-for-field")
    order_ok = [notice["id"] for notice in expected] == [notice.get("id") for notice in published]
    report.info(f"city_lgu: notices list order matches published order: {order_ok}")


def compare_aggregate(scope: str, agg: dict[str, Any], scope_obj: dict[str, Any],
                      report: "Report") -> None:
    """Explicit per-field comparison of the re-derived aggregate, with key
    presence compared separately from values (review Task A)."""
    exp_scalars = {f: agg[f] for f in AGGREGATE_SCALAR_FIELDS if f in agg}
    pub_scalars = {f: scope_obj[f] for f in AGGREGATE_SCALAR_FIELDS if f in scope_obj}
    report_field_diffs(report, f"{scope}: aggregate totals, counts, statuses and gate fields",
                       exp_scalars, pub_scalars, noun="scalar fields")
    for field in GROUPED_AGGREGATE_FIELDS:
        expected_rows = agg.get(field)
        published_rows = scope_obj.get(field)
        ok = canon(expected_rows) == canon(published_rows)
        report.check(f"{scope}: {field} grouped rows re-derived (name/count/abc/complete/withheld)",
                     ok, f"{len(expected_rows or [])} rows" + ("" if ok else " — MISMATCH"))
    ok = canon(agg.get("top_notices")) == canon(scope_obj.get("top_notices"))
    report.check(f"{scope}: top_notices ranking re-derived (post-withholding)", ok,
                 f"{len(agg.get('top_notices') or [])} entries, withheld={agg.get('top_notices_withheld')}"
                 + ("" if ok else " — MISMATCH"))


# ---------------------------------------------------------------------------
# Comparison helpers
# ---------------------------------------------------------------------------

def canon(obj: Any) -> str:
    """Canonical JSON form for deep equality comparisons."""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def pair_key(finding: dict[str, Any]) -> tuple[str, ...]:
    return tuple(sorted(str(nid) for nid in (finding.get("notice_ids") or [])))


def required_key(finding: dict[str, Any]) -> tuple[Any, ...]:
    """The completeness-critical identity of a finding: notice-ID pair,
    finding_kind, resolution and gated."""
    return (pair_key(finding), finding.get("finding_kind"),
            finding.get("resolution"), bool(finding.get("gated")))


def iter_audit_rows(obj: Any) -> Iterator[list[str]]:
    """Yield every audit row list anywhere in a finding object (top-level
    `audit` blocks and per-signature-component blocks)."""
    if isinstance(obj, dict):
        left, right = obj.get("left_rows"), obj.get("right_rows")
        if isinstance(left, list) and isinstance(right, list):
            for side in (left, right):
                for row in side:
                    if isinstance(row, list):
                        yield row
            return
        for value in obj.values():
            yield from iter_audit_rows(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from iter_audit_rows(value)


class Report:
    def __init__(self) -> None:
        self.failures: list[tuple[str, str]] = []
        self.check_count = 0

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.check_count += 1
        line = f"[{'PASS' if ok else 'FAIL'}] {name}"
        if detail:
            line += f" — {detail}"
        print(line, flush=True)
        if not ok:
            self.failures.append((name, detail))
        return ok

    def info(self, message: str) -> None:
        print(f"[info] {message}", flush=True)


def _examples(items: list[Any], formatter) -> str:
    shown = [formatter(item) for item in items[:MAX_EXAMPLES]]
    suffix = f" ... (+{len(items) - MAX_EXAMPLES} more)" if len(items) > MAX_EXAMPLES else ""
    return "; ".join(shown) + suffix


def compare_finding_sets(scope: str, derived: list[dict[str, Any]],
                         published: list[dict[str, Any]], report: Report) -> None:
    """Compare the complete re-derived finding set with the published one."""
    derived_kinds = Counter(f.get("finding_kind") for f in derived)
    published_kinds = Counter(f.get("finding_kind") for f in published)
    report.check(
        f"{scope}: finding counts",
        len(derived) == len(published) and derived_kinds == published_kinds,
        f"derived {len(derived)} {dict(derived_kinds)} vs published {len(published)} {dict(published_kinds)}")

    # 1) the set of notice-ID pairs (multiset): deletion/fabrication detector
    derived_pairs = Counter(pair_key(f) for f in derived)
    published_pairs = Counter(pair_key(f) for f in published)
    missing_pairs = list((derived_pairs - published_pairs).elements())
    extra_pairs = list((published_pairs - derived_pairs).elements())
    report.check(
        f"{scope}: notice-ID pair set",
        not missing_pairs and not extra_pairs,
        (f"matched {sum((derived_pairs & published_pairs).values())} pairs; "
         f"missing from artifact (derived but not published): {len(missing_pairs)}"
         + (f" [{_examples(missing_pairs, lambda p: '/'.join(p))}]" if missing_pairs else "")
         + f"; extra in artifact (published but not derived): {len(extra_pairs)}"
         + (f" [{_examples(extra_pairs, lambda p: '/'.join(p))}]" if extra_pairs else "")))

    # 2) required fields per pair: finding_kind, resolution, gated
    derived_req = Counter(required_key(f) for f in derived)
    published_req = Counter(required_key(f) for f in published)
    missing_req = list((derived_req - published_req).elements())
    extra_req = list((published_req - derived_req).elements())
    report.check(
        f"{scope}: finding_kind/resolution/gated per pair",
        not missing_req and not extra_req,
        (f"mismatched required fields: {len(missing_req)} derived-only, {len(extra_req)} published-only"
         + (f" [{_examples(missing_req, lambda k: str(k))}]" if missing_req else "")
         + (f" [{_examples(extra_req, lambda k: str(k))}]" if extra_req else "")))

    # 3) deep equality of the whole finding objects (multiset)
    derived_canon = Counter(canon(f) for f in derived)
    published_canon = Counter(canon(f) for f in published)
    deep_ok = derived_canon == published_canon
    detail = ""
    if not deep_ok:
        diffs = _deep_field_diffs(derived, published)
        detail = (f"full-object mismatch; field-level differences: {len(diffs)}"
                  + (f" [{_examples(diffs, lambda d: d)}]" if diffs else ""))
    report.check(f"{scope}: deep finding equality (all fields incl. evidence/audit)", deep_ok, detail)

    # presence-aware key comparison (Task A): deleting a null-valued finding
    # field (or adding one) must be visible even when values would compare equal
    derived_keys = Counter(frozenset(f.keys()) for f in derived)
    published_keys = Counter(frozenset(f.keys()) for f in published)
    report.check(
        f"{scope}: finding key presence matches (null-valued field deletion/addition visible)",
        derived_keys == published_keys,
        (f"derived {sum(derived_keys.values())} findings with {len(derived_keys)} distinct key-sets vs "
         f"published {sum(published_keys.values())} with {len(published_keys)}"
         + ("" if derived_keys == published_keys else " — MISMATCH")))

    order_ok = [canon(f) for f in derived] == [canon(f) for f in published]
    report.info(f"{scope}: finding list order matches published order: {order_ok}")


def _deep_field_diffs(derived: list[dict[str, Any]],
                      published: list[dict[str, Any]]) -> list[str]:
    """Field-level diff report for findings whose full objects differ.

    Findings are grouped by notice-ID pair; within a pair they are matched by
    (finding_kind, title) and then compared field by field.
    """
    def group(findings):
        groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
        for finding in findings:
            groups[pair_key(finding)].append(finding)
        return groups

    derived_groups, published_groups = group(derived), group(published)
    diffs: list[str] = []
    for key in sorted(set(derived_groups) | set(published_groups)):
        d_list = sorted(derived_groups.get(key, []),
                        key=lambda f: (str(f.get("finding_kind")), str(f.get("title")), canon(f)))
        p_list = sorted(published_groups.get(key, []),
                        key=lambda f: (str(f.get("finding_kind")), str(f.get("title")), canon(f)))
        for d_find, p_find in zip(d_list, p_list):
            if canon(d_find) == canon(p_find):
                continue
            pair_label = "/".join(key)
            m_fields, e_fields, v_fields = diff_object_fields(d_find, p_find)
            diffs += [f"pair {pair_label} field {k!r} missing from artifact" for k in m_fields]
            diffs += [f"pair {pair_label} field {k!r} unexpected in artifact" for k in e_fields]
            diffs += [f"pair {pair_label} field {k!r} differs" for k in v_fields]
        if len(d_list) != len(p_list):
            diffs.append(f"pair {'/'.join(key)}: {len(d_list)} derived vs {len(p_list)} published findings")
    return diffs


# ---------------------------------------------------------------------------
# Main verification driver
# ---------------------------------------------------------------------------

def verify(artifact_path: Path, data_dir: Path, report: Report,
           manifest_path: Path = DEFAULT_MANIFEST_PATH) -> int:
    try:
        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.info(f"cannot read artifact {artifact_path}: {exc}")
        return 1

    provenance = artifact.get("provenance")
    if not isinstance(provenance, dict):
        report.info("artifact has no provenance object")
        return 1
    report.info(f"artifact: {artifact_path} (generator: {provenance.get('generator')}, "
                f"status: {provenance.get('status')})")

    sources = provenance.get("sources")
    if not isinstance(sources, list) or not sources:
        report.info("provenance.sources is missing or empty")
        return 1
    audit_fields = provenance.get("audit_row_fields") or []
    if not isinstance(audit_fields, list) or not audit_fields:
        report.info("provenance.audit_row_fields is missing or empty")
        return 1
    locator_mode = LOCATOR_SOURCE_FIELD in audit_fields and LOCATOR_ROW_FIELD in audit_fields
    report.info(f"audit row format: {len(audit_fields)} fields; locators present: {locator_mode}")

    grouping_audit = provenance.get("grouping_audit") or {}
    identity_evidence = provenance.get("identity_evidence") or []

    # --- Tasks C/E: the artifact must equal the pinned manifest exactly ------
    manifest_doc = load_source_manifest(manifest_path)
    manifest_entries = manifest_doc["sources"]
    manifest_error = manifest_doc["error"]
    pinned_ie = manifest_doc["identity_evidence"]
    report.check("pinned source manifest present and well-formed", manifest_error is None,
                 manifest_error or (f"{len(manifest_entries)} pinned sources: "
                                    + ", ".join(entry["key"] for entry in manifest_entries)))
    manifest_by_key = {entry["key"]: entry for entry in manifest_entries} if manifest_entries else {}

    # Turn 4 Task 2: reviewed publication-shape pin for location_context.notices.
    # The key is NEVER silently deleted from the scope comparison: the pinned
    # shape ("absent" or "null") is enforced presence-aware in the scope loop.
    scope_pins = manifest_doc["scope_publication_pins"]
    location_notices_pin = scope_pins.get("location_context.notices") if isinstance(scope_pins, dict) else None
    report.check("manifest pins the location_context.notices publication shape",
                 location_notices_pin in LOCATION_NOTICES_PIN_VALUES,
                 f"pinned {location_notices_pin!r} (expected one of {LOCATION_NOTICES_PIN_VALUES}); "
                 f"the verifier enforces the pinned shape presence-aware and rejects any deviation")
    if location_notices_pin not in LOCATION_NOTICES_PIN_VALUES:
        # Fail closed: the pin check above FAILED; use the strictest detection
        # (any presence of the key is an extra-field violation).
        location_notices_pin = "absent"

    # Task C: the reviewed identity_evidence narrative must match the manifest
    # pin EXACTLY, so narrative tampering fails closed until human re-review.
    if pinned_ie is None:
        report.check("manifest pins the reviewed identity_evidence narrative", False,
                     "manifest has no identity_evidence section; narrative cannot be pinned")
        pinned_ie_entries = None
    else:
        pinned_ie_entries = pinned_ie.get("entries")
        pinned_sha = pinned_ie.get("canonical_json_sha256")
        actual_pin_sha = hashlib.sha256(canon(pinned_ie_entries).encode("utf-8")).hexdigest()
        report.check("manifest identity_evidence pin is internally consistent",
                     actual_pin_sha == pinned_sha,
                     f"canonical JSON sha256 {actual_pin_sha[:16]}… vs pinned {str(pinned_sha)[:16]}…")
        artifact_ie_canon = canon(identity_evidence)
        pinned_ie_canon = canon(pinned_ie_entries)
        ie_ok = artifact_ie_canon == pinned_ie_canon and actual_pin_sha == pinned_sha
        ie_detail = ""
        if not ie_ok:
            if artifact_ie_canon != pinned_ie_canon:
                ie_detail = (f"artifact identity_evidence differs from the pinned reviewed narrative "
                             f"({len(identity_evidence)} vs {len(pinned_ie_entries or [])} entries)")
            else:
                ie_detail = "pinned canonical sha256 mismatch"
        report.check("artifact identity_evidence matches pinned reviewed narrative exactly",
                     ie_ok, ie_detail or f"{len(identity_evidence)} entries match the manifest pin")
    # Turn 4 Task 3: per-entry amount provenance (UI-rendered since v0.6.7).
    # These checks run independently of the pin-equality check above, so a
    # coordinated manifest+artifact re-pin carrying an unreviewed (or missing)
    # amount_provenance value still fails closed.
    allowed_ap = pinned_ie.get("allowed_amount_provenance") if isinstance(pinned_ie, dict) else None
    allowed_ap_ok = (isinstance(allowed_ap, list) and bool(allowed_ap)
                     and all(isinstance(v, str) and v for v in allowed_ap))
    report.check("manifest pins reviewed amount_provenance values for identity_evidence",
                 allowed_ap_ok,
                 f"pinned allowed_amount_provenance={allowed_ap!r}")
    if isinstance(pinned_ie_entries, list) and allowed_ap_ok:
        bad_pinned = [str(e.get("pe")) if isinstance(e, dict) else f"entry #{i}"
                      for i, e in enumerate(pinned_ie_entries)
                      if not isinstance(e, dict) or e.get("amount_provenance") not in allowed_ap]
        report.check("manifest identity_evidence entries carry reviewed amount_provenance",
                     not bad_pinned,
                     (f"entries without a reviewed amount_provenance: {bad_pinned}" if bad_pinned
                      else f"all {len(pinned_ie_entries)} pinned entries carry a reviewed value"))
    ap_problems: list[str] = []
    if not allowed_ap_ok:
        ap_problems.append("manifest does not pin valid allowed_amount_provenance values")
    for index, entry in enumerate(identity_evidence):
        if not isinstance(entry, dict):
            ap_problems.append(f"entry #{index} is not an object")
            continue
        if "amount_provenance" not in entry:
            ap_problems.append(f"entry #{index} ({entry.get('pe')!r}): amount_provenance missing")
        elif not isinstance(entry["amount_provenance"], str) or not entry["amount_provenance"]:
            ap_problems.append(f"entry #{index} ({entry.get('pe')!r}): amount_provenance is not a "
                               f"non-empty string")
        elif allowed_ap_ok and entry["amount_provenance"] not in allowed_ap:
            ap_problems.append(f"entry #{index} ({entry.get('pe')!r}): amount_provenance "
                               f"{entry['amount_provenance']!r} is not in the reviewed set {allowed_ap}")
    report.check("artifact identity_evidence amount_provenance present and reviewed for every entry",
                 not ap_problems,
                 "; ".join(ap_problems) if ap_problems
                 else f"all {len(identity_evidence)} entries carry a reviewed amount_provenance")

    # derivation uses the PINNED narrative when available (tampering cannot
    # influence grouping even before the pin check reports it)
    curated_distinct = make_curated_checker(
        pinned_ie_entries if pinned_ie_entries is not None else identity_evidence)
    if manifest_entries is not None:
        artifact_keys = [str(source.get("key")) for source in sources]
        manifest_keys = [entry["key"] for entry in manifest_entries]
        problems: list[str] = []
        if artifact_keys != manifest_keys:
            missing = [k for k in manifest_keys if k not in artifact_keys]
            extra = [k for k in artifact_keys if k not in manifest_keys]
            duplicates = sorted({k for k in artifact_keys if artifact_keys.count(k) > 1})
            if missing:
                problems.append(f"missing sources: {missing}")
            if extra:
                problems.append(f"extra sources not in manifest: {extra}")
            if duplicates:
                problems.append(f"duplicate source keys: {duplicates}")
            if not (missing or extra or duplicates):
                problems.append(f"source order differs from manifest: {artifact_keys} vs {manifest_keys}")
        # Turn 4 Task 1: per-field value comparison moved to the post-parse
        # complete-source-object comparison below (strictly stronger: it is
        # presence-aware over the COMPLETE published source object).
        report.check("artifact source set equals pinned manifest exactly (keys and order)",
                     not problems,
                     "; ".join(problems) if problems
                     else f"all {len(manifest_keys)} sources match the manifest keys and order exactly")
        coverage = artifact.get("coverage")
        cov_problems: list[str] = []
        if not isinstance(coverage, dict):
            cov_problems.append("coverage object missing")
        else:
            if coverage.get("source_count") != len(manifest_entries):
                cov_problems.append(f"source_count={coverage.get('source_count')!r} != {len(manifest_entries)}")
            if sorted(coverage.get("periods") or []) != sorted(entry["period"] for entry in manifest_entries):
                cov_problems.append("coverage.periods != manifest periods")
            if coverage.get("q4_2026_included") != any(entry["period"] == "2026-Q4" for entry in manifest_entries):
                cov_problems.append("q4_2026_included inconsistent with manifest periods")
        report.check("artifact coverage matches pinned manifest", not cov_problems,
                     "; ".join(cov_problems) if cov_problems
                     else "source_count/periods/q4_2026_included consistent with manifest")
    else:
        report.info("manifest unavailable (check above FAILED); source hashes are still checked "
                    "against the artifact's own provenance")

    # Published finding copies, per scope.
    published: dict[str, list[dict[str, Any]]] = {}
    audit_copy: dict[str, list[dict[str, Any]]] = {}
    structure_ok = True
    for scope in SCOPE_NAMES:
        scope_obj = artifact.get(scope)
        findings = (scope_obj or {}).get("reconciliation_findings") if isinstance(scope_obj, dict) else None
        copy = (grouping_audit.get(scope) or {}).get("cross_group_findings") \
            if isinstance(grouping_audit.get(scope), dict) else None
        if not isinstance(findings, list) or not isinstance(copy, list):
            report.info(f"scope {scope}: reconciliation_findings or grouping_audit copy missing")
            structure_ok = False
            findings = findings if isinstance(findings, list) else []
            copy = copy if isinstance(copy, list) else []
        published[scope] = findings
        audit_copy[scope] = copy
    if not report.check("artifact structure (scopes, finding copies, audit fields)", structure_ok):
        return 2

    # Check 7a: the two published copies must be exactly equal.
    for scope in SCOPE_NAMES:
        report.check(
            f"{scope}: published finding copies identical "
            f"(scope.reconciliation_findings == grouping_audit.cross_group_findings)",
            published[scope] == audit_copy[scope],
            f"{len(published[scope])} vs {len(audit_copy[scope])} findings")

    # Check 7b: every finding carries exactly two distinct, well-formed IDs.
    shape_problems = []
    for scope in SCOPE_NAMES:
        for origin, findings in (("scope", published[scope]), ("grouping_audit", audit_copy[scope])):
            for index, finding in enumerate(findings):
                ids = finding.get("notice_ids")
                if (not isinstance(ids, list) or len(ids) != 2 or ids[0] == ids[1]
                        or any(not isinstance(nid, str) or not NOTICE_ID_RE.fullmatch(nid) for nid in ids)):
                    shape_problems.append(f"{scope}/{origin} finding #{index}: notice_ids={ids!r}")
    report.check(
        "every finding has exactly two distinct philgeps-<24hex> notice IDs",
        not shape_problems,
        _examples(shape_problems, lambda s: s) if shape_problems else
        f"{sum(len(published[s]) + len(audit_copy[s]) for s in SCOPE_NAMES)} findings checked")

    # Collect audit-row locators (v0.6.4+ artifacts) before parsing, so the
    # exact rows can be captured in the single pass over each source.
    wanted: dict[str, set[int]] = defaultdict(set)
    locator_shape_problems: list[str] = []
    audit_row_total = 0
    key_index = audit_fields.index(LOCATOR_SOURCE_FIELD) if locator_mode else -1
    row_index = audit_fields.index(LOCATOR_ROW_FIELD) if locator_mode else -1
    for scope in SCOPE_NAMES:
        for origin, findings in (("scope", published[scope]), ("grouping_audit", audit_copy[scope])):
            for finding in findings:
                for row in iter_audit_rows(finding):
                    audit_row_total += 1
                    if not locator_mode:
                        continue
                    if len(row) != len(audit_fields):
                        locator_shape_problems.append(
                            f"{scope}/{origin}: audit row has {len(row)} values, "
                            f"expected {len(audit_fields)}")
                        continue
                    try:
                        row_number = int(str(row[row_index]))
                    except ValueError:
                        locator_shape_problems.append(
                            f"{scope}/{origin}: unparseable _row_number {row[row_index]!r}")
                        continue
                    wanted[str(row[key_index])].add(row_number)
    report.info(f"audit rows published: {audit_row_total}"
                + (f"; distinct locator targets: {sum(len(v) for v in wanted.values())}"
                   if locator_mode else " (no locators in this artifact)"))

    # Checks 1+2: SHA-256 (vs artifact AND manifest) and independent re-parse.
    source_order: list[str] = []
    source_rows_total: dict[str, int] = {}
    parsed_meta_by_key: dict[str, dict[str, Any]] = {}
    per_source_rows: dict[str, list[dict[str, Any]]] = {}
    located_rows: dict[tuple[str, int], dict[str, Any]] = {}
    source_meta_ok = True
    for source in sources:
        key = str(source.get("key"))
        source_order.append(key)
        path = data_dir / str(source.get("file"))
        if not path.exists():
            report.check(f"source {key}: file present", False, f"missing {path}")
            source_meta_ok = False
            continue
        actual_sha = sha256_of(path)
        actual_bytes = path.stat().st_size
        pin = manifest_by_key.get(key)
        sha_ok = actual_sha == source.get("sha256")
        bytes_ok = actual_bytes == source.get("bytes")
        pin_ok = pin is None or (actual_sha == pin["sha256"] and actual_bytes == pin["bytes"]
                                 and source.get("sha256") == pin["sha256"]
                                 and source.get("bytes") == pin["bytes"])
        report.check(f"source {key}: sha256/bytes match provenance and pinned manifest",
                     sha_ok and bytes_ok and pin_ok,
                     f"actual {actual_sha[:16]}…/{actual_bytes} vs artifact "
                     f"{str(source.get('sha256'))[:16]}…/{source.get('bytes')}"
                     + (f" vs manifest {pin['sha256'][:16]}…/{pin['bytes']}" if pin
                        else " (no manifest pin)"))
        if not (sha_ok and bytes_ok and pin_ok):
            source_meta_ok = False
        try:
            parsed = read_source(source, data_dir, wanted.get(key, set()))
        except SourceShapeError as exc:
            report.check(f"source {key}: independent parse", False, str(exc))
            source_meta_ok = False
            continue
        meta_ok = (
            parsed["delimiter"] == source.get("delimiter")
            and parsed["schema"] == source.get("schema")
            and parsed["rows_total"] == source.get("rows_total")
            and parsed["rows_city_lgu"] == source.get("rows_city_lgu")
            and parsed["rows_location"] == source.get("rows_location"))
        report.check(
            f"source {key}: independent parse matches published meta",
            meta_ok,
            f"delimiter={parsed['delimiter']!r} schema={parsed['schema']} "
            f"rows_total={parsed['rows_total']} city={parsed['rows_city_lgu']} "
            f"location={parsed['rows_location']} "
            f"(published {source.get('delimiter')!r}/{source.get('schema')}/"
            f"{source.get('rows_total')}/{source.get('rows_city_lgu')}/{source.get('rows_location')})")
        if not meta_ok:
            source_meta_ok = False
        per_source_rows[key] = parsed["scoped_rows"]
        source_rows_total[key] = parsed["rows_total"]
        parsed_meta_by_key[key] = {f: parsed[f] for f in PARSE_META_FIELDS}
        for row_number, record in parsed["located"].items():
            located_rows[(key, row_number)] = record
    if not report.check("all sources SHA-verified and independently parsed", source_meta_ok):
        return 2

    # Turn 4 Task 1: presence-aware comparison of each COMPLETE published source
    # object against the pinned manifest metadata plus the independently
    # re-parsed layout/row-count metadata. Missing, extra and mismatched fields
    # are reported as distinct failures. system/url/download_url are UI-rendered
    # strings verified by exact equality, HTTPS-only, embedding the pinned id.
    if manifest_entries is not None:
        artifact_sources_by_key = {str(s.get("key")): s for s in sources}
        for entry in manifest_entries:
            key = entry["key"]
            source = artifact_sources_by_key.get(key)
            parsed_meta = parsed_meta_by_key.get(key)
            if source is None or parsed_meta is None:
                continue  # already reported by the set-equality / parse checks
            expected_source = {f: entry[f] for f in ARTIFACT_SOURCE_PINNED_FIELDS}
            expected_source.update(parsed_meta)
            report_field_diffs(
                report,
                f"source {key}: complete source object vs pinned manifest + independent parse",
                expected_source, source, noun="fields")
            system = source.get("system")
            report.check(
                f"source {key}: rendered system string matches pinned reviewed text (UI-rendered)",
                isinstance(system, str) and system == entry["system"],
                f"published {system!r} vs pinned {entry['system']!r}")
            for field in ("url", "download_url"):
                value = source.get(field)
                ok = (isinstance(value, str) and value == entry[field]
                      and urllib.parse.urlsplit(value).scheme == "https"
                      and f"id={entry['id']}" in value)
                report.check(
                    f"source {key}: rendered {field} is the pinned HTTPS URL embedding the pinned "
                    f"Drive id{' (UI href)' if field == 'url' else ''}",
                    ok,
                    f"published {value!r} vs pinned {entry[field]!r} (pinned id {entry['id']!r})")
    else:
        report.info("manifest unavailable; complete source-object comparison skipped "
                    "(the manifest check above FAILED)")

    # Check 3: scope filters re-applied to the raw rows.
    scope_rows: dict[str, list[dict[str, Any]]] = {
        "city_lgu": [row for key in source_order for row in per_source_rows.get(key, [])
                     if normalized(row["pe"]) == SCOPE_CITY_PE],
        "location_context": [row for key in source_order for row in per_source_rows.get(key, [])
                             if normalized(row["city"]) == SCOPE_LOCATION_CITY],
    }

    # Checks 4/5 + Tasks A/B: rebuild components, notices, findings, aggregates
    # and gates entirely from the raw rows, then compare every published number.
    scope_derived: dict[str, dict[str, Any]] = {}
    all_derived_ids: dict[str, set[str]] = {}
    for scope in SCOPE_NAMES:
        rows = scope_rows[scope]
        built = build_scope(rows, audit_fields, curated_distinct)
        components = built["components"]
        stats = built["stats"]
        findings = built["findings"]
        identities = built["identities"]
        notices = built["notices"]
        notice_ids = [identities[root][1] for root in components]
        all_derived_ids[scope] = set(notice_ids)

        scope_obj = artifact.get(scope) or {}
        report.check(
            f"{scope}: scoped row count",
            scope_obj.get("source_row_count") == len(rows),
            f"derived {len(rows)} raw rows vs published source_row_count "
            f"{scope_obj.get('source_row_count')}")
        report.check(
            f"{scope}: notice (component) count",
            scope_obj.get("notice_count") == len(components),
            f"derived {len(components)} components vs published notice_count "
            f"{scope_obj.get('notice_count')}")

        if scope == "city_lgu":
            published_notices = scope_obj.get("notices")
            if isinstance(published_notices, list):
                published_ids = [n.get("id") for n in published_notices if isinstance(n, dict)]
                report.check(
                    "city_lgu: published notice ID set equals re-derived component IDs",
                    set(published_ids) == set(notice_ids) and len(published_ids) == len(notice_ids),
                    f"derived {len(set(notice_ids))} unique IDs vs published {len(set(published_ids))}")
                compare_notice_lists(notices, published_notices, report)
            else:
                report.check("city_lgu: published notices[] list present for notice-level verification",
                             False, "city_lgu.notices is missing; notice-level amounts unverifiable")

        # Task B: every grouping_audit input re-derived from the raw rows.
        published_ga = grouping_audit.get(scope)
        if not isinstance(published_ga, dict):
            report.check(f"{scope}: grouping_audit scope present", False, "missing grouping_audit scope")
            published_ga = {}
        expected_ga = {k: v for k, v in stats.items() if k != "cross_group_samples"}
        scalar_diffs = [f"{name}: derived {stats.get(name)!r} vs published {published_ga.get(name)!r}"
                        for name in GROUPING_AUDIT_SCALAR_STATS
                        if published_ga.get(name) != stats.get(name)]
        report.check(
            f"{scope}: every grouping_audit gate input re-derived ({len(GROUPING_AUDIT_SCALAR_STATS)} scalars)",
            not scalar_diffs,
            "; ".join(scalar_diffs) if scalar_diffs else
            str({name: stats.get(name) for name in GROUPING_AUDIT_SCALAR_STATS}))
        report_field_diffs(
            report, f"{scope}: grouping_audit deep equality (incl. mixed_reference_samples and finding list)",
            expected_ga, published_ga, noun="grouping_audit fields")

        # Every published finding must reference re-derived component IDs.
        unknown_ids = sorted({nid for f in published[scope] for nid in (f.get("notice_ids") or [])
                             if nid not in all_derived_ids[scope]})
        report.check(
            f"{scope}: published finding notice IDs exist in re-derived components",
            not unknown_ids,
            f"unknown IDs: {unknown_ids[:MAX_EXAMPLES]}" if unknown_ids else
            f"all referenced IDs resolve to re-derived components")

        # Check 5: the complete finding set comparison (turn-1 checks, unchanged).
        compare_finding_sets(scope, findings, published[scope], report)

        # Tasks A/B: aggregate and gate re-derivation, with withholding applied
        # exactly as documented (gate first, then withhold, then contradictions).
        agg = derive_aggregate(notices, include_notices=(scope == "city_lgu"))
        failures = scope_failures(stats, agg)
        unresolved = agg["abc_unresolved_count"]
        gate = gate_for(failures, unresolved)
        agg["gate_status"] = gate
        agg["gate_failures"] = failures
        agg["gate_reviews"] = ([f"{unresolved} notices in unresolved reconciliation pairs; "
                                f"complete headlines blocked"] if unresolved else [])
        if gate != "PASS":
            withhold_totals(agg)
        agg["reconciliation_findings"] = findings
        # rendered free text is verified too (Task B): pin the static basis and
        # scope-caveat strings onto the expected scope object so the deep
        # comparison covers them by exact equality
        agg["abc_basis"] = ABC_BASIS_PINNED
        agg["contract_basis"] = CONTRACT_BASIS_PINNED
        agg["scope_caveat"] = SCOPE_CAVEAT_PINNED[scope]
        scope_derived[scope] = {"agg": agg, "stats": stats, "gate": gate, "failures": failures,
                                "unresolved": unresolved, "notices": notices, "findings": findings}

        compare_aggregate(scope, agg, scope_obj, report)
        report.check(
            f"{scope}: gate_status/gate_failures/gate_reviews match derived gate inputs",
            (scope_obj.get("gate_status") == gate
             and scope_obj.get("gate_failures") == failures
             and scope_obj.get("gate_reviews") == agg["gate_reviews"]),
            f"derived gate={gate} failures={failures} unresolved={unresolved} vs published "
            f"gate={scope_obj.get('gate_status')!r} failures={scope_obj.get('gate_failures')!r}")
        if scope == "city_lgu":
            # City notices are compared field-for-field by compare_notice_lists
            # above; keep them out of the scalar deep compare.
            expected_scope = {k: v for k, v in agg.items() if k != "notices"}
            published_scope = {k: v for k, v in scope_obj.items() if k != "notices"}
        else:
            # Turn 4 Task 2: the location_context.notices publication shape is a
            # reviewed manifest pin enforced presence-aware. The key is NEVER
            # silently deleted from the comparison: under the "absent" pin any
            # presence (null / amount-bearing payload) is an extra field; under
            # the "null" pin a missing key is a missing field and any non-null
            # value is a mismatch.
            pin = location_notices_pin
            if pin == "null":
                # derive_aggregate (mirroring importer v0.6.8) already carries
                # notices=None for location_context
                expected_scope = dict(agg)
                published_scope = dict(scope_obj)
                shape_ok = "notices" in scope_obj and scope_obj.get("notices") is None
                shape_detail = (f"pin 'null': key present: {'notices' in scope_obj}, "
                                f"published value {scope_obj.get('notices')!r}")
            else:
                # "absent" pin (or an invalid/missing pin whose check already
                # FAILED): strictest detection — any published notices key is an
                # extra field in the deep compare below.
                expected_scope = {k: v for k, v in agg.items() if k != "notices"}
                published_scope = dict(scope_obj)
                shape_ok = "notices" not in scope_obj
                shape_detail = (f"pin {pin!r}: key present: {'notices' in scope_obj}, "
                                f"published value {scope_obj.get('notices')!r}")
            report.check(
                f"location_context: notices publication shape matches the reviewed manifest pin "
                f"({pin!r}) — no location notice list is published by design",
                shape_ok, shape_detail)
        report_field_diffs(
            report, f"{scope}: scope object deep equality (every published number, gate and rendered string)",
            expected_scope, published_scope, noun="fields")
        if scope == "location_context":
            report.info("location_context publishes no notice list by design (reviewed manifest pin "
                        f"{location_notices_pin!r}); its notice-level amounts are verified through the "
                        "re-derived aggregates, grouping_audit inputs and complete finding set, and any "
                        "deviation from the pinned notices shape is rejected presence-aware")

    # Task B: provenance-level status, review_required and every check gate.
    expectations = derive_provenance_expectations(scope_derived)
    if expectations is not None:
        status = expectations["status"]
        report.check(
            "provenance.status matches derived gates and withholding contradictions",
            provenance.get("status") == status,
            f"derived {status} (gates={sorted(expectations['gate_statuses'])}, "
            f"contradictions={len(expectations['contradictions'])}) "
            f"vs published {provenance.get('status')!r}")
        expected_triples = expectations["triples"]
        published_checks = provenance.get("checks")
        published_triples = ([(c.get("name"), c.get("status"), c.get("gated"))
                              for c in published_checks if isinstance(c, dict)]
                             if isinstance(published_checks, list) else [])
        triple_diffs: list[str] = []
        for index, (exp, pub) in enumerate(zip(expected_triples, published_triples)):
            if exp != pub:
                triple_diffs.append(f"check #{index}: derived {exp} vs published {pub}")
        if len(expected_triples) != len(published_triples):
            triple_diffs.append(f"check count: derived {len(expected_triples)} vs published {len(published_triples)}")
        report.check(
            "provenance.checks name/status/gated match derived expectations",
            not triple_diffs,
            "; ".join(triple_diffs) if triple_diffs else f"all {len(expected_triples)} check gates match")

        # Task B: regenerate every rendered free-text string and compare exactly
        rendered_sources = [{"key": k, "rows_total": source_rows_total.get(k, 0),
                             "period": next((str(s.get("period")) for s in sources
                                             if str(s.get("key")) == k), "")}
                            for k in source_order]
        rendered = derive_rendered_text(scope_derived, expectations, rendered_sources)
        published_details = {c.get("name"): c.get("detail") for c in published_checks
                             if isinstance(c, dict)} if isinstance(published_checks, list) else {}
        report_field_diffs(report, "provenance.checks detail strings regenerated exactly from derived data",
                           rendered["check_details"], published_details, noun="check details")
        for scope in SCOPE_NAMES:
            scope_obj = artifact.get(scope) or {}
            report.check(f"{scope}: abc_basis matches pinned reviewed text",
                         scope_obj.get("abc_basis") == rendered["abc_basis"],
                         "pinned static explanatory text (no current-state claims)")
            report.check(f"{scope}: contract_basis matches pinned reviewed text",
                         scope_obj.get("contract_basis") == rendered["contract_basis"],
                         "pinned static explanatory text (no current-state claims)")
            report.check(f"{scope}: scope_caveat matches pinned reviewed text",
                         scope_obj.get("scope_caveat") == rendered["scope_caveat"][scope],
                         "pinned static explanatory text (no current-state claims)")
        published_caveats = provenance.get("caveats")
        report.check("provenance.caveats match pinned/derived templates exactly",
                     isinstance(published_caveats, list)
                     and published_caveats == rendered["caveats"],
                     f"derived {len(rendered['caveats'])} entries vs published "
                     f"{len(published_caveats) if isinstance(published_caveats, list) else 'n/a'}")
        report.check("provenance.source_page matches pinned text",
                     provenance.get("source_page") == rendered["source_page"],
                     "pinned static text")
        report.check("provenance.source_page_data_as_of matches pinned text",
                     provenance.get("source_page_data_as_of") == rendered["source_page_data_as_of"],
                     "pinned static text")
        generator = provenance.get("generator")
        report.check("provenance.generator is well-formed import metadata",
                     isinstance(generator, str) and bool(GENERATOR_RE.fullmatch(generator)),
                     f"{generator!r} (exact version is import metadata, not derivable from raw data; "
                     f"format-pinned only)")
        accessed = provenance.get("accessed_at_utc")
        report.check("provenance.accessed_at_utc is ISO-8601 import metadata",
                     isinstance(accessed, str) and bool(ACCESSED_RE.fullmatch(accessed)),
                     f"{accessed!r} (import-time metadata, not derivable from raw data; format-pinned only)")
        report.check(
            "provenance.review_required matches derived check statuses",
            provenance.get("review_required") == expectations["review_required"],
            f"derived {expectations['review_required']} vs published {provenance.get('review_required')!r}")

    # Check 6: audit-row locator verification against the raw CSV rows.
    if locator_mode:
        key_index = audit_fields.index(LOCATOR_SOURCE_FIELD)
        row_index = audit_fields.index(LOCATOR_ROW_FIELD)
        mismatches: list[str] = []
        checked = 0
        seen_rows: set[str] = set()
        for scope in SCOPE_NAMES:
            for origin, findings in (("scope", published[scope]), ("grouping_audit", audit_copy[scope])):
                for finding in findings:
                    for row in iter_audit_rows(finding):
                        if len(row) != len(audit_fields):
                            continue  # already reported as a shape problem
                        fingerprint = canon(row)
                        if fingerprint in seen_rows:
                            continue
                        seen_rows.add(fingerprint)
                        source_key = str(row[key_index])
                        try:
                            row_number = int(str(row[row_index]))
                        except ValueError:
                            continue  # already reported as a shape problem
                        checked += 1
                        record = located_rows.get((source_key, row_number))
                        label = f"{scope}/{origin} {source_key}:{row_number}"
                        if record is None:
                            mismatches.append(
                                f"{label}: locator does not resolve to a row in the SHA-verified source")
                            continue
                        expected = audit_row_values(record, audit_fields)
                        if list(row) != expected:
                            for field, got, want in zip(audit_fields, row, expected):
                                if got != want:
                                    mismatches.append(
                                        f"{label}: field {field!r} published {got!r} != source {want!r}")
        report.check(
            "audit-row locators re-read from raw CSVs match published values",
            not mismatches and not locator_shape_problems,
            (f"{checked} distinct audit rows re-read and verified"
             if not mismatches and not locator_shape_problems else
             f"{len(mismatches)} mismatched/forged rows, {len(locator_shape_problems)} shape problems"
             + (f" [{_examples(mismatches + locator_shape_problems, lambda s: s)}]"
                if mismatches or locator_shape_problems else "")))
    else:
        report.info("audit rows carry no _source_key/_row_number locators (pre-v0.6.4 "
                    "artifact): exact row re-read not applicable; authenticity of every "
                    "published audit row is instead enforced by the deep finding equality "
                    "check above, which re-derives those rows from the raw CSVs")

    print(flush=True)
    if report.failures:
        print(f"RESULT: FAIL — {len(report.failures)} of {report.check_count} checks failed:", flush=True)
        for name, detail in report.failures:
            print(f"  - {name}" + (f": {detail[:400]}" if detail else ""), flush=True)
        return 2
    print(f"RESULT: PASS — all {report.check_count} checks passed; the published finding set, "
          f"every notice-level amount, every aggregate and every gate is complete and authentic "
          f"w.r.t. the raw sources and the pinned manifest.", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", dest="json_path", default="/tmp/philgeps-full-v18.json",
                        help="path to the generated PhilGEPS artifact JSON")
    parser.add_argument("--data-dir", default="/tmp",
                        help="directory containing the raw PhilGEPS CSV/TSV extracts")
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST_PATH),
                        help="pinned source manifest JSON (default: scripts/philgeps-source-manifest.json)")
    args = parser.parse_args(argv)
    report = Report()
    return verify(Path(args.json_path), Path(args.data_dir), report, Path(args.manifest))


if __name__ == "__main__":
    sys.exit(main())
