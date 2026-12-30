#!/usr/bin/env python3
"""Tests for scripts/reprovision_sources.py (D37/D38 re-provisioning tool).

Synthetic tests always run: fixture manifests in a tmpdir + file:// URLs, so no
network is touched. Real-mode test is opt-in and fetches one small pinned
source over the network:
  RISE_REPROVISION_REAL=1 python3 scripts/test_reprovision_sources.py -v
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEN = ROOT / "scripts" / "reprovision_sources.py"

REAL = os.environ.get("RISE_REPROVISION_REAL") == "1"


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def write_manifest(scripts_dir: Path, name: str, coll: str, docs: list[dict],
                   url_f="url", file_f="file", sha_f="sha256", bytes_f="bytes"):
    mapped = []
    for d in docs:
        m = {"key": d["key"], url_f: d["url"], file_f: d["file"],
             sha_f: d["sha"], bytes_f: d["bytes"]}
        mapped.append(m)
    (scripts_dir / name).write_text(json.dumps({"manifest_version": 1, coll: mapped}))


def run_gen(scripts_dir: Path, data_root: Path, extra=None):
    args = [sys.executable, str(GEN), "--scripts-dir", str(scripts_dir),
            "--data-root", str(data_root)]
    if extra:
        args += extra
    proc = subprocess.run(args, capture_output=True, text=True)
    return proc


class TestSynthetic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.scripts = self.dir / "scripts"
        self.scripts.mkdir()
        self.data = self.dir / "data"
        # two payload files with known content
        self.payload_a = self.dir / "a.bin"
        self.payload_a.write_bytes(b"alpha-payload-12345")
        self.payload_b = self.dir / "b.bin"
        self.payload_b.write_bytes(b"beta-payload-67890")
        self.sha_a = sha256_file(self.payload_a)
        self.sha_b = sha256_file(self.payload_b)

    def make_dbm_manifest(self):
        write_manifest(
            self.scripts, "dbm-nta-source-manifest.json", "documents",
            [{"key": "doc-a", "url": self.payload_a.as_uri(), "file": "a.bin",
              "sha": self.sha_a, "bytes": self.payload_a.stat().st_size},
             {"key": "doc-b", "url": self.payload_b.as_uri(), "file": "b.bin",
              "sha": self.sha_b, "bytes": self.payload_b.stat().st_size}],
            url_f="pdf_url")

    def test_happy_path_fetch_and_pin_verify(self):
        self.make_dbm_manifest()
        report = self.dir / "report.json"
        proc = run_gen(self.scripts, self.data,
                       ["--only", "dbm-nta", "--report", str(report)])
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertEqual((self.data / "dbm-nta-raw" / "a.bin").read_bytes(),
                         self.payload_a.read_bytes())
        self.assertEqual((self.data / "dbm-nta-raw" / "b.bin").read_bytes(),
                         self.payload_b.read_bytes())
        rep = json.loads(report.read_text())
        self.assertEqual(rep["summary"], {"requested": 2, "ok": 2, "failed": 0})
        self.assertTrue(all(f["status"] == "ok" for f in rep["files"]))
        self.assertEqual(rep["files"][0]["actual_sha256"], self.sha_a)

    def test_hash_mismatch_discards_file_and_fails_closed(self):
        self.make_dbm_manifest()
        # corrupt the pin for doc-b
        mpath = self.scripts / "dbm-nta-source-manifest.json"
        m = json.loads(mpath.read_text())
        m["documents"][1]["sha256"] = "0" * 64
        mpath.write_text(json.dumps(m))
        proc = run_gen(self.scripts, self.data, ["--only", "dbm-nta"])
        self.assertEqual(proc.returncode, 2)
        # doc-a landed, doc-b did NOT (discarded, not left in the data dir)
        self.assertTrue((self.data / "dbm-nta-raw" / "a.bin").exists())
        self.assertFalse((self.data / "dbm-nta-raw" / "b.bin").exists())
        self.assertFalse(list((self.data / "dbm-nta-raw").glob("*.part")))
        self.assertIn("MISMATCH", proc.stdout)

    def test_missing_pin_field_fails_closed(self):
        write_manifest(
            self.scripts, "dbm-nta-source-manifest.json", "documents",
            [{"key": "doc-a", "url": self.payload_a.as_uri(), "file": "a.bin",
              "sha": "", "bytes": 1}], url_f="pdf_url")
        proc = run_gen(self.scripts, self.data, ["--only", "dbm-nta"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("FAIL-CLOSED", proc.stderr)

    def test_missing_manifest_fails_closed(self):
        # no manifests at all, no --only -> every provider missing
        proc = run_gen(self.scripts, self.data, [])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("FAIL-CLOSED", proc.stderr)

    def test_verify_only_mode(self):
        self.make_dbm_manifest()
        # pre-place a correct file and a wrong file
        d = self.data / "dbm-nta-raw"
        d.mkdir(parents=True)
        (d / "a.bin").write_bytes(self.payload_a.read_bytes())
        (d / "b.bin").write_bytes(b"tampered")
        proc = run_gen(self.scripts, self.data, ["--only", "dbm-nta", "--verify-only"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("MISMATCH", proc.stdout)
        # fix b.bin -> all ok
        (d / "b.bin").write_bytes(self.payload_b.read_bytes())
        proc = run_gen(self.scripts, self.data, ["--only", "dbm-nta", "--verify-only"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # remove a.bin -> missing fails closed
        (d / "a.bin").unlink()
        proc = run_gen(self.scripts, self.data, ["--only", "dbm-nta", "--verify-only"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("missing", proc.stdout)

    def test_blgf_host_routing(self):
        # a batac-city manifest doc whose URL is on blgf.gov.ph must land in blgf-raw
        write_manifest(
            self.scripts, "batac-city-source-manifest.json", "sources",
            [{"key": "city-file", "url": self.payload_a.as_uri(), "file": "city.bin",
              "sha": self.sha_a, "bytes": self.payload_a.stat().st_size},
             {"key": "blgf-file", "url": "https://blgf.gov.ph/wp-content/uploads/x/By-LGU-SRE-2024.xlsx",
              "file": "blgf.bin", "sha": self.sha_b, "bytes": self.payload_b.stat().st_size}])
        # only fetch the city file (file://); the blgf one would hit network, so
        # verify routing via collect_pins directly instead of fetching.
        sys.path.insert(0, str(ROOT / "scripts"))
        import reprovision_sources as rs
        pins = rs.collect_pins({"batac-city"}, self.scripts)
        dirs = {p["key"]: p["dir"] for p in pins}
        self.assertEqual(dirs["city-file"], "batac-city-raw")
        self.assertEqual(dirs["blgf-file"], "blgf-raw")

    def test_only_filter_restricts_providers(self):
        self.make_dbm_manifest()
        write_manifest(
            self.scripts, "blgf-sre-source-manifest.json", "documents",
            [{"key": "blgf-doc", "url": self.payload_a.as_uri(), "file": "blgf.bin",
              "sha": self.sha_a, "bytes": self.payload_a.stat().st_size}])
        proc = run_gen(self.scripts, self.data, ["--only", "blgf-sre"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue((self.data / "blgf-raw" / "blgf.bin").exists())
        self.assertFalse((self.data / "dbm-nta-raw").exists())

    def test_companion_pins_fetched_and_verified(self):
        # portal-style manifest: primary PDF pin + WP-JSON companion pin (D38)
        write_manifest(
            self.scripts, "batac-portal-source-manifest.json", "documents",
            [{"key": "noa-rice", "url": self.payload_a.as_uri(), "file": "noa.pdf",
              "sha": self.sha_a, "bytes": self.payload_a.stat().st_size}],
            url_f="pdf_url", file_f="pdf_file", sha_f="pdf_sha256", bytes_f="pdf_bytes")
        mpath = self.scripts / "batac-portal-source-manifest.json"
        m = json.loads(mpath.read_text())
        m["documents"][0].update({
            "wp_json_url": self.payload_b.as_uri(),
            "wp_json_file": "wp-post-6778.json",
            "wp_json_sha256": self.sha_b,
            "wp_json_bytes": self.payload_b.stat().st_size,
        })
        mpath.write_text(json.dumps(m))
        proc = run_gen(self.scripts, self.data, ["--only", "batac-portal"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        d = self.data / "batac-portal-raw"
        self.assertEqual((d / "noa.pdf").read_bytes(), self.payload_a.read_bytes())
        self.assertEqual((d / "wp-post-6778.json").read_bytes(), self.payload_b.read_bytes())

    def test_partial_companion_pin_set_fails_closed(self):
        write_manifest(
            self.scripts, "batac-portal-source-manifest.json", "documents",
            [{"key": "noa-rice", "url": self.payload_a.as_uri(), "file": "noa.pdf",
              "sha": self.sha_a, "bytes": self.payload_a.stat().st_size}],
            url_f="pdf_url", file_f="pdf_file", sha_f="pdf_sha256", bytes_f="pdf_bytes")
        mpath = self.scripts / "batac-portal-source-manifest.json"
        m = json.loads(mpath.read_text())
        # companion url+file present but sha missing -> partial pin set
        m["documents"][0].update({
            "wp_json_url": self.payload_b.as_uri(),
            "wp_json_file": "wp-post-6778.json",
        })
        mpath.write_text(json.dumps(m))
        proc = run_gen(self.scripts, self.data, ["--only", "batac-portal"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("partial", proc.stderr)
        self.assertIn("FAIL-CLOSED", proc.stderr)


@unittest.skipUnless(REAL, "real mode requires RISE_REPROVISION_REAL=1 (network fetch of one pinned source)")
class TestRealMode(unittest.TestCase):
    def test_fetch_smallest_pinned_source_matches_pin(self):
        # batac-sre-q1-2026.xls is the smallest pinned source (~40 KB)
        manifest = json.loads((ROOT / "scripts" / "batac-city-source-manifest.json").read_text())
        doc = next(d for d in manifest["sources"] if d["key"] == "sre_q1_2026")
        with tempfile.TemporaryDirectory() as td:
            data_root = Path(td)
            # build a single-doc fixture manifest pointing at the real URL+pin
            scripts = data_root / "scripts"
            scripts.mkdir()
            write_manifest(
                scripts, "batac-city-source-manifest.json", "sources",
                [{"key": doc["key"], "url": doc["url"], "file": doc["file"],
                  "sha": doc["sha256"], "bytes": doc["bytes"]}])
            proc = run_gen(scripts, data_root, ["--only", "batac-city"])
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            got = data_root / "batac-city-raw" / doc["file"]
            self.assertTrue(got.exists())
            self.assertEqual(sha256_file(got), doc["sha256"])
            self.assertEqual(got.stat().st_size, doc["bytes"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
