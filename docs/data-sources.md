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

**BLGF slice status (2026-12-28, D31):** `scripts/import_blgf_sre.py` v0.1.0 (stdlib-only) re-provisions and pins the two BLGF workbooks in `scripts/blgf-sre-source-manifest.json` — both re-downloads match the hashes recorded above EXACTLY (cross-session source stability). Access note: the BLGF WAF returns empty bodies to HTTP/2 curl; **HTTP/1.1 GET with a browser UA works**. The slice extracts the Batac scope row (exact 4-field match) with field-level provenance, verifies an 18-identity accounting tree (all pass on the Batac row both years; no identity violated on any of the 1,716 LGU rows), gates cross-year fund-balance continuity (₱2,721,893,465.33, diff 0.00), and gates a **cross-provider reconciliation: BLGF FY2025 Region I NTA actuals equal DBM LBM 90-A FY2025 Region I shares to the peso at all three available grains** (provinces ₱12,439,860,529 / cities ₱7,814,823,499 / municipalities ₱22,052,682,434; barangays have no BLGF row grain). Artifact `rise-frontend/public/data/blgf-sre-batac.json` — FY2024 PASS, FY2025 REVIEW (BLGF labels it Preliminary). Grain fact: one row per LGU (province/city/municipality); **no barangay grain and no national totals** (the FY2024 workbook notes some LGUs were not captured). Unit hazard: title cell says 'In Php Million' but values are pesos — recorded as observed label vs inferred unit (basis documented). Licensing: workbook metadata requires BLGF acknowledgement and restricts redistribution without written permission. 4 cells (Mandaluyong/Quezon City/Valenzuela FY2025, Makati FY2024, net-increase column) carry sub-centavo precision beyond noise tolerance and are withheld, named in the artifact for human adjudication.  The older `import_lgu_batac.py` raw files (/tmp/lgu) were re-provisioned on 2026-12-28 (D32): all five city files plus the BLGF pair match the committed artifact's recorded hashes EXACTLY, are pinned in `scripts/batac-city-source-manifest.json`, and are independently re-derived by `scripts/verify_lgu_batac_independent.py` — 70/70 gated checks PASS (SRE internal identities, quarterly NTA release diff ₱3.00, budget grand totals, FDP subtotals/grand total/project count 27, 20% DF ratio 19.89%, artifact + cross-artifact consistency); three attacks (forged value, forged pin, signatory injection) all FAIL the verifier and are re-runnable via `scripts/test_verify_lgu_attacks.py`. Surfaced findings: a #REF! error cell in the FY2026 budget GRAND TOTAL row (two other columns agree), and a ₱23,108,443.76 cross-source tension between the city SRE beginning cash and the BLGF FY2025 end balance (recorded for accounting review, not resolved by assumption). Raw city files contain signature blocks with personal names — never propagated; a generic detector blocklists them and the committed artifact is verified clean.

