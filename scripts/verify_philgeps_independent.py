#!/usr/bin/env python3
"""Independent verification of a generated PhilGEPS procurement JSON.

Deliberately does NOT import scripts/import_philgeps.py. It:
  * recomputes per-period notice counts and ABC available totals from the raw
    CSV/TSV extracts with a separate simple grouping;
  * verifies every source SHA-256;
  * recomputes EVERY reconciliation finding from the raw source rows published
    in each finding's `audit` block (provenance.audit_row_fields): titles,
    dates, references, solicitations, deliveries, categories, line/amount
    signatures, finding kind, every decisive flag and the final resolution are
    all re-derived and compared. `evidence_values` must match that
    recomputation exactly, so tampering with either the raw rows or the
    derived evidence is detected.
  * validates signature schema strictly and compares numeric positions as
    Decimals (trailing zeros / exponent notation that are numerically
    identical cannot cause false mismatches; malformed signatures cannot pass);
  * derives cross-title finding kind from titles and amount signatures, and
    verifies the any-unresolved/any-gated merge from `signature_components`;
  * binds curated resolutions to opposite-side references AND the reviewed
    notice IDs;
  * derives every notice's reconciliation status and each scope's unresolved
    count from the findings themselves, and requires any unresolved/gated
    finding to force a non-PASS gate with fully withheld headlines — for BOTH
    scopes, so a tampered gate/count/headline cannot hide unresolved findings.

Use scripts/test_verify_philgeps_independent.py for negative fixtures proving
this auditor rejects consistently wrong derived data and whole-artifact
tampering.

Usage:
  python scripts/verify_philgeps_independent.py \
    --json /tmp/philgeps-full-v16.json --data-dir /tmp --expect-city-gated 2
  python scripts/verify_philgeps_independent.py --json out.json --skip-arithmetic

Exit 0 = every check passed; exit 2 = a contradiction was found.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

NULL = {"", "NULL", "null", "None", "N/A", "NA", "-"}
LEGACY = ["pe","region","province","city","branch","org","org_group","ref","title","classification","mode","category","funds","instrument","rules","abc","published","closing","delivery","duration","line","item","description","quantity","uom","budget","status","award_ref","award_title","unspsc","unspsc_desc","award_published","award_date","contract","award_status","ntp","effectivity","end","awardee","country","awardee_region","awardee_province","awardee_city","awardee_size","jv"]
# Independent copy of the published raw-row field order (asserted equal to
# provenance.audit_row_fields before any finding is audited).
AUDIT_FIELDS = [
    "pe", "title", "line_item_no", "quantity", "uom", "abc", "item_budget",
    "contract_amount", "award_date", "awardee", "item_name", "published_date",
    "bid_ref", "award_ref", "solicitation_no", "delivery_location", "category",
    "classification", "procurement_mode", "_source_key", "_row_number",
]
# Independent constant taken from the primary-source evidence record, not from
# the importer: the MMSU vending-machine notices were proven distinct by their
# public solicitation numbers. Curated resolution is bound to these references
# on OPPOSITE sides and to exactly this reviewed notice pair.
CURATED_DISTINCT = [{
    "references": frozenset({"12353011", "12353557"}),
    "notice_ids": frozenset({"philgeps-03bc2207552638f0564ba39d", "philgeps-5ae8fbc82e65861636afacc5"}),
}]
TITLE_STRENGTH = {"missing": 0, "different": 1, "similar": 2, "substring": 3, "same": 4}
DATE_SEVERITY = {"compatible": 0, "missing": 1, "unparseable": 2, "different": 3}
LINE_NUMERIC = (5, 6, 7)   # abc, item_budget, contract_amount
AMOUNT_NUMERIC = (3, 4, 5)  # abc, item_budget, contract_amount
LINE_LENGTH = 9
AMOUNT_LENGTH = 10
GROUPED_FIELDS = ("by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity")


def clean(value):
    text = ("" if value is None else str(value)).strip()
    return "" if text in NULL else text


def norm(value):
    return re.sub(r"\s+", " ", clean(value)).casefold()


def decimal_value(value):
    text = clean(value).replace(",", "").replace("₱", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def independent_period(path):
    """Return (notice_count, abc_available_total, conflicts, food_rows)."""
    with open(path, newline="", encoding="utf-8-sig", errors="replace") as handle:
        first = handle.readline(); handle.seek(0)
        delimiter = "\t" if first.count("\t") > first.count(",") else ","
        reader = csv.reader(handle, delimiter=delimiter)
        header = next(reader)
        legacy = "Calendar Type" in header and "Solicitation No." not in header and delimiter == "\t"
        names = LEGACY if legacy else header
        groups = defaultdict(list)
        food_rows = []
        for row in reader:
            if len(row) < len(names):
                row = row + [""] * (len(names) - len(row))
            record = {name: clean(row[index]) for index, name in enumerate(names)}
            pe = record.get("Procuring Entity (PE)", record.get("pe", ""))
            if norm(pe) != "city of batac, ilocos norte":
                continue
            ref = record.get("Bid Reference No.", record.get("ref", ""))
            title = record.get("Notice Title", record.get("title", ""))
            published = record.get("Published Date", record.get("published", ""))
            solicitation = record.get("Solicitation No.", "")
            abc = record.get("Approved Budget of the Contract", record.get("abc", ""))
            key = ("ref", ref) if ref and ref != "0" else ("composite", solicitation, norm(title), published)
            groups[key].append(abc)
            if "FOOD ASSISTANCE" in title.upper():
                food_rows.append({
                    "ref": ref, "title": title, "published": published, "abc": abc,
                    "line": record.get("Line Item No", record.get("line", "")),
                    "item": record.get("Item Name", record.get("item", "")),
                    "budget": record.get("Item Budget", record.get("budget", "")),
                    "award_ref": record.get("Award Reference No.", record.get("award_ref", "")),
                    "contract": record.get("Contract Amount", record.get("contract", "")),
                    "award_date": record.get("Award Date", record.get("award_date", "")),
                    "awardee": record.get("Awardee Organization Name", record.get("awardee", "")),
                })
        total = Decimal(0); conflicts = 0
        for key, values in groups.items():
            nums = {decimal_value(value) for value in values if decimal_value(value) is not None}
            if len(nums) > 1:
                conflicts += 1
            elif len(nums) == 1:
                total += next(iter(nums))
        return len(groups), total, conflicts, food_rows


def sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------- independent date parsing (raw dates only) ----------

def parse_date_aliases(raw_values):
    """Return (aliases, unparseable) computed only from raw published dates.

    Mirrors the documented source-date rules: the normalized raw text is always
    retained as an alias; numeric dates yield every valid calendar interpretation
    (month/day/year and day/month/year when both are possible); a non-empty raw
    value with no ISO-looking alias marks the side unparseable.
    """
    aliases, unparseable = set(), False
    for value in raw_values:
        raw = norm(value)
        if not raw:
            continue
        row_aliases = {raw}
        match = re.fullmatch(r"(\d{1,4})[/.\-](\d{1,2})[/.\-](\d{1,4})", raw)
        if match:
            first, second, third = match.groups()
            candidates = []
            if len(first) == 4:
                candidates.append((int(first), int(second), int(third)))
            elif len(third) == 4:
                year = int(third)
                a, b = int(first), int(second)
                if 1 <= a <= 12 and 1 <= b <= 31:
                    candidates.append((year, a, b))
                if 1 <= b <= 12 and 1 <= a <= 31:
                    candidates.append((year, b, a))
            for year, month, day in candidates:
                try:
                    row_aliases.add(date(year, month, day).isoformat())
                except ValueError:
                    pass
        aliases |= row_aliases
        if not any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", alias) for alias in row_aliases):
            unparseable = True
    return aliases, unparseable


def date_identity(value):
    aliases, _ = parse_date_aliases([value])
    iso = sorted(alias for alias in aliases if re.fullmatch(r"\d{4}-\d{2}-\d{2}", alias))
    return iso[0] if len(iso) == 1 else "raw:" + norm(value)


def title_relation(left, right):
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


# ---------- independent signature reconstruction from raw rows ----------

def line_signature(row):
    required = [row["line_item_no"], row["abc"], row["item_budget"], row["contract_amount"], row["award_date"]]
    if not all(clean(value) for value in required):
        return None
    return (
        norm(row["pe"]), norm(row["title"]), clean(row["line_item_no"]),
        norm(row["quantity"]), norm(row["uom"]), decimal_value(row["abc"]),
        decimal_value(row["item_budget"]), decimal_value(row["contract_amount"]),
        date_identity(row["award_date"]),
    )


def amount_signature(row):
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


def canonical_signature(published, kind, notice_ids):
    """Parse one published signature string with strict schema validation.

    Numeric positions are compared as Decimals, so numerically identical forms
    (trailing zeros, exponent notation) cannot cause false mismatches, while
    malformed JSON, wrong types, wrong lengths, non-finite or non-numeric
    amount fields are rejected outright.
    """
    numeric, length = (LINE_NUMERIC, LINE_LENGTH) if kind == "line" else (AMOUNT_NUMERIC, AMOUNT_LENGTH)
    assert isinstance(published, str), ("signature is not a string", notice_ids, published)
    try:
        values = json.loads(published)
    except json.JSONDecodeError as error:
        raise AssertionError(("signature is not valid JSON", notice_ids, published)) from error
    assert isinstance(values, list) and len(values) == length, ("signature shape", notice_ids, published)
    canonical = []
    for index, value in enumerate(values):
        if index in numeric:
            if value is None:
                canonical.append(None)
                continue
            assert isinstance(value, str), ("numeric signature position is not a string", notice_ids, index, value)
            try:
                number = Decimal(value.replace(",", ""))
            except (InvalidOperation, ValueError) as error:
                raise AssertionError(("numeric signature position is not decimal", notice_ids, index, value)) from error
            assert number.is_finite(), ("numeric signature position is not finite", notice_ids, index, value)
            canonical.append(number)
        else:
            assert isinstance(value, str), ("signature position is not a string", notice_ids, index, value)
            canonical.append(value)
    return tuple(canonical)


def audit_rows(audit, side, notice_ids):
    rows = (audit or {}).get(f"{side}_rows")
    assert isinstance(rows, list) and rows, ("missing raw audit rows", notice_ids, side)
    result = []
    for raw in rows:
        assert isinstance(raw, list) and len(raw) == len(AUDIT_FIELDS), ("audit row shape", notice_ids, side)
        assert all(isinstance(value, str) for value in raw), ("audit row values must be raw strings", notice_ids, side)
        row = dict(zip(AUDIT_FIELDS, raw))
        # Locators are optional for synthetic fixtures but must be well-formed
        # when present; authenticity against the source CSV is verified by
        # scripts/verify_philgeps_raw.py.
        if row.get("_source_key") or row.get("_row_number"):
            assert row.get("_source_key") and row.get("_row_number", "").isdigit(), (
                "malformed audit row locator", notice_ids, side, row.get("_source_key"), row.get("_row_number"))
        result.append(row)
    return result


def info_from_rows(rows):
    info = {"titles": set(), "raw_dates": set(), "dates": set(), "unparseable": False,
            "refs": set(), "awards": set(), "solicitations": set(), "deliveries": set(),
            "categories": set(), "classifications": set(), "modes": set(),
            "line_sigs": set(), "amount_sigs": set()}
    for row in rows:
        info["titles"].add(norm(row["title"]))
        raw_date = clean(row["published_date"])
        if raw_date:
            info["raw_dates"].add(raw_date)
            aliases, _ = parse_date_aliases([raw_date])
            info["dates"] |= aliases
            if not any(re.fullmatch(r"\d{4}-\d{2}-\d{2}", alias) for alias in aliases):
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
        line = line_signature(row)
        if line is not None:
            info["line_sigs"].add(line)
        amount = amount_signature(row)
        if amount is not None:
            info["amount_sigs"].add(amount)
    return info


def merge_infos(infos):
    merged = {"titles": set(), "raw_dates": set(), "dates": set(), "unparseable": False,
              "refs": set(), "awards": set(), "solicitations": set(), "deliveries": set(),
              "categories": set(), "classifications": set(), "modes": set(),
              "line_sigs": set(), "amount_sigs": set()}
    for info in infos:
        for key, value in info.items():
            if key == "unparseable":
                merged[key] = merged[key] or value
            else:
                merged[key] |= value
    return merged


SIMPLE_EVIDENCE_FIELDS = ("solicitations", "deliveries", "categories", "classifications", "modes",
                          "dates", "raw_dates", "refs", "titles", "awards")


def assert_evidence(published, left, right, notice_ids):
    """Published evidence_values must equal the recomputation from raw rows."""
    assert isinstance(published, dict), ("evidence_values missing", notice_ids)
    for field in SIMPLE_EVIDENCE_FIELDS:
        for side, info in (("left", left), ("right", right)):
            key = f"{side}_{field}"
            values = published.get(key)
            assert isinstance(values, list), ("evidence field missing", notice_ids, key)
            assert sorted(values) == sorted(info[field]), ("evidence mismatch", notice_ids, key)
    for side, info in (("left", left), ("right", right)):
        assert bool(published.get(f"{side}_unparseable")) == info["unparseable"], ("unparseable flag", notice_ids, side)
    for field, kind, info_key in (("line_signatures", "line", "line_sigs"), ("amount_signatures", "amount", "amount_sigs")):
        for side, info in (("left", left), ("right", right)):
            key = f"{side}_{field}"
            values = published.get(key)
            assert isinstance(values, list), ("evidence field missing", notice_ids, key)
            canonical = {canonical_signature(value, kind, notice_ids) for value in values}
            assert len(canonical) == len(values), ("duplicate signatures", notice_ids, key)
            assert canonical == info[info_key], ("signature mismatch", notice_ids, key)


def curated_membership(left, right, notice_ids):
    ids = frozenset(notice_ids or [])
    for entry in CURATED_DISTINCT:
        references = entry["references"]
        if entry["notice_ids"] and ids != entry["notice_ids"]:
            continue
        left_refs = left["refs"] & references
        right_refs = right["refs"] & references
        if len(left_refs) == 1 and len(right_refs) == 1 and left_refs | right_refs == references:
            return True
    return False


def derive(left, right, kind, notice_ids):
    """Re-derive every decisive flag and the resolution from recomputed info."""
    ldates, rdates = left["dates"], right["dates"]
    if not ldates or not rdates:
        relation = "missing"
    elif ldates & rdates:
        relation = "compatible"
    elif left["unparseable"] or right["unparseable"]:
        relation = "unparseable"
    else:
        relation = "different"
    descriptive = relation in ("different", "unparseable")
    for field in ("categories", "classifications", "modes"):
        if left[field] and right[field] and left[field] != right[field]:
            descriptive = True
    curated = curated_membership(left, right, notice_ids)
    mixed = bool(left["refs"]) != bool(right["refs"])
    placeholder = (not left["refs"] and not right["refs"]) and (not left["awards"] or not right["awards"])
    exact = bool(left["line_sigs"] & right["line_sigs"])
    amount_match = bool(left["amount_sigs"] & right["amount_sigs"])
    positive = []
    if left["solicitations"] and right["solicitations"] and left["solicitations"].isdisjoint(right["solicitations"]):
        positive.append("disjoint solicitation numbers")
    if left["deliveries"] and right["deliveries"] and left["deliveries"].isdisjoint(right["deliveries"]):
        positive.append("disjoint delivery locations")
    distinct_refs = bool(left["refs"]) and bool(right["refs"]) and left["refs"] != right["refs"]
    result = {"date_relation": relation, "descriptive_conflict": descriptive,
              "curated_evidence": curated, "mixed_reference": mixed,
              "placeholder_without_award": placeholder, "exact_match": exact,
              "amount_signature_match": amount_match, "distinctness_evidence": positive,
              "distinct_real_references": distinct_refs}
    if kind == "cross_title":
        pairs = [(lt, rt) for lt in left["titles"] for rt in right["titles"] if lt and rt and lt != rt]
        assert pairs, ("cross-title component has no differing titles", notice_ids)
        relation_title = max((title_relation(lt, rt) for lt, rt in pairs), key=lambda value: TITLE_STRENGTH[value])
        result["title_relation"] = relation_title
        base_gated = (relation_title in ("substring", "similar") and not distinct_refs) or mixed
        result["gated"] = base_gated and not curated
        result["resolution"] = "resolved_distinct" if curated else "unresolved"
    else:
        conflicting = exact or mixed or placeholder
        resolved = curated or (bool(positive) and not conflicting and not descriptive)
        result["resolution"] = "resolved_distinct" if resolved else "unresolved"
        base_gated = exact or ((mixed or placeholder) and relation in ("compatible", "missing", "unparseable"))
        result["gated"] = base_gated and not resolved
    return result


def assert_flags(published, expected, fields, notice_ids):
    for field in fields:
        assert published.get(field) == expected[field], (field, published.get(field), expected[field], notice_ids)
    assert sorted(published.get("distinctness_evidence") or []) == sorted(expected["distinctness_evidence"]), (
        "distinctness_evidence", notice_ids)


# ---------- finding-level audits ----------

def audit_same_title(finding):
    notice_ids = finding.get("notice_ids")
    audit = finding.get("audit") or {}
    left_rows = audit_rows(audit, "left", notice_ids)
    right_rows = audit_rows(audit, "right", notice_ids)
    # Group membership is derived, not trusted: every published row must carry
    # the finding's normalized (procuring entity, title) key, and both sides
    # must have identical titles. A cross-title pair relabeled "same_title"
    # fails here.
    for row in left_rows + right_rows:
        assert clean(row["title"]), ("same-title row with blank title", notice_ids)
        assert (norm(row["pe"]), norm(row["title"])) == (finding.get("pe"), finding.get("title")), (
            "same-title group membership", notice_ids)
    left = info_from_rows(left_rows)
    right = info_from_rows(right_rows)
    assert left["titles"] == right["titles"] == {finding.get("title")}, ("same-title titles differ", notice_ids)
    expected = derive(left, right, "same_title", notice_ids)
    assert_flags(finding, expected, ["date_relation", "descriptive_conflict", "curated_evidence",
                                     "mixed_reference", "placeholder_without_award", "exact_match",
                                     "amount_signature_match", "gated", "resolution"], notice_ids)
    assert_evidence(finding.get("evidence_values"), left, right, notice_ids)
    if finding.get("gated"):
        assert finding["resolution"] == "unresolved", notice_ids
    return {"left": left, "right": right, "expected": expected}


def audit_cross_title_component(component, notice_ids):
    audit = component.get("audit") or {}
    left = info_from_rows(audit_rows(audit, "left", notice_ids))
    right = info_from_rows(audit_rows(audit, "right", notice_ids))
    # Each component is exactly one amount-signature group: every row on both
    # sides must reproduce that single shared signature.
    assert len(left["amount_sigs"]) == 1 and len(right["amount_sigs"]) == 1, (
        "component amount signature count", notice_ids)
    assert left["amount_sigs"] == right["amount_sigs"], ("component amount signatures differ", notice_ids)
    expected = derive(left, right, "cross_title", notice_ids)
    assert_flags(component, expected, ["gated", "date_relation", "title_relation",
                                       "distinct_real_references", "mixed_reference", "resolution",
                                       "descriptive_conflict", "curated_evidence"], notice_ids)
    return {"left": left, "right": right, "expected": expected}


def audit_cross_title(finding):
    notice_ids = finding.get("notice_ids")
    components = finding.get("signature_components")
    assert isinstance(components, list) and components, ("missing signature_components", notice_ids)
    audited = [audit_cross_title_component(component, notice_ids) for component in components]
    # Verify the published merge from the components, never from unioned
    # evidence or stored booleans.
    assert finding.get("gated") == any(a["expected"]["gated"] for a in audited), ("merged gated", notice_ids)
    expected_resolution = ("resolved_distinct" if all(a["expected"]["resolution"] == "resolved_distinct" for a in audited)
                           else "unresolved")
    assert finding.get("resolution") == expected_resolution, ("merged resolution", notice_ids)
    assert finding.get("date_relation") == max((a["expected"]["date_relation"] for a in audited),
                                               key=lambda value: DATE_SEVERITY[value]), ("merged date_relation", notice_ids)
    assert finding.get("title_relation") == max((a["expected"]["title_relation"] for a in audited),
                                                key=lambda value: TITLE_STRENGTH[value]), ("merged title_relation", notice_ids)
    for field in ("distinct_real_references", "mixed_reference", "descriptive_conflict", "curated_evidence"):
        assert bool(finding.get(field)) == any(a["expected"][field] for a in audited), ("merged", field, notice_ids)
    expected_titles = sorted({title for a in audited for title in (a["left"]["titles"] | a["right"]["titles"])})
    assert finding.get("titles") == expected_titles, ("merged titles", notice_ids)
    assert finding.get("title") == " / ".join(expected_titles), ("merged title", notice_ids)
    assert finding.get("exact_match") is False and finding.get("amount_signature_match") is True, (
        "cross-title signature flags", notice_ids)
    assert_evidence(finding.get("evidence_values"),
                    merge_infos([a["left"] for a in audited]),
                    merge_infos([a["right"] for a in audited]), notice_ids)
    if finding.get("gated"):
        assert finding["resolution"] == "unresolved", notice_ids
    return audited


def audit_finding(finding):
    """Recompute a finding from its raw rows; raise on any mismatch."""
    kind = finding.get("finding_kind")
    assert kind in ("same_title", "cross_title"), ("unknown finding_kind", finding.get("notice_ids"))
    if kind == "same_title":
        return audit_same_title(finding)
    return audit_cross_title(finding)


def audit_findings(findings):
    for finding in findings:
        assert finding.get("resolution") in ("resolved_distinct", "unresolved"), finding.get("notice_ids")
        audit_finding(finding)
    return len(findings)


# ---------- whole-artifact checks ----------

def derive_notice_statuses(findings):
    """Derive each linked notice's status from the findings themselves."""
    linked = defaultdict(list)
    for finding in findings:
        for notice_id in finding["notice_ids"]:
            linked[notice_id].append(finding)
    statuses = {}
    for notice_id, linked_findings in linked.items():
        if any(finding["resolution"] == "unresolved" for finding in linked_findings):
            statuses[notice_id] = "unresolved"
        else:
            statuses[notice_id] = "resolved_distinct"
    return statuses


