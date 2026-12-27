# RISE — Decision Log

Running record of decisions, so the reasoning survives beyond any single chat session.
Newest entries at the bottom. Format: date, decision, rationale, what would change it.

---

## 2026-12-27 — Project foundation (locked with maintainer)

**Purpose.** RISE (Responsibility, Integrity, Service, Excellence) is a civic-tech platform for the Philippines with two jobs:
1. Make public spending visible and traceable — national budget → agency → project → location — using **real, verifiable data** ("every peso visible").
2. Give citizens a credible channel to report problems on those projects (photos/evidence), tracked Pending → Reviewed → Resolved, with notifications.

**D1. Data strategy: hybrid.** Parse public sources now (DBM General Appropriations Act, PhilGEPS, COA audit reports, data.gov.ph, LGU postings) *and* pursue an official partnership/MOU in parallel.
*Rationale:* the app's core promise depends on real data; public sources are immediately available, partnership adds credibility and reliability.
*Would change if:* a partner agency offers a official data feed (then prioritize it), or public sources prove unusable (then partnership becomes the only path).

**D2. First real release: one LGU pilot, then scale.** Pilot = **Batac City, Ilocos Norte**, with published metrics and explicit scale/kill criteria.
*Rationale:* civic platforms live or die on real usage and trust; a pilot produces evidence, a national launch produces risk.

**D3. Batac connection is informal.** The maintainer's "contacts" are people they worked with during OJT on `batac-dms` at Batac City LGU — personal network, not an official channel. Interviews with them are informal (they speak personally, not for the LGU). Any official partnership is a separate, later step through proper LGU channels. The maintainer must not imply current LGU affiliation (they were OJT, not staff).

**D4. Citizen reports: tiered identity + moderation ("implement both").**
- Verified reporters: full status-tracking, priority moderation.
- Anonymous reports: still accepted, but held in a stricter moderation queue with limits.
*Rationale:* PH libel/cyberlibel exposure (RPC art. 353, RA 10175) and Data Privacy Act (RA 10173) obligations make unverified, unmoderated accusations a real legal risk for the operator. Interpretation of maintainer's "implement both" — confirm if meant differently.

**D5. Capacity: solo, part-time.** Process must stay lightweight: vertical slices, docs-as-we-go, no heavy ceremonies. Big upfront planning phases are explicitly out of scope (see D7).

**D6. Repository stays public** (github.com/lukexodus/rise, MIT). Consequences: never commit secrets or personal data; assume pushed content is permanently public; privacy/moderation design must be right from day one.

**D7. Planning is compressed, not big.** Rejected a heavy upfront "Phase 0 documentation" plan. Keep only what de-risks expensive-to-reverse decisions: (a) legal/privacy review before real citizen reports, (b) data rights + provenance before building on government data, (c) stack ADR before mass code. Everything else is decided just-in-time, one page, next to the code. Build in vertical slices, each gated on evidence *external* to us (figures reconcile with primary sources; independent review; real pilot usage).

