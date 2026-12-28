#!/usr/bin/env python3
"""Negative and positive fixtures for scripts/verify_philigeps_independent.py.

Proves the independent auditor rejects derived data that is consistently wrong
but contradicted by the published raw audit rows, rejects malformed or
wrong-type signatures, accepts numerically equivalent signature forms, and
rejects whole-artifact tampering (gate/count/headline/status mutations) for
BOTH scopes. Runs against a real generated output so fixtures use genuine
evidence.

Usage:
  RISE_PHILGEPS_JSON=/tmp/philgeps-full-v18.json python scripts/test_verify_philgeps_independent.py -v
Skipped cleanly when the verified output is not present.
"""
import copy
import importlib.util
import json
import os
import re
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("verify_philgeps_independent", ROOT / "scripts" / "verify_philgeps_independent.py")
auditor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(auditor)

JSON_PATH = Path(os.environ.get("RISE_PHILGEPS_JSON", "/tmp/philgeps-full-v18.json"))

# An explicitly requested artifact is a hard requirement (CI): fail rather
# than skip, so a clean runner can never silently skip the audit fixtures.
if "RISE_PHILGEPS_JSON" in os.environ and not JSON_PATH.exists():
    raise SystemExit(f"RISE_PHILGEPS_JSON was set explicitly but the artifact is missing: {JSON_PATH}")


def load_data():
    return json.loads(JSON_PATH.read_text(encoding="utf-8"))


def load_findings(data):
    return (data["city_lgu"].get("reconciliation_findings", [])
            + data["location_context"].get("reconciliation_findings", []))


def audit_block(finding):
    if "audit" in finding:
        return finding["audit"]
    return finding["signature_components"][0]["audit"]


def tamper(finding, **changes):
    copied = copy.deepcopy(finding)
    for key, value in changes.items():
        if key.startswith("evidence."):
            copied["evidence_values"][key.split(".", 1)[1]] = value
        else:
            copied[key] = value
    return copied


def tamper_raw_row(finding, side, field, value, row_index=0):
    copied = copy.deepcopy(finding)
    rows = audit_block(copied)[f"{side}_rows"]
    rows[row_index][auditor.AUDIT_FIELDS.index(field)] = value
    return copied


def reformat_signatures(finding, transform):
    """Rewrite published signature strings' numeric positions via transform."""
    copied = copy.deepcopy(finding)
    evidence = copied["evidence_values"]
    for key in ("left_line_signatures", "right_line_signatures", "left_amount_signatures", "right_amount_signatures"):
        kind = "line" if "line" in key else "amount"
        numeric = auditor.LINE_NUMERIC if kind == "line" else auditor.AMOUNT_NUMERIC
        rewritten = []
        for signature in evidence.get(key, []):
            values = json.loads(signature)
            for index in numeric:
                if isinstance(values[index], str):
                    values[index] = transform(values[index])
            rewritten.append(json.dumps(values))
        evidence[key] = rewritten
    return copied


def trailing_zeros(value):
    return value + ".00" if re.fullmatch(r"\d+", value) else value


def exponent_form(value):
    try:
        return f"{Decimal(value):E}"
    except Exception:
        return value


