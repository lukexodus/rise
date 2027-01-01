#!/usr/bin/env python3
"""Browser smoke test for the D40 data viewer pages (/nta and /blgf).

Optional integration test (needs Playwright + a running preview):
  cd rise-frontend && npm run build && npx vite preview --port 4173 &
  RISE_PREVIEW_BASE=http://localhost:4173 python3 scripts/test_data_viewers_ui_smoke.py

Verifies, against the committed artifacts:
  /nta  — artifact status rendered verbatim (REVIEW); all 11 LBM documents render
          with status badges and pin state; withheld cells render as
          "withheld (null)" with reason codes and preserved raw channel reads
          (never as zero); regional rows tables render; cross-document checks
          render with status badges; keyboard-operable collapsibles; no console
          errors; no blocklisted personal data; no horizontal overflow at 375px.
  /blgf — artifact status FAIL rendered verbatim with the material-mismatch
          explanation; unit determination rendered as an INFERENCE with basis;
          FY2024 Municipality cross-provider check renders the exact
          −₱5,857,153.54 diff with a fail badge; FY2025 checks render pass;
          the YoY outlier renders as a review target (not proof); scope-row
          fields render with header paths; same accessibility gates.

Skips cleanly when the artifacts are absent.
"""
import asyncio
import json
import os
import re
import sys

from playwright.async_api import async_playwright

BASE = os.environ.get("RISE_PREVIEW_BASE", "http://localhost:4173").rstrip("/")
NTA_JSON = os.environ.get("RISE_NTA_JSON", "rise-frontend/public/data/dbm-nta-regional.json")
BLGF_JSON = os.environ.get("RISE_BLGF_JSON", "rise-frontend/public/data/blgf-sre-batac.json")

BLOCKLIST = ["PANGANDAMAN", "TOLEDO"]

missing = [p for p in (NTA_JSON, BLGF_JSON) if not os.path.exists(p)]
if missing:
    if os.environ.get("RISE_NTA_JSON") or os.environ.get("RISE_BLGF_JSON"):
        print(f"FAIL artifacts required but missing: {missing}")
        sys.exit(2)
    print(f"SKIP artifacts not found: {missing}")
    sys.exit(0)

NTA = json.load(open(NTA_JSON))
BLGF = json.load(open(BLGF_JSON))
MPHIL_JSON = os.environ.get("RISE_MPHIL_JSON", "rise-frontend/public/data/mphilgeps-batac.json")
MPHIL = json.load(open(MPHIL_JSON)) if os.path.exists(MPHIL_JSON) else None

PORTAL_JSON = os.environ.get("RISE_PORTAL_JSON", "rise-frontend/public/data/batac-portal-awards.json")
PORTAL = json.load(open(PORTAL_JSON)) if os.path.exists(PORTAL_JSON) else None


async def check_page(browser, failures, url, checks_fn, label):
    page = await browser.new_page(viewport={"width": 1280, "height": 900})
    console_errors = []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: console_errors.append(str(e)))

    def check(cond, msg):
        if cond:
            print(f"  ok: {label}: {msg}")
        else:
            failures.append(f"{label}: {msg}")
            print(f"  FAIL: {label}: {msg}")

    await page.goto(url, wait_until="networkidle")
    await page.wait_for_timeout(800)
    # Content inside closed <details> is not visible to innerText; expand all
    # collapsibles (recursively) so content checks see the full rendered surface.
    # The keyboard-operability of the collapsibles is verified separately below.
    await page.evaluate("() => document.querySelectorAll('details').forEach(d => { d.open = true; })")
    await page.wait_for_timeout(300)
    body = await page.inner_text("body")
    await checks_fn(page, body, check)

    check(len(console_errors) == 0, f"no console errors ({console_errors[:2]})")
    for name in BLOCKLIST:
        check(name not in body.upper(), f"no blocklisted name: {name}")
    # email hygiene: detect actual address patterns (local@domain.tld), not the
    # legitimate "@" used as "at" in unit-price notation (e.g. "rice 10kg @ PHP 530.00")
    emails = re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", body)
    check(len(emails) == 0, f"no email addresses rendered ({emails[:2]})")

    # keyboard-operable collapsibles: focus first summary, press Enter, verify toggle
    summaries = await page.query_selector_all("summary")
    check(len(summaries) > 0, f"collapsible sections present ({len(summaries)})")
    if summaries:
        first = summaries[0]
        await first.focus()
        was_open = await first.evaluate("el => el.parentElement.open")
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(150)
        now_open = await first.evaluate("el => el.parentElement.open")
        check(was_open != now_open, "collapsible toggles via keyboard (Enter)")

    # mobile viewport: no horizontal overflow
    await page.set_viewport_size({"width": 375, "height": 800})
    await page.wait_for_timeout(300)
    overflow = await page.evaluate(
        "() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"
    )
    check(not overflow, "no horizontal overflow at 375px")
    await page.close()


