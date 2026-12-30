#!/usr/bin/env python3
"""Adversarial attacks against scripts/verify_mphilgeps_independent.py (D41).

Every attack must make the verifier FAIL (exit 2); the genuine pair must PASS
(exit 0). Synthetic attacks always run (small invented fixtures, fast).
Real-mode attacks are opt-in and run against the genuine pinned extract:
  RISE_MPHILGEPS_REAL=1 RISE_MPHILGEPS_DATA_DIR=/tmp/mphilgeps-raw \
      python3 scripts/test_verify_mphilgeps_attacks.py -v

Attack classes:
  synthetic: tampered artifact counts, tampered selected-row field, tampered
             status vocabulary claim, truncated CSV (pin mismatch), header
             deviation, near-match PE removal — each on invented fixtures.
  real:      genuine artifact+data PASS; artifact rows_total tampered FAIL;
             artifact selected-row field tampered FAIL.
"""
from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = ROOT / "scripts" / "verify_mphilgeps_independent.py"
ADAPTER = ROOT / "scripts" / "import_mphilgeps.py"

_spec = importlib.util.spec_from_file_location("import_mphilgeps", ADAPTER)
mp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mp)

REAL = os.environ.get("RISE_MPHILGEPS_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_MPHILGEPS_DATA_DIR", "/tmp/mphilgeps-raw"))
COMMITTED_ARTIFACT = ROOT / "rise-frontend" / "public" / "data" / "mphilgeps-batac.json"
MANIFEST = ROOT / "scripts" / "mphilgeps-source-manifest.json"

if REAL and not (DATA_DIR / json.loads(MANIFEST.read_text())["sources"][0]["file"]).exists():
    raise SystemExit(f"RISE_MPHILGEPS_REAL=1 but pinned extract missing in {DATA_DIR}")


def run_verifier(artifact: Path, data_dir: Path, manifest: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(VERIFIER), "--artifact", str(artifact),
         "--data-dir", str(data_dir), "--manifest", str(manifest)],
        capture_output=True, text=True, cwd=ROOT)


def make_row(**overrides):
    row = [""] * len(mp.MPHILGEPS_SCHEMA_V1)
    row[0] = "ACME NATIONAL AGENCY - SAMPLE BRANCH"
    row[3] = "Sample City"
    row[7] = "12345"
    row[8] = "Procurement of test items"
    row[14] = "1000000.00"
    row[19] = "Single Lot"
    row[21] = "Test item alpha"
    row[25] = "100000.00"
    row[26] = "Closed"
    row[33] = "900000.00"
    for k, v in overrides.items():
        row[int(k)] = v
    return row


