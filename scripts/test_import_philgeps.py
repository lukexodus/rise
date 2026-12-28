#!/usr/bin/env python3
"""Regression tests for import_philgeps.py (standard library only)."""
import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from collections import Counter
from decimal import Decimal
from pathlib import Path
from unittest import mock

SPEC = importlib.util.spec_from_file_location("import_philgeps", Path(__file__).with_name("import_philgeps.py"))
imp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(imp)


def row(**overrides):
    base = {field: "" for field in imp.CANONICAL_FIELDS}
    base.update({
        "pe": "CITY OF BATAC, ILOCOS NORTE", "city": "Batac", "bid_ref": "0",
        "solicitation_no": "S-1", "title": "Notice A", "published_date": "01/01/2026",
        "abc": "1000", "line_item_no": "1", "item_name": "Item", "item_budget": "1000",
        "bid_status": "Closed", "_source_key": "test", "_period": "2026-Q1", "_row_number": 2,
    })
    base.update(overrides)
    return base


def build_with_curated(rows, references, notice_ids=None):
    """Build notices with a temporary curated entry bound to specific notice IDs.

    Curated resolutions are side- and notice-bound (v0.6.3): the entry must
    name the exact reviewed notice pair and show one reference per side, so
    fixtures bind a temporary entry to the IDs generated from these rows
    instead of reusing the production MMSU entry.
    """
    original = imp.CURATED_DISTINCT_ENTRIES
    try:
        imp.CURATED_DISTINCT_ENTRIES = []
        notices, _ = imp.build_notices(rows)
        ids = list(notice_ids) if notice_ids is not None else sorted(n["id"] for n in notices)
        imp.CURATED_DISTINCT_ENTRIES = [{
            "references": list(references), "notice_ids": ids,
            "resolution": "resolved_distinct",
        }]
        return imp.build_notices(rows)
    finally:
        imp.CURATED_DISTINCT_ENTRIES = original


class NoticeKeyTests(unittest.TestCase):
    def test_zero_reference_does_not_merge_distinct_notices(self):
        _, first = imp.notice_key(row(title="Notice A"))
        _, second = imp.notice_key(row(title="Notice B"))
        self.assertNotEqual(first, second)

    def test_award_reference_is_fallback_only_for_incomplete_key(self):
        complete, first = imp.notice_key(row(published_date="", award_ref="A-1", title="Same"))
        complete2, second = imp.notice_key(row(published_date="", award_ref="A-2", title="Same"))
        self.assertTrue(complete)
        self.assertTrue(complete2)
        self.assertNotEqual(first, second)
        self.assertTrue(first.startswith("award|"))

    def test_complete_notice_still_uses_notice_composite_key(self):
        complete, key = imp.notice_key(row(award_ref="A-1"))
        self.assertTrue(complete)
        self.assertTrue(key.startswith("composite|"))


