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
- **FY2025 equivalent downloaded valid on retry (2026-12-27):** `https://www.dbm.gov.ph/wp-content/uploads/GAA/GAA2025/GAA-2025.xlsx` — 68,455,361 bytes, 723,105 data rows × 20 cols (dimension A1:T723106), same structure as FY2026. Official FY2025 total NOT yet configured in `OFFICIAL_TOTALS` — verify the enacted figure before importing FY2025 (announced ≈ ₱6.326T; confirm via DBM/PCO).

**Structure (both years):** one sheet, ~737k (FY2026) / ~723k (FY2025) data rows × 20 columns.
`SORDER, DEPARTMENT, UACS_DPT_DSC, AGENCY, UACS_AGY_DSC, PREXC_FPAP_ID, PREXC_LEVEL, DSC, OPERUNIT, UACS_OPER_DSC, UACS_REG_ID, UACS_OPERDIV_ID, UACS_DIV_DSC, FUNDCD, UACS_FUNDSUBCAT_DSC, UACS_EXP_CD, UACS_EXP_DSC, UACS_OBJ_CD, UACS_OBJ_DSC, AMT`

Hierarchy: department → agency → PREXC program (levels) → operating unit → region → division → fund → expenditure class → object of expenditure → amount.

**Units: `AMT` is in THOUSANDS of pesos** (verified by reconciliation below and by the Senate anchor).

### Reconciliation — evidence gate PASSED at national level (FY2026)
- The **last row** (index 736847) is a grand-total row: every dimension null, `AMT = 6,793,162,000`.
- **Detail rows** (532,108 rows carrying amounts, excluding that row) sum to **6,793,162,000 thousand = ₱6,793,162,000,000**.
- Official FY2026 GAA total: **₱6.793 trillion — RA 12314, signed 2026-01-05** (PCO, PNA, Philstar). Match.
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
2. Verify + configure the official FY2025 total, then import FY2025 (file already downloaded valid).
3. PhilGEPS open-data extraction via a real browser (JS grid); BLGF retry with backoff; COA/FDP alternates; source Batac's NTA share (DBM NTA-per-LGU publication).
4. Browser smoke test of `/budget` (screenshot) — in progress.
5. GitHub Action for scheduled re-import + JSON diff as audit trail (ADR 0001 phase 1).
6. Confirm DBM redistribution terms; lawyer consult against `docs/legal-issues.md`; first OJT interviews against `docs/interview-questions.md`.
7. Ratify ADR 0001 with external second opinion (loom shuttle once auth is fixed).