**Caveats:** city LBP files carry stale template labels (2019/2021, "Internal Revenue Allotment"); BLGF files say "In Php Million" but values are pesos (cross-checked against Batac's own peso-denominated SRE); BLGF FY2025 is Preliminary; the FY2025 LBP totals row has no clean GRAND TOTAL label (kept verbatim).

## 2c. PhilGEPS Open Data — downloadable procurement datasets (verified 2026-12-27)

**Source page:** `https://philgeps.gov.ph/CmsHomePages/open-data#datasets` (the page also embeds Power BI dashboards for Bids and Awards, Procuring Entities, and other views).

- The Datasets section exposes **89 public Google Drive downloads**, covering quarterly/annual extracts from 2000 through 2026, split between **PhilGEPS 1.5** and **mPhilGEPS**. The dataset anchors carry machine-readable `data-year`/`data-system`/`data-quarter` attributes (mapped 2026-12-28: PhilGEPS 1.5 coverage 2000–2026; **mPhilGEPS coverage 2022–2026**). The current pilot importer uses PhilGEPS 1.5 only; it does not merge the two systems and risk duplicate notices.
- **mPhilGEPS shape test (2026-12-28, D29):** the 2026 Q3 mPhilGEPS extract (81,801 rows, pinned in `scripts/mphilgeps-source-manifest.json`) has a genuinely different shape — 45 columns with different names, a **duplicated 'Item/Lot Name' header** (notice-side vs award-side), a different status vocabulary ('Published'/'CONCLUDED'/'CANCEL_APPROVED' outside the 1.5 set), and 'DD-Mon-YYYY' dates. The pilot importer **fails closed** on it with a precise missing-columns error; a prototype adapter (`scripts/import_mphilgeps.py`, positional schema-pinned mapping) parses it into the canonical model without touching the gated pipeline. The extract contains **no exact City of Batac PE rows**; its 31 Batac-location rows are PhilRice Batac Branch Station, DepEd Division of Batac City, and MMSU — substring 'BATAC' matching would corrupt the city scope, validating the exact-match rule. Cross-system merge rules do not exist yet; mPhilGEPS sources must not join the pilot config until they do.
- Configured coverage: **2025 Q1–Q4 and 2026 Q1–Q3**. Q4 2026 was not listed when accessed; coverage is therefore not a full FY2026 total. Every configured URL, local byte count, row count, schema, and SHA-256 is recorded in the generated JSON.
- Current 2026 files are comma-separated, 47 columns, with line-item rows and both bid/award field groups. The 2025 files vary: Q1–Q3 are comma-separated 46-column files; Q4 is tab-separated with a shifted legacy row layout. Detection uses header shape plus status/numeric-budget tripwires, not the delimiter alone; every row is validated.
- **Scope separation:** `city_lgu` is an exact normalized Procuring Entity match for `CITY OF BATAC, ILOCOS NORTE`. `location_context` is a superset containing every entity whose City/Municipality is Batac (including City Hall, the hospital, MMSU, national agencies, and barangays). Never add or subtract those scopes without a separate reconciliation.
- **Aggregation rule:** source rows are line items. ABC and Contract Amount repeat across rows, so row-level sums are invalid. Rows are unioned by real bid/award references and normalized metadata; bid reference `0` is a placeholder. Suspicious remaining splits fail closed, and incomplete/conflicting headline totals are `null` (never zero).
- **Award caveat:** many extracts have NULL award/contract fields. `Bid Notice Status = Awarded` is source-reported, not independent proof of award, payment, implementation, or completion. Contract headlines are withheld unless all award-bearing notices have one consistent amount.
- **Identity evidence example:** MMSU references `12353011` and `12353557` have identical title/date/ABC but different public solicitation numbers (`2025-06-181(06207512)` vs `2025-06-166(07308603)`), verified on their PhilGEPS notice pages 2026-12-27. They remain distinct notices; different real bid references are never merged by metadata alone. URLs and the observation are recorded in JSON `provenance.identity_evidence`.
- **Pipeline:** `scripts/import_philgeps.py` streams the raw files with the Python standard library; raw CSV/TSV files are not committed. `scripts/test_import_philgeps.py` (22 tests) covers placeholder keys, split identities, ID collisions, amount double-counting, corrected line items and preserved variants, period preservation, distinct awards, multi-award grain, cross-title duplicate signatures, comma/TSV legacy layouts, and end-to-end FAIL/PASS output consistency.
- **Fail-closed reconciliation (importer v0.4.0):** every same-title component pair is published with stable notice IDs and a date relation; exact line-item/amount/award-date matches gate even across different publication dates. A second pass flags **identical supplier/award-date/amount signatures across different titles** (gated when titles are substring/similar, review-only when unrelated). Multi-award components with no shared real bid reference gate the scope; multi-award contract amounts are withheld as ambiguous. Line items keep every source variant and conflicting item-budget totals are `null`, never summed. Withholding happens **before** checks are computed, and a `withheld_output_consistency` gate plus grouped-row `abc_withheld` flags prevent a FAIL file from contradicting itself.
- **Primary-source duplicate case (2026-12-27):** five PhilGEPS award records for Batac "food assistance" (three rice at ₱11,130,000, two canned goods at ₱5,670,000) were checked against the City of Batac's own signed NOA/PO/NTP documents, which show **one** rice award (Country Ricemill, 21,000 bags @ ₱530) and **one** canned-goods award (New Javier, ₱5,670,000), both dated 2 Oct 2024, emergency procurement. One PhilGEPS record names New Javier for rice, conflicting with the signed documents. Records stay gated and totals withheld pending LGU/BAC confirmation. Full record: [`docs/evidence/philgeps-batac-food-assistance-2024.md`](evidence/philgeps-batac-food-assistance-2024.md); URLs + SHA-256 also embedded in JSON `provenance.identity_evidence`.

## 2d. Batac City procurement portal — NOA/NTP/PO primary documents (found 2026-12-27)

- **URL:** `https://procurement.batac.gov.ph/` — the City Government of Batac's own Bids & Awards bulletin (WordPress). Sections: Opportunities (Invitation to Bid/RFQ), Bid Results, Addendum & Clarification; posts include **NOA (Notice of Award), NTP (Notice to Proceed), PO (Purchase Order)** with attached signed PDFs.
- **Machine-readable discovery:** WordPress JSON API works with plain GET — `/wp-json/wp/v2/search?search=<terms>`, `/wp-json/wp/v2/posts/<id>`, `/wp-json/wp/v2/pages/<id>`. Post content contains the PDF links; no authentication required for public posts.
- **Why it matters:** these are *award/contract* documents (supplier, amount, items, dates, mode of procurement), one step closer to actual spending than PhilGEPS budget notices. The food-assistance case above was resolved with them. The posts also name a BAC contact email and reference PhilGEPS (contact address not reproduced here — see the portal directly).
- **Status:** **thin slice imported (2026-12-28, D27–D28).** `scripts/import_batac_portal.py` reads locally-provisioned snapshots (WP-JSON + PDFs, never committed) pinned in `scripts/batac-portal-source-manifest.json`, extracts structured fields with page-image OCR as primary and the tripwire-gated text layer as cross-check, validates accounting identities, and emits `rise-frontend/public/data/batac-portal-awards.json` (status REVIEW by design: handwritten PO numbers and two illegible date stamps withheld with reasons). Independent second-config re-derivation (300 DPI / PSM 3) passes 158 checks; executed attacks (forged total, signatory injection, gate tampering) all fail the verifier. **Extraction caveat (binding):** embedded PDF text layers are untrustworthy on all six food-assistance documents (3 mirrored, 3 OCR-error) — page-image OCR is the primary channel; handwritten fields fail closed. Signed documents of real people are referenced by public URL + SHA-256 only, never republished; signatory names are excluded from the artifact. Wider portal coverage (more posts/years), a UI page, and domain-expert review remain future work.

## 2e. DBM Local Budget Memoranda — CY NTA-of-LGUs Annex A tables (found 2026-12-28)

- **Documents (all pinned in `scripts/dbm-nta-source-manifest.json`):** LBM No. 90-A (FY2025 FINAL, 2024-12-26, annex p.4), LBM No. 92 (FY2026 INDICATIVE, 2025-06-09, annex p.16), LBM No. 92A (FY2026 ADJUSTED, 2025-08-27, annex p.3), LBM No. 92B (FY2026 FINAL, 2025-12-26, annex p.4) — `dbm.gov.ph` → Local Budget Memorandum listing (Joomla article ids 3153 / 3434 / 3563 / 3765). GET works with a browser UA (HEAD returns 403).
- **Source characterization (binding for extraction):** these are **scanner products, not born-digital PDFs** (Producer: Kodak Capture Pro Software; landscape pages ~853.65×592.4 pt). The embedded text layer is the scanner's own OCR and is **untrustworthy**: peso-sign/leading-one artifacts in every annex header (`NTAP1,034,604,869,000`, `NTA PI,190,509,672,000`, `NTA Pl.190,509,672,000`), separator artifacts in cells (`11.266.846,178`, `13,115,412.171`, `239,045,960.732`), and roman-numeral mangling (`REGION 1`, `REGION |`, `REGION Il`). Ground truth is the page image.
- **What the annexes carry:** region × LGU-level **aggregates** (provinces / cities / municipalities / barangays / grand total per region) — **per-LGU shares are NOT published in the posted documents** (open item; DBM Regional Office notification or FOI follow-up is authorization-gated). The memo narrative names the formula factors: PSA Census of Population (2020 POPCEN per Proclamation No. 1179 for LBM 92; **2024 POPCEN per Presidential Proclamation No. 973** adopted by 92A/92B) and the LMB-certified Master List of Land Area; LBM 92 §2.2.1 (p.3) also publishes the pool's revenue-source control table (BIR ₱868,654,499,000 + BOC ₱321,788,965,000 + other agencies ₱66,208,000 = **₱1,190,509,672,000**, based on FY2023 actual collections) and states the FY2026 level is **₱155,904,803,000 / 15.07% higher** than FY2025 — which equals the annex-derived FY2026−FY2025 grand-total diff exactly.
- **Adjustment chain (documented by the memos themselves):** 92 (indicative, 2020 POPCEN) → 92A (adjusted for 2024 POPCEN) → 92B (final, further adjustments). Region I cities aggregate: FY2025 ₱7,814,823,499 → indicative ₱8,960,917,942 → adjusted ₱8,869,249,627 → final ₱8,869,249,627. The FY2026 GRAND TOTAL row is invariant across 92/92A/92B (₱1,190,509,672,000 overall); FY2025 (90-A) is ₱1,034,604,869,000 with **17 regions (pre-Negros-Island-Region)** vs **18 regions** in all FY2026 documents.
- **Status:** **thin slice imported (2026-12-28, D30).** `scripts/import_dbm_nta.py` v0.2.0 extracts via two independent renderings of the page image (embedded text layer via `pdftotext -bbox`; fresh 300-dpi tesseract TSV) with **position-aware column assignment** (x-center clustering, never token order), strict number parsing (artifact forms withheld, never auto-normalized), position-primary row assignment with exact-name cross-check (OCR roman-numeral collisions withheld, not misassigned), and the documents' own accounting identities as arbiters (row / column / grand-total / header-stated / memo-control-table / cross-document pool invariance and memo-stated increase). Artifact: `rise-frontend/public/data/dbm-nta-regional.json` — status **REVIEW** (exit 2): 90-A, 92 and 92B foot completely (every identity PASS, 0 withheld cells; 92B's four known hazard cells resolved by the clean channel and identity-corroborated); 92A — the worst-quality scan — honestly withholds 3 cells (REGION II municipalities; REGION III cities + barangays) with raw channel values recorded; not-verifiable identities are never counted as pass. 37 tests (25 synthetic + 12 real-mode opt-in) pass; cold-start regeneration (OCR caches deleted) is byte-identical apart from the ephemeral `ocr_cache_used` flag. No signatory names in the artifact; no cross-LGU comparison is made or implied.