@unittest.skipUnless(JSON_PATH.exists(), f"verified output not found: {JSON_PATH}")
class AuditorRejectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_data()
        cls.findings = load_findings(cls.data)
        assert cls.findings, "no findings to audit"
        # Sanity: the genuine artifact and every genuine finding pass before
        # any tampering.
        auditor.check_artifact(cls.data)
        for finding in cls.findings:
            auditor.audit_finding(finding)

    def first(self, predicate):
        return next((finding for finding in self.findings if predicate(finding)), None)

    def require(self, finding):
        self.assertIsNotNone(finding, "fixture finding not present in this output")
        return finding

    def assertRejected(self, finding):
        with self.assertRaises(AssertionError):
            auditor.audit_finding(finding)

    def assertArtifactRejected(self, data):
        with self.assertRaises(AssertionError):
            auditor.check_artifact(data)

    # ---------- genuine data and numerically equivalent forms pass ----------

    def test_trailing_zero_signatures_accepted(self):
        base = self.require(self.first(lambda f: f["evidence_values"].get("left_line_signatures")))
        auditor.audit_finding(reformat_signatures(base, trailing_zeros))

    def test_exponent_signatures_accepted(self):
        base = self.require(self.first(lambda f: f["evidence_values"].get("left_line_signatures")))
        auditor.audit_finding(reformat_signatures(base, exponent_form))

    # ---------- decisive flag tampering is rejected ----------

    def test_exact_match_flag_flip_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper(base, exact_match=False))

    def test_resolution_flip_rejected(self):
        base = self.require(self.first(lambda f: f["resolution"] == "unresolved" and not f.get("exact_match")))
        self.assertRejected(tamper(base, resolution="resolved_distinct"))

    def test_gated_flip_rejected(self):
        base = self.require(self.first(lambda f: f.get("gated")))
        self.assertRejected(tamper(base, gated=False))
        base2 = self.require(self.first(lambda f: not f.get("gated")))
        self.assertRejected(tamper(base2, gated=True))
        resolved = self.first(lambda f: not f.get("gated") and f["resolution"] == "resolved_distinct")
        if resolved is not None:
            self.assertRejected(tamper(resolved, gated=True))

    def test_curated_flip_rejected(self):
        base = self.require(self.first(lambda f: f.get("curated_evidence")))
        self.assertRejected(tamper(base, curated_evidence=False))
        other = self.first(lambda f: not f.get("curated_evidence") and f["resolution"] == "resolved_distinct")
        if other is not None:
            self.assertRejected(tamper(other, curated_evidence=True))

    def test_curated_notice_binding_rejected(self):
        base = self.require(self.first(lambda f: f.get("curated_evidence")))
        self.assertRejected(tamper(base, notice_ids=["philgeps-not", "philgeps-reviewed"]))

    def test_curated_side_binding(self):
        entry_left = {"refs": {"12353011", "12353557"}}
        entry_right = {"refs": set()}
        ids = ["philgeps-03bc2207552638f0564ba39d", "philgeps-5ae8fbc82e65861636afacc5"]
        self.assertFalse(auditor.curated_membership(entry_left, entry_right, ids))
        self.assertFalse(auditor.curated_membership(entry_right, entry_left, ids))
        self.assertTrue(auditor.curated_membership({"refs": {"12353011"}}, {"refs": {"12353557"}}, ids))
        self.assertFalse(auditor.curated_membership({"refs": {"12353011"}}, {"refs": {"12353557"}},
                                                    ["philgeps-other", "philgeps-pair"]))

    def test_descriptive_conflict_flip_rejected(self):
        base = self.require(self.first(lambda f: f.get("descriptive_conflict")))
        self.assertRejected(tamper(base, descriptive_conflict=False))
        base2 = self.require(self.first(lambda f: not f.get("descriptive_conflict")))
        self.assertRejected(tamper(base2, descriptive_conflict=True))

    def test_date_relation_flip_rejected(self):
        base = self.require(self.first(lambda f: f["date_relation"] == "different"))
        self.assertRejected(tamper(base, date_relation="compatible"))

    def test_mixed_reference_flip_rejected(self):
        base = self.require(self.first(lambda f: "mixed_reference" in f))
        self.assertRejected(tamper(base, mixed_reference=not base["mixed_reference"]))

    def test_placeholder_flip_rejected(self):
        base = self.require(self.first(lambda f: "placeholder_without_award" in f))
        self.assertRejected(tamper(base, placeholder_without_award=not base["placeholder_without_award"]))

    def test_title_relation_flip_rejected(self):
        base = self.require(self.first(lambda f: f.get("finding_kind") == "cross_title"))
        flipped = "different" if base["title_relation"] != "different" else "substring"
        self.assertRejected(tamper(base, title_relation=flipped))

    def test_amount_signature_flip_rejected(self):
        base = self.require(self.first(lambda f: f.get("finding_kind") == "cross_title"))
        self.assertRejected(tamper(base, amount_signature_match=False))
        self.assertRejected(tamper(base, **{"evidence.left_amount_signatures": []}))

    # ---------- raw audit row tampering is rejected ----------

    def test_raw_date_tamper_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper_raw_row(base, "left", "published_date", "01/01/1999"))

    def test_raw_reference_tamper_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper_raw_row(base, "left", "bid_ref", "999999999"))

    def test_raw_amount_tamper_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper_raw_row(base, "left", "abc", "1"))

    def test_raw_title_tamper_rejected(self):
        base = self.require(self.first(lambda f: f["finding_kind"] == "same_title"))
        self.assertRejected(tamper_raw_row(base, "right", "title", "A DIFFERENT TITLE ENTIRELY"))

    # ---------- signature schema and consistency ----------

    def test_line_signature_removal_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": []}))

    def test_garbage_signature_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": ["garbage"],
                                            "evidence.right_line_signatures": ["garbage"]}))

    def test_malformed_signature_rejected(self):
        base = self.require(self.first(lambda f: f.get("exact_match")))
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": ['["unclosed"']}))

    def test_wrong_length_signature_rejected(self):
        base = self.require(self.first(lambda f: f["evidence_values"].get("left_line_signatures")))
        signature = base["evidence_values"]["left_line_signatures"][0]
        shortened = json.dumps(json.loads(signature)[:-1])
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": [shortened]}))

    def test_wrong_type_signature_rejected(self):
        base = self.require(self.first(lambda f: f["evidence_values"].get("left_line_signatures")))
        signature = base["evidence_values"]["left_line_signatures"][0]
        values = json.loads(signature)
        values[auditor.LINE_NUMERIC[0]] = 12345  # number instead of string
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": [json.dumps(values)]}))
        values2 = json.loads(signature)
        values2[0] = 12345  # non-numeric position must be a string too
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": [json.dumps(values2)]}))

    def test_non_numeric_and_non_finite_signatures_rejected(self):
        base = self.require(self.first(lambda f: f["evidence_values"].get("left_line_signatures")))
        signature = base["evidence_values"]["left_line_signatures"][0]
        for bad in ("not-a-number", "NaN", "Infinity"):
            values = json.loads(signature)
            values[auditor.LINE_NUMERIC[0]] = bad
            self.assertRejected(tamper(base, **{"evidence.left_line_signatures": [json.dumps(values)]}))

    def test_consistent_derived_lie_rejected(self):
        """Signatures and flags mutually consistent, raw rows contradict them."""
        base = self.require(self.first(lambda f: f.get("exact_match") and f["evidence_values"].get("left_line_signatures")))
        original = base["evidence_values"]["left_line_signatures"][0]
        values = json.loads(original)
        # A schema-valid but different signature on BOTH sides keeps
        # exact_match=true and every flag consistent; only the raw rows expose it.
        values[auditor.LINE_NUMERIC[0]] = "999999999"
        forged = json.dumps(values)
        self.assertRejected(tamper(base, **{"evidence.left_line_signatures": [forged],
                                            "evidence.right_line_signatures": [forged]}))

    # ---------- finding kind is derived, never trusted ----------

    def test_kind_flip_consistent_lie_rejected(self):
        """The reviewer's cross-title pair relabeled same_title with every
        dependent flag set consistently must be rejected."""
        amount_signature = json.dumps(["shared-amount-signature"])
        finding = {
            "finding_kind": "same_title", "pe": "city of batac, ilocos norte", "title": "title a",
            "notice_ids": ["N1", "N2"], "date_relation": "compatible",
            "descriptive_conflict": False, "curated_evidence": False,
            "mixed_reference": False, "placeholder_without_award": False,
            "exact_match": False, "amount_signature_match": True,
            "resolution": "resolved_distinct", "gated": False,
            "distinctness_evidence": ["disjoint solicitation numbers"],
            "evidence_values": {
                "left_titles": ["title a"], "right_titles": ["title b"],
                "left_amount_signatures": [amount_signature], "right_amount_signatures": [amount_signature],
                "left_line_signatures": [], "right_line_signatures": [],
                "left_solicitations": ["S1"], "right_solicitations": ["S2"],
                "left_deliveries": [], "right_deliveries": [],
                "left_categories": [], "right_categories": [],
                "left_classifications": [], "right_classifications": [],
                "left_modes": [], "right_modes": [],
                "left_dates": ["01/01/2026", "2026-01-01"], "right_dates": ["01/01/2026", "2026-01-01"],
                "left_raw_dates": ["01/01/2026"], "right_raw_dates": ["01/01/2026"],
                "left_unparseable": False, "right_unparseable": False,
                "left_refs": ["R1"], "right_refs": ["R2"],
                "left_awards": ["A1"], "right_awards": ["A2"],
            },
        }
        row = [""] * len(auditor.AUDIT_FIELDS)

        def raw(title, ref, solicitation):
            values = list(row)
            values[auditor.AUDIT_FIELDS.index("pe")] = "CITY OF BATAC, ILOCOS NORTE"
            values[auditor.AUDIT_FIELDS.index("title")] = title
            values[auditor.AUDIT_FIELDS.index("published_date")] = "01/01/2026"
            values[auditor.AUDIT_FIELDS.index("bid_ref")] = ref
            values[auditor.AUDIT_FIELDS.index("award_ref")] = "A1"
            values[auditor.AUDIT_FIELDS.index("solicitation_no")] = solicitation
            return values

        finding["audit"] = {"left_rows": [raw("title a", "R1", "S1")],
                            "right_rows": [raw("title b", "R2", "S2")]}
        self.assertRejected(finding)

    def test_cross_title_without_components_rejected(self):
        base = self.require(self.first(lambda f: f.get("finding_kind") == "cross_title"))
        self.assertRejected(tamper(base, signature_components=[]))