class AggregationTests(unittest.TestCase):
    def test_abc_is_counted_once_per_notice_not_per_line_item(self):
        rows = [row(bid_ref="R-1", line_item_no="1"), row(bid_ref="R-1", line_item_no="2", item_name="Item 2")]
        notices, _ = imp.build_notices(rows)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["abc_php"], 1000)
        self.assertEqual(notices[0]["line_item_count"], 2)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertEqual(aggregate["abc_total_php"], 1000)

    def test_conflicting_abc_is_not_silently_added_to_total(self):
        rows = [row(bid_ref="R-1", abc="1000"), row(bid_ref="R-1", abc="2000", line_item_no="2")]
        notices, _ = imp.build_notices(rows)
        self.assertEqual(notices[0]["abc_status"], "conflict")
        self.assertIsNone(notices[0]["abc_php"])
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIsNone(aggregate["abc_total_php"])
        self.assertEqual(aggregate["abc_available_total_php"], 0)
        self.assertEqual(aggregate["abc_total_status"], "incomplete")
        self.assertEqual(aggregate["abc_conflict_count"], 1)

    def test_incomplete_contract_coverage_has_null_headline_total(self):
        rows = [
            row(bid_ref="R-1", award_ref="A-1", contract_amount="1000", bid_status="Awarded", title="Notice A"),
            row(bid_ref="R-1", award_ref="A-1", contract_amount="2000", bid_status="Awarded", title="Notice A", line_item_no="2"),
            row(bid_ref="R-2", award_ref="A-2", contract_amount="1000", bid_status="Awarded", title="Notice B"),
        ]
        notices, _ = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        self.assertEqual(sum(n["contract_status"] == "conflict" for n in notices), 1)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIsNone(aggregate["contract_total_php"])
        self.assertEqual(aggregate["contract_available_total_php"], 1000)
        self.assertEqual(aggregate["contract_total_status"], "incomplete")

    def test_notices_key_is_always_present_and_explicitly_null_when_not_published(self):
        # Presence-aware invariant (review turn 11): omitting the key would make
        # deletion of the field undetectable and let a payload be injected
        # unnoticed. include_notices=False must emit an explicit null.
        notices, _ = imp.build_notices([row(bid_ref="R-1", abc="1000")])
        withheld = imp.aggregate(notices, include_notices=False)
        self.assertIn("notices", withheld)
        self.assertIsNone(withheld["notices"])
        published = imp.aggregate(notices, include_notices=True)
        self.assertIn("notices", published)
        self.assertEqual(len(published["notices"]), 1)

    def test_mixed_real_and_placeholder_reference_is_gated(self):
        rows = [
            row(bid_ref="2026/001", solicitation_no="S-1", title="Same notice", published_date="01/02/2026"),
            row(bid_ref="0", solicitation_no="S-2", title="Same notice", published_date="02/01/2026", line_item_no="2"),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        self.assertEqual(stats["cross_group_duplicates"], 1)

    def test_distinct_award_references_are_review_not_gated(self):
        rows = [
            row(published_date="", award_ref="A-1", title="Same award title"),
            row(published_date="", award_ref="A-2", title="Same award title", line_item_no="2"),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        self.assertEqual(stats["cross_group_duplicates"], 0)
        self.assertEqual(stats["cross_group_review"], 1)

    def test_notice_ids_do_not_collide_for_sanitized_references(self):
        rows = [
            row(bid_ref="2026/001", title="Notice A"),
            row(bid_ref="2026-001", title="Notice B"),
            row(bid_ref="2026 001", title="Notice C"),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len({notice["id"] for notice in notices}), 3)
        self.assertEqual(stats["id_collisions"], 0)

    def test_duplicate_periods_and_sources_are_preserved(self):
        first = row(bid_ref="R-1", _period="2026-Q1", _source_key="q1")
        second = row(bid_ref="R-1", _period="2026-Q2", _source_key="q2", _row_number=3)
        notices, _ = imp.build_notices([first, second])
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["periods"], ["2026-Q1", "2026-Q2"])
        self.assertEqual(notices[0]["source_keys"], ["q1", "q2"])
        self.assertEqual(notices[0]["line_item_count"], 1)

    def test_corrected_line_item_keeps_latest_and_flags_conflict(self):
        first = row(bid_ref="R-1", award_ref="A-1", item_budget="1000", _period="2026-Q1", _source_key="q1")
        second = row(bid_ref="R-1", award_ref="A-1", item_budget="1200", _period="2026-Q2", _source_key="q2", _row_number=3)
        notices, stats = imp.build_notices([first, second])
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]["line_item_count"], 1)
        self.assertEqual(notices[0]["line_items"][0]["item_budget_php"], 1200)
        self.assertIn("item_budget", notices[0]["line_item_conflict_fields"])
        self.assertIsNone(notices[0]["item_budget_total_php"])
        self.assertEqual(notices[0]["periods"], ["2026-Q1", "2026-Q2"])
        self.assertEqual(stats["line_item_conflicts"], 1)


    def test_distinct_real_references_are_not_merged_by_metadata(self):
        rows = [
            row(bid_ref="12353011", title="Procurement of Automatic Vending Machine", published_date="30/08/2025", abc="370000"),
            row(bid_ref="12353557", title="Procurement of Automatic Vending Machine", published_date="30/08/2025", abc="370000", line_item_no="2"),
        ]
        # Curated resolutions are side- and notice-bound (v0.6.3): the entry
        # must name the exact reviewed notice pair, so the fixture binds a
        # temporary entry to the IDs generated from these rows rather than
        # reusing the production MMSU entry.
        notices, stats = build_with_curated(rows, ["12353011", "12353557"])
        self.assertEqual(len(notices), 2)
        self.assertEqual(stats["identifier_conflicts"], 0)
        self.assertEqual(stats["cross_group_duplicates"], 0)
        # These are the exact MMSU references covered by curated primary-source
        # evidence (IDENTITY_EVIDENCE resolution="resolved_distinct"), so the
        # pair resolves as distinct instead of blocking complete headlines.
        self.assertEqual(stats["cross_group_resolved_distinct"], 1)
        self.assertEqual(stats["cross_group_review"], 0)
        finding = stats["cross_group_findings"][0]
        self.assertEqual(finding["resolution"], "resolved_distinct")
        self.assertTrue(finding["curated_evidence"])
        # Curated ONLY: automatic evidence is absent (solicitations equal,
        # deliveries empty), so removing the override would fail this test.
        self.assertEqual(finding["distinctness_evidence"], [])
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertEqual(aggregate["abc_total_php"], 740000)

    def test_curated_cross_title_resolution(self):
        """Curated primary evidence can resolve a cross-title amount-signature pair."""
        common = dict(
            published_date="14/01/2025", abc="370000", item_budget="370000",
            contract_amount="370000", award_date="02/10/2024", quantity="1", uom="Lot",
            line_item_no="1", item_name="VENDING MACHINE", awardee="ACME CORP", solicitation_no="",
        )
        rows = [
            row(**common, bid_ref="12353011", title="Procurement of Automatic Vending Machine"),
            row(**common, bid_ref="12353557", title="Vending Machine Procurement (repost)", _row_number=3),
        ]
        notices, stats = build_with_curated(rows, ["12353011", "12353557"])
        self.assertEqual(len(notices), 2)
        cross_title = [f for f in stats["cross_group_findings"] if f.get("amount_signature_match")]
        self.assertEqual(len(cross_title), 1)
        finding = cross_title[0]
        self.assertEqual(finding["resolution"], "resolved_distinct")
        self.assertTrue(finding["curated_evidence"])
        self.assertFalse(finding["gated"])
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertEqual(aggregate["abc_total_php"], 740000)
        self.assertEqual(aggregate["abc_total_status"], "complete")

    def test_same_title_finding_publishes_raw_audit_rows(self):
        rows = [
            row(bid_ref="R-1", title="Notice A"),
            row(bid_ref="R-2", title="Notice A", _row_number=3),
        ]
        _, stats = imp.build_notices(rows)
        finding = stats["cross_group_findings"][0]
        self.assertEqual(finding["finding_kind"], "same_title")
        audit = finding["audit"]
        self.assertEqual(len(audit["left_rows"]), 1)
        self.assertEqual(len(audit["right_rows"]), 1)
        ref_index = imp.AUDIT_ROW_FIELDS.index("bid_ref")
        title_index = imp.AUDIT_ROW_FIELDS.index("title")
        self.assertEqual(audit["left_rows"][0][ref_index], "R-1")
        self.assertEqual(audit["right_rows"][0][ref_index], "R-2")
        self.assertEqual(audit["left_rows"][0][title_index], "Notice A")
        # Raw source strings, not normalized values: the auditor does its own
        # cleaning and normalization.
        self.assertEqual(audit["left_rows"][0][imp.AUDIT_ROW_FIELDS.index("pe")],
                         "CITY OF BATAC, ILOCOS NORTE")

    def test_cross_title_finding_publishes_signature_components(self):
        common = dict(
            published_date="14/01/2025", abc="370000", item_budget="370000",
            contract_amount="370000", award_date="02/10/2024", quantity="1", uom="Lot",
            line_item_no="1", item_name="VENDING MACHINE", awardee="ACME CORP", solicitation_no="",
        )
        rows = [
            row(**common, bid_ref="R-1", title="Procurement of Automatic Vending Machine"),
            row(**common, bid_ref="R-2", title="Vending Machine Procurement (repost)", _row_number=3),
        ]
        _, stats = imp.build_notices(rows)
        cross_title = [f for f in stats["cross_group_findings"] if f["finding_kind"] == "cross_title"]
        self.assertEqual(len(cross_title), 1)
        finding = cross_title[0]
        self.assertEqual(len(finding["signature_components"]), 1)
        component = finding["signature_components"][0]
        self.assertEqual(component["resolution"], finding["resolution"])
        self.assertEqual(component["gated"], finding["gated"])
        self.assertEqual(len(component["audit"]["left_rows"]), 1)
        self.assertEqual(len(component["audit"]["right_rows"]), 1)
        title_index = imp.AUDIT_ROW_FIELDS.index("title")
        self.assertEqual(component["audit"]["left_rows"][0][title_index],
                         "Procurement of Automatic Vending Machine")
        self.assertEqual(component["audit"]["right_rows"][0][title_index],
                         "Vending Machine Procurement (repost)")

    def test_curated_resolution_is_notice_bound(self):
        """The same references with a different notice pair stay unresolved."""
        rows = [
            row(bid_ref="12353011", title="Procurement of Automatic Vending Machine", published_date="30/08/2025", abc="370000"),
            row(bid_ref="12353557", title="Procurement of Automatic Vending Machine", published_date="30/08/2025", abc="370000", line_item_no="2"),
        ]
        _, stats = build_with_curated(rows, ["12353011", "12353557"],
                                      notice_ids=["philgeps-not", "philgeps-reviewed"])
        finding = stats["cross_group_findings"][0]
        self.assertFalse(finding["curated_evidence"])
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertEqual(stats["cross_group_resolved_distinct"], 0)

    def test_curated_references_must_be_on_opposite_sides(self):
        original = imp.CURATED_DISTINCT_ENTRIES
        try:
            imp.CURATED_DISTINCT_ENTRIES = [{
                "references": ["R1", "R2"], "notice_ids": ["N1", "N2"],
                "resolution": "resolved_distinct",
            }]
            # Both references on one side is not the reviewed pair layout.
            self.assertFalse(imp.curated_distinct({"refs": {"R1", "R2"}}, {"refs": set()}, "N1", "N2"))
            self.assertFalse(imp.curated_distinct({"refs": set()}, {"refs": {"R1", "R2"}}, "N1", "N2"))
            # One per side with the reviewed notice IDs resolves.
            self.assertTrue(imp.curated_distinct({"refs": {"R1"}}, {"refs": {"R2"}}, "N1", "N2"))
            # One per side but a different notice pair does not.
            self.assertFalse(imp.curated_distinct({"refs": {"R1"}}, {"refs": {"R2"}}, "N1", "OTHER"))
            # Only one of the two references present is not enough.
            self.assertFalse(imp.curated_distinct({"refs": {"R1"}}, {"refs": set()}, "N1", "N2"))
        finally:
            imp.CURATED_DISTINCT_ENTRIES = original