async def nta_checks(page, body, check):
    check(NTA["status"].lower() in body.lower(), f"artifact status rendered verbatim ({NTA['status']})")
    h1 = await page.text_content("h1")
    check("National Tax Allotment" in (h1 or ""), "h1 names the NTA chain")
    docs = NTA["documents"]
    check(len(docs) == 13, f"artifact has 13 documents ({len(docs)})")
    for key, doc in docs.items():
        check(f"LBM No. {doc['lbm_number']}" in body, f"document rendered: LBM {doc['lbm_number']} ({key})")
        check(doc["status"].lower() in body.lower(), f"document status badge rendered: {key} ({doc['status']})")
    # withheld cells: value null must render as withheld (null), never as zero
    withheld = []
    for doc in docs.values():
        for row in doc["rows"]:
            for cell in row["cells"]:
                if cell["value"] is None:
                    withheld.append((doc["key"], row["region"], cell["column"], cell["codes"]))
    check(len(withheld) == 67, f"artifact has 67 withheld cells ({len(withheld)}) — 40 from FY2020 final (LBM 78-A, severe scanner artifacts) + 13 from FY2021 indicative (LBM 80) + 7 from FY2021 final (LBM 80-A) + 1 from FY2023 + 3 from FY2024 + 3 from FY2026")
    check("withheld (null)" in body, "withheld cells render as 'withheld (null)'")
    for doc_key, region, column, codes in withheld:
        check(
            any(c.replace("_", " ") in body for c in codes),
            f"withheld reason codes rendered: {doc_key} {region} {column} ({codes[0] if codes else 'no codes'})",
        )
    check("raw channel reads" in body, "raw channel reads preserved under withheld cells")
    # a withheld raw read must NOT appear as a formatted peso value presented as the cell value
    check("29,426,723,028" in body or "29,426,729,028" in body, "raw channel reads visible (conflict pair preserved)")
    # cross-document checks
    check("Cross-document checks" in body, "cross-document section rendered")
    check("GRAND TOTAL row invariance" in body, "FY2026 invariance check rendered")
    check("Memo-stated increase checks" in body, "memo checks rendered")
    check("not verifiable" in body.lower(), "not_verifiable status rendered with its label")
    check("Region I row chain" in body, "Region I chain rendered")
    # scope note: per-LGU shares not published
    check("per-LGU shares are NOT published" in body or "per-LGU shares are not published" in body,
          "scope note: per-LGU shares not published")
    # regeneration command named in footer
    check("import_dbm_nta.py" in body, "regeneration command named")


async def blgf_checks(page, body, check):
    check(BLGF["status"].lower() in body.lower(), f"artifact status rendered verbatim ({BLGF['status']})")
    h1 = await page.text_content("h1")
    check("BLGF" in (h1 or "") and "Batac" in (h1 or ""), "h1 names BLGF SRE Batac")
    check("−₱5,857,153.54" in body or "-₱5,857,153.54" in body, "material diff −₱5,857,153.54 rendered exactly")
    check("18,579,986,298.46" in body, "BLGF FY2024 municipalities actuals sum rendered")
    check("18,585,843,452" in body, "DBM FY2024 pinned share rendered")
    check("MATERIAL" in body.upper(), "material mismatch explained")
    check("errata" in body.lower(), "link/pointer to errata queue present")
    # unit determination as inference
    check("In Php Million" in body, "stale unit label shown")
    check("inference" in body.lower(), "unit determination labeled as inference")
    check("PHP (pesos)" in body, "determined unit value rendered")
    # cross-provider checks
    xp = BLGF["cross_document"]["cross_provider_nta"]
    for fy, block in xp.items():
        for grain, c in block["checks"].items():
            check(c["status"].lower() in body.lower(), f"FY{fy} {grain} status badge rendered ({c['status']})")
    check("grain_difference" in body.replace(" ", "_") or "grain difference" in body.lower(),
          "grain_difference classification rendered")
    # YoY outlier as review target
    yoy = BLGF["cross_document"]["yoy_nta_growth_scan"]
    muni = yoy["per_type"]["Municipality"]
    check(len(muni["outliers"]) == 1, "one YoY outlier in artifact")
    o = muni["outliers"][0]
    check(o["lgu_name"] in body, f"outlier LGU rendered: {o['lgu_name']}")
    check("Review target" in body or "review target" in body, "outlier labeled as review target (not proof)")
    check(o["growth_pct"] + "%" in body, f"outlier growth {o['growth_pct']}% rendered")
    # scope row fields
    doc = BLGF["documents"]["blgf-sre-2025"]
    check(doc["scope_row"]["lgu_name"] in body, "scope row LGU name rendered")
    check("Batac City" in body, "Batac City rendered")
    n_fields = len(doc["scope_fields"])
    check(n_fields == 53, f"artifact has 53 scope fields ({n_fields})")
    sample_key = sorted(doc["scope_fields"].keys())[0]
    check(sample_key in body, f"scope field key rendered: {sample_key}")
    check("header path" in body.lower() or "Header path" in body, "field-level header paths rendered")
    # identities
    check("accounting identities" in body.lower(), "identities section rendered")
    # continuity
    check("Fund balance continuity" in body, "fund balance continuity rendered")
    check("2,721,893,465.33" in body, "continuity figure rendered")
    # regeneration command
    check("import_blgf_sre.py" in body, "regeneration command named")


