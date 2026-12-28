# scripts/ — data pipelines

## import_gaa.py — GAA import with provenance + reconciliation gate

Reads a DBM General Appropriations Act "by object" Excel file, verifies the numbers
against the file's own grand-total row and the official enacted total, and emits one
aggregated JSON for the frontend. **Exit code 2 if reconciliation fails** — wire this
into CI later so a bad import can never silently reach the site.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r scripts/requirements.txt

# from an already-downloaded file:
python scripts/import_gaa.py \
  --input /path/to/FY2026-GAA-Byobject.xlsx \
  --out rise-frontend/public/data --fy 2026

# or straight from DBM (browser User-Agent is set automatically; HEAD is blocked, GET works):
python scripts/import_gaa.py \
  --input https://www.dbm.gov.ph/wp-content/uploads/GAA/GAA2026/FY2026-GAA-Byobject.xlsx \
  --out rise-frontend/public/data --fy 2026
```

Output: `rise-frontend/public/data/gaa-fy<FY>.json` — containing `provenance`
(source URL, sha256, access time, reconciliation status), `national`, `batac`,
`region1`, `ilocos_norte` aggregates. The frontend page `/budget` reads this file.

The generated JSON **is committed** so a static deploy shows real data without
running the pipeline; regenerate when a new GAA drops and the diff review is part
of the audit trail. Raw .xlsx files are NOT committed (64 MB+; re-downloadable).

Data rules encoded in the script (learned the hard way in recon — see
`docs/data-sources.md`): exclude the all-null grand-total row (naive sum = exactly
2x the budget); never dedup on (program, object, amount); group by
(department, agency); keep null-amount project rows labelled; source AMT is in
thousands of pesos, output is PHP.

## import_lgu_batac.py — Batac LGU own-funds import (city documents + BLGF)

Reads 7 primary sources (URLs and access notes in `docs/data-sources.md` §2b):
Batac SRE Q1 2026 (.xls), annual budget / LBP Form 2 files FY2024–FY2026,
20% NTA Development Fund utilization (FDP Form 7) Q1 2026, and BLGF By-LGU SRE
FY2024 + FY2025 (preliminary). Input files are downloaded separately and NOT
committed; the script currently reads them from `/tmp/lgu/`.

```bash
python scripts/import_lgu_batac.py rise-frontend/public/data/lgu-batac.json
```

Emits `lgu-batac.json` with per-file sha256 provenance, 4 reconciliation checks
(3 gated — **exit 2 on FAIL**), the NTA series FY2024–FY2026, FY2026 income
targets vs Q1 actuals, appropriations totals, BLGF SRE actuals, and the
27-project 20% Development Fund program with barangay locations.

The `/budget` page renders this as the "Batac City LGU — own funds" section
(optional fetch; the page still works if the file is absent). Caveats encoded:
stale LBP template labels, BLGF "In Php Million" label vs actual peso values,
BLGF FY2025 preliminary, FY2025 LBP totals row kept verbatim.

## import_philgeps.py — PhilGEPS notice-level procurement import

Streams the public PhilGEPS Open Data quarterly extracts (URLs in
`docs/data-sources.md` §2c) and emits `philgeps-batac.json`. Raw CSV/TSV files
are downloaded separately and are not committed.

```bash
python scripts/import_philgeps.py \
  --data-dir /tmp --out rise-frontend/public/data/philgeps-batac.json

