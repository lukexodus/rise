#!/usr/bin/env python3
"""Browser smoke test for the errata/review-queue page (D36).

Optional integration test (needs Playwright + a running preview):
  python3 scripts/build_errata_queue.py            # regenerate the queue artifact
  cd rise-frontend && npm run build && npx vite preview --port 4173 &
  RISE_ERRATA_JSON=rise-frontend/public/data/errata-queue.json \
  RISE_PREVIEW_URL=http://127.0.0.1:4173/errata \
    python3 scripts/test_errata_ui_smoke.py

Verifies: the page renders every queue entry with its id, severity and status
badges; counts match the artifact; withheld cells are shown as withheld (null),
never as zero; evidence collapsibles expose the evidence_source label and are
keyboard-operable; related-entry links resolve; no console errors; no
blocklisted personal data; mobile viewport has no horizontal overflow. Skips
cleanly when the queue artifact is absent.
"""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

URL = os.environ.get("RISE_PREVIEW_URL", "http://127.0.0.1:4173/errata")
ARTIFACT = os.environ.get("RISE_ERRATA_JSON", "rise-frontend/public/data/errata-queue.json")

if not os.path.exists(ARTIFACT):
    if os.environ.get("RISE_ERRATA_JSON"):
        print(f"FAIL artifact required but missing: {ARTIFACT}")
        sys.exit(2)
    print(f"SKIP artifact not found: {ARTIFACT}")
    sys.exit(0)

QUEUE = json.load(open(ARTIFACT))
ENTRIES = QUEUE["entries"]
BLOCKLIST = ["PANGANDAMAN", "TOLEDO"]


async def main():
    failures = []

    def check(cond, msg):
        if cond:
            print(f"  ok: {msg}")
        else:
            failures.append(msg)
            print(f"  FAIL: {msg}")

    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1280, "height": 900})
        console_errors = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        await page.goto(URL, wait_until="networkidle")

        # 1. header + summary
        h1 = await page.text_content("h1")
        check(h1 and "Corrections" in h1 and "Errata" in h1, f"h1 renders ({h1!r})")
        body = await page.text_content("body")
        check(str(QUEUE["counts"]["total"]) in body, "total entry count rendered")
        for sev, n in QUEUE["counts"]["by_severity"].items():
            check(f"{n} {sev}" in body, f"severity summary '{n} {sev}' rendered")

        # 2. every entry id rendered with badges
        for e in ENTRIES:
            check(e["id"] in body, f"entry id rendered: {e['id']}")
        check(body.count("material") >= QUEUE["counts"]["by_severity"].get("material", 0),
              "material badges rendered")

        # 3. withheld cells shown as withheld, never as zero
        withheld = [e for e in ENTRIES if e["class"] == "withheld_cell"]
        check(len(withheld) > 0, "withheld_cell entries exist")
        for e in withheld:
            check("null, never zero" in e["detail"] or "withheld" in e["title"].lower(),
                  f"withheld language present: {e['id']}")
        # D49: target the LBM 87 entry specifically — multiple documents now
        # have REGION-VIII-CITIES entries and the first match may not carry
        # the visual-review pin.
        viii = next((e for e in ENTRIES if "LBM-87" in e["id"] and e["id"].endswith("REGION-VIII-CITIES")), None)
        if viii:
            check("18,708,595,528" not in json.dumps(viii["evidence"].get("visual_review_pin", {})),
                  "wrong OCR value not presented as the pin")
            check(viii["evidence"].get("visual_review_pin", {}).get("pinned") == "8708595528",
                  "image-verified pin value recorded on the REGION VIII cities entry")

        # 4. evidence collapsibles: evidence_source label + keyboard operability
        details = await page.query_selector_all("details")
        check(len(details) >= 2 * len(ENTRIES), f"evidence+adjudication collapsibles present ({len(details)})")
        first_summary = await page.query_selector("details summary")
        await first_summary.focus()
        await page.keyboard.press("Enter")
        opened = await first_summary.evaluate("el => el.parentElement.open")
        check(opened, "details toggles open via keyboard (Enter)")
        await page.keyboard.press("Enter")
        closed = await first_summary.evaluate("el => el.parentElement.open")
        check(not closed, "details toggles closed via keyboard (Enter)")
        ev_text = await page.text_content("body")
        check("machine-derived from committed artifact" in ev_text or "human-declared" in ev_text,
              "evidence_source label rendered")

        # 5. related-entry links resolve to existing anchors
        links = await page.query_selector_all('a[href^="#h-"]')
        for a in links:
            href = await a.get_attribute("href")
            target = await page.query_selector(href)
            check(target is not None, f"related link resolves: {href}")

        # 6. no console errors, no blocklisted personal data
        check(not console_errors, f"no console errors ({console_errors[:3]})")
        upper = (await page.text_content("body")).upper()
        for name in BLOCKLIST:
            check(name not in upper, f"no blocklisted name: {name}")
        check("@" not in upper.replace("HTTP", ""), "no email addresses rendered")

        # 7. mobile viewport: no horizontal overflow
        await page.set_viewport_size({"width": 375, "height": 800})
        await page.reload(wait_until="networkidle")
        overflow = await page.evaluate(
            "document.documentElement.scrollWidth > document.documentElement.clientWidth + 1")
        check(not overflow, "no horizontal overflow at 375px")

        await browser.close()

    print()
    if failures:
        print(f"RESULT: FAIL — {len(failures)} check(s) failed")
        for f in failures:
            print(f"  - {f}")
        sys.exit(2)
    print(f"RESULT: PASS — all errata UI checks passed ({len(ENTRIES)} entries)")
    sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
