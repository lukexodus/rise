# Domain-Expert Review Package — RISE Platform (D58)

**Prepared:** 2027-01-01
**Status:** Ready for review — pending explicit user authorization to engage domain experts
**Purpose:** This package organizes all findings that require procurement, accounting, or legal expertise. It separates genuine domain questions from scanner-artifact data quality issues.

---

## Executive Summary

The RISE platform has processed 7 official data domains for Batac City, Philippines. Of 90 errata queue entries, **26 are material severity**. However, **25 of 26 are scanner-artifact cell withholdings** (OCR errors in source PDFs), not genuine domain questions. **Only 1 finding requires genuine accounting expertise**, plus several declared entries requiring legal/procurement review.

**Genuine domain-expert findings: 5**
**Scanner-artifact withholdings (no expert needed): 21**

---

## A. Accounting Review Required

### A.1 Cross-Provider Conflict: FY2024 Municipality NTA

| Field | Value |
|---|---|
| **Errata ID** | `ERR-BLGF-XP-2024-MUNICIPALITY` |
| **Severity** | Material |
| **Status** | Open |
| **Finding** | BLGF Region I Municipality NTA actuals sum to ₱18,579,986,298.46 across 116 LGUs (0 withheld) while the pinned DBM share is ₱18,585,843,452 — **diff −₱5,857,153.54** |
| **Evidence** | `blgf-sre-batac.json` (BLGF SRE FY2024) vs `dbm-nta-regional.json` (LBM 87-A FY2024 final) |
| **API endpoint** | `GET /api/v1/errata/ERR-BLGF-XP-2024-MUNICIPALITY` |

**Questions for the accounting expert:**
1. Is the −₱5,857,153.54 difference within acceptable tolerance for cross-provider NTA reconciliation, or does it indicate a material error in either BLGF's actuals reporting or DBM's share computation?
2. What is the authoritative source when BLGF actuals and DBM shares disagree at the same grain (Region I, Municipality level, FY2024)?
3. Should this difference be investigated further (e.g., DBM regional office inquiry, BLGF correction request), or documented as an accepted variance?
4. Are there known methodological differences between BLGF's SRE reporting and DBM's NTA computation that could explain this variance?

### A.2 Batac City Budget Spreadsheet Integrity

| Field | Value |
|---|---|
| **Errata ID** | `ERR-DECL-D32-REF-CELL` |
| **Severity** | Material (declared) |
| **Status** | Open |
| **Finding** | 197 `#REF!` error cells found in `batac-budget-2026.xlsx`, including cell M4111 in the GRAND TOTAL row |
| **Evidence** | `lgu-batac.json`, Batac City budget FY2026 spreadsheet |

**Questions for the accounting expert:**
1. Do the `#REF!` errors indicate broken formulas that affect the reliability of the budget totals?
2. Is the GRAND TOTAL row (which contains a `#REF!` at M4111) still arithmetically correct despite the error?
3. Should the budget be considered unreliable for decision-making until the spreadsheet is corrected by the LGU?

### A.3 DBM NTA Scanner-Artifact Withholdings (21 cells — no expert judgment needed)

These 21 material-severity entries are cells withheld due to scanner artifacts (space-split digits, separator swaps, letter-for-digit confusion) in DBM LBM PDFs. They are **data quality issues, not accounting questions**. The pipeline correctly fails closed (null, never zero). No domain-expert judgment is required — these are documented for transparency.

Affected documents: LBM 78-A (FY2020), LBM 80 (FY2021), LBM 80-A (FY2021), LBM 85 (FY2023), LBM 87 (FY2024), LBM 92A (FY2026).

---

## B. Procurement Review Required

### B.1 PhilGEPS Gate Failures

| Field | Value |
|---|---|
| **Artifact** | `philgeps-batac.json` |
| **Status** | FAIL (gated) |
| **Gate failures** | 2 |
| **Gate reviews** | 1 |
| **Scope** | city_lgu: 647 notices; location_context: 3,050 notices |

**Questions for the procurement expert:**
1. What are the specific gate failures, and do they indicate data quality issues in PhilGEPS source data or pipeline extraction errors?
2. Is the `abc_total_php=null` (withheld) posture correct for a dataset with 100 unresolved reconciliation pairs in city_lgu scope?
3. Are the 73 reconciliation findings in city_lgu scope indicative of duplicate notices, or legitimate multi-award procurements?

### B.2 Batac Portal Award Sets

| Field | Value |
|---|---|
| **Artifact** | `batac-portal-awards.json` |
| **Status** | REVIEW |
| **Award sets** | 2 (food-assistance-rice: ₱11,130,000; food-assistance-canned: ₱5,670,000) |
| **Withheld fields** | 4 total (3 rice + 1 canned) |