python scripts/test_import_philgeps.py -v
```

The importer keeps `city_lgu` (exact City of Batac procuring entity) separate
from `location_context` (a superset of all entities located in Batac). It unions
strong notice identities, never treats bid reference `0` as an ID, counts ABC
once per notice rather than per line item, preserves all source periods/keys,
and detects both current and shifted legacy CSV/TSV layouts with every-row
validation. Gated failures exit 2 and withhold the affected scope's headline
totals; incomplete or conflicting totals are `null`, not zero. Award status is
source-reported and is not proof of payment or completion.

Reconciliation behavior (v0.6.1, 37 regression tests):

- **Same-title pairs** are all published in `reconciliation_findings` with stable
  notice IDs/keys and a `date_relation` (`missing`/`compatible`/`unparseable`/
  `different`). Exact line-item/quantity/UOM/ABC/item-budget/contract/award-date
  matches gate even across different publication dates.
- **Cross-title pairs** with identical supplier/award-date/amount/item signatures
  are flagged too: gated when titles are substring/similar AND there are no
  distinct real bid references; review-only otherwise. This catches reposted
  awards with edited titles without auto-merging anything.
- **Resolution requires positive evidence.** Every finding is
  `resolved_distinct` or `unresolved`. Resolved distinct needs component-wide
  **disjoint** non-empty solicitation numbers or delivery locations, no
  conflicting descriptive metadata (dates/category/classification/mode), and no
  strong duplicate signals; distinct real bid references alone are insufficient
  (a repost can receive a new reference). Exact matches and mixed
  real/placeholder references always stay unresolved. Cross-title amount-
  signature matches are never resolved by descriptive metadata — only curated
  primary evidence (`IDENTITY_EVIDENCE` with `resolution="resolved_distinct"`)
  can resolve them. Findings publish `evidence_values` — actual left/right
  solicitation and delivery lists, date aliases/raw dates/unparseable flags,
  categories, classifications, modes and real bid references — so
  `date_relation`, `descriptive_conflict`, curated membership and the final
  resolution can all be independently recomputed. Each finding side also
  publishes the exact raw source rows (`audit`) behind it, and cross-title
  findings publish `signature_components`, so an independent auditor can
  recompute every decisive input instead of trusting serialized signatures.
  Curated resolutions are side- and notice-bound. End-to-end tests prove both
  a resolved pair exiting 0 with a complete headline and any unresolved link
  forcing REVIEW/exit 2. Each notice carries `reconciliation_status`.
- **Complete headlines require zero unresolved notices.** `abc_unresolved_count`
  feeds `abc_complete`/`contract_complete` and every grouped row. Gate statuses
  are `FAIL` (strong evidence), `REVIEW` (only unresolved pairs) and `PASS`;
  any non-PASS scope is withheld and the exit code is non-zero unless all
  scopes are PASS. Available amounts stay in the JSON for audit. While totals
  are withheld the UI shows no amounts inline by default: flagged notices keep
  their figures in per-card audit-only collapsibles with a never-cite warning,
  and an opt-in toggle reveals source amounts inline only for fully clear
  notices. Available totals never appear in tooltips or attributes.
- **Artifact guard:** `python scripts/check_procurement_artifact.py
  [--require-artifact]` exits 2 when the committed JSON was generated by an
  older importer, when provenance status contradicts scope gates, when a
  non-PASS scope carries headline totals, or when dist/ differs from public/.
  It then runs the full independent audit below (findings recomputed from raw
  rows; gates and unresolved counts derived for both scopes). It SKIPs (exit 0)
  while no reviewed artifact is committed.

- **Anonymous line items** (blank line number) with more than one incompatible
  fingerprint *that carries line-item content* fail closed: null item-budget
  totals and a gated `anonymous_line_identity` check. Rows with no line-item
  content are award/metadata rows and cannot create a conflict by themselves.
- **Multi-award grain** is explicit: `award_grain_status`, plus
  `award_grain_conflict` (gated) when several award references are merged without
  consistent real bid references, including real+placeholder mixtures. A single repeated contract amount across awards is
  ambiguous, so `contract_status="multi_award"` and the amount is withheld.
- **Line variants** are preserved on `line_items[].variants` with periods, source
  keys and row counts; the latest-period variant is the representative. Any
  conflicting field makes `item_budget_total_php` `null` (never a summed value);
  `item_budget_available_total_php` is audit-only across representatives.
- **Withholding precedes checks.** `withhold_totals()` nulls headlines, marks
  every grouped/period row `abc_withheld`, and clears rankings
  (`top_notices_withheld`). `output_contradictions()` plus the gated
  `withheld_output_consistency` check make a FAIL file self-consistent.
- **Evidence never overrides gates.** `provenance.identity_evidence` records
  external primary documents (URLs + SHA-256), including the Batac food-assistance
  case in `docs/evidence/philgeps-batac-food-assistance-2024.md`.

## Independent verification (does not import the importer)

```bash
A=rise-frontend/public/data/philgeps-batac.json   # the committed reviewed artifact
python scripts/verify_philgeps_independent.py \
  --json $A --data-dir /tmp/philgeps-raw --expect-city-gated 2
RISE_PHILGEPS_JSON=$A \
  python scripts/test_verify_philgeps_independent.py -v
RISE_PHILGEPS_JSON=$A \
  python scripts/test_check_procurement_artifact.py -v
