#!/usr/bin/env python3
"""Tests for scripts/import_batac_portal.py (portal thin slice, D27 rules).

Synthetic tests always run anywhere (no OCR subprocesses, no raw snapshots):
pure-core unit tests plus adversarial fixtures for the fail-closed rules.
All fixture content is INVENTED (fictional suppliers/amounts) — genuine OCR
text of signed documents is never committed to this repository.

Real-mode tests are opt-in (mirroring the PhilGEPS CI-honesty pattern):
  RISE_PORTAL_RAW_REAL=1 RISE_PORTAL_DATA_DIR=/tmp/batac-portal-raw \
      python3 scripts/test_import_batac_portal.py -v
They run the full importer on the genuine pinned snapshots and assert the
reviewed expected outcome. Explicitly requested but unprovisioned real mode
FAILS rather than silently skipping.
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("import_batac_portal", ROOT / "scripts" / "import_batac_portal.py")
imp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(imp)

REAL = os.environ.get("RISE_PORTAL_RAW_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_PORTAL_DATA_DIR", "/tmp/batac-portal-raw"))
if REAL and not DATA_DIR.exists():
    raise SystemExit(f"RISE_PORTAL_RAW_REAL=1 but data dir missing: {DATA_DIR}")


# ---------------------------------------------------------------------------
# Invented fixture documents (fictional content, genuine structure).
# ---------------------------------------------------------------------------

FICTIONAL_NOA_OCR = """Republic of the Philippines
Province of Testville
CITY OF SAMPLE

OFFICE OF THE CITY MAYOR

NOTICE OF AWARD

MAR 05 2025

AUTHORIZED REPRESENTATIVE/OWNER
ACME OFFICE SUPPLIES CORPORATION
123 TEST ROAD, SAMPLE CITY

Sir/Madam:

This is to notify you that your submitted quote on March 1 2025, for the City
Government of Sample's "PURCHASE OF OFFICE CHAIRS FOR TEST OFFICES" with total
quoted price of TWELVE MILLION THREE HUNDRED THOUSAND PESOS (Php 12,300,000.00)
is hereby accepted.

Very truly yours,
"""

FICTIONAL_NOA_TEXT_LAYER = FICTIONAL_NOA_OCR  # clean layer agrees

FICTIONAL_PO_OCR = """ANNEX 29

PURCHASE ORDER
CITY OF SAMPLE

Supplier: ACME OFFICE SUPPLIES CORPORATION PO.No: [handwritten scribble]
Address: 123 TEST ROAD, SAMPLE CITY Date: March 5, 2025
E-mail Address: Mode of Procurement: NP-Emergency Purchase
Telephone No.: PR No.:
TIN: Date: March 1, 2025
Gentlemen:
Please furnish this office the following articles subject to the terms and conditions contained herein:
ITEM NO. QTY UNIT DESCRIPTION UNIT COST AMOUNT
1 100 PCS |OFFICE CHAIR - TEST MODEL 50.00 5,000.00
2 200 PCS |TEST DESK - MODEL B 36,500.00 7,300,000.00
(TOTAL AMOUNT IN WORDS) SEVEN MILLION THREE HUNDRED FIVE THOUSAND PESOS ONLY 7,305,000.00

In case of failure to make the full delivery within the time specified above, a penalty of one-tenth (1/10)
of one for everyday of delay shall be imposed.
"""

# Text-layer column layout: values stacked, labels separate (genuine shape).
FICTIONAL_PO_TEXT_LAYER = """ANNEX 29

PURCHASE OROER
CITY OF SAMPLE

ACME OFFICE SUPPLIES CORPORATION
123 TEST ROAD, SAMPLE CITY

Supplier:
Address:
E-mail Address:
Teleohone No.:

[handwritten scribble]

PO No

March 5, 202'
Mode ol PTowrement NP

PR No·

TIN:
Gentlemen:

March 1, 202,