@unittest.skipUnless(JSON_PATH.exists(), f"verified output not found: {JSON_PATH}")
class WholeArtifactTamperingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = load_data()
        auditor.check_artifact(cls.data)

    def assertArtifactRejected(self, mutate):
        data = copy.deepcopy(self.data)
        mutate(data)
        with self.assertRaises(AssertionError):
            auditor.check_artifact(data)

    def test_location_pass_mutation_rejected(self):
        """The reviewer's exact mutation: zero the count, flip the gate and
        publish a complete headline while all 425 findings stay unchanged."""
        def mutate(data):
            location = data["location_context"]
            location["abc_unresolved_count"] = 0
            location["gate_status"] = "PASS"
            location["abc_total_php"] = location["abc_available_total_php"]
            location["abc_total_status"] = "complete"
        self.assertArtifactRejected(mutate)

    def test_city_unresolved_count_zeroed_rejected(self):
        self.assertArtifactRejected(lambda data: data["city_lgu"].__setitem__("abc_unresolved_count", 0))

    def test_location_unresolved_count_zeroed_rejected(self):
        self.assertArtifactRejected(lambda data: data["location_context"].__setitem__("abc_unresolved_count", 0))

    def test_city_notice_status_flip_rejected(self):
        def mutate(data):
            notice = next(n for n in data["city_lgu"]["notices"] if n["reconciliation_status"] == "unresolved")
            notice["reconciliation_status"] = "clear"
        self.assertArtifactRejected(mutate)

    def test_city_gate_flip_rejected(self):
        self.assertArtifactRejected(lambda data: data["city_lgu"].__setitem__("gate_status", "PASS"))

    def test_grouped_row_unwithheld_rejected(self):
        def mutate(data):
            row = data["location_context"]["by_period"][0]
            row["abc_php"] = row["abc_available_php"]
            row["abc_complete"] = True
            row["abc_withheld"] = False
        self.assertArtifactRejected(mutate)

    def test_top_notices_restored_rejected(self):
        def mutate(data):
            data["city_lgu"]["top_notices"] = [{"id": "philgeps-forged", "abc_php": 1}]
            data["city_lgu"]["top_notices_withheld"] = False
        self.assertArtifactRejected(mutate)

    def test_provenance_status_flip_rejected(self):
        self.assertArtifactRejected(lambda data: data["provenance"].__setitem__("status", "PASS"))

    def test_headline_published_while_gate_fail_rejected(self):
        def mutate(data):
            city = data["city_lgu"]
            city["abc_total_php"] = city["abc_available_total_php"]
            city["abc_total_status"] = "complete"
        self.assertArtifactRejected(mutate)

    def test_scope_finding_deleted_rejected(self):
        """Deleting a finding from one published copy must be detected."""
        self.assertArtifactRejected(lambda data: data["location_context"]["reconciliation_findings"].pop())

    def test_grouping_audit_finding_deleted_rejected(self):
        self.assertArtifactRejected(
            lambda data: data["provenance"]["grouping_audit"]["city_lgu"]["cross_group_findings"].pop())

    def test_notice_backreference_deleted_rejected(self):
        def mutate(data):
            notice = next(n for n in data["city_lgu"]["notices"] if n["reconciliation_findings"])
            notice["reconciliation_findings"].pop()
        self.assertArtifactRejected(mutate)

    def test_finding_notice_ids_invalid_rejected(self):
        def mutate(data):
            finding = data["city_lgu"]["reconciliation_findings"][0]
            finding["notice_ids"] = [finding["notice_ids"][0]]
        self.assertArtifactRejected(mutate)

    def test_finding_notice_ids_duplicated_rejected(self):
        def mutate(data):
            finding = data["city_lgu"]["reconciliation_findings"][0]
            finding["notice_ids"] = [finding["notice_ids"][0], finding["notice_ids"][0]]
        self.assertArtifactRejected(mutate)

    def test_audit_row_fields_spec_flip_rejected(self):
        self.assertArtifactRejected(lambda data: data["provenance"].__setitem__("audit_row_fields", []))

    def test_location_notices_key_deleted_rejected(self):
        """Review turn 11: an omitted key must not let deletion hide."""
        self.assertArtifactRejected(lambda data: data["location_context"].pop("notices"))

    def test_location_notices_payload_injected_rejected(self):
        self.assertArtifactRejected(
            lambda data: data["location_context"].__setitem__(
                "notices", [{"id": "philgeps-forged", "abc_php": 999999999}]))

    def test_location_notices_empty_list_rejected(self):
        self.assertArtifactRejected(lambda data: data["location_context"].__setitem__("notices", []))

    def test_city_notices_null_rejected(self):
        self.assertArtifactRejected(lambda data: data["city_lgu"].__setitem__("notices", None))


if __name__ == "__main__":
    unittest.main()