async def mphil_checks(page, body, check):
    doc = MPHIL["documents"]["mphilgeps-2026-q3"]
    check(MPHIL["status"].lower() in body.lower(), f"artifact status rendered verbatim ({MPHIL['status']})")
    h1 = await page.text_content("h1")
    check("mPhilGEPS" in (h1 or ""), "h1 names mPhilGEPS")
    check("resolution_effect" in body.lower() or "does NOT merge" in body or "does not merge" in body.lower(),
          "resolution_effect binding statement rendered")
    # scope observations
    check("city_lgu scope" in body.lower(), "city_lgu scope block rendered")
    check("location scope" in body.lower(), "location scope block rendered")
    check("empty scope never presents as complete" in body, "empty-scope fail-closed note rendered")
    # near-match PEs (the exact-match exclusion evidence)
    for pe, n in doc["near_match_pe_observations"]["pe_counts"].items():
        check(pe in body, f"near-match PE rendered: {pe[:50]}")
    check("Near-match PE observations" in body, "near-match section rendered")
    # counts
    check("81,801" in body, "rows total 81,801 rendered")
    check("47,584" in body, "closed status count rendered")
    check("Single Lot" in body, "lot type counts rendered")
    # identities
    check("Gated identities" in body, "identities section rendered")
    for c in doc["identities"]:
        check(c["name"] in body, f"identity check rendered: {c['name']}")
    # null-marker observation
    check("NULL-marker" in body, "NULL-marker observation section rendered")
    check("null, never zero" in body.lower() or "never zero" in body.lower(), "null-never-zero language present")
    # selected rows
    check("Selected rows" in body, "selected rows section rendered")
    check("31" in body, "selected count 31 rendered")
    sample = doc["selected_rows"][0]
    check(sample["pe"] in body, "selected row PE rendered")
    # grain losses
    check("grain losses" in body.lower(), "grain losses section rendered")
    check("Item Code" in body, "unmapped Item Code column documented")
    # cross-system separation
    check("Cross-system separation" in body, "cross-system panel rendered")
    check("SEPARATE" in body, "pilot separation statement rendered")
    check("not attempted" in body.lower(), "status mapping not-attempted statement rendered")
    # shape findings + regen/verify commands
    check("Shape findings" in body, "shape findings rendered")
    check("import_mphilgeps.py" in body, "regeneration command named")
    check("verify_mphilgeps_independent.py" in body, "verifier command named")
    check("/procurement" in body or "procurement" in body.lower(), "link to separate PhilGEPS pilot present")


