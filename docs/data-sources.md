# Data Sources — Recon Findings

Hands-on recon, 2026-12-27 (Slice 1). These are measured findings, not plans.
Raw files were kept out of the repo during recon (`/tmp/rise-data/`); any future import script must record provenance (URL, access date, sha256) per import.

Tooling note: the FY2026 sheet XML is ~560 MB uncompressed — `openpyxl` needs ~15 min for a full pass; `pandas` with the `calamine` engine (Rust) does it in ~2–3 min. Recon venv: `/tmp/rise-venv` (system pandas + python-calamine).

---

## 1. DBM General Appropriations Act (GAA) — primary source, verified working

**FY2026 "by object" Excel:**
- File: `https://www.dbm.gov.ph/wp-content/uploads/GAA/GAA2026/FY2026-GAA-Byobject.xlsx`
- 64,536,763 bytes · sha256 `461b3ae2ba031e324d888f3c73318766592ef0218b41d7181ec09431da4adbf2` · accessed 2026-12-27
- Landing page: `https://www.dbm.gov.ph/index.php/2026/general-appropriations-act-gaa-fy-2026`
- Also on that page: per-agency PDFs (`.../GAA2026/VolumeIA/<AGENCY>.pdf`) and the Official Gazette PDF — usable as an independent reconciliation reference.
- FY2025 equivalent exists (`.../GAA2025/GAA-2025.xlsx`) but the first download was truncated (40 MB, invalid zip) — retry with a longer timeout. FY2026 suffices for Slice 1.

**Structure:** one sheet, 736,848 data rows × 20 columns.
`SORDER, DEPARTMENT, UACS_DPT_DSC, AGENCY, UACS_AGY_DSC, PREXC_FPAP_ID, PREXC_LEVEL, DSC, OPERUNIT, UACS_OPER_DSC, UACS_REG_ID, UACS_OPERDIV_ID, UACS_DIV_DSC, FUNDCD, UACS_FUNDSUBCAT_DSC, UACS_EXP_CD, UACS_EXP_DSC, UACS_OBJ_CD, UACS_OBJ_DSC, AMT`

Hierarchy: department → agency → PREXC program (levels) → operating unit → region → division → fund → expenditure class → object of expenditure → amount.

**Units: `AMT` is in THOUSANDS of pesos** (verified by reconciliation below and by the Senate anchor).

### Reconciliation — evidence gate PASSED at national level
- The **last row** (index 736847) is a grand-total row: every dimension null, `AMT = 6,793,162,000`.
- **Detail rows** (532,108 rows carrying amounts, excluding that row) sum to **6,793,162,000 thousand = ₱6,793,162,000,000**.
- Official FY2026 GAA total: **₱6.793 trillion — RA 12314, signed 2026-01-05** (PCO, PNA, Philstar). Match.
- A naive sum of the whole file = 13,586,324,000 = **exactly 2× the budget**. → **Rule: always exclude the all-null grand-total row before aggregating.**
- Cross-checks that also tie out:
  - Expenditure classes sum exactly to the total: Personnel Services ₱1.844T, MOOE ₱2.980T, Capital Outlays ₱1.019T, Financial Expenses ₱950B.
  - Fund `10401258` = ₱1.19T = National Tax Allotment; fund `10401110` = ₱950B = debt interest payments.
  - Senate detail sum = ₱8.82B (official 2026 proposals ranged ₱7.5–9.67B — plausible; exact enacted figure to confirm against the Official Gazette PDF).

### Data-quality caveats discovered (all matter for the pipeline)
1. **Grand-total row** must be excluded (see above).
2. **Amounts legitimately repeat** across operating units/divisions (same program + object + amount in many rows). Do **not** deduplicate on (program, object, amount).
3. **Agency names are not unique across departments** ("Office of the Secretary" exists in many departments). Always group by (department, agency).
4. **Some project-description rows carry no `AMT`** (e.g., several DA farm-to-market road project rows naming Batac barangays). Amounts may sit on sibling rows — handle nulls explicitly, never silently drop.
5. `PREXC_LEVEL`: amounts appear on level 7 (detail) and level 3 (lump sums, incl. per-LGU NTA allocations); rollup rows have empty `AMT`.

