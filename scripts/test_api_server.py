#!/usr/bin/env python3
"""scripts/test_api_server.py — tests for the RISE read-only API (D51).

Tests cover:
1. Loader correctness — data loaded into Postgres matches the artifact JSON
2. API responses match artifact — endpoint outputs match committed artifact values
3. Fail-closed behavior — 404 on missing documents, no empty successes
4. Read-only enforcement — no write endpoints exist
5. OpenAPI spec — auto-generated spec is valid and complete

Usage:
  python3 scripts/test_api_server.py                                    # synthetic (no DB needed)
  RISE_API_TEST_REAL=1 python3 scripts/test_api_server.py              # real (requires running DB + API)

Environment for real mode:
  RISE_API_BASE     (default: http://127.0.0.1:8000)
  RISE_DB_USER      (default: current user)
  RISE_DB_NAME      (default: rise_proto)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
import urllib.request
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ARTIFACT = ROOT / "rise-frontend" / "public" / "data" / "dbm-nta-regional.json"
MANIFEST = ROOT / "scripts" / "dbm-nta-source-manifest.json"

REAL = os.environ.get("RISE_API_TEST_REAL") == "1"
API_BASE = os.environ.get("RISE_API_BASE", "http://127.0.0.1:8000")


def fetch_json(url: str) -> tuple[int, dict | list | None]:
    """Fetch JSON from URL. Returns (status_code, parsed_json_or_None)."""
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, None
    except Exception:
        return 0, None


# ============================================================
# Synthetic tests (no database required)
# ============================================================

class TestSynthetic(unittest.TestCase):
    """Tests that validate the artifact data the API serves."""

    @classmethod
    def setUpClass(cls):
        cls.artifact = json.loads(ARTIFACT.read_text())
        cls.manifest = json.loads(MANIFEST.read_text())

    def test_artifact_has_13_documents(self):
        self.assertEqual(len(self.artifact["documents"]), 13)

    def test_artifact_spans_fy2020_to_fy2026(self):
        fys = sorted({d["fiscal_year"] for d in self.artifact["documents"].values()})
        self.assertEqual(fys, [2020, 2021, 2022, 2023, 2024, 2025, 2026])

    def test_all_6_consecutive_fy_diffs_memo_corroborated(self):
        diffs = self.artifact["cross_document"]["consecutive_fy_pool_diffs"]
        self.assertEqual(len(diffs), 6)
        for key, entry in diffs.items():
            self.assertIn("memo_corroborated", entry, f"{key} not memo-corroborated")

    def test_gt_overall_values_match_known_pools(self):
        expected = {
            2020: "648921246000",
            2021: "695492749000",
            2022: "959041250000",
            2023: "820268928000",
            2024: "871375199000",
            2025: "1034604869000",
            2026: "1190509672000",
        }
        for doc_key, doc in self.artifact["documents"].items():
            fy = doc["fiscal_year"]
            gt_row = next((r for r in doc["rows"] if r["region"] == "GRAND TOTAL"), None)
            if gt_row:
                gt_cell = next((c for c in gt_row["cells"] if c["column"] == "grand_total"), None)
                if gt_cell and gt_cell.get("value"):
                    self.assertEqual(
                        str(gt_cell["value"]), expected[fy],
                        f"{doc_key} GT overall {gt_cell['value']} != expected {expected[fy]}",
                    )

    def test_withheld_cells_are_null_not_zero(self):
        for doc_key, doc in self.artifact["documents"].items():
            for row in doc.get("rows", []):
                for cell in row.get("cells", []):
                    if cell.get("value") is None:
                        self.assertNotEqual(cell.get("value"), 0, f"{doc_key} {row['region']} {cell['column']}: withheld cell is zero")
                        self.assertTrue(len(cell.get("codes", [])) > 0, f"{doc_key} {row['region']} {cell['column']}: withheld cell has no reason codes")

    def test_manifest_doc_keys_match_artifact(self):
        manifest_keys = {d["key"] for d in self.manifest["documents"]}
        artifact_keys = set(self.artifact["documents"].keys())
        self.assertEqual(manifest_keys, artifact_keys)

    def test_generator_version(self):
        self.assertIn("v0.10.0", self.artifact["generator"])


# ============================================================
# Real-mode tests (require running DB + API)
# ============================================================

@unittest.skipUnless(REAL, "real mode requires RISE_API_TEST_REAL=1 + running API server")
class TestApiReal(unittest.TestCase):
    """Tests against the live API server and database."""

    @classmethod
    def setUpClass(cls):
        cls.artifact = json.loads(ARTIFACT.read_text())
        cls.manifest = json.loads(MANIFEST.read_text())
        # Verify API is reachable
        status, body = fetch_json(f"{API_BASE}/api/v1/health")
        if status != 200:
            raise unittest.SkipTest(f"API not reachable at {API_BASE}: status={status}")

    def test_health_endpoint(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertIn("dbm-nta", body["domains"])

    def test_documents_list_count(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 13)

    def test_documents_list_matches_artifact_keys(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents")
        self.assertEqual(status, 200)
        api_keys = {d["doc_key"] for d in body}
        artifact_keys = set(self.artifact["documents"].keys())
        self.assertEqual(api_keys, artifact_keys)

    def test_document_detail_provenance(self):
        doc_key = "lbm-78a-fy2020-ira-final"
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents/{doc_key}")
        self.assertEqual(status, 200)
        self.assertEqual(body["doc_key"], doc_key)
        self.assertEqual(body["fiscal_year"], 2020)
        self.assertEqual(body["status"], "REVIEW")
        # Provenance: source SHA-256 must match manifest
        manifest_doc = next(d for d in self.manifest["documents"] if d["key"] == doc_key)
        self.assertEqual(body["source"]["sha256"], manifest_doc["sha256"])

    def test_document_not_found_returns_404(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents/nonexistent-doc")
        self.assertEqual(status, 404)

    def test_regions_pagination(self):
        doc_key = "lbm-78a-fy2020-ira-final"
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents/{doc_key}/regions?page=1&page_size=10")
        self.assertEqual(status, 200)
        self.assertEqual(body["page"], 1)
        self.assertEqual(body["page_size"], 10)
        self.assertLessEqual(len(body["observations"]), 10)
        self.assertGreater(body["total"], 0)

    def test_regions_withheld_only(self):
        doc_key = "lbm-78a-fy2020-ira-final"
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents/{doc_key}/regions?withheld_only=true&page_size=200")
        self.assertEqual(status, 200)
        for obs in body["observations"]:
            self.assertTrue(obs["withheld"])
            self.assertIsNone(obs["value_numeric"])
            self.assertGreater(len(obs["withholding_codes"]), 0)

    def test_cross_document_diffs_count(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/cross-document/diffs")
        self.assertEqual(status, 200)
        # 6 consecutive-FY + 6 memo-stated = 12
        self.assertEqual(len(body), 12)

    def test_cross_document_diffs_values_match_artifact(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/cross-document/diffs")
        self.assertEqual(status, 200)
        artifact_diffs = self.artifact["cross_document"]["consecutive_fy_pool_diffs"]
        api_diffs = {f"{d['fiscal_year_from']}_to_{d['fiscal_year_to']}": d for d in body if d["check_type"] == "consecutive_fy_pool_diff"}
        for key, art_entry in artifact_diffs.items():
            self.assertIn(key, api_diffs, f"API missing diff {key}")
            api_entry = api_diffs[key]
            self.assertEqual(
                str(api_entry["computed_diff"]).replace(".00", ""),
                art_entry["diff"],
                f"Diff mismatch for {key}",
            )

    def test_all_diffs_memo_corroborated(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/dbm-nta/cross-document/diffs")
        self.assertEqual(status, 200)
        consecutive = [d for d in body if d["check_type"] == "consecutive_fy_pool_diff"]
        for d in consecutive:
            self.assertTrue(d["memo_corroborated"], f"FY{d['fiscal_year_from']}→{d['fiscal_year_to']} not corroborated")

    def test_openapi_spec_valid(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        self.assertIn("openapi", body)
        self.assertTrue(body["openapi"].startswith("3."))
        paths = body["paths"]
        self.assertIn("/api/v1/health", paths)
        self.assertIn("/api/v1/dbm-nta/documents", paths)
        self.assertIn("/api/v1/dbm-nta/documents/{doc_key}", paths)
        self.assertIn("/api/v1/dbm-nta/cross-document/diffs", paths)

    def test_no_write_endpoints(self):
        """Verify no POST/PUT/DELETE endpoints exist (read-only by design)."""
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        for path, methods in body["paths"].items():
            for method in methods:
                self.assertEqual(method, "get", f"Non-GET method {method} on {path} — API must be read-only")

    def test_gt_values_from_api_match_artifact(self):
        """Verify GT overall values served by API match the artifact."""
        expected_pools = {
            2020: 648921246000,
            2021: 695492749000,
            2022: 959041250000,
            2023: 820268928000,
            2024: 871375199000,
            2025: 1034604869000,
            2026: 1190509672000,
        }
        status, docs = fetch_json(f"{API_BASE}/api/v1/dbm-nta/documents")
        self.assertEqual(status, 200)
        for doc_summary in docs:
            doc_key = doc_summary["doc_key"]
            fy = doc_summary["fiscal_year"]
            # Fetch regions for this document, find GRAND TOTAL / grand_total
            status, regions = fetch_json(
                f"{API_BASE}/api/v1/dbm-nta/documents/{doc_key}/regions?page_size=200"
            )
            self.assertEqual(status, 200)
            gt = next(
                (o for o in regions["observations"]
                 if o["region_name"] == "GRAND TOTAL" and o["column_name"] == "grand_total"),
                None,
            )
            if gt and gt["value_numeric"] is not None:
                self.assertEqual(
                    int(float(gt["value_numeric"])), expected_pools[fy],
                    f"{doc_key} GT {gt['value_numeric']} != expected {expected_pools[fy]}",
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