def check_scope(scope_name, scope):
    findings = scope.get("reconciliation_findings") or []
    for finding in findings:
        ids = finding.get("notice_ids")
        assert isinstance(ids, list) and len(ids) == 2 and len(set(ids)) == 2 and all(ids), (
            scope_name, "finding must link exactly two distinct notice IDs", ids)
    audit_findings(findings)
    statuses = derive_notice_statuses(findings)
    unresolved = {notice_id for notice_id, status in statuses.items() if status == "unresolved"}
    # The stored count must be derived from the findings, never trusted: a
    # zeroed count cannot hide unresolved findings behind a PASS gate.
    assert scope.get("abc_unresolved_count") == len(unresolved), (
        scope_name, "abc_unresolved_count", scope.get("abc_unresolved_count"), len(unresolved))
    notices = scope.get("notices")
    # Presence-aware invariant (review turn 11): the key must be PRESENT, so
    # deleting it cannot hide. city_lgu publishes the full notice list;
    # location_context must be exactly null — never omitted, never a payload.
    assert "notices" in scope, (scope_name, "notices key must be present, not omitted")
    if scope_name == "location_context":
        assert notices is None, (scope_name, "location notices must be exactly null", type(notices).__name__)
    else:
        assert isinstance(notices, list), (scope_name, "city notices must be a list", type(notices).__name__)
    if notices is not None:
        expected_refs = defaultdict(list)
        for finding in findings:
            for notice_id in finding["notice_ids"]:
                expected_refs[notice_id].append({
                    "reason": finding["reason"], "gated": finding["gated"],
                    "resolution": finding["resolution"], "date_relation": finding["date_relation"],
                    "notice_ids": finding["notice_ids"],
                    "amount_signature_match": finding.get("amount_signature_match", False),
                    "title_relation": finding.get("title_relation"),
                })
        ids = [notice["id"] for notice in notices]
        assert len(ids) == len(set(ids)), (scope_name, "duplicate notice ids")
        assert set(statuses) <= set(ids), (scope_name, "findings reference unknown notices")
        for notice in notices:
            expected = statuses.get(notice["id"], "clear")
            assert notice.get("reconciliation_status") == expected, (
                scope_name, notice["id"], notice.get("reconciliation_status"), expected)
            if notice.get("anonymous_line_conflict"):
                assert notice["item_budget_total_php"] is None and notice["item_budget_available_total_php"] is None, notice["id"]
            # Both directions: no deleted or forged notice-level back-references.
            published_refs = sorted(json.dumps(ref, sort_keys=True) for ref in notice.get("reconciliation_findings", []))
            expected = sorted(json.dumps(ref, sort_keys=True) for ref in expected_refs.get(notice["id"], []))
            assert published_refs == expected, (scope_name, notice["id"], "notice back-references differ from scope findings")
    any_gated = any(finding.get("gated") for finding in findings)
    gate = scope.get("gate_status")
    if unresolved or any_gated:
        assert gate != "PASS", (scope_name, "unresolved/gated findings behind a PASS gate", len(unresolved), any_gated)
    if any_gated:
        assert gate == "FAIL", (scope_name, "gated findings but gate", gate)
    if gate != "PASS":
        assert scope["abc_total_php"] is None and scope["abc_total_status"] == "withheld", scope_name
        assert scope["contract_total_php"] is None and scope["contract_total_status"] == "withheld", scope_name
        assert scope["top_notices_withheld"] is True and scope["top_notices"] == [], scope_name
        for field in GROUPED_FIELDS:
            for row in scope.get(field, []):
                assert row["abc_php"] is None and row["abc_complete"] is False and row["abc_withheld"] is True, (scope_name, field, row)
    else:
        assert not unresolved and not any_gated, (scope_name, "PASS gate with unresolved findings")
        assert scope["abc_total_status"] != "withheld" and scope["contract_total_status"] != "withheld", scope_name
        assert not scope.get("top_notices_withheld"), scope_name
        for field in GROUPED_FIELDS:
            for row in scope.get(field, []):
                assert not row.get("abc_withheld"), (scope_name, field, row)
    return len(findings), len(unresolved), any_gated


