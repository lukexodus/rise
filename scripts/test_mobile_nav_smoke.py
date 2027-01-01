#!/usr/bin/env python3
"""Browser smoke test for the mobile bottom-navigation Data sheet (D43, updated D59).

Optional integration test (needs Playwright + a running preview):
  cd rise-frontend && npm run build && npx vite preview --port 4173 &
  RISE_PREVIEW_BASE=http://localhost:4173 python3 scripts/test_mobile_nav_smoke.py

Verifies, at a 375px mobile viewport:
  - the bottom bar renders 5 targets (4 primary + Data overflow), each with a
    text label (never icon-only). D59: primary targets are real-data
    destinations only (Home, Budget, Procurement, NTA Chain) — the generic
    template destinations (Search, Map, Community, Analytics) were removed
    with their routes;
  - the Data button opens an accessible dialog (role=dialog, aria-modal,
    labelled by a visible heading) listing the 4 remaining verified-data
    viewer pages (BLGF SRE, mPhilGEPS, Portal Awards, Errata);
  - every sheet destination renders a text label + description;
  - Escape closes the sheet and restores focus to the Data trigger;
  - the focus trap keeps Tab inside the sheet while open;
  - tapping a destination navigates to that route and closes the sheet;
  - the Data button shows its active state when on a data page;
  - no console errors; no horizontal overflow at 375px.

Skips cleanly when the preview is unreachable.
"""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

BASE = os.environ.get("RISE_PREVIEW_BASE", "http://localhost:4173").rstrip("/")

DATA_PAGES = [
    ("/blgf", "BLGF SRE"),
    ("/mphilgeps", "mPhilGEPS"),
    ("/portal-awards", "Portal Awards"),
    ("/errata", "Errata"),
]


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
        page = await browser.new_page(viewport={"width": 375, "height": 800})
        console_errors = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: console_errors.append(str(e)))

        try:
            await page.goto(f"{BASE}/", wait_until="networkidle", timeout=15000)
        except Exception as e:
            print(f"SKIP preview unreachable at {BASE}: {e}")
            sys.exit(0)
        await page.wait_for_timeout(500)

        # --- bottom bar: 5 targets, each with a text label ---
        bar = await page.query_selector("div.fixed.bottom-0")
        check(bar is not None, "bottom navigation bar present at 375px")
        links = await page.query_selector_all("div.fixed.bottom-0 a, div.fixed.bottom-0 button")
        check(len(links) == 5, f"bottom bar has 5 targets ({len(links)})")
        labels = []
        for el in links:
            t = (await el.inner_text()).strip()
            labels.append(t)
        for expected in ("Home", "Budget", "Procurement", "NTA Chain", "Data"):
            check(any(expected in l for l in labels), f"bottom bar label rendered: {expected}")
        # D59: generic template destinations must be gone from the bar
        for removed in ("Search", "Map", "Community", "Analytics"):
            check(not any(removed in l for l in labels), f"removed template label absent from bar: {removed}")

        # --- Data button opens the sheet ---
        data_btn = await page.query_selector('button[aria-label*="Data viewers"]')
        check(data_btn is not None, "Data overflow button present with aria-label")
        check(await data_btn.get_attribute("aria-haspopup") == "dialog", "Data button aria-haspopup=dialog")
        check(await data_btn.get_attribute("aria-expanded") == "false", "Data button aria-expanded=false initially")
        await data_btn.click()
        await page.wait_for_timeout(300)
        check(await data_btn.get_attribute("aria-expanded") == "true", "Data button aria-expanded=true when open")

        # --- sheet is an accessible dialog ---
        dialog = await page.query_selector('[role="dialog"]')
        check(dialog is not None, "sheet renders role=dialog")
        check(await dialog.get_attribute("aria-modal") == "true", "sheet aria-modal=true")
        labelledby = await dialog.get_attribute("aria-labelledby")
        check(labelledby is not None, "sheet aria-labelledby present")
        if labelledby:
            heading = await page.query_selector(f"#{labelledby}")
            check(heading is not None, "sheet labelled by a visible heading")
            if heading:
                check("Verified data" in (await heading.inner_text()), "sheet heading names verified data viewers")

        # --- all 4 data pages listed with text labels (scoped to the dialog) ---
        dialog_text = await dialog.inner_text()
        for path, label in DATA_PAGES:
            check(label in dialog_text, f"sheet lists destination: {label}")
        # D59: Procurement and NTA Chain moved to the main bar, not the sheet
        for moved in ("Procurement", "NTA Chain"):
            check(moved not in dialog_text, f"main-bar destination not duplicated in sheet: {moved}")
        check("Read-only surfaces" in dialog_text, "sheet explains read-only posture")

        # --- focus moved into the sheet ---
        focused_in_sheet = await page.evaluate(
            "() => { const d = document.querySelector('[role=dialog]'); return d ? d.contains(document.activeElement) : false; }"
        )
        check(focused_in_sheet, "focus moves into the sheet on open")

        # --- focus trap: Tab from last wraps to first ---
        await page.keyboard.press("Shift+Tab")  # from first -> should wrap to last
        still_in = await page.evaluate(
            "() => { const d = document.querySelector('[role=dialog]'); return d ? d.contains(document.activeElement) : false; }"
        )
        check(still_in, "focus trap keeps focus inside the sheet (Shift+Tab wrap)")

        # --- Escape closes and restores focus to trigger ---
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(200)
        dialog_after = await page.query_selector('[role="dialog"]')
        check(dialog_after is None, "Escape closes the sheet")
        focus_restored = await page.evaluate(
            "() => document.activeElement?.getAttribute('aria-label')?.includes('Data viewers') ?? false"
        )
        check(focus_restored, "focus restored to the Data trigger after Escape")

        # --- navigate via the sheet ---
        await data_btn.click()
        await page.wait_for_timeout(300)
        errata_btn = await page.query_selector('[role="dialog"] button:has-text("Errata")')
        check(errata_btn is not None, "Errata destination button present in sheet")
        if errata_btn:
            await errata_btn.click()
            await page.wait_for_timeout(800)
            check("/errata" in page.url, f"tapping Errata navigates to /errata (url={page.url})")
            dialog_gone = await page.query_selector('[role="dialog"]')
            check(dialog_gone is None, "sheet closes after navigation")

        # --- Data button active state on a data page ---
        data_btn2 = await page.query_selector('button[aria-label*="Data viewers"]')
        cls = await data_btn2.get_attribute("class")
        check("text-[#1A3E73]" in (cls or ""), "Data button shows active state on a data page")

        # --- no console errors, no overflow ---
        check(len(console_errors) == 0, f"no console errors ({console_errors[:2]})")
        overflow = await page.evaluate(
            "() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1"
        )
        check(not overflow, "no horizontal overflow at 375px")

        await browser.close()

    print()
    if failures:
        print(f"RESULT: FAIL — {len(failures)} check(s) failed")
        for f in failures:
            print(f"  - {f}")
        sys.exit(1)
    print("RESULT: PASS — all mobile bottom-nav Data sheet checks passed")


if __name__ == "__main__":
    asyncio.run(main())