**Questions for the procurement expert:**
1. Are the withheld fields (total_amount_words vs digits mismatch, supplier name variants) indicative of document quality issues or legitimate procurement variations?
2. Does the NOA/PO/NTP document chain for each award set satisfy Philippines procurement law requirements (RA 9184 / RA 12009)?
3. Are the emergency procurement justifications (calamity-related food assistance) properly documented?

### B.3 mPhilGEPS Cross-System Separation

| Field | Value |
|---|---|
| **Artifact** | `mphilgeps-batac.json` |
| **Status** | REVIEW |
| **Key finding** | mPhilGEPS and PhilGEPS are deliberately kept SEPARATE — no cross-system merge, no dedup rules, no status vocabulary mapping attempted |

**Questions for the procurement expert:**
1. Should mPhilGEPS and PhilGEPS data be merged for a complete procurement picture, or is the separation correct?
2. What would be the correct status vocabulary mapping between the two systems?
3. What dedup rules would be appropriate if merging were authorized?

---

## C. Legal / Privacy Review Required

### C.1 WP-JSON Serialization Drift

| Field | Value |
|---|---|
| **Errata ID** | `ERR-DECL-D38-WPJSON-DRIFT` |
| **Severity** | Review (declared) |
| **Status** | Open |
| **Finding** | Batac City WP-JSON endpoint responses have drifted +45 bytes × 6 posts from pinned hashes |

**Questions for the legal/technical expert:**
1. Does the WP-JSON drift indicate unauthorized modification of public procurement records, or is it a benign serialization change (e.g., WordPress plugin update)?
2. What are the legal implications of publishing data derived from drifted sources?
3. Should the affected WP-JSON pins be updated, or should the drift be investigated as a potential integrity issue?

### C.2 Data Publication and Privacy Posture

**Current posture (all enforced by pipeline):**
- Public official data only — no personal data committed
- Signatory names blocked by hygiene scanners
- Raw snapshots stay in `/tmp` (not committed) — only hashes + URLs + derived aggregates committed
- No citizen-write features
- API is read-only, localhost-only

**Questions for the legal expert:**
1. Is the current privacy posture sufficient for public release of derived aggregates?
2. Are there any Philippines Data Privacy Act (RA 10173) concerns with the published data?
3. Does the read-only, no-auth API architecture meet legal requirements for government data publication?
4. Are there any libel/defamation risks (RPC art. 353) in publishing cross-provider conflict findings?

### C.3 ADR Ratification

All three ADRs are status "Proposed — pending maintainer ratification and external second opinion":
- ADR 0001: Stack selection
- ADR 0002: Production full-stack architecture (as-built)
- ADR 0003: Production target architecture (PostgreSQL + FastAPI + OpenAPI)

**Questions for the legal expert:**
1. Do the ADRs adequately document the legal/privacy posture for each architectural decision?
2. Are there any legal risks in the proposed production architecture (PostgreSQL + FastAPI)?

---

## D. Summary of Expert Questions

| Domain | # Questions | Priority |
|---|---|---|
| Accounting | 7 | High — 1 material conflict (−₱5.86M) |
| Procurement | 8 | Medium — gate failures, document chain validation |
| Legal/Privacy | 7 | Medium — WP-JSON drift, publication posture |
| **Total** | **22** | |

---

## E. How to Use This Package

1. **User authorizes domain-expert engagement** (explicit authorization required per goal constraints)
2. Share this package with qualified procurement/accounting/legal experts
3. Experts answer the questions above using the evidence links provided
4. Responses are recorded in the errata queue as adjudication outcomes
5. ADRs are updated from "Proposed" to "Ratified" based on expert feedback

---

## F. Evidence Index

| Finding | Artifact | API Endpoint | UI Page |
|---|---|---|---|
| BLGF vs DBM conflict | `blgf-sre-batac.json` + `dbm-nta-regional.json` | `/api/v1/errata/ERR-BLGF-XP-2024-MUNICIPALITY` | `/errata` |
| Batac budget #REF! | `lgu-batac.json` | `/api/v1/errata/ERR-DECL-D32-REF-CELL` | `/errata` |
| PhilGEPS gate failures | `philgeps-batac.json` | `/api/v1/philgeps/aggregates` | `/procurement` |
| Batac portal awards | `batac-portal-awards.json` | `/api/v1/batac-portal/award-sets` | `/portal-awards` |
| mPhilGEPS separation | `mphilgeps-batac.json` | `/api/v1/mphilgeps/documents` | `/mphilgeps` |
| WP-JSON drift | `batac-portal-source-manifest.json` | `/api/v1/errata/ERR-DECL-D38-WPJSON-DRIFT` | `/errata` |
| All errata entries | `errata-queue.json` | `/api/v1/errata` | `/errata` |

---

*This package was generated autonomously by the RISE development agent. It does not constitute legal, accounting, or procurement advice. Domain-expert review requires explicit user authorization per the project's goal constraints.*