def check_artifact(data, expect_city_gated=None):
    provenance = data["provenance"]
    assert provenance.get("audit_row_fields") == AUDIT_FIELDS, (
        "provenance.audit_row_fields does not match the independent field specification")
    gates = {}
    total = 0
    for scope_name in ("city_lgu", "location_context"):
        count, unresolved, any_gated = check_scope(scope_name, data[scope_name])
        gates[scope_name] = data[scope_name].get("gate_status")
        total += count
        print(scope_name, "findings audited", count, "| derived unresolved notices", unresolved,
              "| gated findings", any_gated, "| gate", gates[scope_name])
    for scope_name in ("city_lgu", "location_context"):
        published = data[scope_name].get("reconciliation_findings") or []
        grouping = provenance.get("grouping_audit") or {}
        copy = (grouping.get(scope_name) or {}).get("cross_group_findings")
        assert copy is not None, (scope_name, "provenance.grouping_audit finding copy is missing")
        assert copy == published, (scope_name, "finding copies differ between scope and provenance.grouping_audit")
    expected_status = "FAIL" if "FAIL" in gates.values() else "REVIEW" if "REVIEW" in gates.values() else "PASS"
    assert provenance["status"] == expected_status, (provenance["status"], expected_status)
    if expect_city_gated is not None:
        gated = [finding for finding in data["city_lgu"]["reconciliation_findings"] if finding["gated"]]
        assert len(gated) == expect_city_gated, ("city gated", len(gated), expect_city_gated)
    return total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", default="/tmp/philgeps-full-v18.json", help="generated JSON to verify")
    parser.add_argument("--data-dir", default="/tmp", help="directory containing the raw source files")
    parser.add_argument("--skip-arithmetic", action="store_true", help="skip raw-CSV recomputation (audit only)")
    parser.add_argument("--expect-city-gated", type=int, default=None, help="expected number of gated city findings")
    args = parser.parse_args()
    try:
        data = json.loads(Path(args.json).read_text(encoding="utf-8"))
        city = data["city_lgu"]
        if not args.skip_arithmetic:
            expected = {}
            for source in data["provenance"]["sources"]:
                path = Path(args.data_dir) / source["file"]
                assert source["sha256"] == sha(path), source["key"]
                count, total, conflicts, _food = independent_period(path)
                expected[source["period"]] = (count, total, conflicts)
                print(source["period"], "independent notices", count, "ABC available", total, "conflicts", conflicts)
            actual = {row["period"]: row for row in city["by_period"]}
            assert set(expected) == set(actual), (set(expected), set(actual))
            for period, (count, total, conflicts) in expected.items():
                row = actual[period]
                assert row["notice_count"] == count, (period, row["notice_count"], count)
                assert Decimal(str(row["abc_available_php"])) == total, (period, row["abc_available_php"], total)
                assert conflicts == 0, (period, conflicts)
                if row.get("abc_withheld"):
                    assert row["abc_php"] is None and row["abc_complete"] is False, period
                elif row.get("abc_complete"):
                    assert Decimal(str(row["abc_php"])) == total, (period, row["abc_php"], total)
            available_sum = sum(Decimal(str(row["abc_available_php"])) for row in city["by_period"])
            assert available_sum == Decimal(str(city["abc_available_total_php"])), (available_sum, city["abc_available_total_php"])
            print("CITY independent available total", available_sum, "notices", city["notice_count"])
            print("source SHA-256 verified:", len(data["provenance"]["sources"]))
        count = check_artifact(data, expect_city_gated=args.expect_city_gated)
        print("independent resolution audit recomputed from raw rows for", count, "findings")
        print("gate statuses", data["city_lgu"]["gate_status"], data["location_context"]["gate_status"],
              "overall", data["provenance"]["status"])
        print("ALL INDEPENDENT CHECKS PASSED")
        return 0
    except AssertionError as error:
        print("AUDIT FAILURE:", error)
        return 2


if __name__ == "__main__":
    sys.exit(main())
