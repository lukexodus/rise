# Data Sources — Recon Findings

Hands-on recon, 2026-12-27 (Slice 1). These are measured findings, not plans.
Raw files were kept out of the repo during recon (`/tmp/rise-data/`); any future import script must record provenance (URL, access date, sha256) per import.

Tooling note: the FY2026 sheet XML is ~560 MB uncompressed — `openpyxl` needs ~15 min for a full pass; `pandas` with the `calamine` engine (Rust) does it in ~2–3 min (longer under memory pressure). Recon venv: `/tmp/rise-venv` (system pandas + python-calamine).

---

## 1. DBM General Appropriations Act (GAA) — primary source, verified working

**FY2026 "by object" Excel:**
- File: `https://www.dbm.gov.ph/wp-content/uploads/GAA/GAA2026/FY2026-GAA-Byobject.xlsx`
- 64,536,763 bytes · sha256 `461b3ae2ba031e324d888f3c73318766592ef0218b41d7181ec09431da4adbf2` · accessed 2026-12-27
- Landing page: `https://www.dbm.gov.ph/index.php/2026/general-appropriations-act-gaa-fy-2026`
- Also on that page: per-agency PDFs (`.../GAA2026/VolumeIA/<AGENCY>.pdf`) and the Official Gazette PDF — usable as an independent reconciliation reference.
- **FY2025 equivalent downloaded valid on retry (2026-12-27):** `https://www.dbm.gov.ph/wp-content/uploads/GAA/GAA2025/GAA-2025.xlsx` — 68,455,361 bytes, 723,105 data rows × 20 cols (dimension A1:T723106), same structure as FY2026. Official FY2025 total configured in `OFFICIAL_TOTALS` as **6,326,324,300 thousand (exact, verified directly from DBM's annex PDF)** — import pending (see Next steps).

**Structure (both years):** one sheet, ~737k (FY2026) / ~723k (FY2025) data rows × 20 columns.
`SORDER, DEPARTMENT, UACS_DPT_DSC, AGENCY, UACS_AGY_DSC, PREXC_FPAP_ID, PREXC_LEVEL, DSC, OPERUNIT, UACS_OPER_DSC, UACS_REG_ID, UACS_OPERDIV_ID, UACS_DIV_DSC, FUNDCD, UACS_FUNDSUBCAT_DSC, UACS_EXP_CD, UACS_EXP_DSC, UACS_OBJ_CD, UACS_OBJ_DSC, AMT`

Hierarchy: department → agency → PREXC program (levels) → operating unit → region → division → fund → expenditure class → object of expenditure → amount.

**Units: `AMT` is in THOUSANDS of pesos** (verified by reconciliation below and by the Senate anchor).

### Reconciliation — evidence gate PASSED at national level (FY2026)
- The **last row** (index 736847) is a grand-total row: every dimension null, `AMT = 6,793,162,000`.
- **Detail rows** (532,108 rows carrying amounts, excluding that row) sum to **6,793,162,000 thousand = ₱6,793,162,000,000**.
- Official FY2026 GAA total: **₱6,793,162,000,000 exactly — RA 12314, signed 2026-01-05**, verified **directly from DBM's own annex PDF** (`e-Fund_Releases/Status-of-Allotment-Releases/2026/June/By-Department-June-2026.pdf`: "TOTAL 6,793,162,000" thousand pesos, original program). Announced as ₱6.793T (PCO, PNA, Philstar). Match to the peso.
- **FY2025 exact total also verified directly from DBM's annex PDF** (`.../2025/January/By-Department-January-2025.pdf`): "TOTAL 6,326,324,300" thousand pesos = **₱6,326,324,300,000 — RA 12116, signed 2024-12-30** (announced ₱6.326T after ₱194B vetoes). Both years configured in `OFFICIAL_TOTALS` with exact figures, tolerance 1 thousand — no circular checks (expected values come from DBM documents, never from the file being checked).
- Bonus from the annexes (future feature): release status — FY2026 releases stood at 6,108,519,273 thousand (89.9% of program) in the June 2026 report; FY2025 at 4,102,641,640 thousand (64.9%) in the January 2025 report. "Appropriated vs released" is a natural RISE view.
- A naive sum of the whole file = 13,586,324,000 = **exactly 2× the budget**. → **Rule: always exclude the all-null grand-total row before aggregating.**
- Cross-checks that also tie out:
  - Expenditure classes sum exactly to the total: Personnel Services ₱1.844T, MOOE ₱2.980T, Capital Outlays ₱1.019T, Financial Expenses ₱950B.
  - Fund `10401258` = ₱1.19T = National Tax Allotment; fund `10401110` = ₱950B = debt interest payments.
  - Senate detail sum = ₱8.82B (official 2026 proposals ranged ₱7.5–9.67B — plausible; exact enacted figure to confirm against the Official Gazette PDF).

### Data-quality caveats discovered (all encoded in `scripts/import_gaa.py`)
1. **Grand-total row** must be excluded (see above).
2. **Amounts legitimately repeat** across operating units/divisions (same program + object + amount in many rows). Do **not** deduplicate on (program, object, amount).
3. **Agency names are not unique across departments** ("Office of the Secretary" exists in many departments). Always group by (department, agency).
4. **Some project-description rows carry no `AMT`** (e.g., several DA farm-to-market road project rows naming Batac barangays). Amounts may sit on sibling rows — handle nulls explicitly, never silently drop.
5. `PREXC_LEVEL`: amounts appear on level 7 (detail) and level 3 (lump sums, incl. per-LGU NTA allocations); rollup rows have empty `AMT`.
6. **Header names differ between fiscal years**: FY2025 uses `UACS_SOBJ_CD`/`UACS_SOBJ_DSC` where FY2026 uses `UACS_OBJ_CD`/`UACS_OBJ_DSC` (same 20-column layout otherwise, AMT at column T in both). The pipeline normalizes via `COLUMN_ALIASES` and fails loudly on unknown schemas — the FY2025 import initially failed on exactly this, which is the gate working as intended.

---

## 2. Batac / Region I relevance (pilot) — real data exists today

From the FY2026 GAA file alone (now also in `public/data/gaa-fy2026.json`):
- **382 amount-carrying rows mention "Batac" → ₱1,165,186,000 total:**
  - State Universities and Colleges: **₱480.0M** (Batac hosts MMSU's main campus — confirm which SUC)
  - DepEd: **₱446.7M**, of which **359 rows have Batac as the operating unit/division**: Division of Batac City ₱320.7M, City of Batac NHS Poblacion ₱50.5M, Batac NHS ₱20.9M, Cabatacan HS ₱17.1M, + 5 more named schools
  - DPWH: **₱238.5M**
- **591 rows mention "Batac" in total** (incl. null-amount rows) — e.g., DA "Concreting of … FMR, Brgy. …, Batac City, Ilocos Norte" farm-to-market road projects (amounts on sibling rows; 50 such project rows listed in the JSON).
- **6,246 rows mention "Ilocos Norte" → ₱11.89B** (incl. DAR PARO–Ilocos Norte operating expenses).
- **Region I (`UACS_REG_ID = 1`): 30,944 detail rows → ₱157.45B**; incl. Division of Ilocos Norte ₱3.67B, Division of Laoag City ₱850M, Mariano Marcos Memorial Hospital ₱3.04B. (Rows with region code 1 but no operating-unit name aggregate ₱70.5B — labelled "(unspecified)" in output.)
- **Batac's own NTA share is NOT in this file**: the 20 level-3 NTA/lump-sum rows (₱1.299T total) do not name LGUs in any text column. Source it from DBM's NTA-per-LGU publication or BLGF instead.
- The LGU's **own corporate budget** (Batac City's local budget) is not in the GAA at all — that comes from BLGF / DILG Full Disclosure Portal / the LGU itself (partnership track).

---

## 2b. Batac City LGU own funds — city documents + BLGF By-LGU SRE (found 2026-12-27)

The LGU's own budget side (previously a documented gap) is publicly available:

| Source | URL | What it gives |
|---|---|---|
| Batac SRE Q1 2026 (BLGF format) | `batac.gov.ph/.../STATEMENT-OF-RECEIPTS-AND-EXPENDITURES-Q1-2026.xls` | FY2026 income targets + Q1 2026 actuals |
| Batac Annual Budget FY2026 (LBP Form 2) | `batac.gov.ph/.../BATAC-ANNUAL-BUDGET-2026.xlsx` | Appropriations GRAND TOTAL **₱1,371,443,873.09** (expenditures side filled; receipts side is an unfilled stale template) |
| Annual budget reports FY2024 / FY2025 | `batac.gov.ph/.../ANNUAL-BUDGET-REPORT-ANNUAL-CY-2024.xlsx`, `.../ANNUAL-BUDGET-REPORT-ANNUAL-2025.xlsx` | Prior-year appropriations (FY2024 GRAND TOTAL **₱857,266,938.66**; FY2025 totals row kept verbatim — no clean label) |
| 20% NTA Development Fund utilization Q1 2026 (FDP Form 7) | `batac.gov.ph/.../20-OF-THE-NATIONAL-TAX-ALLOTMENT-UTILIZATION-Q1-2026.xlsx` | **₱180,337,633** program, 27 projects with barangay locations, certified by City Budget Officer + Mayor |
| BLGF By-LGU SRE FY2025 (Preliminary) / FY2024 | `blgf.gov.ph/.../By-LGU-SRE-2025.xlsx`, `.../By-LGU-SRE-2024.xlsx` | All-LGU actuals; Batac row extracted (WAF blocks plain curl — retrieved via browser request context) |

**Key figures (Batac City):**
- **NTA share: ₱668,190,387 (FY2024 actual) → ₱792,683,507 (FY2025 actual, preliminary) → ₱906,688,165 (FY2026 budgeted)** — +18.6% then +14.4%
- FY2026 income target **₱1,379,761,909.69** (NTA 65.7%; other national-tax shares ₱302,186,037 incl. RA 7171 tobacco funds; local sources ₱170,887,707.69)
- FY2025 actuals: total operating income ₱972,525,991.29; operating expenditures ₱618,643,320.42; **fund/cash balance end ₱2,598,240,767.91**
- Q1 2026 actuals: income ₱578,725,684.51 (NTA received ₱226,672,042 = exactly one quarter of the FY target); operating expenditures ₱76,331,963.40
- 20% Development Fund FY2026 program: **₱180,337,633** (19.89% of NTA) across 27 projects (fertilizer ₱60.6M, water pumps ₱22M, slope protection ₱10M, wastewater treatment ₱8M…)

**Pipeline:** `scripts/import_lgu_batac.py` → `public/data/lgu-batac.json` with per-file sha256 provenance and 4 reconciliation checks, **all PASS**: BLGF balance continuity (FY2024 end = FY2025 beginning, exactly ₱2,721,893,465.33), quarterly NTA release (Q1 × 4 = target ± ₱3), 20% DF ratio (19.89%), budget-vs-SRE (informational, diff −₱8.32M).

**Caveats:** city LBP files carry stale template labels (2019/2021, "Internal Revenue Allotment"); BLGF files say "In Php Million" but values are pesos (cross-checked against Batac's own peso-denominated SRE); BLGF FY2025 is Preliminary; the FY2025 LBP totals row has no clean GRAND TOTAL label (kept verbatim).

## 3. Other sources — access status (probed 2026-12-27)

| Source | URL | Status | Notes |
|---|---|---|---|
| DBM | dbm.gov.ph | 200 OK | GAA Excel + PDF direct links; HEAD requests return 403 — use GET; browser UA set by pipeline |
| data.gov.ph | data.gov.ph | 200 OK | Angular SPA; `/api` and `/robots.txt` return SPA HTML — no public API discovered yet; needs browser-based investigation |
| PhilGEPS | philgeps.gov.ph | 200 OK | Open-data pages exist (`/CmsHomePages/open-data`, `/CmsHomePages/open_data_grid`) but downloads are an interactive JS grid — needs browser-driven extraction. PS-DBM Statistical Bulletins 2023–2025 PDFs published. Site behind WAF (Dynatrace); robots.txt is not a real file |
| COA | coa.gov.ph | 403 | Blocked even with browser User-Agent — audit reports need another route |
| BLGF | blgf.gov.ph | 200 with browser UA on first probe; flaky on retry (timeout) | LGU financial data — key for the Batac pilot; retry with backoff or use a browser |
| DILG FDP | fdp.dilg.gov.ph | Unreachable (connection failure, http + https) | Full Disclosure Portal (LGU budgets) — retry from a PH network or via DILG contact |

---

## 4. Implications for architecture (inputs to ADR 0001)

- ~737k rows / 64 MB per fiscal year → import into a real database when write features start; until then, aggregated static JSON (current thin slice) is sufficient and fastest for low-bandwidth users.
- Every import records provenance: source URL, access date, sha256, and a reconciliation report (detail sum vs. grand-total row vs. official total). Pipeline exits non-zero on mismatch.
- Every displayed figure carries: units label, fiscal year, source link, and reconciliation status (✓/✗) — implemented on `/budget`.
- Licensing: the GAA is a public law (RA 12314); DBM's terms for bulk redistribution still to be confirmed — **TODO before any public launch**.

## Slice 1 thin slice — BUILT 2026-12-27
- `scripts/import_gaa.py`: provenance + reconciliation gate (exit 2 on FAIL) + aggregated JSON. Run took ~8 min under memory pressure (calamine engine).
- Output: `rise-frontend/public/data/gaa-fy2026.json` (167,744 bytes, committed) — reconciliation **PASS** (detail sum = file grand-total row = official RA 12314 total = 6,793,162,000 thousand PHP).
- Frontend: `/budget` route (`RealBudgetPage.tsx`) with reconciliation badge, full provenance, national / Batac / Region I views; sidebar + bottom-nav links added; existing prototype pages untouched.
- Verified: JSON internal-consistency checks pass (department, expenditure-class, and line-item sums each equal their totals); `vite build` passes (2176 modules); `dist/data/gaa-fy2026.json` present.

## Next steps
1. ~~Extract a clean Batac slice~~ — done (382 line items + 50 no-amount project rows in the JSON).
2. ~~Verify + configure official totals~~ — done for BOTH years, exact figures verified directly from DBM annex PDFs (FY2026: 6,793,162,000; FY2025: 6,326,324,300 thousand).
3. ~~Re-run FY2026 import~~ and ~~import FY2025~~ — both done and verified (PASS, official_diff 0.0 both years; `dist` ships both JSONs). FY2025 Batac slice: **₱2,295,335,000** (464 line items, 638 mentions; DPWH ₱1.91B, DepEd ₱386.7M) vs FY2026 **₱1,165,186,000** (382 line items; SUCs ₱480M, DepEd ₱446.7M, DPWH ₱238.5M); Ilocos Norte mentions FY2025 ₱30.79B vs FY2026 ₱11.89B. Large year-over-year shifts (methodology caveat: text-mention matching, coverage varies by year) → **year-over-year comparison is a priority `/budget` feature**.
4. ~~Browser smoke test of `/budget`~~ — done (HTTP 200 + headless Chromium screenshot visually verified).
5. ~~GitHub Action for scheduled re-import~~ — written (`.github/workflows/gaa-import.yml`, YAML-validated); activates on push (D9).
6. PhilGEPS open-data extraction via a real browser (JS grid); BLGF retry with backoff; COA/FDP alternates; source Batac's NTA share (DBM NTA-per-LGU publication).
7. Confirm DBM redistribution terms; lawyer consult against `docs/legal-issues.md`; first OJT interviews against `docs/interview-questions.md`.
8. ~~Fiscal-year switcher on `/budget`~~ — done (FY2025/FY2026 toggle, deep-linkable via `?fy=2025`, plus a year-over-year comparison table with direction-only arrows and an explicit methodology caveat; verified by headless screenshots of both views, deltas cross-checked against the JSONs). Ratify ADR 0001 with external second opinion (loom shuttle once auth is fixed).
