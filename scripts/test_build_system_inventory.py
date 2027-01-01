#!/usr/bin/env python3
"""Tests for scripts/build_system_inventory.py (D37 system inventory).

Synthetic tests always run (fixture repo tree in a tmpdir). Real-mode tests are
opt-in and scan the actual repository:
  RISE_INVENTORY_REAL=1 python3 scripts/test_build_system_inventory.py -v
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
GEN = ROOT / "scripts" / "build_system_inventory.py"

REAL = os.environ.get("RISE_INVENTORY_REAL") == "1"


def make_fixture_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "rise-frontend" / "public" / "data").mkdir(parents=True)
    (repo / "rise-frontend" / "src").mkdir(parents=True)
    (repo / "docs").mkdir(parents=True)

    (repo / "scripts" / "import_x.py").write_text(
        '"""import_x.py v1.2.3 — fixture adapter."""\nGENERATOR = "import_x.py v1.2.3"\n'
        'import os\nGATE = os.environ.get("RISE_X_REAL")\n')
    (repo / "scripts" / "verify_y.py").write_text(
        '"""verify_y.py v0.1.0 — fixture verifier."""\n')
    (repo / "scripts" / "test_z.py").write_text(
        '"""tests"""\nimport os, unittest\nREAL = os.environ.get("RISE_Z_REAL") == "1"\n'
        '@unittest.skipUnless(REAL, "real")\nclass T(unittest.TestCase):\n    pass\n')
    (repo / "scripts" / "x-source-manifest.json").write_text(json.dumps({
        "manifest_version": 1, "documents": [{"key": "a"}, {"key": "b"}]}))
    (repo / "rise-frontend" / "public" / "data" / "art.json").write_text(json.dumps({
        "artifact": "fixture", "generator": "import_x.py v1.2.3", "status": "REVIEW"}))
    (repo / "rise-frontend" / "public" / "data" / "art2.json").write_text(json.dumps({
        "provenance": {"generator": "g", "status": "PASS"}}))
    (repo / "rise-frontend" / "src" / "App.tsx").write_text(
        'const x = (\n<Routes>\n<Route path="/" element={<Layout />} />\n'
        '<Route path="budget" element={<ErrorBoundary>\n<RealBudgetPage />\n</ErrorBoundary>} />\n'
        '<Route path="errata" element={<ErrataPage />} />\n</Routes>\n);\n')
    return repo


def run_gen(repo: Path, out: Path, extra=None):
    args = [sys.executable, str(GEN), "--repo-root", str(repo), "--out", str(out),
            "--generated-utc", "2026-12-28T00:00:00Z"]
    if extra:
        args += extra
    proc = subprocess.run(args, capture_output=True, text=True)
    artifact = json.loads(out.read_text()) if out.exists() else None
    return proc, artifact


class TestSynthetic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_full_inventory(self):
        repo = make_fixture_repo(self.dir)
        out = self.dir / "inv.json"
        proc, a = run_gen(repo, out)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(a["generated_utc"], "2026-12-28T00:00:00Z")
        self.assertEqual(a["gaps"], [])
        # scripts: kinds, versions, roles, env gates
        by_path = {s["path"]: s for s in a["scripts"]}
        imp = by_path["scripts/import_x.py"]
        self.assertEqual(imp["kind"], "ingestion_adapter")
        self.assertEqual(imp["version"], "1.2.3")
        self.assertEqual(imp["opt_in_env_gates"], ["RISE_X_REAL"])
        ver = by_path["scripts/verify_y.py"]
        self.assertEqual(ver["kind"], "independent_verifier")
        self.assertEqual(ver["version"], "0.1.0")
        tst = by_path["scripts/test_z.py"]
        self.assertEqual(tst["kind"], "test_suite")
        self.assertEqual(tst["opt_in_env_gates"], ["RISE_Z_REAL"])
        # manifests
        self.assertEqual(len(a["manifests"]), 1)
        self.assertEqual(a["manifests"][0]["pinned_items"], 2)
        self.assertEqual(a["manifests"][0]["item_keys"], ["a", "b"])
        self.assertEqual(len(a["manifests"][0]["sha256"]), 64)
        # artifacts: status lookup order (top-level, then provenance)
        arts = {x["path"]: x for x in a["artifacts"]}
        self.assertEqual(arts["rise-frontend/public/data/art.json"]["status"], "REVIEW")
        self.assertEqual(arts["rise-frontend/public/data/art2.json"]["status"], "PASS")
        self.assertEqual(arts["rise-frontend/public/data/art.json"]["generator"], "import_x.py v1.2.3")
        # routes: ErrorBoundary-wrapped and plain
        routes = {r["path"]: r["element"] for r in a["ui_routes"]}
        self.assertEqual(routes["/"], "Layout")
        self.assertEqual(routes["budget"], "RealBudgetPage")
        self.assertEqual(routes["errata"], "ErrataPage")
        # test suites
        self.assertEqual(len(a["test_suites"]), 1)
        self.assertTrue(a["test_suites"][0]["has_real_mode"])
        # counts consistent
        c = a["counts"]
        self.assertEqual(c["scripts"], len(a["scripts"]))
        self.assertEqual(c["artifacts"], len(a["artifacts"]))

    def test_missing_categories_fail_closed(self):
        repo = self.dir / "empty-repo"
        repo.mkdir()
        out = self.dir / "inv.json"
        proc, a = run_gen(repo, out)
        self.assertEqual(proc.returncode, 2)
        self.assertIsNotNone(a)
        self.assertEqual(len(a["gaps"]), len(["scripts", "manifests", "artifacts", "ui_routes", "test_suites"]))
        for g in a["gaps"]:
            self.assertIn(":", g)

    def test_unreadable_artifact_recorded_as_gap(self):
        repo = make_fixture_repo(self.dir)
        (repo / "rise-frontend" / "public" / "data" / "art.json").write_text("{bad json")
        out = self.dir / "inv.json"
        proc, a = run_gen(repo, out)
        self.assertEqual(proc.returncode, 2)
        self.assertTrue(any("art.json" in g for g in a["gaps"]))
        # the readable artifact still appears
        paths = [x["path"] for x in a["artifacts"]]
        self.assertIn("rise-frontend/public/data/art2.json", paths)


@unittest.skipUnless(REAL, "real mode requires RISE_INVENTORY_REAL=1 (scans the actual repo)")
class TestRealMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "inv.json"
        cls.proc = subprocess.run(
            [sys.executable, str(GEN), "--repo-root", str(ROOT), "--out", str(cls.out),
             "--generated-utc", "2026-12-28T00:00:00Z"],
            capture_output=True, text=True, cwd=ROOT)
        cls.a = json.loads(cls.out.read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_no_gaps_and_exit_zero(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        self.assertEqual(self.a["gaps"], [])

    def test_known_scripts_present(self):
        paths = {s["path"] for s in self.a["scripts"]}
        for expected in ("scripts/import_dbm_nta.py", "scripts/import_blgf_sre.py",
                         "scripts/import_philgeps.py", "scripts/verify_philgeps_independent.py",
                         "scripts/verify_lgu_batac_independent.py", "scripts/build_errata_queue.py",
                         "scripts/build_system_inventory.py", "scripts/import_mphilgeps.py",
                         "scripts/verify_mphilgeps_independent.py"):
            self.assertIn(expected, paths)
        by_path = {s["path"]: s for s in self.a["scripts"]}
        self.assertEqual(by_path["scripts/import_dbm_nta.py"]["version"], "0.10.0")
        self.assertEqual(by_path["scripts/import_blgf_sre.py"]["version"], "0.2.0")
        self.assertEqual(by_path["scripts/build_errata_queue.py"]["version"], "0.3.0")
        self.assertEqual(by_path["scripts/import_batac_portal.py"]["version"], "0.2.0")
        self.assertEqual(by_path["scripts/import_lgu_batac.py"]["version"], "0.2.0")
        self.assertEqual(by_path["scripts/import_lgu_batac.py"]["kind"], "ingestion_adapter")
        self.assertEqual(by_path["scripts/reprovision_sources.py"]["version"], "0.2.0")
        self.assertEqual(by_path["scripts/reprovision_sources.py"]["kind"], "source_acquisition")
        self.assertEqual(by_path["scripts/import_mphilgeps.py"]["version"], "0.2.0")
        self.assertEqual(by_path["scripts/import_mphilgeps.py"]["kind"], "ingestion_adapter")
        self.assertEqual(by_path["scripts/verify_mphilgeps_independent.py"]["version"], "0.1.0")
        self.assertEqual(by_path["scripts/verify_mphilgeps_independent.py"]["kind"], "independent_verifier")
        self.assertEqual(by_path["scripts/verify_dbm_nta_independent.py"]["version"], "0.4.0")
        self.assertEqual(by_path["scripts/verify_dbm_nta_independent.py"]["kind"], "independent_verifier")

    def test_known_artifacts_present_with_statuses(self):
        arts = {x["path"].split("/")[-1]: x for x in self.a["artifacts"]}
        for name in ("dbm-nta-regional.json", "blgf-sre-batac.json", "philgeps-batac.json",
                     "lgu-batac.json", "errata-queue.json", "gaa-fy2026.json",
                     "batac-portal-awards.json", "gaa-fy2025.json", "mphilgeps-batac.json"):
            self.assertIn(name, arts)
            self.assertEqual(len(arts[name]["sha256"]), 64, name)
        self.assertEqual(arts["dbm-nta-regional.json"]["status"], "REVIEW")
        self.assertEqual(arts["blgf-sre-batac.json"]["status"], "FAIL")
        self.assertEqual(arts["philgeps-batac.json"]["status"], "FAIL")
        self.assertEqual(arts["lgu-batac.json"]["status"], "PASS")
        self.assertEqual(arts["mphilgeps-batac.json"]["status"], "REVIEW")

    def test_known_routes_present(self):
        routes = {r["path"]: r["element"] for r in self.a["ui_routes"]}
        self.assertEqual(routes.get("budget"), "RealBudgetPage")
        self.assertEqual(routes.get("procurement"), "RealProcurementPage")
        self.assertEqual(routes.get("errata"), "ErrataPage")
        self.assertEqual(routes.get("nta"), "NtaChainPage")
        self.assertEqual(routes.get("blgf"), "BlgfSrePage")
        self.assertEqual(routes.get("mphilgeps"), "MphilgepsPage")
        self.assertEqual(routes.get("portal-awards"), "PortalAwardsPage")

    def test_known_manifests_present(self):
        names = {m["path"].split("/")[-1] for m in self.a["manifests"]}
        for expected in ("dbm-nta-source-manifest.json", "blgf-sre-source-manifest.json",
                         "philgeps-source-manifest.json", "batac-city-source-manifest.json",
                         "batac-portal-source-manifest.json", "mphilgeps-source-manifest.json",
                         "errata-declared-entries.json"):
            self.assertIn(expected, names)
        dbm = next(m for m in self.a["manifests"] if m["path"].endswith("dbm-nta-source-manifest.json"))
        self.assertEqual(dbm["pinned_items"], 13)  # 13 LBM documents pinned (D35: 7; D44: +LBM 85; D45: +LBM 82, 82-A; D46: +LBM 80; D48: +LBM 80-A; D49: +LBM 78-A)
        portal = next(m for m in self.a["manifests"] if m["path"].endswith("batac-portal-source-manifest.json"))
        self.assertEqual(portal["pinned_items"], 12)  # 6 PDFs + 6 WP-JSON companions (manifest v2, D38)
        self.assertEqual(portal["manifest_version"], 2)
        decl = next(m for m in self.a["manifests"] if m["path"].endswith("errata-declared-entries.json"))
        self.assertEqual(decl["pinned_items"], 6)  # 5 (D36) + 1 WP-JSON drift entry (D38)
        mphil = next(m for m in self.a["manifests"] if m["path"].endswith("mphilgeps-source-manifest.json"))
        self.assertEqual(mphil["manifest_version"], 2)  # v2 adds header_line_sha256 pin (D41)
        self.assertEqual(mphil["pinned_items"], 1)  # single 2026-Q3 extract CSV

    def test_test_suites_have_gates_documented(self):
        suites = {s["path"].split("/")[-1]: s for s in self.a["test_suites"]}
        self.assertIn("test_import_dbm_nta.py", suites)
        self.assertIn("RISE_DBM_NTA_REAL", suites["test_import_dbm_nta.py"]["opt_in_env_gates"])
        self.assertIn("test_build_errata_queue.py", suites)
        self.assertIn("RISE_ERRATA_REAL", suites["test_build_errata_queue.py"]["opt_in_env_gates"])
        self.assertIn("test_import_mphilgeps.py", suites)
        self.assertIn("RISE_MPHILGEPS_REAL", suites["test_import_mphilgeps.py"]["opt_in_env_gates"])
        self.assertIn("test_verify_mphilgeps_attacks.py", suites)
        self.assertIn("RISE_MPHILGEPS_REAL", suites["test_verify_mphilgeps_attacks.py"]["opt_in_env_gates"])
        self.assertIn("test_mobile_nav_smoke.py", suites)
        self.assertIn("test_verify_dbm_nta_attacks.py", suites)
        self.assertIn("RISE_DBM_NTA_REAL", suites["test_verify_dbm_nta_attacks.py"]["opt_in_env_gates"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
