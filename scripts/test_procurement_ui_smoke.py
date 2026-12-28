"""Browser smoke test for the procurement page's fail-closed amount display.

Optional integration test (needs Playwright + a running preview):
  RISE_PHILGEPS_JSON=/tmp/philgeps-full-v18.json \
  RISE_PREVIEW_URL=http://127.0.0.1:4173/procurement \
    python3 scripts/test_procurement_ui_smoke.py

Verifies that no monetary amount appears in any text node or attribute outside
the explicitly labeled audit-only collapsibles (desktop and mobile), that the
opt-in inline-amount toggle never reveals amounts on flagged notices, and that
audit details preserve the figures on demand with a never-cite warning. Skips
cleanly when the generated artifact is absent.
"""
import asyncio
import json
import os
import sys
from playwright.async_api import async_playwright

URL = os.environ.get("RISE_PREVIEW_URL", "http://127.0.0.1:4173/procurement")
ARTIFACT = os.environ.get("RISE_PHILGEPS_JSON", "/tmp/philgeps-full-v18.json")

if not os.path.exists(ARTIFACT):
    if os.environ.get("RISE_PHILGEPS_JSON"):
        print(f"FAIL artifact required but missing: {ARTIFACT}")
        sys.exit(2)
    print(f"SKIP artifact not found: {ARTIFACT}")
    sys.exit(0)


def available_total_strings():
    """Every audit-only available total, in the formats the UI could print."""
    data = json.load(open(ARTIFACT))
    values = set()

    def add(value):
        if value is None:
            return
        values.add(float(value))

    for scope in ("city_lgu", "location_context"):
        block = data[scope]
        add(block.get("abc_available_total_php"))
        add(block.get("contract_available_total_php"))
        for row in block.get("by_period", []):
            add(row.get("abc_available_php"))
    strings = set()
    for value in values:
        strings.add(str(value))
        strings.add(f"{value:,}")
        strings.add(f"{value:,.1f}")
        strings.add(f"{value:,.2f}")
        strings.add(str(int(value)) if float(value).is_integer() else str(value))
        strings.add(f"{int(value):,}" if float(value).is_integer() else f"{value:,}")
    return sorted(strings)


AVAILABLE_STRINGS = available_total_strings()
PERIODS = json.load(open(ARTIFACT))["coverage"]["periods"]

# Generic amount patterns apply everywhere EXCEPT (a) audit-only collapsibles
# and (b) the primary-source evidence narratives, whose quoted amounts come
# from signed documents. The available-total strings are forbidden EVERYWHERE
# outside the audit collapsibles, including the evidence narratives.
LEAK_SCAN = r"""
({includeAudit, availableStrings}) => {
  const details = [...document.querySelectorAll('details')].filter(d =>
    (d.querySelector('summary')?.textContent || '').toLowerCase().includes('audit-only'));
  const auditRoots = new Set(details);
  // Only signed-document entries are exempt from generic amount patterns;
  // curated notice-review entries keep their amounts inside audit-only details.
  const evidenceRoots = new Set([...document.querySelectorAll('#identity-evidence article')].filter(a =>
    a.getAttribute('data-amount-provenance') === 'signed_lgu_documents'));
  const inside = (el, roots) => { let n = el; while (n) { if (roots.has(n)) return true; n = n.parentElement; } return false; };
  const generic = [/₱\s?\d/, /PHP\s?\d[\d,]*/i, /\d{1,3}(,\d{3})+\.\d{2}/];
  const leaks = [];
  const scan = (text, kind, tag, attr, skipGeneric) => {
    if (!text) return;
    if (availableStrings.some(p => text.includes(p))) {
      leaks.push({kind, tag, attr, rule: 'available-total', text: text.trim().slice(0, 160)});
    } else if (!skipGeneric && generic.some(p => p.test(text))) {
      leaks.push({kind, tag, attr, rule: 'generic', text: text.trim().slice(0, 160)});
    }
  };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const parent = node.parentElement;
    if (!parent) continue;
    const inAudit = inside(parent, auditRoots);
    if (inAudit && !includeAudit) continue;
    scan(node.nodeValue, 'text', parent.tagName, null, inAudit || inside(parent, evidenceRoots));
  }
  for (const el of document.querySelectorAll('*')) {
    const inAudit = inside(el, auditRoots);
    if (inAudit && !includeAudit) continue;
    const skipGeneric = inAudit || inside(el, evidenceRoots);
    for (const attr of el.attributes) scan(attr.value, 'attr', el.tagName, attr.name, skipGeneric);
  }
  return leaks;
}
"""

