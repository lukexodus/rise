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
