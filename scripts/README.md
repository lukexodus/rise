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