FLAGGED_CARD_SCAN = r"""
() => {
  const patterns = [/₱\s?\d/, /PHP\s?\d[\d,]*/i, /\d{1,3}(,\d{3})+\.\d{2}/];
  const details = [...document.querySelectorAll('details')].filter(d =>
    (d.querySelector('summary')?.textContent || '').toLowerCase().includes('audit-only'));
  const auditRoots = new Set(details);
  const insideAudit = (el) => { let n = el; while (n) { if (auditRoots.has(n)) return true; n = n.parentElement; } return false; };
  const flagged = (el) => {
    const card = el.closest ? el.closest('article[data-card-blocked="true"]') : null;
    return card ? ['data-card-blocked'] : null;
  };
  const bad = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walker.nextNode())) {
    const text = node.nodeValue || '';
    if (!patterns.some(p => p.test(text))) continue;
    const parent = node.parentElement;
    if (!parent || insideAudit(parent)) continue;
    const badges = flagged(parent);
    if (badges) bad.push({kind: 'text', text: text.trim().slice(0, 80), badges});
  }
  for (const el of document.querySelectorAll('*')) {
    if (insideAudit(el)) continue;
    const badges = flagged(el);
    if (!badges) continue;
    for (const attr of el.attributes) {
      if (patterns.some(p => p.test(attr.value))) {
        bad.push({kind: 'attr', attr: attr.name, value: attr.value.slice(0, 80), badges});
      }
    }
  }
  return bad;
}
"""


async def leak_scan(page, include_audit=False):
    return await page.evaluate(LEAK_SCAN, {"includeAudit": include_audit, "availableStrings": AVAILABLE_STRINGS})


def verified_text_strings():
    """Free-text strings the raw verifier pins; the UI must render them verbatim."""
    data = json.load(open(ARTIFACT))
    strings = []
    for check in data["provenance"].get("checks", []):
        if check.get("detail"):
            strings.append(check["detail"])
    strings.extend(data["provenance"].get("caveats", []))
    for scope in ("city_lgu", "location_context"):
        for field in ("abc_basis", "contract_basis", "scope_caveat"):
            if data[scope].get(field):
                strings.append(data[scope][field])
    for source in data["provenance"].get("sources", []):
        if source.get("system"):
            strings.append(source["system"])
        if source.get("sha256"):
            strings.append(source["sha256"])
    return strings