## 3. Other sources — access status (probed 2026-12-27)

| Source | URL | Status | Notes |
|---|---|---|---|
| DBM | dbm.gov.ph | 200 OK | GAA Excel + PDF direct links; HEAD requests return 403 — use GET; browser UA set by pipeline |
| data.gov.ph | data.gov.ph | 200 OK | Angular SPA; `/api` and `/robots.txt` return SPA HTML — no public API discovered yet; needs browser-based investigation |
| PhilGEPS | philgeps.gov.ph | 200 OK | Open Data Datasets page exposes 89 public Drive CSV/TSV downloads (2000–2026); Power BI dashboards are embedded. Pilot importer and regression tests work; see §2c. PS-DBM Statistical Bulletins 2023–2025 PDFs also published. Site behind WAF (Dynatrace); robots.txt is not a real file |
| COA | coa.gov.ph | 403 | Blocked even with browser User-Agent — audit reports need another route |
| BLGF | blgf.gov.ph | 200 with browser UA on first probe; flaky on retry (timeout) | LGU financial data — key for the Batac pilot; retry with backoff or use a browser |
| DILG FDP | fdp.dilg.gov.ph | Unreachable (connection failure, http + https) | Full Disclosure Portal (LGU budgets) — retry from a PH network or via DILG contact |
| Batac procurement portal | procurement.batac.gov.ph | 200 OK | LGU's own NOA/NTP/PO bulletin; WP-JSON API readable; signed PDFs downloadable. See §2d |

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
6. ~~PhilGEPS open-data extraction~~ — done via the 89 public Drive datasets (§2c); importer + fail-closed gates + `/procurement` UI built, currently **withheld pending reconciliation** of the documented duplicate cases. Remaining: BLGF SRE 2020–2023 via browser request context; COA/FDP alternates; Batac NTA share (DBM NTA-per-LGU publication); decide with the LGU how to resolve the gated PhilGEPS records (§2c/§2d); evaluate a procurement.batac.gov.ph NOA/PO slice.
7. Confirm DBM redistribution terms; lawyer consult against `docs/legal-issues.md`; first OJT interviews against `docs/interview-questions.md`.
8. ~~Fiscal-year switcher on `/budget`~~ — done (FY2025/FY2026 toggle, deep-linkable via `?fy=2025`, plus a year-over-year comparison table with direction-only arrows and an explicit methodology caveat; verified by headless screenshots of both views, deltas cross-checked against the JSONs). Ratify ADR 0001 with external second opinion (loom shuttle once auth is fixed).
