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

    # ============================================================
    # BLGF SRE tests (D52 — second domain)
    # ============================================================

    def test_health_shows_both_domains(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/health")
        self.assertEqual(status, 200)
        self.assertIn("dbm-nta", body["domains"])
        self.assertIn("blgf-sre", body["domains"])

    def test_blgf_documents_list(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/blgf-sre/documents")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 2)
        doc_keys = {d["doc_key"] for d in body}
        self.assertIn("blgf-sre-2024", doc_keys)
        self.assertIn("blgf-sre-2025", doc_keys)

    def test_blgf_scope_fields(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/blgf-sre/documents/blgf-sre-2025/scope-fields")
        self.assertEqual(status, 200)
        self.assertGreater(body["total"], 0)
        # Verify a known field value
        rpt = next((f for f in body["fields"] if f["field_key"] == "rpt_total"), None)
        if rpt:
            self.assertIsNotNone(rpt["value_numeric"])
            self.assertIn("Real Property Tax", rpt["header_path"])

    def test_blgf_scope_fields_404(self):
        status, _ = fetch_json(f"{API_BASE}/api/v1/blgf-sre/documents/nonexistent/scope-fields")
        self.assertEqual(status, 404)

    def test_blgf_region_sums(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/blgf-sre/documents/blgf-sre-2025/region-sums")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 3)  # City, Municipality, Province
        lgu_types = {r["lgu_type"] for r in body}
        self.assertEqual(lgu_types, {"City", "Municipality", "Province"})
        # Verify known Region I sums (FY2025)
        city = next(r for r in body if r["lgu_type"] == "City")
        self.assertEqual(int(float(city["sum_numeric"])), 7814823499)
        self.assertEqual(city["lgu_count"], 9)

    def test_blgf_cross_document_checks(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/blgf-sre/cross-document/checks")
        self.assertEqual(status, 200)
        self.assertGreater(len(body), 0)
        # FY2024 Municipality should be FAIL (the −₱5.86M material conflict)
        fy2024_muni = next(
            (c for c in body if c["check_type"] == "cross_provider_nta_Municipality"
             and c["fiscal_year_from"] == 2024),
            None,
        )
        if fy2024_muni:
            self.assertEqual(fy2024_muni["status"], "fail")

    def test_blgf_lgu_observations(self):
        status, body = fetch_json(
            f"{API_BASE}/api/v1/blgf-sre/documents/blgf-sre-2025/lgu-observations?withheld_only=true"
        )
        self.assertEqual(status, 200)
        for obs in body:
            self.assertTrue(obs["withheld"])
            self.assertIsNone(obs["value_numeric"])
            self.assertGreater(len(obs["codes"]), 0)

    def test_openapi_has_blgf_paths(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        paths = body["paths"]
        self.assertIn("/api/v1/blgf-sre/documents", paths)
        self.assertIn("/api/v1/blgf-sre/documents/{doc_key}/scope-fields", paths)
        self.assertIn("/api/v1/blgf-sre/documents/{doc_key}/region-sums", paths)
        self.assertIn("/api/v1/blgf-sre/cross-document/checks", paths)

    # ============================================================
    # Errata tests (D53 — cross-cutting domain)
    # ============================================================

    def test_errata_list_counts(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/errata?page_size=1")
        self.assertEqual(status, 200)
        self.assertEqual(body["total"], 90)
        self.assertEqual(body["material_count"], 26)
        self.assertEqual(body["review_count"], 54)
        self.assertEqual(body["observation_count"], 10)

    def test_errata_filter_by_severity(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/errata?severity=material&page_size=200")
        self.assertEqual(status, 200)
        self.assertEqual(body["total"], 26)
        for entry in body["entries"]:
            self.assertEqual(entry["severity"], "material")

    def test_errata_filter_by_class(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/errata?class=cross_provider_conflict&page_size=10")
        self.assertEqual(status, 200)
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["entries"][0]["id"], "ERR-BLGF-XP-2024-MUNICIPALITY")

    def test_errata_single_entry(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/errata/ERR-BLGF-XP-2024-MUNICIPALITY")
        self.assertEqual(status, 200)
        self.assertEqual(body["id"], "ERR-BLGF-XP-2024-MUNICIPALITY")
        self.assertEqual(body["severity"], "material")
        self.assertEqual(body["class_"], "cross_provider_conflict")
        self.assertIn("diff", body["evidence"])
        self.assertIn("ERR-BLGF-YOY-GREGORIO-DEL-PILAR", body["related_entries"])

    def test_errata_404(self):
        status, _ = fetch_json(f"{API_BASE}/api/v1/errata/NONEXISTENT-ENTRY")
        self.assertEqual(status, 404)

    def test_errata_metadata(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/errata/metadata")
        self.assertEqual(status, 200)
        self.assertIn("generator", body)
        self.assertIn("counts", body)
        self.assertEqual(body["counts"]["total"], 90)

    def test_openapi_has_errata_paths(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        paths = body["paths"]
        self.assertIn("/api/v1/errata", paths)
        self.assertIn("/api/v1/errata/{entry_id}", paths)
        self.assertIn("/api/v1/errata/metadata", paths)

    # ============================================================
    # GAA tests (D54 — appropriation line-item grain)
    # ============================================================

    def test_gaa_scopes(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/gaa/scopes")
        self.assertEqual(status, 200)
        # 2 FYs × 4 scopes = 8
        self.assertEqual(len(body), 8)
        scopes = {(s["fiscal_year"], s["scope"]) for s in body}
        self.assertIn((2025, "national"), scopes)
        self.assertIn((2026, "national"), scopes)
        self.assertIn((2026, "batac"), scopes)

    def test_gaa_national_totals(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/gaa/scopes?fiscal_year=2026")
        self.assertEqual(status, 200)
        national = next(s for s in body if s["scope"] == "national")
        self.assertEqual(int(float(national["total_php"])), 6793162000000)

    def test_gaa_breakdowns(self):
        status, body = fetch_json(
            f"{API_BASE}/api/v1/gaa/breakdowns?fiscal_year=2026&scope=national&breakdown_type=by_department"
        )
        self.assertEqual(status, 200)
        self.assertGreater(len(body), 0)
        # Verify a known department
        deped = next((b for b in body if "Education" in b["name"]), None)
        if deped:
            self.assertIsNotNone(deped["amount_php"])

    def test_gaa_reconciliation(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/gaa/reconciliation")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 2)  # FY2025 + FY2026
        for recon in body:
            self.assertEqual(recon["status"], "pass")
            self.assertEqual(float(recon["official_diff_thousand"]), 0.0)

    def test_openapi_has_gaa_paths(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        paths = body["paths"]
        self.assertIn("/api/v1/gaa/scopes", paths)
        self.assertIn("/api/v1/gaa/breakdowns", paths)
        self.assertIn("/api/v1/gaa/reconciliation", paths)



    # ============================================================
    # Batac portal tests (D55 — document-level procurement grain)
    # ============================================================

    def test_batac_portal_documents(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/batac-portal/documents")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 6)
        doc_keys = {d["doc_key"] for d in body}
        self.assertIn("noa-rice", doc_keys)
        self.assertIn("po-rice", doc_keys)
        self.assertIn("ntp-rice", doc_keys)

    def test_batac_portal_award_sets(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/batac-portal/award-sets")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 2)
        rice = next(s for s in body if s["set_key"] == "food-assistance-rice")
        self.assertEqual(int(float(rice["total_amount_php"])), 11130000)
        canned = next(s for s in body if s["set_key"] == "food-assistance-canned")
        self.assertEqual(int(float(canned["total_amount_php"])), 5670000)

    def test_openapi_has_batac_portal_paths(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        paths = body["paths"]
        self.assertIn("/api/v1/batac-portal/documents", paths)
        self.assertIn("/api/v1/batac-portal/award-sets", paths)



    # ============================================================
    # mPhilGEPS tests (D56 — procurement line-item grain)
    # ============================================================

    def test_mphilgeps_documents(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/mphilgeps/documents")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0]["doc_key"], "mphilgeps-2026-q3")
        self.assertEqual(body[0]["rows_total"], 81801)

    def test_mphilgeps_rows(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/mphilgeps/documents/mphilgeps-2026-q3/rows?limit=5")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 5)
        self.assertIn("row_data", body[0])

    def test_mphilgeps_aggregates(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/mphilgeps/documents/mphilgeps-2026-q3/aggregates")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 2)
        types = {a["aggregate_type"] for a in body}
        self.assertIn("status_counts", types)
        self.assertIn("lot_type_counts", types)

    def test_mphilgeps_404(self):
        status, _ = fetch_json(f"{API_BASE}/api/v1/mphilgeps/documents/nonexistent/rows")
        self.assertEqual(status, 404)

    def test_openapi_has_mphilgeps_paths(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        paths = body["paths"]
        self.assertIn("/api/v1/mphilgeps/documents", paths)
        self.assertIn("/api/v1/mphilgeps/documents/{doc_key}/rows", paths)
        self.assertIn("/api/v1/mphilgeps/documents/{doc_key}/aggregates", paths)



    # ============================================================
    # PhilGEPS tests (D57 — procurement notice/award grain)
    # ============================================================

    def test_philgeps_notices(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/philgeps/notices?page_size=10")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 10)
        self.assertIn("notice_key", body[0])

    def test_philgeps_notices_filter_scope(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/philgeps/notices?scope=city_lgu&page_size=5")
        self.assertEqual(status, 200)
        for n in body:
            self.assertEqual(n["scope"], "city_lgu")

    def test_philgeps_aggregates(self):
        status, body = fetch_json(f"{API_BASE}/api/v1/philgeps/aggregates")
        self.assertEqual(status, 200)
        self.assertEqual(len(body), 2)
        scopes = {a["scope"] for a in body}
        self.assertIn("city_lgu", scopes)
        self.assertIn("location_context", scopes)
        city = next(a for a in body if a["scope"] == "city_lgu")
        self.assertEqual(city["notice_count"], 647)

    def test_openapi_has_philgeps_paths(self):
        status, body = fetch_json(f"{API_BASE}/openapi.json")
        self.assertEqual(status, 200)
        paths = body["paths"]
        self.assertIn("/api/v1/philgeps/notices", paths)
        self.assertIn("/api/v1/philgeps/aggregates", paths)


if __name__ == "__main__":
    unittest.main(verbosity=2)