**D8. Second opinions via `loom shuttle`** (multi-provider AI CLI on the maintainer's machine) for judgment-heavy reviews (stack ADR, legal issue-spotting) — used to poke holes in our work, not to generate more planning. Status: auth/Cloudflare fixes in progress in another session; blocked until then.

---

## Repo state at foundation (2026-12-27)
- Frontend-only prototype (Vite 6 + React 18 + TS + Tailwind v4 + Radix), exported from Figma Make.
- All data is mock JSON in `rise-frontend/src/data/` — no real data flows anywhere.
- No backend (docker-compose API service commented out), no tests, no CI, no lint config.
- Fixed at foundation: added `LICENSE` (MIT, was only mentioned in README), `SECURITY.md`, this log; `vercel.json` now builds `rise-frontend` correctly (was `outputDirectory: "build"` while Vite emits `dist`, and build ran at repo root where no package.json exists); `.gitignore` no longer excludes `package-lock.json` (lockfiles should be committed) and now ignores `dist/`, `.env*`.

---

## 2026-12-27 — D9. Thin slice shipped additive; commits local-only until push is authorized
- Built `/budget` (`RealBudgetPage.tsx`) + `scripts/import_gaa.py` + generated `rise-frontend/public/data/gaa-fy2026.json`; existing prototype pages untouched; sidebar + bottom-nav links added.
- Pipeline exits 2 on reconciliation FAIL (future CI gate); JSON carries provenance (source URL, sha256, accessed_at, units, caveats) and a reconciliation badge is shown in the UI.
- Verified: reconciliation PASS (detail sum = file grand-total row = official RA 12314 total); JSON internal-consistency checks pass; `vite build` passes; `dist/data/` ships the JSON.
- Repo checkpoints are **local commits only** — nothing pushed to public GitHub without the maintainer's explicit word.
- `docs/adr/0001-stack.md` proposed (static JSON now → Supabase when write features start) — **pending maintainer ratification + external second opinion** (loom shuttle auth blocked, another session fixing).

---

## 2026-12-27 — D10. Official totals come only from external primary sources; scheduled import workflow added
- Caught and fixed a circularity risk: `OFFICIAL_TOTALS` must **never** be set from the file being checked. Both exact totals were verified **directly from DBM's own annex PDFs** (e-Fund Releases, By-Department reports): FY2026 RA 12314 = 6,793,162,000 thousand; FY2025 RA 12116 = 6,326,324,300 thousand. Configured with per-FY tolerance; JSON records tolerance + diff.
- Added `.github/workflows/gaa-import.yml`: monthly scheduled re-import behind the reconciliation gate (fails loudly on mismatch) with auto-commit of the JSON diff as audit trail. **Activates only when pushed** (D9). YAML-validated locally.
- Annex PDFs also yielded release-status figures (FY2026 89.9%, FY2025 64.9% at report dates) — recorded in `docs/data-sources.md` as a future "appropriated vs released" view.

---

## 2026-12-27 — D11. `/budget` is now multi-year with YoY comparison
- Fiscal-year switcher (FY2025/FY2026) with deep-linkable `?fy=` param; YoY table (national, Batac total + by department, Region I, Ilocos mentions) with **direction-only arrows** (no good/bad coloring) and an explicit text-mention methodology caveat.
- Provenance UI now shows tolerance + official diff alongside the reconciliation status.
- Verified by headless Chromium screenshots of both `/budget` and `/budget?fy=2025`; every delta percentage cross-checked against the JSONs.
- YoY headline: Batac DPWH ₱1.91B (FY2025) → ₱238.5M (FY2026); SUCs ₱0 → ₱480M; Ilocos mentions ₱30.79B → ₱11.89B; national +7.4%.

---

## 2026-12-27 — D12. LGU own-funds data is now real and reconciled; wired into /budget
- `scripts/import_lgu_batac.py` reads 7 primary documents (Batac transparency portal: SRE Q1 2026, annual budgets FY2024–FY2026, 20% NTA Development Fund FDP Form 7; BLGF By-LGU SRE FY2024/FY2025) and emits `public/data/lgu-batac.json` with per-file sha256 provenance.
- 4 reconciliation checks, all PASS; gated checks exit 2 on FAIL: BLGF balance continuity (FY2024 end = FY2025 beginning = ₱2,721,893,465.33 exactly), quarterly NTA release (Q1 × 4 = FY target ± ₱3), 20% DF ratio (19.89%); budget-vs-SRE informational (diff −₱8.32M).
- `/budget` gained a "Batac City LGU — own funds" section: NTA series ₱668.19M (FY2024 actual) → ₱792.68M (FY2025 prelim) → ₱906.69M (FY2026 budgeted), FY2026 income target vs Q1 actuals, BLGF SRE actuals incl. fund balance end ₱2,598,240,767.91 (FY2025 prelim), 20% DF program ₱180,337,633 across 27 projects with barangay locations, and the check details. LGU caveats added to the amber "read before citing" panel. Section fetch is optional (page works without the file).
- Verified: scoped `tsc` clean on the page (project has no tsconfig — Figma Make scaffold), `vite build` OK, `dist/data/lgu-batac.json` ships, HTTP 200 on `/budget` + JSON, headless Chromium screenshot visually confirmed.
- Caveats honored: BLGF files labeled "In Php Million" but values are pesos (cross-checked); BLGF WAF blocks plain curl (retrieved via browser request context); BLGF FY2025 is Preliminary; city LBP files carry stale template labels.
