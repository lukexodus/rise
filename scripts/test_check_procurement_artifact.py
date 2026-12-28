#!/usr/bin/env python3
"""Tests for scripts/check_procurement_artifact.py.

Uses a temporary sandbox for public/ and dist/ artifacts so the repository is
never touched. RISE_PHILGEPS_JSON points at a genuine generated artifact
(default /tmp/philgeps-full-v18.json); tests skip when it is absent.
"""
import contextlib
import copy
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("check_procurement_artifact", ROOT / "scripts" / "check_procurement_artifact.py")
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

ARTIFACT = Path(os.environ.get("RISE_PHILGEPS_JSON", "/tmp/philgeps-full-v18.json"))

# An explicitly requested artifact is a hard requirement (CI): fail rather
# than skip, so a clean runner can never silently skip the audit fixtures.
if "RISE_PHILGEPS_JSON" in os.environ and not ARTIFACT.exists():
    raise SystemExit(f"RISE_PHILGEPS_JSON was set explicitly but the artifact is missing: {ARTIFACT}")


def run_guard(public: Path, dist: Path, require: bool = False) -> tuple[int, str]:
    argv = ["check_procurement_artifact.py"] + (["--require-artifact"] if require else [])
    output = io.StringIO()
    with mock.patch.object(guard, "PUBLIC", public), \
         mock.patch.object(guard, "DIST", dist), \
         mock.patch.object(sys, "argv", argv), \
         contextlib.redirect_stdout(output):
        code = guard.main()
    return code, output.getvalue()


class MissingArtifactTests(unittest.TestCase):
    def test_missing_artifact_skips(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            code, output = run_guard(missing, Path(directory) / "dist.json")
            self.assertEqual(code, 0)
            self.assertIn("SKIP", output)

    def test_missing_artifact_required_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            code, output = run_guard(missing, Path(directory) / "dist.json", require=True)
            self.assertEqual(code, 2)
            self.assertIn("FAIL", output)


@unittest.skipUnless(ARTIFACT.exists(), f"genuine artifact not found: {ARTIFACT}")
class ArtifactGuardTests(unittest.TestCase):
    def setUp(self):
        self.data = json.loads(ARTIFACT.read_text(encoding="utf-8"))
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.public = Path(self.tempdir.name) / "public.json"
        self.dist = Path(self.tempdir.name) / "dist.json"

    def write(self, data, dist_data=None):
        self.public.write_text(json.dumps(data), encoding="utf-8")
        if dist_data is not None:
            self.dist.write_text(json.dumps(dist_data), encoding="utf-8")
        elif self.dist.exists():
            self.dist.unlink()

    def test_genuine_artifact_passes(self):
        self.write(self.data, dist_data=self.data)
        code, output = run_guard(self.public, self.dist, require=True)
        self.assertEqual(code, 0, output)
        self.assertIn("OK artifact consistent", output)

    def test_stale_generator_rejected(self):
        data = copy.deepcopy(self.data)
        data["provenance"]["generator"] = "scripts/import_philgeps.py v0.2.0"
        self.write(data)
        code, output = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)
        self.assertIn("generator", output)

    def test_status_contradiction_rejected(self):
        data = copy.deepcopy(self.data)
        data["provenance"]["status"] = "PASS"
        self.write(data)
        code, _ = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)

    def test_location_pass_mutation_rejected(self):
        """Zeroed count + PASS gate + complete headline must not slip through."""
        data = copy.deepcopy(self.data)
        location = data["location_context"]
        location["abc_unresolved_count"] = 0
        location["gate_status"] = "PASS"
        location["abc_total_php"] = location["abc_available_total_php"]
        location["abc_total_status"] = "complete"
        self.write(data)
        code, output = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)
        self.assertIn("independent audit", output)

    def test_city_unresolved_count_zeroed_rejected(self):
        data = copy.deepcopy(self.data)
        data["city_lgu"]["abc_unresolved_count"] = 0
        self.write(data)
        code, _ = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)

    def test_headline_published_while_gate_fail_rejected(self):
        data = copy.deepcopy(self.data)
        city = data["city_lgu"]
        city["abc_total_php"] = city["abc_available_total_php"]
        city["abc_total_status"] = "complete"
        self.write(data)
        code, _ = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)

    def test_forged_finding_evidence_rejected(self):
        data = copy.deepcopy(self.data)
        finding = next(f for f in data["city_lgu"]["reconciliation_findings"] if f.get("exact_match"))
        finding["evidence_values"]["left_line_signatures"] = ["garbage"]
        finding["evidence_values"]["right_line_signatures"] = ["garbage"]
        self.write(data)
        code, _ = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)

    def test_dist_mismatch_rejected(self):
        self.write(self.data, dist_data={"different": True})
        code, output = run_guard(self.public, self.dist)
        self.assertEqual(code, 2)
        self.assertIn("dist", output)


if __name__ == "__main__":
    unittest.main()
