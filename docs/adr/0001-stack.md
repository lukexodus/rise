# ADR 0001 — Stack for the pilot

- **Status:** Proposed 2026-12-27 — **pending maintainer ratification and external second opinion** (loom shuttle auth currently blocked; another session is fixing it). Nothing here is irreversible yet.
- **Context:** solo part-time maintainer; Batac City pilot; read-only budget display first, citizen reports only after legal review (see `docs/legal-issues.md`); public repo; provenance + reconciliation are non-negotiable (`scripts/import_gaa.py`); PH low-bandwidth users.

## Options considered

| Option | What it is | Pros | Cons |
|---|---|---|---|
| **A. Static JSON + scheduled pipeline (current thin slice)** | Python import → aggregated JSON in repo → existing React/Vite frontend; GitHub Actions regenerates on schedule | Zero ops, zero cost, provenance in git, fastest possible page loads (static), perfect for read-only display | No auth, no writes — cannot support reports/moderation |
| **B. Supabase (Postgres + Auth + Storage + RLS)** | Managed backend; Python pipeline writes via SQL/supabase-py | Managed auth/storage/RLS ideal for solo; PostGIS for maps; row-level security maps well to report visibility states (pending/reviewed/resolved, moderator-only) | Vendor lock-in; free-tier limits; another service to learn |
| **C. FastAPI + managed Postgres (Neon/Railway/Render)** | Python API + DB, self-managed | Same language as pipeline; full control; easy to reason about | Ops burden (migrations, backups, monitoring) on a solo part-time maintainer; auth/storage must be built |
| **D. Next.js full-stack (route handlers + Postgres + Auth.js)** | One TS codebase end-to-end, Vercel-native | Single language; great DX; existing Vercel deploy | Python pipeline still separate anyway; auth/moderation still to build; bundle already 1.3 MB (code-splitting needed) |

## Proposal (phased, reversible)

1. **Now → pilot data display: Option A.** The thin slice (`/budget`) proves real reconciled data can be shown with zero backend. Add a GitHub Action that re-runs `scripts/import_gaa.py` on a schedule and commits the JSON diff — the diff *is* the audit trail.
2. **When the reports feature starts (only after the lawyer consult in `docs/legal-issues.md`): Option B (Supabase)** — lean: managed auth + Postgres + storage + RLS minimize solo ops burden, and RLS models report visibility/moderation states cleanly. The Python pipeline keeps ownership of GAA ingestion, writing into the same Postgres.
3. **Revisit if** the maintainer strongly prefers one-language TypeScript end-to-end (then Option D with Neon Postgres), or if Supabase pricing/limits bite at pilot scale.

## Decision drivers
Solo capacity (ops burden is the scarcest resource) · legal gating of writes · provenance/auditability · cost at pilot scale · low-bandwidth delivery (static first) · no hiring planned.

## Consequences
- Two-language repo (Python pipeline + TS frontend) is accepted and documented in `scripts/README.md`.
- This ADR must be revisited and re-rated **before any write feature (reports, auth, moderation) is built** — that is the point where Option A stops being sufficient.
- External second opinion on this ADR is required before ratification (loom shuttle, or a human reviewer).

## Open questions for the second opinion
- Is Supabase RLS sufficient for the tiered verified/anonymous moderation model (D4), or do we need app-level moderation queues regardless?
- GitHub Actions scheduled imports of a 64 MB xlsx — runner time/memory limits acceptable? (FY2026 load took ~2–15 min depending on engine.)
- Any PH-hosting or data-residency concern for citizen report photos under RA 10173 cross-border rules? (Overlaps `docs/legal-issues.md` §2.)