```

`verify_philgeps_independent.py` recomputes per-period notice counts and ABC
available totals from the raw extracts with separate grouping code and verifies
all source SHA-256 hashes. Every reconciliation finding is then recomputed
from the **raw source rows** published in its `audit` block (field order in
`provenance.audit_row_fields`): titles, date aliases, references,
solicitations, deliveries, categories, line/amount signatures, finding kind,
`date_relation`, `descriptive_conflict`, curated membership (side- and
notice-bound), `mixed_reference`, `placeholder_without_award`, `exact_match`,
`amount_signature_match`, `title_relation`, `gated` and the final `resolution`.
Signatures are schema-validated and compared numerically as `Decimal`
(trailing zeros and exponent forms accepted; malformed, wrong-type and
non-finite values rejected). Cross-title merges are verified from
`signature_components`. Finally, each scope's notice statuses, unresolved
count, gate and withheld headlines are **derived from the findings for both
scopes** — a zeroed count or a flipped gate cannot hide unresolved findings
behind a complete headline. `--skip-arithmetic` runs only this audit.

`verify_philgeps_raw.py` is the completeness and authenticity gate: it
independently re-parses the SHA-verified raw CSVs, rebuilds components with its
own union-find and notice-ID hashes, and re-derives the COMPLETE finding set
(counts, notice-ID pair multiset, per-pair kind/resolution/gated, deep
equality), every city notice field-for-field (all amounts, statuses, line items
and variants), both scopes' aggregates and grouped rows, and every gate input
with the resulting gate statuses. It re-reads every `_source_key`/`_row_number`
locator row from the sources, cross-checks both published finding copies, and
requires the artifact's source keys and order to equal
`philgeps-source-manifest.json` EXACTLY, then presence-compares every complete
published source object against the manifest's pinned identity fields plus
independently re-parsed delimiter/schema/row-count metadata. HTTPS URLs must
embed the pinned Drive ID (the artifact does not publish that ID itself), and
system text and SHA-256/bytes are pinned — so deleted/fabricated findings,
forged amounts, hidden gates, source-metadata injection and regenerated
`--only` subsets all fail loudly.
The manifest also pins `location_context.notices` to the reviewed present-null
shape: the key must exist with value `null`; deletion, an empty list, a scalar
or an amount-bearing payload is rejected presence-aware. Run it directly or
through the guard:

```bash
A=rise-frontend/public/data/philgeps-batac.json
python scripts/verify_philgeps_raw.py --json $A --data-dir /tmp/philgeps-raw
python scripts/check_procurement_artifact.py --require-artifact --data-dir /tmp/philgeps-raw
RISE_PHILGEPS_JSON=$A python scripts/test_verify_philgeps_raw.py -v
```

The same verifier also regenerates every rendered free-text string (all 19
check details, basis/caveat texts) from derived data and compares exactly, and
requires `provenance.identity_evidence` to match the reviewed pin in the
manifest, including per-entry `amount_provenance`, so injected display text,
narrative tampering and provenance relabeling fail closed. The current genuine
v18 artifact passes **145 raw checks**. The raw suite has **138 tests**: the
synthetic mode runs without raw extracts (14 real tests skip with a reason),
while provisioned real mode requires `RISE_PHILGEPS_RAW_REAL=1`,
`RISE_PHILGEPS_JSON` and `RISE_PHILGEPS_DATA_DIR` and fails rather than silently
skipping when explicitly requested but unavailable.
`download_philgeps_sources.py` provisions the pinned extracts for the manual
release workflow `.github/workflows/philgeps-raw-gate.yml`; that workflow also
builds the frontend and runs the fail-closed Playwright smoke gate. The ordinary
build runs only the synthetic tests, not a claimed automatic raw-data gate.

`test_verify_philgeps_independent.py` (46 fixtures) proves genuine findings and
numerically equivalent signature forms pass, while tampered flags, raw rows,
malformed/wrong-type/non-finite signatures, mutually consistent derived lies,
finding-kind flips and whole-artifact mutations (gate/count/headline/status)
are rejected. `test_check_procurement_artifact.py` (10 tests) covers the guard,
which now runs this full independent audit and is wired into CI together with
all suites. `test_procurement_ui_smoke.py` (needs Playwright and a running preview;
an explicitly requested missing artifact exits 2) proves no monetary amount
appears in any text node or attribute outside the audit-only collapsibles, on
desktop and mobile, and that the opt-in inline-amount toggle never reveals
amounts on flagged notices. It also checks verified rendered strings, HTTPS
source links, per-entry evidence provenance, mobile overflow and the linked-
notice queue hand-off, including the cross-title regression pair.

Current full output is intentionally **FAIL/withheld** while the documented
duplicate records await LGU/BAC confirmation; available amounts are audit-only.
The reviewed v18 artifact is committed at
`rise-frontend/public/data/philgeps-batac.json`; the full independent release
gate (provisioning → import → independent audit → raw re-derivation → guard →
all suites in real mode → frontend build → Playwright UI smoke) was executed
end-to-end and is green — see `docs/decisions.md` D26 for the evidence log.

`/procurement` renders the notices, filters, line-item variants, reconciliation
queue, withheld badges, primary-source evidence, source hashes, review checks,
and caveats. `/budget` links to it; the desktop sidebar also links to it. The
six-item mobile bottom bar is intentionally unchanged pending the later
information-architecture/UI overhaul.

## import_batac_portal.py — Batac procurement portal thin slice (WP-JSON + signed PDFs)

Reads immutable local snapshots (WP-JSON post JSON + signed NOA/PO/NTP PDFs)
pinned in `scripts/batac-portal-source-manifest.json`, verifies every
SHA-256/byte pin, and extracts structured award fields with **page-image OCR
as the primary channel** and the embedded PDF text layer as a
**tripwire-gated cross-check** (dictionary-score mirror/garble detector).
Implements the binding design rules of `docs/decisions.md` D27.

```bash
# snapshots provisioned locally (never committed — signed documents):
#   WP-JSON posts + PDFs in /tmp/batac-portal-raw (see docs/data-sources.md §2d)
python scripts/import_batac_portal.py \
  --data-dir /tmp/batac-portal-raw \
  --out rise-frontend/public/data/batac-portal-awards.json