class LegacySchemaTests(unittest.TestCase):
    def test_legacy_tsv_uses_validated_positional_layout(self):
        header = [
            "Procuring Entity (PE)", "Region", "Province", "City/Municipality", "Government Branch",
            "PE Organization Type", "PE Organization Type (Grouped)", "Bid Reference No.", "Notice Title",
            "Classification", "Procurement Mode", "Business Category", "Funding Source", "Funding Instrument",
            "Trade Agreement", "Approved Budget of the Contract", "Published Date", "Closing Date",
            "Area of Delivery", "Contract Duration", "Calendar Type", "Line Item No", "Item Name",
            "Item Description", "Quantity", "UOM", "Item Budget", "Bid Notice Status", "Award Reference No.",
            "Award Title", "UNSPSC Code", "UNSPSC Description", "Published Date(Award)", "Award Date",
            "Contract Amount", "Award Notice Status", "Notice to Proceed Date", "Contract Effectivity Date",
            "Contract End Date", "Awardee Organization Name", "Country of Awardee", "Region of Awardee",
            "Province of Awardee", "City/Municipality of Awardee", "Awardee Size", "Awardee Joint Venture",
        ]
        values = [""] * 46
        values[0] = "CITY OF BATAC, ILOCOS NORTE"
        values[3] = "Batac"
        values[7] = "0"
        values[8] = "Legacy notice"
        values[15] = "125000"
        values[16] = "17/12/2025"
        values[20] = "1"  # actual row layout: line item no, not Calendar Type
        values[21] = "Rice"
        values[22] = "Rice 10kg"
        values[23] = "1"
        values[24] = "Bag"
        values[25] = "125000"
        values[26] = "Awarded"
        values[27] = "AWARD-1"
        values[33] = "125000"
        values[38] = "Supplier"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy.csv"
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle, delimiter="\t")
                writer.writerow(header)
                writer.writerow(values)
            source = {"key": "legacy", "period": "2025-Q4", "system": "PhilGEPS 1.5", "file": path.name,
                      "url": "https://example.invalid/source", "download_url": "https://example.invalid/download"}
            result = imp.read_source(source, Path(directory))
        self.assertEqual(result["schema"], "legacy-tsv-2025-positional")
        self.assertEqual(result["rows_city_lgu"], 1)
        selected = result["selected_rows"][0]
        self.assertEqual(selected["line_item_no"], "1")
        self.assertEqual(selected["item_name"], "Rice")
        self.assertEqual(selected["item_budget"], "125000")
        self.assertEqual(selected["bid_status"], "Awarded")
        self.assertEqual(selected["award_ref"], "AWARD-1")
        self.assertEqual(selected["contract_amount"], "125000")
    def test_comma_delimited_shifted_layout_is_detected(self):
        header = [f"column_{index}" for index in range(46)]
        header[20] = "Calendar Type"
        values = [""] * 46
        values[0] = "CITY OF BATAC, ILOCOS NORTE"
        values[3] = "Batac"
        values[7] = "0"
        values[8] = "Comma legacy notice"
        values[15] = "125000"
        values[16] = "17/12/2025"
        values[20] = "1"
        values[21] = "Rice"
        values[22] = "Rice 10kg"
        values[23] = "1"
        values[24] = "Bag"
        values[25] = "125000"
        values[26] = "Awarded"
        values[27] = "AWARD-1"
        values[33] = "125000"
        values[38] = "Supplier"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "legacy-comma.csv"
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle, delimiter=",")
                writer.writerow(header)
                writer.writerow(values)
            source = {"key": "legacy-comma", "period": "2025-Q4", "system": "PhilGEPS 1.5", "file": path.name,
                      "url": "https://example.invalid/source", "download_url": "https://example.invalid/download"}
            result = imp.read_source(source, Path(directory))
        self.assertEqual(result["schema"], "legacy-csv-2025-positional")
        selected = result["selected_rows"][0]
        self.assertEqual(selected["line_item_no"], "1")
        self.assertEqual(selected["item_budget"], "125000")
        self.assertEqual(selected["bid_status"], "Awarded")
        self.assertEqual(selected["contract_amount"], "125000")


