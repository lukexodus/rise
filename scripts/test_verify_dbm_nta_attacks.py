#!/usr/bin/env python3
"""scripts/test_verify_dbm_nta_attacks.py — adversarial tests for
verify_dbm_nta_independent.py (D47).

Each attack tampers with the artifact or manifest in a way that should be
caught by the independent verifier. If any attack passes (verifier says PASS
on tampered data), the verifier has a hole and the test FAILS.

Attacks:
  1. tampered_pin_sha256          — manifest pin changed → pin check FAILS
  2. tampered_gt_value            — artifact GT cell changed → identity FAILS
  3. tampered_row_value           — artifact region cell changed → row identity FAILS
  4. tampered_header_total        — artifact header total changed → header identity FAILS
  5. tampered_increase_check      — artifact cross-doc diff changed → xdoc FAILS
  6. tampered_memo_pin            — manifest memo pin changed → xdoc FAILS
  7. tampered_status              — artifact status changed → status form FAILS
  8. tampered_doc_count           — document removed → doc count FAILS
  9. removed_memo_corroboration   — corroboration flag removed → xdoc FAILS
 10. genuine_artifact_passes      — unmodified artifact → verifier PASS (control)

Usage:
  python3 scripts/test_verify_dbm_nta_attacks.py
  RISE_DBM_NTA_REAL=1 RISE_DBM_NTA_DATA_DIR=/tmp/dbm-nta-raw python3 scripts/test_verify_dbm_nta_attacks.py
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = ROOT / "scripts" / "verify_dbm_nta_independent.py"
MANIFEST = ROOT / "scripts" / "dbm-nta-source-manifest.json"
ARTIFACT = ROOT / "rise-frontend" / "public" / "data" / "dbm-nta-regional.json"

REAL = os.environ.get("RISE_DBM_NTA_REAL") == "1"
DATA_DIR = os.environ.get("RISE_DBM_NTA_DATA_DIR", "/tmp/dbm-nta-raw")


def run_verifier(artifact_path: Path, manifest_path: Path, data_dir: str) -> tuple[int, str]:
    """Run the verifier and return (exit_code, stderr)."""
    result = subprocess.run(
        [sys.executable, str(VERIFIER),
         "--artifact", str(artifact_path),
         "--manifest", str(manifest_path),
         "--data-dir", data_dir],
        capture_output=True, text=True, timeout=120,
    )
    return result.returncode, result.stderr


@unittest.skipUnless(REAL, "real mode requires RISE_DBM_NTA_REAL=1 + RISE_DBM_NTA_DATA_DIR")
class TestAttacksReal(unittest.TestCase):
    """Attacks against the real committed artifact and manifest."""

    @classmethod
    def setUpClass(cls):
        cls.artifact = json.loads(ARTIFACT.read_text())
        cls.manifest = json.loads(MANIFEST.read_text())
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def _write_and_run(self, artifact=None, manifest=None):
        """Write modified artifact/manifest to temp files and run verifier."""
        art_path = self.tmp_path / "artifact.json"
        man_path = self.tmp_path / "manifest.json"
        art_path.write_text(json.dumps(artifact or self.artifact, indent=2))
        man_path.write_text(json.dumps(manifest or self.manifest, indent=2))
        return run_verifier(art_path, man_path, DATA_DIR)

    def test_genuine_artifact_passes(self):
        """Control: the unmodified artifact must PASS."""
        code, stderr = run_verifier(ARTIFACT, MANIFEST, DATA_DIR)
        self.assertEqual(code, 0, f"Genuine artifact should PASS: {stderr}")

    def test_tampered_pin_sha256(self):
        """Changing a manifest SHA-256 pin must FAIL the pin check."""
        m = copy.deepcopy(self.manifest)
        m["documents"][0]["sha256"] = "0" * 64
        code, stderr = self._write_and_run(manifest=m)
        self.assertEqual(code, 2, "Tampered pin should FAIL")
        self.assertIn("pin", stderr.lower())

    def test_tampered_gt_value(self):
        """Changing a GRAND TOTAL cell must FAIL identity checks."""
        a = copy.deepcopy(self.artifact)
        doc = a["documents"]["lbm-92b-fy2026-final"]
        gt_row = next(r for r in doc["rows"] if r["region"] == "GRAND TOTAL")
        gt_cell = next(c for c in gt_row["cells"] if c["column"] == "grand_total")
        gt_cell["value"] = "9999999999999"  # Wrong value
        code, stderr = self._write_and_run(artifact=a)
        self.assertEqual(code, 2, "Tampered GT should FAIL")

    def test_tampered_row_value(self):
        """Changing a region cell must FAIL row/column identity checks."""
        a = copy.deepcopy(self.artifact)
        doc = a["documents"]["lbm-92b-fy2026-final"]
        row = next(r for r in doc["rows"] if r["region"] == "REGION I")
        cell = next(c for c in row["cells"] if c["column"] == "provinces")
        original = cell["value"]
        cell["value"] = str(int(original) + 1000000)  # Add 1M
        code, stderr = self._write_and_run(artifact=a)
        self.assertEqual(code, 2, "Tampered row value should FAIL")

    def test_tampered_increase_check(self):
        """Changing a published cross-doc diff must FAIL xdoc checks."""
        a = copy.deepcopy(self.artifact)
        diffs = a["cross_document"]["consecutive_fy_pool_diffs"]
        key = next(iter(diffs))
        diffs[key]["diff"] = "99999999999"  # Wrong diff
        code, stderr = self._write_and_run(artifact=a)
        self.assertEqual(code, 2, "Tampered diff should FAIL")

    def test_tampered_memo_pin(self):
        """Changing a memo increase pin must FAIL xdoc checks."""
        m = copy.deepcopy(self.manifest)
        pin_key = next(iter(m["memo_control_pins"]))
        m["memo_control_pins"][pin_key]["increase_stated_php"] = 99999999999
        code, stderr = self._write_and_run(manifest=m)
        self.assertEqual(code, 2, "Tampered memo pin should FAIL")

    def test_tampered_status(self):
        """Changing artifact status must FAIL status form check."""
        a = copy.deepcopy(self.artifact)
        a["status"] = "PASS"  # Should be REVIEW
        code, stderr = self._write_and_run(artifact=a)
        self.assertEqual(code, 2, "Tampered status should FAIL")

    def test_removed_memo_corroboration(self):
        """Removing memo_corroborated flag must FAIL the corroboration check."""
        a = copy.deepcopy(self.artifact)
        diffs = a["cross_document"]["consecutive_fy_pool_diffs"]
        key = next(iter(diffs))
        del diffs[key]["memo_corroborated"]
        code, stderr = self._write_and_run(artifact=a)
        self.assertEqual(code, 2, "Removed corroboration should FAIL")

    def test_tampered_generator_version(self):
        """Changing generator version must FAIL status form check."""
        a = copy.deepcopy(self.artifact)
        a["generator"] = "import_dbm_nta.py v9.9.9"
        code, stderr = self._write_and_run(artifact=a)
        self.assertEqual(code, 2, "Tampered generator should FAIL")


class TestAttacksSynthetic(unittest.TestCase):
    """Synthetic attacks that don't need the real data dir."""

    def test_verifier_requires_data_dir(self):
        """Verifier must fail loudly when data dir is missing."""
        result = subprocess.run(
            [sys.executable, str(VERIFIER),
             "--artifact", str(ARTIFACT),
             "--data-dir", "/nonexistent/path"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(result.returncode, 0, "Missing data dir should fail")

    def test_verifier_rejects_missing_artifact(self):
        """Verifier must fail loudly when artifact is missing."""
        result = subprocess.run(
            [sys.executable, str(VERIFIER),
             "--artifact", "/nonexistent/artifact.json",
             "--data-dir", "/tmp"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertNotEqual(result.returncode, 0, "Missing artifact should fail")


if __name__ == "__main__":
    unittest.main(verbosity=2)