---

## 2. Batac / Region I relevance (pilot) — real data exists today

From the FY2026 GAA file alone:
- **382 amount-carrying rows mention "Batac" → ₱1,165,186,000 total:**
  - State Universities and Colleges: **₱480.0M** (Batac hosts MMSU's main campus — confirm which SUC)
  - DepEd: **₱446.7M**, of which **359 rows have Batac as the operating unit/division**: Division of Batac City ₱320.7M, City of Batac NHS Poblacion ₱50.5M, Batac NHS ₱20.9M, Cabatacan HS ₱17.1M, + 5 more named schools
  - DPWH: **₱238.5M**
- **591 rows mention "Batac" in total** (incl. null-amount rows) — e.g., DA "Concreting of … FMR, Brgy. …, Batac City, Ilocos Norte" farm-to-market road projects (amounts on sibling rows).
- **6,246 rows mention "Ilocos Norte" → ₱11.89B** (incl. DAR PARO–Ilocos Norte operating expenses).
- **Region I (`UACS_REG_ID = 1`): 30,944 detail rows → ₱157.45B**; incl. Division of Ilocos Norte ₱3.67B, Division of Laoag City ₱850M, Mariano Marcos Memorial Hospital ₱3.04B.
- **Batac's own NTA share is NOT in this file**: the 20 level-3 NTA/lump-sum rows (₱1.299T total) do not name LGUs in any text column. Source it from DBM's NTA-per-LGU publication or BLGF instead.
- The LGU's **own corporate budget** (Batac City's local budget) is not in the GAA at all — that comes from BLGF / DILG Full Disclosure Portal / the LGU itself (partnership track).

---

## 3. Other sources — access status (probed 2026-12-27)

| Source | URL | Status | Notes |
|---|---|---|---|
| DBM | dbm.gov.ph | 200 OK | GAA Excel + PDF direct links; HEAD requests return 403 — use GET |
| data.gov.ph | data.gov.ph | 200 OK | Angular SPA; no CKAN-style API at `/api/3/action` — needs investigation |
| PhilGEPS | philgeps.gov.ph | 200 OK | Procurement data endpoints not yet probed (RA 12009 portal) |
| COA | coa.gov.ph | 403 | Blocked even with browser User-Agent — audit reports need another route |
| BLGF | blgf.gov.ph | 200 with browser UA (403 without) | LGU financial data — key for the Batac pilot |
| DILG FDP | fdp.dilg.gov.ph | Unreachable (connection failure, http + https) | Full Disclosure Portal (LGU budgets) — retry from a PH network or via DILG contact |

---

## 4. Implications for architecture (inputs to the stack ADR)

- ~737k rows / 64 MB per fiscal year → import into a real database (Postgres) via a Python pipeline; serve **aggregated** API responses to the frontend. Do not ship raw files to the browser.
- Every import records provenance: source URL, access date, sha256, and a reconciliation report (detail sum vs. grand-total row vs. Official Gazette).
- Every displayed figure carries: units label (thousands of PHP), fiscal year, source link, and reconciliation status (✓/✗).
- Licensing: the GAA is a public law (RA 12314); DBM's terms for bulk redistribution still to be confirmed — **TODO before any public launch**.

## Next steps
1. Extract a clean Batac slice (DepEd division + schools, DPWH, SUCs, DA projects with amounts resolved) — saved during recon at `/tmp/rise-data/batac_rows.pkl`.
2. Retry FY2025 download; probe PhilGEPS endpoints; find COA/FDP alternates; source Batac's NTA share.
3. Thin slice: import script → aggregated JSON → one real view in the existing prototype, with source links + reconciliation status.
4. Confirm DBM redistribution terms; draft the legal issue list for the lawyer consult.