VERIFIED_STRINGS = verified_text_strings()


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
        page = await browser.new_page(viewport={"width": 1280, "height": 1800})
        errors, console = [], []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda msg: console.append((msg.type, msg.text)) if msg.type in ["error", "warning"] else None)
        response = await page.goto(URL, wait_until="networkidle", timeout=90000)
        await page.wait_for_timeout(2000)
        print("HTTP", response.status if response else None)
        text = await page.locator("body").inner_text()
        checks = {
            "withheld_headline": "Withheld" in text,
            "reconciliation_queue": "Reconciliation queue" in text,
            "identity_evidence": "Primary-source identity evidence" in text,
            "evidence_documents": "NOA — Well-Milled Rice" in text and "sha256" in text,
            "evidence_amount_provenance_label": "Amount provenance:" in text,
            "evidence_signed_label": "signed LGU documents (NOA/PO/NTP PDFs, SHA-256 pinned)" in text,
            "evidence_review_label": "curated PhilGEPS notice review — source-reported amounts, audit only" in text,
            "ranking_withheld": "Ranking withheld" in text,
            "audit_detail_present": "Audit-only available amounts" in text,
            "audit_only_footnote": "can include unresolved duplicate" in text,
            "resolution_wording": "unresolved" in text and "resolved distinct" in text,
            "inline_toggle_default_off": not await page.locator('input[type="checkbox"]:visible').first.is_checked(),
        }
        print("CHECKS", checks)
        assert all(checks.values()), checks

        leaks = await leak_scan(page)
        print("LEAKS_INITIAL", leaks[:10], "count", len(leaks))
        assert not leaks, leaks[:10]

        # The UI must render exactly the free-text strings the raw verifier
        # pins — no truncated, altered, or injected display text.
        hrefs = await page.evaluate("[...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))")
        artifact_data = json.load(open(ARTIFACT))
        for source in artifact_data["provenance"].get("sources", []):
            url = source.get("url", "")
            assert url.startswith("https://"), url
            assert url in hrefs, f"source URL not rendered: {url}"
        print("SOURCE_HREFS_OK", len(artifact_data["provenance"].get("sources", [])))
        # Source metadata lives in a collapsed details section; expand it so
        # this check sees exactly what a reader sees when the section is opened.
        await page.locator('summary:has-text("Source files & SHA-256 provenance")').first.click()
        await page.wait_for_timeout(300)
        text = await page.locator("body").inner_text()
        body_text = " ".join(text.split())
        missing = [string for string in VERIFIED_STRINGS if " ".join(string.split()) not in body_text]
        print("VERIFIED_TEXT_STRINGS", len(VERIFIED_STRINGS), "missing/altered:", len(missing))
        assert not missing, missing[:3]

        # Positive control: the detector must find amounts when the audit detail
        # is open and included in the scan.
        audit_summary = page.locator('summary:has-text("Audit-only available amounts")').first
        await audit_summary.click()
        await page.wait_for_timeout(300)
        audit_text = await page.locator('details:has-text("Audit-only available amounts")').first.inner_text()
        print("AUDIT_DETAIL_HAS_FIGURES", "1,769,808,544.5" in audit_text or "1,769,808,544.50" in audit_text,
              "| never-cite warning:", "never be cited as totals" in audit_text)
        assert "never be cited as totals" in audit_text
        detected = await leak_scan(page, include_audit=True)
        print("DETECTOR_POSITIVE_CONTROL", len(detected), detected[:3])
        assert detected, "detector found no amounts even inside the audit detail — the scan is broken"
        leaks_open = await leak_scan(page)
        print("LEAKS_AUDIT_OPEN", leaks_open[:10], "count", len(leaks_open))
        assert not leaks_open, leaks_open[:10]
        await audit_summary.click()
        await page.wait_for_timeout(200)
        await page.screenshot(path="/tmp/procurement-v7-top.png", full_page=False)

        search = page.locator('label:has-text("Search notices") input:visible')
        await search.fill("uniforms")
        await page.wait_for_timeout(400)
        print("SEARCH_UNIFORMS", await page.locator("p[aria-live='polite']").first.inner_text())
        leaks = await leak_scan(page)
        print("LEAKS_AFTER_SEARCH", len(leaks))
        assert not leaks, leaks[:10]
        await search.fill("food assistance")
        await page.wait_for_timeout(400)
        print("SEARCH_FOOD", await page.locator("p[aria-live='polite']").first.inner_text())
        food_card = page.locator('article:has-text("multi-award grain")').first
        assert await page.locator('article:has-text("multi-award grain")').count() >= 1
        summary = food_card.locator("summary").first
        await summary.click()
        await page.wait_for_timeout(300)
        card_text = await food_card.inner_text()
        print("VARIANTS_VISIBLE", "source variants" in card_text, "| has 5303156:", "5303156" in card_text,
              "| has 5303164:", "5303164" in card_text)
        assert "source variants" in card_text
        leaks = await leak_scan(page)
        print("LEAKS_CARD_OPEN", len(leaks), leaks[:5])
        assert not leaks, leaks[:10]
        # The flagged card's own audit detail preserves its figures on demand.
        card_audit = food_card.locator('summary:has-text("Audit-only available amounts")').first
        await card_audit.click()
        await page.wait_for_timeout(300)
        card_audit_text = await food_card.locator('details:has-text("Audit-only available amounts")').first.inner_text()
        print("CARD_AUDIT_HAS_FIGURES", "11,130,000" in card_audit_text, "| never-cite:", "never be cited as totals" in card_audit_text)
        assert "never be cited as totals" in card_audit_text
        leaks = await leak_scan(page)
        print("LEAKS_CARD_AUDIT_OPEN", len(leaks))
        assert not leaks, leaks[:10]
        await card_audit.click()
        await page.screenshot(path="/tmp/procurement-v7-food.png", full_page=False)

        await search.fill("")
        await page.wait_for_timeout(300)
        queue_button = page.locator('#reconciliation-queue button:has-text("linked notices")').first
        await queue_button.click()
        await page.wait_for_timeout(400)
        handoff_text = await page.locator("p[aria-live='polite']").first.inner_text()
        print("QUEUE_HANDOFF", handoff_text)
        assert "Showing 0 of 0" not in handoff_text, handoff_text
        assert await page.locator('text=Clear linked-notice filter').count() == 1

        # Cross-title regression: the combined "title A / title B" string used
        # to match nothing. The hand-off must show BOTH linked notice cards.
        canned_button = page.locator('#reconciliation-queue li:has-text("dduring") button').first
        await canned_button.click()
        await page.wait_for_timeout(400)
        canned_text = await page.locator("p[aria-live='polite']").first.inner_text()
        print("QUEUE_CROSS_TITLE_HANDOFF", canned_text)
        assert "Showing 2 of 2" in canned_text, canned_text
        for notice_id in ("philgeps-2f2520c8c073e9495ac434bc", "philgeps-c81ba58ba5b4448ccbe2bbfe"):
            card = page.locator(f'article[data-notice-id="{notice_id}"]')
            assert await card.count() == 1, f"missing linked card {notice_id}"
        print("QUEUE_CROSS_TITLE_CARDS 2/2 present")
        await page.locator('text=Clear linked-notice filter').click()
        await page.wait_for_timeout(300)

        await page.locator("select:visible").first.select_option("2026-Q3")
        await page.wait_for_timeout(400)
        print("PERIOD_Q3", await page.locator("p[aria-live='polite']").first.inner_text())
        await page.locator("select:visible").first.select_option("all")
        await page.wait_for_timeout(300)
        leaks = await leak_scan(page)
        print("LEAKS_FINAL", len(leaks))
        assert not leaks, leaks[:10]

        # Opt-in toggle: inline amounts may appear ONLY on fully clear cards,
        # never on cards with reconciliation/conflict/multi-award badges.
        await search.fill("")
        await page.wait_for_timeout(500)
        toggle = page.locator('input[type="checkbox"]:visible').first
        await toggle.check()
        await page.wait_for_timeout(500)
        inline_after_toggle = await leak_scan(page)
        print("LEAKS_TOGGLE_ON", len(inline_after_toggle))
        assert inline_after_toggle, "toggle did not reveal any clear-notice amounts"

        # Regression (review round v13): this notice is reconciliation-clear but
        # multi-award with a contract conflict. Card-level masking must keep ALL
        # of its amounts (ABC 14,993,350 and line budgets) out of inline view.
        await search.fill("11997237")
        await page.wait_for_timeout(500)
        flagged_card = page.locator('article:has-text("11997237")').first
        assert await flagged_card.count() == 1, "regression notice not found"
        assert "multi-award" in await flagged_card.inner_text()
        flagged_leaks = await page.evaluate(FLAGGED_CARD_SCAN)
        print("FLAGGED_CARD_INLINE_LEAKS", flagged_leaks[:5], "count", len(flagged_leaks))
        assert not flagged_leaks, flagged_leaks[:5]
        await flagged_card.locator('summary:has-text("Line items")').first.click()
        await page.wait_for_timeout(300)
        flagged_leaks = await page.evaluate(FLAGGED_CARD_SCAN)
        print("FLAGGED_CARD_LEAKS_LINE_ITEMS_OPEN", len(flagged_leaks))
        assert not flagged_leaks, flagged_leaks[:5]
        card_audit = flagged_card.locator('summary:has-text("Audit-only available amounts")').first
        await card_audit.click()
        await page.wait_for_timeout(300)
        card_audit_text = await flagged_card.locator('details:has-text("Audit-only available amounts")').first.inner_text()
        print("REGRESSION_CARD_AUDIT_HAS_ABC", "14,993,350" in card_audit_text)
        assert "14,993,350" in card_audit_text
        assert not await page.evaluate(FLAGGED_CARD_SCAN)
        await card_audit.click()

        # Exercise every flagged card across every period and all pagination,
        # with the toggle enabled, scanning text AND attributes each batch.
        period_select = page.locator("select:visible").first
        for period in PERIODS:
            await search.fill("")
            await period_select.select_option(period)
            await page.wait_for_timeout(400)
            for _ in range(40):
                badged = await page.evaluate(FLAGGED_CARD_SCAN)
                assert not badged, (period, badged[:5])
                more = page.locator('button:has-text("Show 25 more"):visible')
                if await more.count() == 0:
                    break
                await more.first.click()
                await page.wait_for_timeout(250)
            else:
                raise AssertionError(f"pagination did not finish for {period}")
            print("PERIOD_SCAN_OK", period)
        await period_select.select_option("all")
        await search.fill("")
        await toggle.uncheck()
        await page.wait_for_timeout(400)
        leaks = await leak_scan(page)
        print("LEAKS_TOGGLE_OFF_AGAIN", len(leaks))
        assert not leaks, leaks[:10]
        await page.screenshot(path="/tmp/procurement-v7-full.png", full_page=True)

        mobile = await browser.new_page(viewport={"width": 390, "height": 844})
        mobile_errors = []
        mobile.on("pageerror", lambda exc: mobile_errors.append(str(exc)))
        await mobile.goto(URL, wait_until="networkidle", timeout=90000)
        await mobile.wait_for_timeout(1500)
        dimensions = await mobile.evaluate("({inner: window.innerWidth, scroll: document.documentElement.scrollWidth, body: document.body.scrollWidth})")
        print("MOBILE_DIMENSIONS", dimensions, "errors", mobile_errors)
        print("MOBILE_NO_OVERFLOW", dimensions["scroll"] <= dimensions["inner"] + 1)
        assert dimensions["scroll"] <= dimensions["inner"] + 1, dimensions
        mobile_leaks = await leak_scan(mobile)
        print("MOBILE_LEAKS", len(mobile_leaks), mobile_leaks[:5])
        assert not mobile_leaks, mobile_leaks[:10]
        await mobile.screenshot(path="/tmp/procurement-v7-mobile.png", full_page=False)
        print("PAGE_ERRORS", errors)
        print("CONSOLE_WARNINGS_ERRORS", console[:20])
        await browser.close()
        if errors or mobile_errors:
            raise SystemExit(2)
        print("ALL V7 UI CHECKS PASSED")

asyncio.run(main())
