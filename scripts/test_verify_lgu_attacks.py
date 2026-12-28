#!/usr/bin/env python3
"""Attack regression tests for scripts/verify_lgu_batac_independent.py (D32).

Runs the verifier as a subprocess against (a) the genuine committed artifact
(must PASS, exit 0) and (b) three forged fixtures (must FAIL, exit 2, with the
expected failing check named). Opt-in on real data:
  RISE_LGU_VERIFY_REAL=1 RISE_LGU_DATA_DIR=/tmp/batac-city-raw \
  RISE_BLGF_DATA_DIR=/tmp/blgf-raw python3 scripts/test_verify_lgu_attacks.py
Synthetic mode (no real data) always runs: it only checks that the attack
fixtures are well-formed; the verifier runs are skipped unless opted in.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERIFIER = ROOT / "scripts" / "verify_lgu_batac_independent.py"
ARTIFACT = ROOT / "rise-frontend/public/data/lgu-batac.json"
BLGF_ARTIFACT = ROOT / "rise-frontend/public/data/blgf-sre-batac.json"
MANIFEST = ROOT / "scripts" / "batac-city-source-manifest.json"

REAL = os.environ.get("RISE_LGU_VERIFY_REAL") == "1"
DATA_DIR = Path(os.environ.get("RISE_LGU_DATA_DIR", "/tmp/batac-city-raw"))
BLGF_DIR = Path(os.environ.get("RISE_BLGF_DATA_DIR", "/tmp/blgf-raw"))


def run_verifier(artifact, manifest=MANIFEST):
    return subprocess.run(
        [sys.executable, str(VERIFIER), "--data-dir", str(DATA_DIR),
         "--blgf-dir", str(BLGF_DIR), "--artifact", str(artifact),
         "--blgf-artifact", str(BLGF_ARTIFACT), "--manifest", str(manifest)],
        capture_output=True, text=True, timeout=280)


class TestAttackFixturesWellFormed(unittest.TestCase):
    """Always runs: the forged fixtures must differ from the genuine inputs."""

    def test_fixtures_differ(self):
        genuine = json.loads(ARTIFACT.read_text())
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            forged = json.loads(json.dumps(genuine))
            forged["fy2026"]["q1_actuals"]["nta_received_q1"] = 999999999.0
            self.assertNotEqual(forged["fy2026"]["q1_actuals"]["nta_received_q1"],
                                genuine["fy2026"]["q1_actuals"]["nta_received_q1"])
            manifest = json.loads(MANIFEST.read_text())
            forged_m = json.loads(json.dumps(manifest))
            forged_m["sources"][0]["sha256"] = "0" * 64
            self.assertNotEqual(forged_m["sources"][0]["sha256"], manifest["sources"][0]["sha256"])


@unittest.skipUnless(REAL, "real mode requires RISE_LGU_VERIFY_REAL=1 + data dirs")
class TestVerifierAttacks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (DATA_DIR / "batac-sre-q1-2026.xls").exists():
            raise SystemExit(f"real mode requested but {DATA_DIR} is unprovisioned")
        cls.td = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.td.name)
        genuine = json.loads(ARTIFACT.read_text())

        forged = json.loads(json.dumps(genuine))
        forged["fy2026"]["q1_actuals"]["nta_received_q1"] = 999999999.0
        cls.forged_value = cls.dir / "forged_value.json"
        cls.forged_value.write_text(json.dumps(forged))

        injected = json.loads(json.dumps(genuine))
        # inject a string taken from the SRE signature block (read generically:
        # the last rows of the converted SRE), not a hardcoded name
        import importlib.util
        spec = importlib.util.spec_from_file_location("v", VERIFIER)
        v = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(v)
        converted, _ = v.convert_xls(DATA_DIR / "batac-sre-q1-2026.xls", cls.dir / "conv")
        x = v.Xlsx(converted)
        g = x.grid("sre_report")
        max_row = max((r for r, _ in g), default=0)
        blocked, _ = v.collect_signature_strings(g, max_row)
        x.close()
        if not blocked:
            raise SystemExit("no signature strings detected — attack fixture impossible")
        injected["provenance"]["caveats"].append(blocked[0])
        cls.injected = cls.dir / "injected.json"
        cls.injected.write_text(json.dumps(injected))

        manifest = json.loads(MANIFEST.read_text())
        manifest["sources"][0]["sha256"] = "0" * 64
        cls.forged_manifest = cls.dir / "forged_manifest.json"
        cls.forged_manifest.write_text(json.dumps(manifest))

    @classmethod
    def tearDownClass(cls):
        cls.td.cleanup()

    def test_genuine_artifact_passes(self):
        proc = run_verifier(ARTIFACT)
        self.assertEqual(proc.returncode, 0, proc.stderr[-600:])

    def test_forged_value_fails(self):
        proc = run_verifier(self.forged_value)
        self.assertEqual(proc.returncode, 2, proc.stderr[-600:])
        self.assertIn("artifact:fy2026.q1.nta_received", proc.stderr)

    def test_forged_pin_fails(self):
        proc = run_verifier(ARTIFACT, manifest=self.forged_manifest)
        self.assertEqual(proc.returncode, 2, proc.stderr[-600:])
        self.assertIn("pin:sre_q1_2026", proc.stderr)

    def test_signatory_injection_fails(self):
        proc = run_verifier(self.injected)
        self.assertEqual(proc.returncode, 2, proc.stderr[-600:])
        self.assertIn("hygiene:no_signature_strings_in_artifact", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