ITEM NO.
QTY
UNIT
1
100
PCS
OFFICE CHAIR
2
200
PCS
TEST DESK
DESCRIPTION
UNIT COST
AMOUNT
50.00
5,000.00
36,500.00
7,300,000.00
(TOTAi. AMOUNT IN WORDS)
7,305,000.00
Fin MiNion Sill Hundr.d Pnos Only
"""

MIRRORED_GARBAGE = "VNHf,'O 'srnoi Alnll Alan peldacce {q eraq s! {00.000,0 SOSga O NVS1OHI AIU \"1 \"l1gsrrl\""


def channel(value, raw=None, parsed=True):
    return {"value": value, "raw": raw, "parsed": parsed}


class TestWordsToNumber(unittest.TestCase):
    def test_simple_million(self):
        self.assertEqual(imp.words_to_number("TWELVE MILLION THREE HUNDRED THOUSAND PESOS"), 12_300_000)

    def test_with_only_and_mixed_case(self):
        self.assertEqual(imp.words_to_number("Five Million Six Hundred Seventy Thousand Pesos Only"), 5_670_000)

    def test_eleven_million_style(self):
        self.assertEqual(imp.words_to_number("ELEVEN MILLION ONE HUNDRED THIRTY THOUSAND PESOS"), 11_130_000)

    def test_garbled_rejected(self):
        self.assertIsNone(imp.words_to_number("Fin MiNion Sill Hundr.d Seventy Thounnd Pnos Only"))

    def test_hundred_without_digit_rejected(self):
        self.assertIsNone(imp.words_to_number("MILLION HUNDRED THOUSAND"))

    def test_scale_without_group_rejected(self):
        self.assertIsNone(imp.words_to_number("THOUSAND PESOS"))

    def test_unknown_token_rejected(self):
        self.assertIsNone(imp.words_to_number("TWELVE MILLION BANANAS PESOS"))

    def test_empty_rejected(self):
        self.assertIsNone(imp.words_to_number(""))
        self.assertIsNone(imp.words_to_number("PESOS ONLY"))


class TestParseDate(unittest.TestCase):
    def test_abbreviated_month(self):
        self.assertEqual(imp.parse_date("OCT 02 2024"), "2024-10-02")

    def test_full_month_with_comma(self):
        self.assertEqual(imp.parse_date("October 2, 2024"), "2024-10-02")

    def test_full_month_no_comma(self):
        self.assertEqual(imp.parse_date("March 1 2025"), "2025-03-01")

    def test_ambiguous_day_token_rejected(self):
        self.assertIsNone(imp.parse_date("OCT O 2 2014"))

    def test_truncated_year_rejected(self):
        self.assertIsNone(imp.parse_date("October 2, 202'"))

    def test_garbled_rejected(self):
        self.assertIsNone(imp.parse_date("orT 02 202"))

    def test_invalid_calendar_date_rejected(self):
        self.assertIsNone(imp.parse_date("FEB 30 2024"))


class TestParseAmount(unittest.TestCase):
    def test_grouped(self):
        self.assertEqual(imp.parse_amount("11,130,000.00"), Decimal("11130000.00"))

    def test_plain_decimal(self):
        self.assertEqual(imp.parse_amount("530.00"), Decimal("530.00"))

    def test_malformed_rejected(self):
        self.assertIsNone(imp.parse_amount("11,130,00.00"))
        self.assertIsNone(imp.parse_amount("abc"))
        self.assertIsNone(imp.parse_amount("1/10"))


class TestTripwire(unittest.TestCase):
    def test_clean_layer_ok(self):
        state = imp.classify_text_layer(FICTIONAL_NOA_OCR)
        self.assertEqual(state["status"], "ok")
        self.assertTrue(state["trusted"])

    def test_mirrored_garbage_untrusted(self):
        state = imp.classify_text_layer(MIRRORED_GARBAGE)
        self.assertNotEqual(state["status"], "ok")
        self.assertFalse(state["trusted"])

    def test_cleanly_reversed_layer_detected(self):
        # A layer that IS cleanly reversible scores better reversed.
        reversed_text = FICTIONAL_NOA_OCR[::-1]
        state = imp.classify_text_layer(reversed_text)
        self.assertEqual(state["status"], "mirrored")
        self.assertFalse(state["trusted"])


class TestReconcileField(unittest.TestCase):
    def test_two_channel_agreement(self):
        rec = imp.reconcile_field("supplier", {
            "image_ocr": channel("ACME CORPORATION", "raw1"),
            "text_layer": channel("ACME CORPORATION", "raw2"),
        }, {})
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["verification"], "two_channel_agreement")

    def test_channel_conflict_withheld(self):
        rec = imp.reconcile_field("total_amount_digits", {
            "image_ocr": channel(Decimal("100.00")),
            "text_layer": channel(Decimal("200.00")),
        }, {})
        self.assertEqual(rec["status"], "withheld")
        self.assertEqual(rec["reason"], "channel_conflict")
        self.assertIsNone(rec["value"])

    def test_asymmetry_flagged_for_text_field(self):
        rec = imp.reconcile_field("doc_date", {
            "image_ocr": channel("2024-10-02", "OCT 02 2024"),
            "text_layer": channel(None, "OCT O 2 2014", parsed=False),
        }, {})
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["verification"], "single_channel_observation")
        self.assertEqual(rec["review_flag"], "channel_parse_asymmetry")

    def test_asymmetry_provisional_for_amount(self):
        # Amount asymmetry is provisional: the identity gate decides final.
        rec = imp.reconcile_field("total_amount_digits", {
            "image_ocr": channel(Decimal("100.00")),
            "text_layer": channel(None, "garbled", parsed=False),
        }, {})
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["verification"], "single_channel_observation")

    def test_single_channel(self):
        rec = imp.reconcile_field("supplier", {
            "image_ocr": channel("ACME CORPORATION", "raw"),
        }, {})
        self.assertEqual(rec["verification"], "single_channel_observation")
        self.assertIsNone(rec["review_flag"])

    def test_unparseable_everywhere_withheld(self):
        rec = imp.reconcile_field("doc_date", {
            "image_ocr": channel(None, "orT 02 202", parsed=False),
        }, {})
        self.assertEqual(rec["status"], "withheld")
        self.assertEqual(rec["reason"], "unparseable_in_all_channels")

    def test_handwritten_always_withheld(self):
        rec = imp.reconcile_field("po_number", {
            "image_ocr": channel("PO-123", "PO.No: PO-123"),
        }, {})
        self.assertEqual(rec["status"], "withheld")
        self.assertEqual(rec["reason"], "handwritten_field_illegible")


class TestIdentities(unittest.TestCase):
    def items(self):
        return [
            {"item_no": "1", "qty": Decimal("100"), "unit": "PCS",
             "description_raw": "OFFICE CHAIR", "unit_cost": Decimal("50.00"),
             "amount": Decimal("5000.00"), "raw_line": "x"},
            {"item_no": "2", "qty": Decimal("200"), "unit": "PCS",
             "description_raw": "TEST DESK", "unit_cost": Decimal("36500.00"),
             "amount": Decimal("7300000.00"), "raw_line": "y"},
        ]

    def test_all_hold(self):
        checks = imp.validate_po_identities(self.items(), Decimal("7305000.00"), 7_305_000)
        self.assertTrue(imp.identity_gate(checks))

    def test_line_violation_fails_gate(self):
        items = self.items()
        items[0]["amount"] = Decimal("5001.00")  # 100 x 50.00 != 5001.00
        checks = imp.validate_po_identities(items, Decimal("7305001.00"), 7_305_001)
        self.assertFalse(imp.identity_gate(checks))

    def test_words_digits_mismatch_fails_gate(self):
        checks = imp.validate_po_identities(self.items(), Decimal("7305000.00"), 7_305_001)
        self.assertFalse(imp.identity_gate(checks))

    def test_nothing_computable_fails_gate(self):
        checks = imp.validate_po_identities([], None, None)
        self.assertFalse(imp.identity_gate(checks))


class TestParsers(unittest.TestCase):
    def test_noa_fields(self):
        f = imp.parse_noa(FICTIONAL_NOA_OCR)
        self.assertEqual(f["doc_date"][0], "2025-03-05")
        self.assertEqual(f["supplier"][0], "ACME OFFICE SUPPLIES CORPORATION")
        self.assertEqual(f["supplier_address"][0], "123 TEST ROAD, SAMPLE CITY")
        self.assertEqual(f["quote_date"][0], "2025-03-01")
        self.assertEqual(f["program_title"][0], "PURCHASE OF OFFICE CHAIRS FOR TEST OFFICES")
        self.assertEqual(f["total_amount_digits"][0], Decimal("12300000.00"))
        self.assertEqual(f["total_amount_words"][0], 12_300_000)

    def test_noa_missing_date_stamp(self):
        # Genuine shape: psm-4 misses a light date stamp entirely.
        text = FICTIONAL_NOA_OCR.replace("MAR 05 2025\n\n", "")
        f = imp.parse_noa(text)
        self.assertIsNone(f["doc_date"][0])

    def test_po_fields_image_layout(self):
        f = imp.parse_po(FICTIONAL_PO_OCR)
        self.assertEqual(f["supplier"][0], "ACME OFFICE SUPPLIES CORPORATION")
        self.assertEqual(f["supplier_address"][0], "123 TEST ROAD, SAMPLE CITY")
        self.assertEqual(f["po_date"][0], "2025-03-05")
        self.assertEqual(f["pr_date"][0], "2025-03-01")
        self.assertEqual(f["mode_of_procurement"][0], "NP-Emergency Purchase")
        self.assertIsNone(f["po_number"][0])  # handwritten: never parsed
        items = f["line_items"][0]
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["qty"], Decimal("100"))
        self.assertEqual(items[0]["unit_cost"], Decimal("50.00"))
        self.assertEqual(items[0]["amount"], Decimal("5000.00"))
        self.assertEqual(f["total_amount_digits"][0], Decimal("7305000.00"))
        self.assertEqual(f["total_amount_words"][0], 7_305_000)

    def test_po_fields_text_layer_column_layout(self):
        f = imp.parse_po(FICTIONAL_PO_TEXT_LAYER)
        # Column layout: row parser cannot reconstruct items (recorded failure).
        self.assertEqual(f["line_items"][0], [])
        # Garbled label 'TOTAi.' still anchors on 'AMOUNT IN WORDS'.
        self.assertEqual(f["total_amount_digits"][0], Decimal("7305000.00"))
        # Garbled words fail closed.
        self.assertIsNone(f["total_amount_words"][0])
        # Truncated-year dates fail closed.
        self.assertIsNone(f["po_date"][0])
        self.assertIsNone(f["pr_date"][0])
        # Garbled mode label fails closed.
        self.assertIsNone(f["mode_of_procurement"][0])
        # Supplier still found via the company-name pattern.
        self.assertEqual(f["supplier"][0], "ACME OFFICE SUPPLIES CORPORATION")

    def test_company_name_not_truncated_at_trading(self):
        # Regression: 'TRADING' must not act as a legal suffix.
        name, _ = imp.parse_company_name("NEW JAVIER TRADING CORPORATION")
        self.assertEqual(name, "NEW JAVIER TRADING CORPORATION")

    def test_labeled_value_bare_label_line(self):
        # Regression: a bare 'Address:' line must not capture the next line
        # or the separator itself.
        text = "Supplier:\nAddress:\nE-mail Address:\n123 TEST ROAD"
        value, _ = imp.parse_labeled_value(text, r"Address")
        self.assertIsNone(value)

    def test_labeled_value_inline(self):
        value, _ = imp.parse_labeled_value("Address: 123 TEST ROAD Date: March 5, 2025",
                                           r"Address", r"\s+Date\s*[:.]")
        self.assertEqual(value, "123 TEST ROAD")

    def test_strip_trailing_annotation(self):
        self.assertEqual(imp.strip_trailing_annotation("OFFICE CHAIR - scribble"), "OFFICE CHAIR")
        self.assertEqual(imp.strip_trailing_annotation("|OFFICE CHAIR"), "OFFICE CHAIR")

    def test_ntp_fields(self):
        text = FICTIONAL_NOA_OCR.replace("NOTICE OF AWARD", "NOTICE TO PROCEED")
        f = imp.parse_ntp(text)
        self.assertEqual(f["doc_date"][0], "2025-03-05")
        self.assertEqual(f["supplier"][0], "ACME OFFICE SUPPLIES CORPORATION")


class TestAdversarialEndToEnd(unittest.TestCase):
    """Fail-closed behavior on mutated channel inputs (D27 rule 3)."""

    def run_doc(self, ocr_text, text_layer, doc_type="PO", tripwire_ok=True):
        parser = imp.PARSERS[doc_type]
        ocr_fields = parser(ocr_text)
        text_fields = parser(text_layer) if tripwire_ok else None
        tripwire = {"status": "ok" if tripwire_ok else "garbled", "trusted": tripwire_ok}
        reconciled = {}
        for field in ocr_fields:
            if field == "line_items":
                reconciled[field] = imp.reconcile_line_items(
                    ocr_fields["line_items"][0],
                    text_fields["line_items"][0] if text_fields else None)
                continue
            results = {"image_ocr": {"value": ocr_fields[field][0], "raw": ocr_fields[field][1],
                                      "parsed": ocr_fields[field][0] is not None}}
            if text_fields is not None:
                results["text_layer"] = {"value": text_fields[field][0], "raw": text_fields[field][1],
                                          "parsed": text_fields[field][0] is not None}
            reconciled[field] = imp.reconcile_field(field, results, tripwire)
        return reconciled, ocr_fields

    def test_words_digits_mismatch_withholds_amount(self):
        # Digits mutated by one centavo: identity must fail closed.
        mutated = FICTIONAL_PO_OCR.replace("7,305,000.00\n", "7,305,000.01\n")
        reconciled, ocr_fields = self.run_doc(mutated, FICTIONAL_PO_TEXT_LAYER)
        items = ocr_fields["line_items"][0]
        checks = imp.validate_po_identities(items, ocr_fields["total_amount_digits"][0],
                                            ocr_fields["total_amount_words"][0])
        self.assertFalse(imp.identity_gate(checks))

    def test_channel_conflict_on_digits_withheld(self):
        mutated_layer = FICTIONAL_PO_TEXT_LAYER.replace("7,305,000.00", "7,305,001.00")
        reconciled, _ = self.run_doc(FICTIONAL_PO_OCR, mutated_layer)
        rec = reconciled["total_amount_digits"]
        self.assertEqual(rec["status"], "withheld")
        self.assertEqual(rec["reason"], "channel_conflict")

    def test_mirrored_layer_excludes_cross_check(self):
        reconciled, _ = self.run_doc(FICTIONAL_PO_OCR, MIRRORED_GARBAGE, tripwire_ok=False)
        rec = reconciled["total_amount_digits"]
        self.assertEqual(rec["status"], "published")
        self.assertEqual(rec["verification"], "single_channel_observation")

    def test_clean_agreement_two_channel(self):
        reconciled, _ = self.run_doc(FICTIONAL_NOA_OCR, FICTIONAL_NOA_TEXT_LAYER, doc_type="NOA")
        rec = reconciled["total_amount_digits"]
        self.assertEqual(rec["verification"], "two_channel_agreement")
        self.assertEqual(rec["value"], Decimal("12300000.00"))


# ---------------------------------------------------------------------------
# WP-JSON snapshot byte-pin enforcement (v0.2.0, D38 fail-closed drift surfacing).
# ---------------------------------------------------------------------------

class TestPostSnapshotBytePins(unittest.TestCase):
    """Synthetic tests for verify_post_snapshot byte-pin enforcement (D38).

    Fixture post content is INVENTED; only the structure mirrors the real
    WP-JSON shape (id/slug/date/content.rendered with marker + PDF link).
    """

    def make_post(self, tmp: Path, post_id=9001, marker="Emergency",
                  pdf_url="https://example.test/wp-content/uploads/2025/01/PO-FICTIONAL.pdf"):
        post = {
            "id": post_id,
            "slug": "po-fictional-office-chairs",
            "date": "2025-03-05T10:00:00",
            "content": {"rendered":
                f'<p>PhilGEPS Reference No. : {marker}</p>'
                f'<p><a href="{pdf_url}">Download PO</a></p>'},
        }
        path = tmp / f"wp-post-{post_id}.json"
        path.write_text(json.dumps(post, separators=(",", ":")))
        return path, post

    def make_doc(self, path: Path, post: dict, with_pins=True):
        import hashlib
        raw = path.read_bytes()
        doc = {
            "post_id": post["id"],
            "post_slug": post["slug"],
            "post_date": "2025-03-05",
            "philgeps_reference_marker": "Emergency",
            "pdf_url": "https://example.test/wp-content/uploads/2025/01/PO-FICTIONAL.pdf",
        }
        if with_pins:
            doc["wp_json_sha256"] = hashlib.sha256(raw).hexdigest()
            doc["wp_json_bytes"] = len(raw)
        return doc

    def test_matching_byte_pins_pass_and_flag_enforced(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path, post = self.make_post(tmp)
            doc = self.make_doc(path, post, with_pins=True)
            rep = imp.verify_post_snapshot(tmp, doc)
            self.assertEqual(rep["pin_verification"], "passed")
            self.assertTrue(rep["wp_json_bytes_pin_enforced"])

    def test_byte_drift_refuses_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path, post = self.make_post(tmp)
            doc = self.make_doc(path, post, with_pins=True)
            # mutate the snapshot AFTER pinning (simulates site serialization drift)
            post["content"]["rendered"] += "<!-- serialization drift -->"
            path.write_text(json.dumps(post, separators=(",", ":")))
            with self.assertRaises(RuntimeError) as ctx:
                imp.verify_post_snapshot(tmp, doc)
            self.assertIn("drifted", str(ctx.exception))
            self.assertIn("fail-closed", str(ctx.exception))

    def test_byte_count_mismatch_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path, post = self.make_post(tmp)
            doc = self.make_doc(path, post, with_pins=True)
            doc["wp_json_bytes"] = doc["wp_json_bytes"] + 45  # the observed D38 drift size
            with self.assertRaises(RuntimeError) as ctx:
                imp.verify_post_snapshot(tmp, doc)
            self.assertIn("byte count", str(ctx.exception))

    def test_v1_style_doc_without_byte_pins_still_verifies_identity_only(self):
        # Backward compatibility for synthetic fixtures that predate manifest v2:
        # identity fields are still enforced; the result flags that byte pins
        # were NOT enforced (fail-closed surfacing, not silent acceptance).
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path, post = self.make_post(tmp)
            doc = self.make_doc(path, post, with_pins=False)
            rep = imp.verify_post_snapshot(tmp, doc)
            self.assertEqual(rep["pin_verification"], "passed")
            self.assertFalse(rep["wp_json_bytes_pin_enforced"])

    def test_identity_field_mismatch_still_refuses(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            path, post = self.make_post(tmp, marker="Emergency")
            doc = self.make_doc(path, post, with_pins=True)
            doc["philgeps_reference_marker"] = "WRONG-MARKER"
            with self.assertRaises(RuntimeError) as ctx:
                imp.verify_post_snapshot(tmp, doc)
            self.assertIn("marker mismatch", str(ctx.exception))


# ---------------------------------------------------------------------------
# Real-mode tests (opt-in): full importer on the genuine pinned snapshots.
# ---------------------------------------------------------------------------

@unittest.skipUnless(REAL, "real mode requires RISE_PORTAL_RAW_REAL=1 + RISE_PORTAL_DATA_DIR")
class TestRealSnapshots(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "artifact.json"
        cls.exit_code = imp.main(["--data-dir", str(DATA_DIR), "--out", str(cls.out)])
        cls.artifact = json.loads(cls.out.read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exit_code_review(self):
        # Genuine outcome: handwritten PO numbers and illegible date stamps are
        # withheld -> REVIEW, exit 2 (fail closed), artifact still written.
        self.assertEqual(self.exit_code, 2)
        self.assertEqual(self.artifact["provenance"]["status"], "REVIEW")

    def test_award_set_totals_published(self):
        sets = {s["key"]: s for s in self.artifact["award_sets"]}
        self.assertEqual(sets["food-assistance-rice"]["total_amount_php"], "11130000.00")
        self.assertEqual(sets["food-assistance-canned"]["total_amount_php"], "5670000.00")
        self.assertEqual(sets["food-assistance-rice"]["supplier_normalized"],
                         "COUNTRY RICEMILL AND TRADING CORPORATION")
        self.assertEqual(sets["food-assistance-canned"]["supplier_normalized"],
                         "NEW JAVIER TRADING CORPORATION")

    def test_no_set_conflicts(self):
        for s in self.artifact["award_sets"]:
            self.assertEqual(s["conflicts"], [])
            self.assertNotEqual(s["status"], "conflict")

    def test_handwritten_po_numbers_withheld(self):
        withheld = {(w["document"], w["field"], w["reason"])
                    for w in self.artifact["provenance"]["withheld_fields"]}
        self.assertIn(("po-rice", "po_number", "handwritten_field_illegible"), withheld)
        self.assertIn(("po-canned", "po_number", "handwritten_field_illegible"), withheld)

    def test_all_amounts_published_with_labels(self):
        for doc in self.artifact["documents"]:
            for field in ("total_amount_digits", "total_amount_words", "line_items"):
                rec = doc["fields"].get(field)
                if rec is None:
                    continue
                if doc["doc_type"] == "NTP":
                    continue  # NTPs carry no amounts
                self.assertEqual(rec["status"], "published",
                                 f"{doc['key']}.{field} should be published")
                self.assertIn(rec["verification"],
                              ("two_channel_agreement", "single_channel_with_identities"),
                              f"{doc['key']}.{field} has weak verification")

    def test_identities_hold(self):
        for doc in self.artifact["documents"]:
            for name, check in (doc.get("identities") or {}).items():
                if check.get("holds") is not None:
                    self.assertTrue(check["holds"], f"{doc['key']}.{name}")

    def test_pins_verified(self):
        for doc in self.artifact["documents"]:
            self.assertEqual(doc["source"]["pin_verification"], "passed")
            self.assertEqual(doc["source"]["post"]["pin_verification"], "passed")

    def test_philgeps_gates_untouched(self):
        for s in self.artifact["award_sets"]:
            self.assertEqual(s["resolution_effect"], "none")

    def test_artifact_excludes_signatory_names_and_full_text(self):
        # Privacy rule: signed documents are referenced by URL+hash only.
        blob = json.dumps(self.artifact)
        self.assertNotIn("CHUA", blob.upper())
        self.assertNotIn("ALBERT", blob.upper())
        # No long prose blocks (full page text) in the artifact.
        for doc in self.artifact["documents"]:
            for field, rec in doc["fields"].items():
                for channel, obs in (rec.get("channel_observations") or {}).items():
                    raw = obs.get("raw")
                    if isinstance(raw, str):
                        self.assertLess(len(raw), 300,
                                        f"{doc['key']}.{field}.{channel} raw too long")


if __name__ == "__main__":
    unittest.main(verbosity=2)