LEGACY_HEADER = [
    "Procuring Entity (PE)", "Region", "Province", "City/Municipality", "Government Branch",
    "PE Organization Type", "PE Organization Type (Grouped)", "Bid Reference No.", "Notice Title",
    "Classification", "Procurement Mode", "Business Category", "Funding Source", "Funding Instrument",
    "Trade Agreement", "Approved Budget of the Contract", "Published Date", "Closing Date",
    "Area of Delivery", "Contract Duration", "Calendar Type", "Line Item No", "Item Name",
    "Item Description", "Quantity", "UOM", "Item Budget", "Bid Notice Status", "Award Reference No.",
    "Award Title", "UNSPSC Code", "UNSPSC Description", "Published Date(Award)", "Award Date",
    "Contract Amount", "Award Notice Status", "Notice to Proceed Date", "Contract Effectivity Date",
    "Contract End Date", "Awardee Organization Name", "Country of Awardee", "Region of Awardee",
    "Province of Awardee", "City/Municipality of Awardee", "Awardee Size", "Awardee Joint Venture",
]


def legacy_values(overrides=None):
    """One valid legacy-positional row; overrides are {column_index: value}."""
    values = [""] * 46
    values[0] = "CITY OF BATAC, ILOCOS NORTE"
    values[3] = "Batac"
    values[7] = "0"
    values[8] = "Legacy notice"
    values[15] = "125000"
    values[16] = "17/12/2025"
    values[20] = "1"
    values[21] = "Rice"
    values[22] = "Rice 10kg"
    values[23] = "1"
    values[24] = "Bag"
    values[25] = "125000"
    values[26] = "Awarded"
    values[27] = "AWARD-1"
    values[33] = "125000"
    values[38] = "Supplier"
    for index, value in (overrides or {}).items():
        values[int(index)] = value
    return values


def write_legacy(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, delimiter="\t")
        writer.writerow(LEGACY_HEADER)
        writer.writerows(rows)