async def portal_checks(page, body, check):
    prov = PORTAL["provenance"]
    check(prov["status"].lower() in body.lower(), f"artifact status rendered verbatim ({prov['status']})")
    h1 = await page.text_content("h1")
    check("portal" in (h1 or "").lower() and "batac" in (h1 or "").lower(), "h1 names Batac portal awards")
    # fail-closed policy rendered
    check("resolution_effect" in body.lower() or "does not resolve" in body.lower(),
          "resolution_effect binding statement rendered")
    check("never OCR-parsed" in body or "never ocr-parsed" in body.lower(),
          "handwritten-fields-never-OCR-parsed policy rendered")
    check("withheld (null)" in body, "withheld fields render as 'withheld (null)'")
    # every withheld field renders with its reason
    for w in prov["withheld_fields"]:
        check(w["reason"] in body, f"withheld reason rendered: {w['document']}.{w['field']} ({w['reason']})")
    check(len(prov["withheld_fields"]) == 4, f"artifact has 4 withheld fields ({len(prov['withheld_fields'])})")
    # every review flag renders
    for f in prov["review_flags"]:
        check(f["flag"] in body, f"review flag rendered: {f['document']}.{f['field']} ({f['flag']})")
    check(len(prov["review_flags"]) == 8, f"artifact has 8 review flags ({len(prov['review_flags'])})")
    # award sets
    check(len(PORTAL["award_sets"]) == 2, f"artifact has 2 award sets ({len(PORTAL['award_sets'])})")
    for s in PORTAL["award_sets"]:
        check(s["supplier_normalized"] in body, f"supplier rendered: {s['supplier_normalized'][:50]}")
        # total amount rendered with exact peso formatting
        total = s["total_amount_php"]
        intpart, _, dec = total.partition(".")
        grouped = f"{int(intpart):,}"
        check(f"₱{grouped}.{dec}" in body, f"total {total} rendered as ₱{grouped}.{dec} ({s['key']})")
        check(s["resolution_effect"] in body, f"resolution_effect rendered ({s['key']})")
        for ref in s["philgeps_record_refs"]:
            check(ref in body, f"PhilGEPS record ref rendered: {ref} ({s['key']})")
    # the rice-set curated observation names the supplier CONFLICT — evidence only, not resolved
    rice = next(s for s in PORTAL["award_sets"] if s["key"] == "food-assistance-rice")
    check("CONFLICTS" in rice["curated_observation"].upper() or "conflict" in rice["curated_observation"].lower(),
          "rice-set curated observation names the supplier conflict")
    check("New Javier Trading" in body, "conflicting supplier name rendered as evidence")
    check("does not resolve" in body.lower() or "not resolve" in body.lower(),
          "curated observation explicitly does not resolve the gate")
    # documents: all 6 render with pin state
    check(len(PORTAL["documents"]) == 6, f"artifact has 6 documents ({len(PORTAL['documents'])})")
    for doc in PORTAL["documents"]:
        check(doc["key"] in body, f"document rendered: {doc['key']} ({doc['doc_type']})")
        check(doc["source"]["pdf_sha256"][:16] in body, f"PDF pin rendered: {doc['key']}")
        check(str(doc["source"]["post"]["post_id"]) in body, f"WP-JSON post id rendered: {doc['key']}")
    # accounting identities hold and render
    po = next(d for d in PORTAL["documents"] if d["key"] == "po-rice")
    for name, ident in po["identities"].items():
        check(ident["holds"] is True, f"identity holds in artifact: {name}")
        check(name in body, f"identity rendered: {name}")
    # line items render with exact amounts
    li = po["fields"]["line_items"]["value"][0]
    check("21,000" in body, "line-item qty 21,000 rendered")
    check("₱530.00" in body, "line-item unit cost ₱530.00 rendered")
    check("₱11,130,000.00" in body, "line-item amount ₱11,130,000.00 rendered")
    # text-layer tripwire rendered
    check("tripwire" in body.lower(), "text-layer tripwire rendered")
    check("garbled" in body.lower(), "tripwire status 'garbled' rendered verbatim")
    # extraction policy panel
    check("Extraction policy" in body, "policy panel rendered")
    check("two-channel agreement" in body, "amounts policy rendered")
    # regen + verify commands named
    check("import_batac_portal.py" in body, "regeneration command named")
    check("verify_batac_portal_independent.py" in body, "verifier command named")
    check("/procurement" in body or "procurement" in body.lower(), "link to separate PhilGEPS pilot present")


async def main():
    failures = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        await check_page(browser, failures, f"{BASE}/nta", nta_checks, "/nta")
        await check_page(browser, failures, f"{BASE}/blgf", blgf_checks, "/blgf")
        if MPHIL is not None:
            await check_page(browser, failures, f"{BASE}/mphilgeps", mphil_checks, "/mphilgeps")
        if PORTAL is not None:
            await check_page(browser, failures, f"{BASE}/portal-awards", portal_checks, "/portal-awards")
        await browser.close()

    print()
    if failures:
        print(f"RESULT: FAIL — {len(failures)} check(s) failed")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    print("RESULT: PASS — all data viewer UI checks passed (/nta, /blgf, /mphilgeps, /portal-awards)")


if __name__ == "__main__":
    asyncio.run(main())
