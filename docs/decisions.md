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