class ReviewRegressionTests(unittest.TestCase):
    """Regressions from the independent NO-SHIP review of the v3 output."""

    def test_line_variant_with_two_award_refs_is_never_summed(self):
        common = dict(
            bid_ref="R-1", title="PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES DURING CALAMITIES",
            published_date="14/01/2025", abc="11130000", item_budget="11130000",
            contract_amount="11130000", award_date="02/10/2024", quantity="21000", uom="Bag",
            line_item_no="1", bid_status="Awarded",
        )
        rows = [
            row(**common, award_ref="5303164", item_name="WELL-MILLE RICE", item_description="WELL-MILLE RICE 10KG"),
            row(**common, award_ref="5303156", item_name="WELL-MILLED RICE", item_description="WELL-MILLED RICE 10KG", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        self.assertEqual(notice["line_item_count"], 1)
        self.assertEqual(notice["line_items"][0]["variant_count"], 2)
        self.assertEqual(
            {variant["item_name"] for variant in notice["line_items"][0]["variants"]},
            {"WELL-MILLE RICE", "WELL-MILLED RICE"},
        )
        self.assertIn("item_name", notice["line_item_conflict_fields"])
        self.assertIn("award_ref", notice["line_item_conflict_fields"])
        self.assertIsNone(notice["item_budget_total_php"])
        self.assertEqual(notice["item_budget_total_status"], "conflict")
        # Audit-only available amount counts the representative once, never 2x.
        self.assertEqual(notice["item_budget_available_total_php"], 11130000)
        self.assertEqual(notice["award_grain_status"], "multi_award")
        self.assertEqual(notice["contract_status"], "multi_award")
        self.assertIsNone(notice["contract_amount_php"])
        self.assertEqual(stats["multi_award_components"], 1)
        self.assertEqual(stats["award_grain_conflicts"], 0)  # shared real bid ref R-1
        self.assertEqual(stats["line_variant_count"], 1)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIsNone(aggregate["contract_total_php"])
        self.assertEqual(aggregate["contract_multi_award_count"], 1)

    def test_disjoint_publication_dates_with_exact_line_match_are_gated(self):
        common = dict(
            bid_ref="0", title="PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES DURING CALAMITIES",
            abc="11130000", item_budget="11130000", contract_amount="11130000",
            award_date="02/10/2024", quantity="21000", uom="Bag", line_item_no="1",
        )
        rows = [
            row(**common, solicitation_no="S-1", published_date="14/01/2025", award_ref="5303164", item_name="WELL-MILLE RICE"),
            row(**common, solicitation_no="S-2", published_date="23/01/2025", award_ref="5322924", item_name="WELL-MILLED RICE", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        self.assertEqual(stats["cross_group_duplicates"], 1)
        finding = stats["cross_group_findings"][0]
        self.assertTrue(finding["gated"])
        self.assertTrue(finding["exact_match"])
        self.assertEqual(finding["date_relation"], "different")
        self.assertEqual(set(finding["notice_ids"]), {notice["id"] for notice in notices})
        self.assertEqual(len(finding["notice_keys"]), 2)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIn("cross-group duplicate suspects", imp.scope_failures(stats, aggregate))

    def test_complete_metadata_merging_different_award_refs_is_gated(self):
        rows = [
            row(bid_ref="0", solicitation_no="S-1", title="Same notice", published_date="01/02/2026",
                award_ref="A-1", contract_amount="1000", line_item_no="1"),
            row(bid_ref="0", solicitation_no="S-1", title="Same notice", published_date="01/02/2026",
                award_ref="A-2", contract_amount="1000", line_item_no="2", item_name="Item 2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        self.assertEqual(notice["award_grain_status"], "multi_award")
        self.assertTrue(notice["award_grain_conflict"])
        self.assertEqual(notice["contract_status"], "multi_award")
        self.assertEqual(stats["award_grain_conflicts"], 1)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIsNone(aggregate["contract_total_php"])
        self.assertIn(
            "multi-award components without consistent real bid references",
            imp.scope_failures(stats, aggregate),
        )

    def test_cross_title_identical_award_signature_is_gated(self):
        """The canned-goods pair: same award, edited titles, different award refs."""
        common = dict(
            bid_ref="0", published_date="14/01/2025", abc="5670000", item_budget="5670000",
            contract_amount="5670000", award_date="02/10/2024", quantity="1", uom="Lot",
            line_item_no="1", item_name="GROCERY ITEMS", awardee="NEW JAVIER TRADING CORPORATION",
        )
        rows = [
            row(**common, title="PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES DDURING CALAMITIES", award_ref="5301351"),
            row(**common, title="PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES", award_ref="5303037", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        cross_title = [f for f in stats["cross_group_findings"] if f.get("amount_signature_match")]
        self.assertEqual(len(cross_title), 1)
        finding = cross_title[0]
        self.assertTrue(finding["gated"])
        self.assertEqual(finding["title_relation"], "substring")
        self.assertEqual(set(finding["notice_ids"]), {n["id"] for n in notices})
        self.assertEqual(stats["cross_group_duplicates"], 1)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIn("cross-group duplicate suspects", imp.scope_failures(stats, aggregate))

    def test_cross_title_unrelated_titles_are_review_not_gated(self):
        common = dict(
            bid_ref="0", published_date="14/01/2025", abc="5670000", item_budget="5670000",
            contract_amount="5670000", award_date="02/10/2024", quantity="1", uom="Lot",
            line_item_no="1", item_name="GROCERY ITEMS", awardee="NEW JAVIER TRADING CORPORATION",
        )
        rows = [
            row(**common, title="PURCHASE OF RICE FOR RELIEF OPERATIONS", award_ref="A-1"),
            row(**common, title="CONSTRUCTION OF DRAINAGE CANAL", award_ref="A-2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        cross_title = [f for f in stats["cross_group_findings"] if f.get("amount_signature_match")]
        self.assertEqual(len(cross_title), 1)
        self.assertFalse(cross_title[0]["gated"])
        self.assertEqual(cross_title[0]["title_relation"], "different")
        self.assertEqual(stats["cross_group_duplicates"], 0)
        self.assertEqual(stats["cross_group_review"], 1)

    def test_cross_title_distinct_real_bid_references_are_review_not_gated(self):
        """Identical per-barangay budgets with different real bid refs are distinct notices."""
        common = dict(
            published_date="07/01/2025", abc="4999991.10", item_budget="4999991.10",
            contract_amount="4999991.10", award_date="14/02/2025", quantity="1", uom="Lot",
            line_item_no="1", item_name="CONSTRUCTION PROJECT",
            awardee="MEGAPOLITAN BUILDERS AND CONSTRUCTION SUPPLY",
        )
        rows = [
            row(**common, bid_ref="11644644", title="CONSTRUCTION OF COVERED COURT AT BARANGAY CAMGUIDAN", award_ref="5560773"),
            row(**common, bid_ref="11644659", title="CONSTRUCTION OF COVERED COURT AT BARANGAY PARANGOPONG", award_ref="5709146", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        cross_title = [f for f in stats["cross_group_findings"] if f.get("amount_signature_match")]
        self.assertEqual(len(cross_title), 1)
        self.assertFalse(cross_title[0]["gated"])
        self.assertTrue(cross_title[0]["distinct_real_references"])
        self.assertEqual(stats["cross_group_duplicates"], 0)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertNotIn("cross-group duplicate suspects", imp.scope_failures(stats, aggregate))

    def test_resolved_distinct_solicitation_evidence_allows_complete_total(self):
        """Automatic resolution: disjoint solicitations, no curated refs involved."""
        rows = [
            row(bid_ref="R-101", solicitation_no="2025-06-181(06207512)", title="Procurement of Automatic Vending Machine",
                published_date="30/08/2025", abc="370000"),
            row(bid_ref="R-102", solicitation_no="2025-06-166(07308603)", title="Procurement of Automatic Vending Machine",
                published_date="30/08/2025", abc="370000", line_item_no="2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        self.assertEqual(stats["cross_group_duplicates"], 0)
        self.assertEqual(stats["cross_group_review"], 0)
        self.assertEqual(stats["cross_group_resolved_distinct"], 1)
        finding = stats["cross_group_findings"][0]
        self.assertEqual(finding["resolution"], "resolved_distinct")
        self.assertIn("disjoint solicitation numbers", finding["distinctness_evidence"])
        self.assertFalse(finding["curated_evidence"])  # automatic path, not the curated override
        self.assertTrue(all(n["reconciliation_status"] == "resolved_distinct" for n in notices))
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertEqual(aggregate["abc_unresolved_count"], 0)
        self.assertEqual(aggregate["abc_total_php"], 740000)
        self.assertEqual(aggregate["abc_total_status"], "complete")

    def test_unresolved_review_pair_blocks_complete_headline(self):
        """Fertilizer pattern: distinct real refs but same solicitation/title/ABC."""
        rows = [
            row(bid_ref="12895753", solicitation_no="CGB-2026-PB-04-01", title="Purchase of Fertilizer",
                published_date="6/4/2026", abc="60634750"),
            row(bid_ref="12898941", solicitation_no="CGB-2026-PB-04-01", title="Purchase of Fertilizer",
                published_date="7/4/2026", abc="60634750", line_item_no="2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        self.assertEqual(stats["cross_group_duplicates"], 0)  # no strong proof
        self.assertEqual(stats["cross_group_review"], 1)
        finding = stats["cross_group_findings"][0]
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertFalse(finding["gated"])
        self.assertTrue(all(n["reconciliation_status"] == "unresolved" for n in notices))
        aggregate = imp.aggregate(notices, include_notices=False)
        # Both ABCs remain visible as audit-only amounts, but the headline can
        # never be labeled complete while the pair is unresolved.
        self.assertEqual(aggregate["abc_available_total_php"], 121269500)
        self.assertIsNone(aggregate["abc_total_php"])
        self.assertEqual(aggregate["abc_total_status"], "incomplete")
        self.assertEqual(aggregate["abc_unresolved_count"], 2)
        self.assertIsNone(aggregate["contract_total_php"])

    def test_mixed_real_placeholder_multi_award_is_gated(self):
        """R1/A-1 merged with 0/A-2 on metadata must not escape the grain gate."""
        rows = [
            row(bid_ref="R-1", award_ref="A-1", solicitation_no="S-1", title="Same notice", published_date="01/02/2026"),
            row(bid_ref="0", award_ref="A-2", solicitation_no="S-1", title="Same notice", published_date="01/02/2026",
                line_item_no="2", item_name="Item 2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        self.assertEqual(notice["award_grain_status"], "multi_award")
        self.assertTrue(notice["award_grain_conflict"])
        self.assertIn("real and placeholder", notice["award_grain_conflict_reason"])
        self.assertEqual(stats["award_grain_conflicts"], 1)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIn(
            "multi-award components without consistent real bid references",
            imp.scope_failures(stats, aggregate),
        )

    def test_anonymous_line_correction_fails_closed(self):
        """Blank line numbers: a spelling correction must not create a summed 2x total."""
        rows = [
            row(bid_ref="R-1", line_item_no="", item_name="WELL-MILLE RICE", item_budget="11130000", abc="11130000"),
            row(bid_ref="R-1", line_item_no="", item_name="WELL-MILLED RICE", item_budget="11130000", abc="11130000", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        self.assertTrue(notice["anonymous_line_conflict"])
        self.assertIn("line_item_no", notice["line_item_conflict_fields"])
        self.assertIsNone(notice["item_budget_total_php"])
        self.assertEqual(notice["item_budget_total_status"], "conflict")
        self.assertIsNone(notice["item_budget_available_total_php"])
        self.assertEqual(stats["anonymous_line_conflicts"], 1)
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIn("anonymous line-item identity conflicts", imp.scope_failures(stats, aggregate))

    def test_anonymous_rows_without_line_content_do_not_gate(self):
        """Award/metadata-only rows with blank item fields are not line identities."""
        rows = [
            row(bid_ref="R-1", line_item_no="", item_name="", item_description="", quantity="", uom="",
                item_budget="", abc="4999825.18", award_ref="A-1"),
            row(bid_ref="R-1", line_item_no="", item_name="", item_description="", quantity="", uom="",
                item_budget="", abc="4999825.18", award_ref="A-2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        self.assertFalse(notice["anonymous_line_conflict"])
        self.assertEqual(stats["anonymous_line_conflicts"], 0)
        self.assertIsNone(notice["item_budget_total_php"])
        self.assertEqual(notice["item_budget_total_status"], "missing")
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertNotIn("anonymous line-item identity conflicts", imp.scope_failures(stats, aggregate))

    def test_solicitation_evidence_requires_disjoint_sets(self):
        left = {"solicitations": {"s1", "s2"}, "deliveries": set()}
        right = {"solicitations": {"s2", "s3"}, "deliveries": set()}
        self.assertEqual(imp.distinctness_evidence(left, right), [])  # shares s2
        disjoint = {"solicitations": {"s4"}, "deliveries": set()}
        self.assertEqual(imp.distinctness_evidence(left, disjoint), ["disjoint solicitation numbers"])
        left_del = {"solicitations": set(), "deliveries": {"ilocos norte"}}
        right_del = {"solicitations": set(), "deliveries": {"ilocos sur"}}
        self.assertEqual(imp.distinctness_evidence(left_del, right_del), ["disjoint delivery locations"])

    def test_cross_title_mixed_reference_different_solicitation_stays_unresolved(self):
        """Review round 3: R1/S1/title A vs 0/S2/'A for relief' must not resolve."""
        common = dict(
            published_date="14/01/2025", abc="5670000", item_budget="5670000",
            contract_amount="5670000", award_date="02/10/2024", quantity="1", uom="Lot",
            line_item_no="1", item_name="GROCERY ITEMS", awardee="NEW JAVIER TRADING CORPORATION",
        )
        rows = [
            row(**common, bid_ref="R-1", solicitation_no="S-1", title="Purchase of Food Assistance", award_ref="A-1"),
            row(**common, bid_ref="0", solicitation_no="S-2", title="Purchase of Food Assistance for Relief", award_ref="A-2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        self.assertEqual(len(notices), 2)
        cross_title = [f for f in stats["cross_group_findings"] if f.get("amount_signature_match")]
        self.assertEqual(len(cross_title), 1)
        finding = cross_title[0]
        self.assertTrue(finding["mixed_reference"])
        self.assertTrue(finding["gated"])
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertTrue(all(n["reconciliation_status"] == "unresolved" for n in notices))
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIsNone(aggregate["abc_total_php"])
        self.assertIn("cross-group duplicate suspects", imp.scope_failures(stats, aggregate))

    def test_conflicting_descriptive_metadata_stays_unresolved(self):
        """Scanner pattern: disjoint delivery strings but conflicting category/date."""
        common = dict(bid_ref="0", title="Purchase of Scanner", abc="330000", solicitation_no="")
        rows = [
            row(**common, published_date="15/07/2025", delivery_location="Ilocos Sur", category="Photographic Equipment", award_ref="A-1"),
            row(**common, published_date="01/08/2025", delivery_location="Ilocos Norte", category="Office Equipment", award_ref="A-2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        finding = stats["cross_group_findings"][0]
        self.assertEqual(finding["resolution"], "unresolved")
        self.assertTrue(finding["descriptive_conflict"])
        self.assertEqual(finding["distinctness_evidence"], ["disjoint delivery locations"])
        self.assertTrue(all(n["reconciliation_status"] == "unresolved" for n in notices))
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertIsNone(aggregate["abc_total_php"])

    def test_disjoint_delivery_with_consistent_metadata_resolves_distinct(self):
        common = dict(bid_ref="0", title="Purchase of Scanner", abc="330000", solicitation_no="", category="Office Equipment")
        rows = [
            row(**common, published_date="15/07/2025", delivery_location="Ilocos Sur", award_ref="A-1"),
            row(**common, published_date="15/07/2025", delivery_location="Ilocos Norte", award_ref="A-2", _row_number=3),
        ]
        notices, stats = imp.build_notices(rows)
        finding = stats["cross_group_findings"][0]
        self.assertEqual(finding["resolution"], "resolved_distinct")
        self.assertFalse(finding["descriptive_conflict"])
        self.assertTrue(all(n["reconciliation_status"] == "resolved_distinct" for n in notices))
        aggregate = imp.aggregate(notices, include_notices=False)
        self.assertEqual(aggregate["abc_total_php"], 660000)
        self.assertEqual(aggregate["abc_total_status"], "complete")

    def test_withhold_totals_marks_every_derived_view(self):
        notices, stats = imp.build_notices([row(bid_ref="R-1", abc="1000")])
        aggregate = imp.aggregate(notices, include_notices=False)
        aggregate["gate_status"] = "FAIL"
        imp.withhold_totals(aggregate)
        self.assertEqual(imp.output_contradictions(aggregate), [])
        self.assertTrue(aggregate["top_notices_withheld"])
        self.assertEqual(aggregate["top_notices"], [])
        for field in ["by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity"]:
            for grouped in aggregate[field]:
                self.assertTrue(grouped["abc_withheld"])
                self.assertIsNone(grouped["abc_php"])
                self.assertFalse(grouped["abc_complete"])
        # A PASS scope must never be flagged by the contradiction detector.
        aggregate["gate_status"] = "PASS"
        self.assertEqual(imp.output_contradictions(aggregate), [])


class MainOutputTests(unittest.TestCase):
    """End-to-end main() checks: FAIL output must not contradict itself."""

    def run_main(self, directory, rows):
        write_legacy(Path(directory) / "philgeps-2025-q4.csv", rows)
        out = Path(directory) / "out.json"
        argv = ["import_philgeps.py", "--data-dir", directory, "--out", str(out), "--only", "2025-q4"]
        with mock.patch.object(sys, "argv", argv):
            code = imp.main()
        return code, json.loads(out.read_text(encoding="utf-8"))

    def run_main_with_rows(self, rows):
        """End-to-end main() over fabricated canonical rows (no raw files)."""
        source = {"key": "2025-q1", "period": "2025-Q1", "system": "PhilGEPS 1.5", "file": "philgeps-2025-q1.csv",
                  "url": "https://example.invalid/source", "download_url": "https://example.invalid/download"}
        fake = {"source": source, "rows_total": len(rows), "rows_city_lgu": len(rows), "rows_location": len(rows),
                "selected_rows": rows, "sha256": "0" * 64, "bytes": 1, "delimiter": ",", "schema": "current-header-aliases"}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "out.json"
            argv = ["import_philgeps.py", "--data-dir", directory, "--out", str(out), "--only", "2025-q1"]
            with mock.patch.object(imp, "read_source", return_value=fake), mock.patch.object(sys, "argv", argv):
                code = imp.main()
            return code, json.loads(out.read_text(encoding="utf-8"))

    def test_main_fail_output_is_internally_consistent(self):
        common = {
            8: "PURCHASE OF FOOD ASSISTANCE FOR AFFECTED FAMILIES DURING CALAMITIES",
            15: "11130000", 20: "1", 23: "21000", 24: "Bag", 25: "11130000",
            26: "Awarded", 32: "02/10/2024", 33: "11130000",
        }
        rows = [
            legacy_values({**common, 16: "14/01/2025", 21: "WELL-MILLE RICE", 27: "5303164"}),
            legacy_values({**common, 16: "23/01/2025", 21: "WELL-MILLED RICE", 27: "5322924"}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            code, data = self.run_main(directory, rows)
        self.assertEqual(code, 2)
        self.assertEqual(data["provenance"]["status"], "FAIL")
        for scope in ["city_lgu", "location_context"]:
            aggregate = data[scope]
            self.assertEqual(aggregate["gate_status"], "FAIL")
            self.assertIsNone(aggregate["abc_total_php"])
            self.assertEqual(aggregate["abc_total_status"], "withheld")
            self.assertIsNone(aggregate["contract_total_php"])
            self.assertEqual(aggregate["contract_total_status"], "withheld")
            self.assertTrue(aggregate["top_notices_withheld"])
            self.assertEqual(aggregate["top_notices"], [])
            self.assertEqual(imp.output_contradictions(aggregate), [])
            for field in ["by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity"]:
                for grouped in aggregate[field]:
                    self.assertTrue(grouped["abc_withheld"], f"{scope}.{field}")
                    self.assertIsNone(grouped["abc_php"])
                    self.assertFalse(grouped["abc_complete"])
        checks = {check["name"]: check for check in data["provenance"]["checks"]}
        self.assertEqual(checks["cross_group_duplicates"]["status"], "FAIL")
        self.assertEqual(checks["withheld_output_consistency"]["status"], "PASS")
        self.assertNotEqual(checks["contract_coverage"]["status"], "PASS")
        findings = data["city_lgu"]["reconciliation_findings"]
        self.assertTrue(any(finding["gated"] and finding["exact_match"] for finding in findings))
        self.assertTrue(all(len(finding["notice_ids"]) == 2 for finding in findings))
        gated = [finding for finding in findings if finding["gated"]]
        self.assertEqual(gated[0]["date_relation"], "different")

    def test_main_review_output_blocks_complete_headline(self):
        # Distinct real bid references but no positive distinctness evidence:
        # no strong duplicate proof, yet no complete headline and a non-zero exit.
        rows = [
            legacy_values({7: "11644644", 8: "Purchase of Fertilizer", 16: "06/04/2026", 26: "Closed", 27: "", 32: "", 33: ""}),
            legacy_values({7: "11644659", 8: "Purchase of Fertilizer", 16: "06/04/2026", 26: "Closed", 27: "", 32: "", 33: ""}),
        ]
        with tempfile.TemporaryDirectory() as directory:
            code, data = self.run_main(directory, rows)
        self.assertEqual(code, 2)
        self.assertEqual(data["provenance"]["status"], "REVIEW")
        for scope in ["city_lgu", "location_context"]:
            aggregate = data[scope]
            self.assertEqual(aggregate["gate_status"], "REVIEW")
            self.assertIsNone(aggregate["abc_total_php"])
            self.assertEqual(aggregate["abc_total_status"], "withheld")
            self.assertEqual(aggregate["abc_unresolved_count"], 2)
            self.assertTrue(aggregate["gate_reviews"])
            self.assertTrue(aggregate["top_notices_withheld"])
            self.assertEqual(imp.output_contradictions(aggregate), [])
        checks = {check["name"]: check for check in data["provenance"]["checks"]}
        self.assertEqual(checks["cross_group_duplicates"]["status"], "PASS")
        self.assertEqual(checks["headline_completeness"]["status"], "REVIEW")
        self.assertEqual(checks["contract_coverage"]["status"], "REVIEW")
        self.assertEqual(checks["withheld_output_consistency"]["status"], "PASS")

    def test_main_cross_title_mixed_reference_exits_nonzero(self):
        """End-to-end: the round-3 latent PASS path must exit 2 with null headlines."""
        common = dict(
            published_date="14/01/2025", abc="5670000", item_budget="5670000",
            contract_amount="5670000", award_date="02/10/2024", quantity="1", uom="Lot",
            line_item_no="1", item_name="GROCERY ITEMS", awardee="NEW JAVIER TRADING CORPORATION",
        )
        rows = [
            row(**common, bid_ref="R-1", solicitation_no="S-1", title="Purchase of Food Assistance", award_ref="A-1"),
            row(**common, bid_ref="0", solicitation_no="S-2", title="Purchase of Food Assistance for Relief", award_ref="A-2", _row_number=3),
        ]
        source = {"key": "2025-q1", "period": "2025-Q1", "system": "PhilGEPS 1.5", "file": "philgeps-2025-q1.csv",
                  "url": "https://example.invalid/source", "download_url": "https://example.invalid/download"}
        fake = {"source": source, "rows_total": len(rows), "rows_city_lgu": len(rows), "rows_location": len(rows),
                "selected_rows": rows, "sha256": "0" * 64, "bytes": 1, "delimiter": ",", "schema": "current-header-aliases"}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "out.json"
            argv = ["import_philgeps.py", "--data-dir", directory, "--out", str(out), "--only", "2025-q1"]
            with mock.patch.object(imp, "read_source", return_value=fake), mock.patch.object(sys, "argv", argv):
                code = imp.main()
            data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 2)
        self.assertEqual(data["provenance"]["status"], "FAIL")
        for scope in ["city_lgu", "location_context"]:
            self.assertNotEqual(data[scope]["gate_status"], "PASS")
            self.assertIsNone(data[scope]["abc_total_php"])
            self.assertEqual(data[scope]["abc_total_status"], "withheld")
            self.assertEqual(imp.output_contradictions(data[scope]), [])

    def test_main_resolved_pair_exits_zero(self):
        """A resolved-distinct pair with no other issues produces a complete PASS."""
        rows = [
            row(bid_ref="R-101", solicitation_no="S-1", title="Shared Title", published_date="01/01/2026", abc="1000"),
            row(bid_ref="R-102", solicitation_no="S-2", title="Shared Title", published_date="01/01/2026", abc="1000",
                line_item_no="2", item_name="Item 2", _row_number=3),
        ]
        code, data = self.run_main_with_rows(rows)
        self.assertEqual(code, 0)
        self.assertEqual(data["provenance"]["status"], "PASS")
        for scope in ["city_lgu", "location_context"]:
            aggregate = data[scope]
            self.assertEqual(aggregate["gate_status"], "PASS")
            self.assertEqual(aggregate["abc_unresolved_count"], 0)
            self.assertEqual(aggregate["abc_total_php"], 2000)
            self.assertEqual(aggregate["abc_total_status"], "complete")
            self.assertFalse(aggregate["top_notices_withheld"])
            self.assertEqual(imp.output_contradictions(aggregate), [])
        findings = data["city_lgu"]["reconciliation_findings"]
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["resolution"], "resolved_distinct")
        self.assertFalse(findings[0]["curated_evidence"])
        checks = {check["name"]: check for check in data["provenance"]["checks"]}
        self.assertEqual(checks["headline_completeness"]["status"], "PASS")

    def test_main_any_unresolved_link_exits_nonzero(self):
        """One unresolved link contaminates a notice even when another link resolved."""
        rows = [
            row(bid_ref="R-101", solicitation_no="S-1", title="Shared Title", published_date="01/01/2026", abc="1000"),
            row(bid_ref="R-102", solicitation_no="S-2", title="Shared Title", published_date="01/01/2026", abc="1000",
                line_item_no="2", item_name="Item 2", _row_number=3),
            row(bid_ref="R-103", solicitation_no="S-2", title="Shared Title", published_date="01/01/2026", abc="1000",
                line_item_no="3", item_name="Item 3", _row_number=4),
        ]
        code, data = self.run_main_with_rows(rows)
        self.assertEqual(code, 2)
        self.assertEqual(data["provenance"]["status"], "REVIEW")
        statuses = Counter(n["reconciliation_status"] for n in data["city_lgu"]["notices"])
        self.assertEqual(statuses["unresolved"], 2)
        self.assertEqual(statuses["resolved_distinct"], 1)
        for scope in ["city_lgu", "location_context"]:
            self.assertEqual(data[scope]["gate_status"], "REVIEW")
            self.assertIsNone(data[scope]["abc_total_php"])
            self.assertEqual(data[scope]["abc_total_status"], "withheld")
            self.assertEqual(data[scope]["abc_unresolved_count"], 2)
            self.assertEqual(imp.output_contradictions(data[scope]), [])

    def test_main_pass_output_has_no_withheld_flags(self):
        with tempfile.TemporaryDirectory() as directory:
            code, data = self.run_main(directory, [legacy_values()])
        self.assertEqual(code, 0)
        self.assertEqual(data["provenance"]["status"], "PASS")
        city = data["city_lgu"]
        self.assertEqual(city["gate_status"], "PASS")
        self.assertEqual(city["abc_total_php"], 125000)
        self.assertEqual(city["abc_total_status"], "complete")
        self.assertFalse(city["top_notices_withheld"])
        self.assertTrue(city["top_notices"])
        self.assertEqual(imp.output_contradictions(city), [])
        for field in ["by_period", "by_classification", "by_procurement_mode", "by_source_of_funds", "by_procuring_entity"]:
            for grouped in city[field]:
                self.assertFalse(grouped["abc_withheld"])
        checks = {check["name"]: check for check in data["provenance"]["checks"]}
        self.assertEqual(checks["withheld_output_consistency"]["status"], "PASS")
        self.assertEqual(checks["cross_group_duplicates"]["status"], "PASS")

    def test_main_location_scope_publishes_explicit_null_notices(self):
        with tempfile.TemporaryDirectory() as directory:
            code, data = self.run_main(directory, [legacy_values()])
        self.assertEqual(code, 0)
        location = data["location_context"]
        self.assertIn("notices", location, "location notices key must be present, not omitted")
        self.assertIsNone(location["notices"], "location notices must be exactly null, never a payload")
        self.assertIn("notices", data["city_lgu"])
        self.assertIsInstance(data["city_lgu"]["notices"], list)


if __name__ == "__main__":
    unittest.main()