def write_csv(path: Path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(list(mp.MPHILGEPS_SCHEMA_V1))
        w.writerows(rows)


def build_fixture(tmp: Path, rows, tamper_artifact=None):
    """Build a fixture CSV + manifest + producer-emitted artifact.
    Returns (artifact_path, data_dir, manifest_path)."""
    csv_path = tmp / "fixture.csv"
    write_csv(csv_path, rows)
    data = csv_path.read_bytes()
    manifest = {
        "manifest_version": 2, "description": "fixture",
        "sources": [{
            "key": "fixture", "period": "2026-Q3", "system": "mPhilGEPS",
            "file": "fixture.csv", "id": "x", "url": "https://example.test/x",
            "download_url": "https://example.test/x", "server_filename": "F.csv",
            "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data),
            "header_line_sha256": hashlib.sha256(data.split(b"\n")[0]).hexdigest(),
            "schema": "mphilgeps-schema-v1-positional", "retrieved_utc": "2026-12-30",
            "rows_total_observed": len(rows),
        }],
    }
    mpath = tmp / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    artifact = tmp / "artifact.json"
    rc = mp.main(["--data-dir", str(tmp), "--manifest", str(mpath), "--out", str(artifact)])
    assert rc in (0, 2), f"fixture emission failed rc={rc}"
    if tamper_artifact:
        a = json.loads(artifact.read_text())
        tamper_artifact(a)
        artifact.write_text(json.dumps(a, indent=1))
    return artifact, tmp, mpath


class TestSyntheticAttacks(unittest.TestCase):
    def test_genuine_fixture_passes(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rows = [make_row(**{"0": "CITY OF BATAC, ILOCOS NORTE", "3": "Batac"})]
            artifact, data_dir, mpath = build_fixture(tmp, rows)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_tampered_rows_total_fails(self):
        def tamper(a):
            a["documents"]["fixture"]["rows_total"] += 1
        with tempfile.TemporaryDirectory() as td:
            artifact, data_dir, mpath = build_fixture(Path(td), [make_row()], tamper)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("FAIL", proc.stdout)

    def test_tampered_status_counts_fail(self):
        def tamper(a):
            a["documents"]["fixture"]["status_counts"]["closed"] += 1
        with tempfile.TemporaryDirectory() as td:
            artifact, data_dir, mpath = build_fixture(Path(td), [make_row()], tamper)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)

    def test_tampered_selected_row_field_fails(self):
        def tamper(a):
            a["documents"]["fixture"]["selected_rows"][0]["title"] = "TAMPERED TITLE"
        with tempfile.TemporaryDirectory() as td:
            rows = [make_row(**{"0": "CITY OF BATAC, ILOCOS NORTE", "3": "Batac"})]
            artifact, data_dir, mpath = build_fixture(Path(td), rows, tamper)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("selected_fields", proc.stdout)

    def test_tampered_scope_count_fails(self):
        def tamper(a):
            a["documents"]["fixture"]["scope"]["location"]["rows"] = 99
        with tempfile.TemporaryDirectory() as td:
            rows = [make_row(**{"3": "Batac"})]
            artifact, data_dir, mpath = build_fixture(Path(td), rows, tamper)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)

    def test_removed_near_match_observation_fails(self):
        def tamper(a):
            a["documents"]["fixture"]["near_match_pe_observations"]["pe_counts"] = {}
        with tempfile.TemporaryDirectory() as td:
            rows = [make_row(**{"0": "PHILIPPINE RICE RESEARCH INSTITUTE - BATAC BRANCH STATION",
                                "3": "Batac"})]
            artifact, data_dir, mpath = build_fixture(Path(td), rows, tamper)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)

    def test_truncated_csv_pin_mismatch_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rows = [make_row() for _ in range(5)]
            artifact, data_dir, mpath = build_fixture(tmp, rows)
            # truncate the CSV after emission -> pin mismatch
            csv_path = tmp / "fixture.csv"
            csv_path.write_bytes(csv_path.read_bytes()[: len(csv_path.read_bytes()) // 2])
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("pin", proc.stdout.lower())

    def test_header_deviation_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            rows = [make_row()]
            artifact, data_dir, mpath = build_fixture(tmp, rows)
            # rename a header column in the CSV (keeping row data intact)
            csv_path = tmp / "fixture.csv"
            lines = csv_path.read_text().splitlines()
            header = next(csv.reader([lines[0]]))
            header[8] = "Notice Title TAMPERED"
            import io
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(header)
            lines[0] = buf.getvalue().rstrip("\n")
            csv_path.write_text("\n".join(lines) + "\n")
            # re-pin the file hash so ONLY the header structure check can catch it
            m = json.loads(mpath.read_text())
            data = csv_path.read_bytes()
            m["sources"][0]["sha256"] = hashlib.sha256(data).hexdigest()
            m["sources"][0]["bytes"] = len(data)
            m["sources"][0]["header_line_sha256"] = hashlib.sha256(data.split(b"\n")[0]).hexdigest()
            mpath.write_text(json.dumps(m))
            # also re-pin inside the artifact provenance so the pin checks pass
            a = json.loads(artifact.read_text())
            a["provenance"]["sources"][0]["sha256"] = m["sources"][0]["sha256"]
            a["provenance"]["sources"][0]["bytes"] = m["sources"][0]["bytes"]
            a["documents"]["fixture"]["source"]["sha256"] = m["sources"][0]["sha256"]
            a["documents"]["fixture"]["source"]["bytes"] = m["sources"][0]["bytes"]
            a["documents"]["fixture"]["source"]["header_line_sha256"] = m["sources"][0]["header_line_sha256"]
            artifact.write_text(json.dumps(a, indent=1))
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("header:structure", proc.stdout)

    def test_null_marker_count_tamper_fails(self):
        def tamper(a):
            a["documents"]["fixture"]["null_marker_cells_observation"]["count"] = 99
        with tempfile.TemporaryDirectory() as td:
            rows = [make_row(**{"14": "NULL"})]
            artifact, data_dir, mpath = build_fixture(Path(td), rows, tamper)
            proc = run_verifier(artifact, data_dir, mpath)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("null_marker", proc.stdout)


@unittest.skipUnless(REAL, "real mode requires RISE_MPHILGEPS_REAL=1 + RISE_MPHILGEPS_DATA_DIR")
class TestRealAttacks(unittest.TestCase):
    def test_genuine_pair_passes(self):
        proc = run_verifier(COMMITTED_ARTIFACT, DATA_DIR, MANIFEST)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("VERDICT: PASS", proc.stdout)

    def test_tampered_real_artifact_rows_total_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tampered = Path(td) / "tampered.json"
            a = json.loads(COMMITTED_ARTIFACT.read_text())
            a["documents"]["mphilgeps-2026-q3"]["rows_total"] += 1
            tampered.write_text(json.dumps(a, indent=1))
            proc = run_verifier(tampered, DATA_DIR, MANIFEST)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("rows:total", proc.stdout)

    def test_tampered_real_artifact_selected_row_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tampered = Path(td) / "tampered.json"
            a = json.loads(COMMITTED_ARTIFACT.read_text())
            a["documents"]["mphilgeps-2026-q3"]["selected_rows"][0]["pe"] = "TAMPERED PE"
            tampered.write_text(json.dumps(a, indent=1))
            proc = run_verifier(tampered, DATA_DIR, MANIFEST)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("selected_fields", proc.stdout)

    def test_tampered_real_artifact_status_claim_fails(self):
        with tempfile.TemporaryDirectory() as td:
            tampered = Path(td) / "tampered.json"
            a = json.loads(COMMITTED_ARTIFACT.read_text())
            a["status"] = "PASS"  # claim completeness on an empty-scope artifact
            tampered.write_text(json.dumps(a, indent=1))
            proc = run_verifier(tampered, DATA_DIR, MANIFEST)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("artifact:status_form", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
