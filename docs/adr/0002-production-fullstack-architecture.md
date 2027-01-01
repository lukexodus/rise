# ADR 0002 — Production full-stack architecture (six-layer provenance pipeline)

- **Status:** Proposed 2026-12-28 — **pending maintainer ratification and external second opinion**. Not ratified. Nothing here authorizes push, deployment, publication, external communication, or any write feature.
- **Supersedes/extends:** ADR 0001 (`0001-stack.md`). ADR 0001's Option A (static JSON + scheduled pipeline) is retained for the read-only display layer but **amended**: unattended scheduled imports are replaced by maintainer-controlled re-provisioning (see L1). ADR 0001's write-feature gating (Option B only after legal review) is unchanged and re-affirmed.
- **Context:** D26–D36 built and independently verified the data plane for the Batac pilot across seven official providers (DBM, BLGF, PhilGEPS, mPhilGEPS, Batac City portal, Batac City files, GAA) plus a corrections/errata layer. This ADR documents the architecture that those slices actually converged on, so it can be reviewed, ratified, and then extended to production scale.

## The six layers (as built and evidenced in D26–D36)

### L1 — Source acquisition (maintainer-controlled, hash-pinned)

Raw primary records are fetched **only by the maintainer, on demand**, into local data directories (`/tmp/*-raw`), never by unattended schedulers. Every accepted file is pinned by SHA-256 + byte size in a committed source manifest (`scripts/*-source-manifest.json`, 7 manifests; 36 pinned files re-verified by `reprovision_sources.py --verify-only` (30 primary downloads + 6 WP-JSON companions; the batac-city manifest's 2 BLGF workbooks duplicate the blgf-sre pins; per-manifest counts in `docs/system-inventory.json`)). Re-provisioning is ONE committed command — `python3 scripts/reprovision_sources.py --data-root /tmp` — which fetches only allowlisted manifest URLs, verifies SHA-256 + bytes against the pins before accepting a file, discards mismatches, and exits 2 fail-closed on any failure (D38; proven end-to-end after a /tmp wipe destroyed all raw data between sessions: all 30 primary sources re-downloaded byte-identical to their pins, plus 6 WP-JSON companions re-fetched and identity-verified).

WAF realities measured on the official channels (evidence in D27–D34):

| Provider | Working method | Blocked method |
|---|---|---|
| dbm.gov.ph | GET + browser UA | HEAD → 403 |
| blgf.gov.ph | HTTP/1.1 GET + browser UA | HTTP/2 curl → empty bodies; browser UA flaky |
| batac.gov.ph | HTTP/1.1 GET + browser UA | HTTP/2 curl → empty bodies |
| psa.gov.ph / rsso01 / officialgazette | **none found** — Cloudflare 403 to curl, headless and headed Chromium | all automated channels (D34 blocker record) |
| data.gov.ph | API requires client-computed X-API-KEY; no PSA datasets present | — |

Consequences, now policy:
- **No unattended scheduled scraping.** ADR 0001's "GitHub Action regenerates on schedule" is withdrawn: the WAF evidence shows scheduled runners would either fail or require bypass behavior we will not implement.
- **No CAPTCHA/Cloudflare bypass, ever.** An access-blocked source is recorded as a **blocker record** (D34 pattern: evidence captured, zero data obtained, zero claims made) — blockers are first-class evidence, not failures to hide.
- Raw snapshots stay local and are not committed (they may embed personal data or signed documents); only hashes, URLs, and derived aggregates are committed.

### L2 — Ingestion adapters (manifest-pinned, fail-closed)

One adapter per provider shape (`scripts/import_*.py`, 7 adapters). Conventions proven across D26–D35:
- Manifest-pinned inputs; the adapter refuses to run against unpinned files.
- Stdlib-preferred parsing (zipfile + ElementTree + Decimal for xlsx; pdftotext + tesseract dual-channel OCR for PDFs) so pipelines are reproducible without heavy dependencies.
- **Dual-channel extraction with conflict detection**: text layer vs OCR are compared; conflicts are surfaced, never silently resolved (D35 channel-conflict handling).
- Strict parsing; unknown/ambiguous/partial → **null with raw reads preserved**, never zero, never an "official total".
- Identity-failure hardening (D35, diff-attribution v0.5.0): when an accounting identity fails, the attributed suspect cell is **withheld** instead of displaying a wrong value; conservative fallback (null the row/column) only when attribution is ambiguous.

### L3 — Verification & gates (independent, adversarial, fail-closed)

- **Independent verifiers** (4) re-derive from raw sources via deliberately different code paths than the producers (D32: libreoffice conversion + generic stdlib reader vs producer's pandas; never imports the producer).
- **Attack suites** (test_suite scripts with real-mode opt-in env gates, 12 suites): synthetic tampering must make verifiers FAIL (D32: 3/3 attacks FAIL the verifier; PhilGEPS 138-test attack suite OK).
- **Identity arbiters**: accounting identities (row/column footings, pool invariance, cross-document indicative→final chains) checked at centavo grain.
- **Cross-provider reconciliation** with declared grain rules (D33): BLGF actuals vs DBM shares compared only at matching grain; mismatches surface as FAIL with exact amounts (FY2024 municipalities −₱5,857,153.54 MATERIAL, adjudication pending — not auto-resolved).
- **Exit semantics**: 0 = PASS, 2 = gated (REVIEW/FAIL with reasons). **Status vocabulary**: PASS / REVIEW / FAIL. **Severities**: material / review / observation.

### L4 — Artifact layer (committed JSON contracts)

Derived artifacts live in `rise-frontend/public/data/*.json` (8 artifacts), each carrying generator version, source provenance (URLs + SHA-256), status, and reconciliation results. The UI never computes official values; it renders artifact status verbatim, including FAIL and withheld cells. `errata-queue.json` carries no status field by design — its gate is the builder's exit code plus entry counts (D36).

### L5 — UI layer (static, read-only, accessible)

React/Vite static build; 14 routes inventoried (`docs/system-inventory.json`), of which the real-data routes are `/budget` (GAA), `/procurement` (PhilGEPS), `/errata` (corrections queue). Requirements proven in D36 and retained:
- Keyboard-operable collapsibles, no console errors, no horizontal overflow at 375px, withheld-language rendering, blocklist scanning for names/emails.
- Static-first for PH low-bandwidth users; current bundle ~1.38 MB → code-splitting is a recorded follow-up, not a blocker for read-only pilot.
- **Read-only by design.** No citizen-write features without explicit authorization + legal/privacy review (RA 10173 / RA 10175 / RPC art. 353 / RA 12009 → `docs/legal-issues.md`).

### L6 — Reproducibility package

Every slice ships: re-provision commands (`scripts/reprovision_sources.py`, allowlist-only + pin-verified, D38), pinned hashes, cold-start byte-identity proof (D32 same-session re-download; D38 cross-session re-provision after a full /tmp wipe — every fetchable source matched its pin exactly), blocker records, and independent replay instructions. `scripts/build_system_inventory.py` generates `docs/system-inventory.json` (30 scripts, 7 manifests, 8 artifacts, 14 routes, 14 test suites, 0 gaps) as the machine-checkable map of the whole system; its test suite fails closed (exit 2) if any category is missing or any artifact is unreadable.

## What changed vs ADR 0001 (with evidence)

| ADR 0001 assumed | Evidence forced | Decision record |
|---|---|---|
| Scheduled GitHub Actions re-imports | WAF blocks unattended fetching on 3 of 5 providers; PSA fully blocked | D27–D30, D34 → L1 policy |
| Single GAA import pipeline | Seven heterogeneous provider shapes needed adapters + manifests | D26–D31 → L2 |
| (not anticipated) | OCR/text-layer conflicts and identity failures can display wrong values | D35 → diff-attribution withholding |
| (not anticipated) | Cross-provider conflicts need human adjudication, not auto-resolution | D33, D36 → errata queue |
| (not anticipated) | Access-blocked sources must be recorded as evidence | D34 → blocker records |
| (not anticipated) | System needs a machine-checkable inventory for review | D37 → `build_system_inventory.py` |

## Security, privacy, legal posture

- Public official data only. Never commit secrets, personal data, signed documents, or signatory names — URL + SHA-256 provenance only; hygiene scanners refuse signatory names/emails (D36 blocklist tests).
- Observation / inference / allegation / confirmed fact stay distinct in artifacts and UI; derived arithmetic is labeled derived, never official.
- Writes (citizen reports, auth, moderation) remain gated on the lawyer consult in `docs/legal-issues.md` and maintainer authorization; ADR 0001's Option B revisit requirement is unchanged.
- No push, deployment, publication, or external communication from this repo without explicit authorization.

## Non-goals

- No citizen-write features, no auth, no moderation engine in this architecture layer.
- No unattended scraping, no CAPTCHA/WAF bypass, no third-party data resale or mirroring.
- No cross-LGU comparison publication until scopes and definitions reconcile (additional LGUs are shape-coverage tests only).

## Open questions for ratification (carried + new)

1. (from ADR 0001) Is Supabase RLS sufficient for the tiered moderation model (D4), or are app-level queues required regardless? — still open; writes remain gated.
2. CI feasibility given WAFs: what can a CI runner actually re-verify without network fetch (answer today: everything except re-provisioning — verifiers run against local raw dirs; `reprovision_sources.py --verify-only` checks existing files against pins with no network, so CI can gate on pins without fetching).
3. Raw-snapshot storage: where do third-party replayers get the pinned raw files, given we do not commit them? Partially answered by D38 — `reprovision_sources.py` re-fetches every allowlisted source from its official URL and proves byte-identity against committed pins, so a third party with network access can rebuild the evidence base from the repo alone; remaining open: sources that become access-blocked later (PSA pattern, D34) would need a maintainer-distributed bundle with hash manifest.
4. Bundle code-splitting (~1.38 MB) — schedule for the static layer.
5. Mobile bottom-navigation parity for `/errata` (desktop sidebar only today, D36 limitation).
6. FY2023 NTA document (LBM ~No. 80s) to convert the implied FY2023 pool (₱820,268,928,000, labeled derived observation) into a verified check.

## Evidence appendix

Machine-checkable inventory: `docs/system-inventory.json` (generated by `scripts/build_system_inventory.py` v0.1.0; tests `scripts/test_build_system_inventory.py`, 9/9 both modes). Decision records D1–D51 in `docs/decisions.md`. Updated 2027-01-01 (D51): 37 scripts, 7 manifests, 9 artifacts, 18 routes, 19 test suites, 0 gaps. DBM NTA chain: 13 documents spanning FY2020–FY2026 with all 6 consecutive-FY diffs memo-corroborated (D49). Artifact statuses: gaa-fy2025 PASS, gaa-fy2026 PASS, lgu-batac PASS, dbm-nta-regional REVIEW (13 docs, 67 withheld cells), batac-portal-awards REVIEW, blgf-sre-batac FAIL (FY2024 MATERIAL municipalities conflict, D33), philgeps-batac FAIL (gated), mphilgeps-batac REVIEW, errata-queue (no status field by design; 90 entries, 26 material open, D49). Production target architecture: ADR 0003 (D51) — PostgreSQL + FastAPI + OpenAPI, first slice implemented (schema + loader + read-only API + 20 tests).