python scripts/test_import_batac_portal.py -v                 # synthetic, always runs
RISE_PORTAL_RAW_REAL=1 RISE_PORTAL_DATA_DIR=/tmp/batac-portal-raw \
  python scripts/test_import_batac_portal.py -v                 # real mode (opt-in)
python scripts/verify_batac_portal_independent.py \
  --json rise-frontend/public/data/batac-portal-awards.json \
  --data-dir /tmp/batac-portal-raw                              # second OCR config
```

**Fail-closed publication policy (per field):** an amount publishes only on
two-channel agreement, or on single-channel OCR validated by accounting
identities (words == digits, qty × unit == line amount, Σ lines == total) —
anything else is `null` with an actionable reason. Dates/text fields publish
with explicit verification labels (`two_channel_agreement`,
`single_channel_observation` + `review_flag` on channel asymmetry).
Handwritten fields (PO numbers, conforme dates) are never OCR-parsed and are
always withheld. Exit codes: 0 PASS, 2 REVIEW/FAIL (artifact still written),
1 pin/IO errors (no artifact).

**Genuine state (committed artifact `batac-portal-awards.json`):** status
REVIEW, exit 2 by design — both award sets aggregate without conflicts
(rice ₱11,130,000.00 Country Ricemill; canned ₱5,670,000.00 New Javier), all
amounts published with verification labels and holding identities, 4 fields
withheld (handwritten PO numbers, illegible date stamps), 8 asymmetry flags
recording genuine text-layer OCR errors. The artifact never resolves,
merges, or re-opens any PhilGEPS gate (`resolution_effect: "none"`).

**Independent verification:** `verify_batac_portal_independent.py` never
imports the importer; it re-verifies all pins, re-OCRs with a second
configuration (300 DPI / PSM 3 — PSM 6 was tested and rejected because it
drops ruled-table columns) and re-parses with separate code: 158 checks PASS.
Executed attacks all FAIL the verifier: forged total (contradicted by
re-derivation), signatory-name injection, `resolution_effect` flip. Full
evidence: `docs/decisions.md` D27–D28. Requires poppler-utils + tesseract;
raw snapshots and OCR text are never committed (`.gitignore` enforced).

## import_mphilgeps.py — mPhilGEPS shape-test adapter prototype (D29)

Proves the versioned canonical model accepts the mPhilGEPS schema (a
contrasting same-provider shape: 45 columns, duplicated 'Item/Lot Name'
header, different status vocabulary, 'DD-Mon-YYYY' dates) WITHOUT modifying
the gated PhilGEPS 1.5 importer. Pins live in the separate
`scripts/mphilgeps-source-manifest.json` (the PhilGEPS raw verifier requires
the pilot manifest to match exactly). The adapter pins the exact 45-column
header signature, maps positionally (disambiguating the duplicate column),
validates an mPhilGEPS-specific status vocabulary per row (raw preserved, no
cross-system mapping), and keeps the pilot's exact-match scopes.

```bash
python scripts/import_mphilgeps.py --data-dir /tmp --out /tmp/mphil-report.json
python scripts/test_import_mphilgeps.py -v                                  # synthetic
RISE_MPHILGEPS_REAL=1 RISE_MPHILGEPS_DATA_DIR=/tmp \
  python scripts/test_import_mphilgeps.py -v                                 # real mode
```

Genuine 2026 Q3 extract: 81,801 rows validated, city_lgu 0 (exact PE match —
extract-local observation), location 31 (PhilRice Batac Branch, DepEd
Division of Batac City, MMSU). The pilot importer fails closed on this file
with a precise missing-columns error. Production integration (dispatch +
version bump + cross-system dedup rules) is a follow-up slice; the prototype
deliberately does not join the pilot config. Evidence: `docs/decisions.md` D29.
