#!/usr/bin/env python3
"""build_errata_queue.py v0.3.0 — RISE corrections/errata review-queue builder (D36, D38, D49).

Reads the COMMITTED pipeline artifacts and emits a single machine-readable
review queue (rise-frontend/public/data/errata-queue.json) that surfaces every
open adjudication item — withheld cells, cross-provider conflicts, tensions,
outliers, data-quality notes, and declared open items — with evidence,
provenance, and the adjudication each item needs. The queue is a REVIEW
SURFACE, not a resolution engine: no entry is ever auto-resolved, withheld
values stay null (never zero), and observation / inference / confirmed fact
stay distinct (every entry carries an explicit evidence_source label:
'artifact' for machine-derived, 'decision_record' for human-declared).

Entry classes: withheld_cell, identity_failure, cross_provider_conflict,
grain_difference, cross_provider_not_verifiable, outlier_review_target,
data_quality_note, data_quality_flag, cross_source_tension, open_item,
document_inconsistency, source_unavailable, source_drift.
Severities: material (blocks reconciliation/publication), review (needs human
adjudication), observation (recorded; no action required yet).
Statuses: open, verified_open (inconsistency verified real, clarification
pending), closed. No entry is closed without authorization.

FAIL CLOSED: a missing or unreadable input artifact produces a
source_unavailable entry (material) and exit code 2 — the gap is visible, never
silently skipped. The output is scanned for signatory names, email addresses,
and phone numbers before writing; any hit refuses the write (exit 2).

Usage:
  python3 scripts/build_errata_queue.py \
      --dbm-artifact rise-frontend/public/data/dbm-nta-regional.json \
      --blgf-artifact rise-frontend/public/data/blgf-sre-batac.json \
      --lgu-artifact rise-frontend/public/data/lgu-batac.json \
      --out rise-frontend/public/data/errata-queue.json
"""

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

GENERATOR = "build_errata_queue.py v0.3.0"

SEVERITY_ORDER = {"material": 0, "review": 1, "observation": 2}

# hygiene tripwires: signatory names observed in raw sources (D30/D32) and
# contact-data patterns that must never propagate (D31 metadata hygiene)
BLOCKLIST_NAMES = ["PANGANDAMAN", "TOLEDO"]
EMAIL_RX = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RX = re.compile(r"(\+63|0)\s?9\d{2}[\s-]?\d{3}[\s-]?\d{4}|\(0\d{2}\)\s?\d{3,4}[\s-]?\d{4}")

LEGEND = {
  "classes": {
    "withheld_cell": "A cell the pipeline could not resolve confidently; value is null, never zero; raw channel reads preserved for adjudication.",
    "identity_failure": "An accounting identity failed during extraction; the original failure is preserved and suspect single-channel cells were withheld (D35 hardening).",
    "cross_provider_conflict": "Two official providers disagree materially at the same grain; surfaced fail-closed, never resolved by assumption.",
    "grain_difference": "A sub-peso difference within the coarser publication grain of one provider; exact diff recorded (declared grain rule, D33).",
    "cross_provider_not_verifiable": "A cross-provider check could not be verified (withheld sums or missing counterpart); never counted as pass.",
    "outlier_review_target": "A statistical outlier named as a review target; an outlier is not proof of error (labeled inference).",
    "data_quality_note": "A caveat recorded on a committed artifact (e.g. stale template labels).",
    "data_quality_flag": "A data-quality defect observed in a source document (e.g. a #REF! error cell).",
    "cross_source_tension": "Two official sources disagree on the same concept; recorded as observation, not resolved by assumption.",
    "open_item": "A known gap or external dependency (e.g. unpublished per-LGU shares, unreachable source).",
    "document_inconsistency": "Two official documents disagree with each other; both readings recorded, neither asserted as operative.",
    "source_unavailable": "An input artifact was missing or unreadable when the queue was built; the gap is visible, never silently skipped.",
    "source_drift": "A live source's served bytes changed between fetches while pinned identity fields still verify; old hashes preserved, new bytes pinned, cause undetermined pending human adjudication (D38)."
  },
  "severities": {
    "material": "Blocks reconciliation or publication until adjudicated.",
    "review": "Needs human adjudication against the recorded evidence.",
    "observation": "Recorded for transparency; no action required yet."
  },
  "statuses": {
    "open": "Awaiting adjudication; no resolution without authorization.",
    "verified_open": "The inconsistency was verified real against primary evidence; clarification from the source is pending (external communication is authorization-gated).",
    "closed": "Resolved with recorded evidence and authorization. No entry is closed by the pipeline."
  },
  "epistemic_labels": "Every entry carries evidence_source: 'artifact' (machine-derived from committed pipeline artifacts) or 'decision_record' (human-declared from reviewed decision records). Observations, inferences, and confirmed facts are kept distinct; derived arithmetic is labeled as such and never presented as an official value."
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def slug(text):
    return re.sub(r"[^A-Z0-9]+", "-", str(text).upper()).strip("-")


def php(value):
    """Format a numeric string as Philippine pesos for human-readable detail
    text (evidence fields keep the raw machine-readable strings)."""
    if value is None:
        return "—"
    s = str(value)
    try:
        from decimal import Decimal
        d = Decimal(s)
    except Exception:
        return s
    sign = "-" if d < 0 else ""
    d = abs(d)
    int_part = int(d)
    frac = d - int_part
    grouped = f"{int_part:,}"
    if frac:
        frac_str = f"{frac:.2f}".split(".")[1].rstrip("0")
        return f"{sign}₱{grouped}.{frac_str}" if frac_str else f"{sign}₱{grouped}"
    return f"{sign}₱{grouped}"


def load_json(path, entries, source_name):
    """Load an input artifact; on any failure emit a source_unavailable entry
    (fail closed) and return (None, None). Returns (data, sha256) on success."""
    p = Path(path)
    if not p.exists():
        entries.append(make_entry(
            f"ERR-SOURCE-{slug(source_name)}", "source_unavailable", "material", "open",
            f"Input artifact missing: {source_name}",
            f"The errata queue could not read {path}; the gap is recorded instead of silently skipped.",
            {"evidence_source": "artifact", "path": str(path), "error": "file missing"},
            "Re-provision or regenerate the artifact, then rebuild the queue."))
        return None, None
    try:
        return json.loads(p.read_text(encoding="utf-8")), sha256_file(p)
    except (OSError, json.JSONDecodeError) as e:
        entries.append(make_entry(
            f"ERR-SOURCE-{slug(source_name)}", "source_unavailable", "material", "open",
            f"Input artifact unreadable: {source_name}",
            f"The errata queue could not parse {path}: {e}",
            {"evidence_source": "artifact", "path": str(path), "error": str(e)},
            "Regenerate the artifact with its pipeline, then rebuild the queue."))
        return None, None


def make_entry(eid, cls, severity, status, title, detail, evidence, adjudication, related=None):
    e = {
        "id": eid, "class": cls, "severity": severity, "status": status,
        "title": title, "detail": detail, "evidence": evidence,
        "adjudication": adjudication,
    }
    if related:
        e["related_entries"] = related
    return e


def pin_lookup(dbm_doc):
    """(row, column) -> pinned value + comparison status, from visual_review."""
    out = {}
    vr = dbm_doc.get("visual_review") or {}
    for c in vr.get("comparisons", []):
        out[(c["row"], c["column"])] = {"pinned": c["pinned"], "status": c["status"]}
    return out


def derive_dbm_entries(dbm, entries):
    for key, doc in (dbm.get("documents") or {}).items():
        pins = pin_lookup(doc)
        doc_slug = slug(key)
        # document-level identity failure (original failure preserved)
        if doc.get("identities_before_withholding"):
            orig_flags = [f["detail"] for f in doc.get("flags", [])
                         if f["code"] in ("identity_failed_original", "identity_attribution_recorded")]
            entries.append(make_entry(
                f"ERR-DBM-{doc_slug}-IDENTITY-FAILURE", "identity_failure", "material", "open",
                f"{key}: an accounting identity failed during extraction; suspect cells withheld (D35 hardening)",
                "The document's own identities failed before withholding; the original failure is preserved on the artifact and the attributed suspect single-channel cells were withheld (null, raw reads preserved) so no wrong value is presented as resolved data.",
                {"evidence_source": "artifact", "artifact": "dbm-nta-regional.json", "document": key,
                 "identities_before_withholding": doc["identities_before_withholding"],
                 "flags": orig_flags},
                "Adjudicate the withheld cells against the recorded raw channel reads and the visual-review pins; the pipeline does not auto-resolve."))
        for row in doc.get("rows", []):
            region = row.get("region")
            for cell in row.get("cells", []):
                if cell.get("value") is not None:
                    continue
                col = cell.get("column")
                codes = cell.get("codes", [])
                # D49: severity reflects whether the CELL ITSELF is suspect,
                # not merely whether it was caught in the D35 diff-attribution
                # net. Scanner-artifact codes (the cell's own raw value is
                # corrupted or ambiguous) => material. Cells that parsed
                # cleanly (only format-variant + structural codes) but were
                # withheld because a row/column identity failed due to scanner
                # artifacts in OTHER cells => review. Previous logic classified
                # any identity_failed_cell_withheld cell as material, which
                # flooded the queue with 40 material entries from LBM 78-A
                # whose cells all parsed cleanly (cents_suffix_dot00 only).
                CELL_SUSPECT_CODES = {
                    "separator_artifact_withheld", "bad_grouping_artifact_withheld",
                    "unparseable_token_withheld", "cell_ambiguous_in_channel",
                    "cell_missing_in_channel",
                }
                severity = ("material" if CELL_SUSPECT_CODES & set(codes)
                            else "review")
                pin = pins.get((region, col))
                evidence = {
                    "evidence_source": "artifact", "artifact": "dbm-nta-regional.json",
                    "document": key, "region": region, "column": col,
                    "raw_by_channel": cell.get("raw_by_channel"), "codes": codes,
                    "provenance": cell.get("provenance"),
                }
                if pin:
                    evidence["visual_review_pin"] = pin
                detail = (f"Cell withheld (null, never zero). Codes: {', '.join(codes)}. "
                          f"Raw channel reads preserved on the artifact for adjudication.")
                if pin:
                    detail += f" Visual-review pin (agent image read, adjudication input only): {pin['pinned']} (comparison status: {pin['status']})."
                entries.append(make_entry(
                    f"ERR-DBM-{doc_slug}-{slug(region)}-{slug(col)}", "withheld_cell", severity, "open",
                    f"{key} · {region} · {col}: withheld cell",
                    detail, evidence,
                    "Human adjudication against the raw channel reads and the pinned image read; corrections flow through the errata process, never through pipeline auto-resolution."))


def derive_blgf_entries(blgf, entries):
    for key, doc in (blgf.get("documents") or {}).items():
        scan = doc.get("all_row_identity_scan") or {}
        for w in scan.get("withheld_cells", []):
            entries.append(make_entry(
                f"ERR-BLGF-{slug(key)}-{slug(w.get('lgu_name'))}-{slug(w.get('column'))}",
                "withheld_cell", "review", "open",
                f"{key} · {w.get('lgu_name')} · {w.get('column')}: sub-centavo value withheld",
                "Stored value carries sub-centavo precision beyond representation-noise tolerance (consistent with upstream float accumulation in the LIFT export); the cell is withheld (null, never zero) and its row identities are not_verifiable.",
                {"evidence_source": "artifact", "artifact": "blgf-sre-batac.json", "document": key,
                 "lgu_name": w.get("lgu_name"), "column": w.get("column"),
                 "raw_value": w.get("raw_value"), "codes": w.get("codes")},
                "Human adjudication (BLGF LIFT export review); the pipeline does not auto-resolve."))
    cross = blgf.get("cross_document") or {}
    xp = cross.get("cross_provider_nta") or {}
    conflict_ids = []
    for fy, entry in sorted(xp.items(), key=lambda kv: str(kv[0])):
        for grain, chk in (entry.get("checks") or {}).items():
            status = chk.get("status")
            base = f"ERR-BLGF-XP-{slug(fy)}-{slug(grain)}"
            evidence = {
                "evidence_source": "artifact", "artifact": "blgf-sre-batac.json",
                "fiscal_year": entry.get("fiscal_year"), "region": entry.get("region"),
                "grain": grain, "dbm_source": entry.get("dbm_source"),
                "blgf_actuals_sum": chk.get("blgf_actuals_sum"),
                "dbm_share_pinned": chk.get("dbm_share_pinned"),
                "diff": chk.get("diff"), "lgu_count": chk.get("lgu_count"),
            }
            if status == "fail":
                conflict_ids.append(base)
                entries.append(make_entry(
                    base, "cross_provider_conflict", "material", "open",
                    f"FY{fy} {grain}: BLGF actuals vs pinned DBM shares differ materially (diff {php(chk.get('diff'))})",
                    f"BLGF Region I {grain} NTA actuals sum to {php(chk.get('blgf_actuals_sum'))} across {chk.get('lgu_count')} LGUs (0 withheld) while the pinned DBM share is {php(chk.get('dbm_share_pinned'))} — diff {php(chk.get('diff'))}. Surfaced fail-closed (artifact status FAIL); not resolved by assumption.",
                    evidence,
                    "Adjudicate against per-LGU evidence: DBM per-LGU shares are not published (see ERR-DECL-D30-PERLGU-SHARES); confirmation requires DBM RO/FOI follow-up or a BLGF correction — both authorization-gated."))
            elif status == "grain_difference":
                entries.append(make_entry(
                    base, "grain_difference", "observation", "open",
                    f"FY{fy} {grain}: sub-peso grain difference (diff {php(chk.get('diff'))})",
                    f"Exact diff {php(chk.get('diff'))} recorded under the declared grain rule: DBM annexes are whole-peso while BLGF actuals are centavo-grain; a sub-peso diff is within the coarser publication grain and is recorded exactly, never rounded away.",
                    evidence,
                    "No action required; recorded for transparency under the declared grain rule (D33)."))
            elif status == "not_verifiable":
                entries.append(make_entry(
                    base, "cross_provider_not_verifiable", "review", "open",
                    f"FY{fy} {grain}: cross-provider check not verifiable",
                    f"The check could not be verified ({chk.get('detail', 'sum unavailable or has withheld cells')}); not_verifiable is never counted as pass.",
                    evidence,
                    "Resolve the withheld/missing sum first, then re-run the reconciliation."))
    yoy = cross.get("yoy_nta_growth_scan") or {}
    years = yoy.get("years") or []
    y1 = years[0] if len(years) > 0 else "?"
    y2 = years[1] if len(years) > 1 else "?"
    for ltype, t in (yoy.get("per_type") or {}).items():
        for o in t.get("outliers", []):
            related = conflict_ids if ltype == "Municipality" else None
            entries.append(make_entry(
                f"ERR-BLGF-YOY-{slug(o.get('lgu_name'))}", "outlier_review_target", "review", "open",
                f"{o.get('lgu_name')} ({o.get('province')}): NTA growth {o.get('growth_pct')}% vs {ltype} median {t.get('median_growth_pct')}%",
                f"Year-over-year NTA growth {o.get('growth_pct')}% (FY{y1} {php(o.get('nta_earlier'))} → FY{y2} {php(o.get('nta_later'))}) deviates {o.get('deviation_from_median_pp')} pp from the Region I {ltype} median {t.get('median_growth_pct')}%. An outlier is a REVIEW TARGET, not proof of error — per-LGU DBM shares are not published, so this cannot be confirmed from posted data (labeled inference).",
                {"evidence_source": "artifact", "artifact": "blgf-sre-batac.json",
                 "lgu_name": o.get("lgu_name"), "province": o.get("province"), "lgu_type": o.get("lgu_type"),
                 "nta_earlier": o.get("nta_earlier"), "nta_later": o.get("nta_later"),
                 "growth_pct": o.get("growth_pct"), "deviation_from_median_pp": o.get("deviation_from_median_pp"),
                 "type_median_growth_pct": t.get("median_growth_pct"),
                 "scan_method": yoy.get("method")},
                "Review target for the errata process; confirmation requires per-LGU DBM shares (FOI/RO, authorization-gated) or a BLGF correction. If its earlier-year cell were understated by exactly the related aggregate diff, its growth would fall inside the type band — derived arithmetic, labeled inference, not proof.",
                related=related))
    cont = cross.get("fund_balance_continuity") or {}
    for pair, c in cont.items():
        if pair in ("description",):
            continue
        if isinstance(c, dict) and c.get("status") not in (None, "pass"):
            entries.append(make_entry(
                f"ERR-BLGF-CONTINUITY-{slug(pair)}", "cross_source_tension",
                "material" if c.get("status") == "fail" else "review", "open",
                f"BLGF fund-balance continuity {pair}: {c.get('status')}",
                json.dumps(c),
                {"evidence_source": "artifact", "artifact": "blgf-sre-batac.json", "check": c},
                "Adjudicate the continuity break against both workbooks."))


def derive_lgu_entries(lgu, entries):
    prov = lgu.get("provenance") or {}
    for i, caveat in enumerate(prov.get("caveats", []), start=1):
        entries.append(make_entry(
            f"ERR-LGU-CAVEAT-{i:02d}", "data_quality_note", "observation", "open",
            f"Batac own-funds artifact caveat {i}",
            caveat,
            {"evidence_source": "artifact", "artifact": "lgu-batac.json",
             "provenance_caveat_index": i},
            "Recorded caveat; interpret affected figures with care. No action required unless a reviewer disputes the cross-checks."))


def hygiene_scan(text):
    hits = []
    upper = text.upper()
    for name in BLOCKLIST_NAMES:
        if name in upper:
            hits.append(f"blocklisted name: {name}")
    for m in EMAIL_RX.finditer(text):
        hits.append(f"email address: {m.group(0)}")
    for m in PHONE_RX.finditer(text):
        hits.append(f"phone number: {m.group(0)}")
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dbm-artifact", default="rise-frontend/public/data/dbm-nta-regional.json")
    ap.add_argument("--blgf-artifact", default="rise-frontend/public/data/blgf-sre-batac.json")
    ap.add_argument("--lgu-artifact", default="rise-frontend/public/data/lgu-batac.json")
    ap.add_argument("--declared", default=str(Path(__file__).with_name("errata-declared-entries.json")))
    ap.add_argument("--out", default="rise-frontend/public/data/errata-queue.json")
    ap.add_argument("--generated-utc", default=None, help="override timestamp (reproducible rebuilds)")
    args = ap.parse_args()

    entries = []
    inputs = {}
    failed = False

    dbm, dbm_sha = load_json(args.dbm_artifact, entries, "dbm-nta-regional")
    if dbm is None:
        failed = True
    else:
        inputs["dbm-nta-regional.json"] = {"path": args.dbm_artifact, "sha256": dbm_sha}
        derive_dbm_entries(dbm, entries)

    blgf, blgf_sha = load_json(args.blgf_artifact, entries, "blgf-sre-batac")
    if blgf is None:
        failed = True
    else:
        inputs["blgf-sre-batac.json"] = {"path": args.blgf_artifact, "sha256": blgf_sha}
        derive_blgf_entries(blgf, entries)

    lgu, lgu_sha = load_json(args.lgu_artifact, entries, "lgu-batac")
    if lgu is None:
        failed = True
    else:
        inputs["lgu-batac.json"] = {"path": args.lgu_artifact, "sha256": lgu_sha}
        derive_lgu_entries(lgu, entries)

    declared, declared_sha = load_json(args.declared, entries, "errata-declared-entries")
    if declared is None:
        failed = True
    else:
        inputs["errata-declared-entries.json"] = {"path": args.declared, "sha256": declared_sha}
        for e in declared.get("entries", []):
            e = dict(e)
            ev = dict(e.get("evidence") or {})
            ev.setdefault("evidence_source", "decision_record")
            e["evidence"] = ev
            entries.append(e)

    entries.sort(key=lambda e: (SEVERITY_ORDER.get(e.get("severity", "observation"), 9), e.get("id", "")))

    # bidirectional related_entries links (outlier <-> conflict)
    by_id = {e["id"]: e for e in entries}
    for e in entries:
        for rel in e.get("related_entries", []):
            target = by_id.get(rel)
            if target is not None:
                back = target.setdefault("related_entries", [])
                if e["id"] not in back:
                    back.append(e["id"])
                    back.sort()

    counts = {"by_class": {}, "by_severity": {}, "by_status": {}, "total": len(entries)}
    for e in entries:
        for axis in ("class", "severity", "status"):
            k = e.get(axis, "unknown")
            counts[f"by_{axis}"][k] = counts[f"by_{axis}"].get(k, 0) + 1

    artifact = {
        "artifact": "errata-queue",
        "generator": GENERATOR,
        "generated_utc": args.generated_utc or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scope_note": (
            "Corrections/errata review queue for RISE pilot artifacts. Every open adjudication item — withheld "
            "cells, identity failures, cross-provider conflicts, grain differences, outliers, data-quality notes, "
            "cross-source tensions, and declared open items — with evidence, provenance, and the adjudication each "
            "needs. This queue is a REVIEW SURFACE, not a resolution engine: no entry is auto-resolved, withheld "
            "values are null (never zero), and observation / inference / confirmed fact stay distinct via the "
            "evidence_source label on every entry. Resolutions and external communications are authorization-gated. "
            "No citizen-write features; read-only surface."),
        "legend": LEGEND,
        "inputs": inputs,
        "counts": counts,
        "entries": entries,
    }

    text = json.dumps(artifact, indent=2, ensure_ascii=False) + "\n"
    hits = hygiene_scan(text)
    if hits:
        print("[errata] HYGIENE REFUSAL — output contains blocked content:", file=sys.stderr)
        for h in hits:
            print(f"[errata]   {h}", file=sys.stderr)
        return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    worst = "material" if counts["by_severity"].get("material") else (
        "review" if counts["by_severity"].get("review") else "observation")
    print(f"[errata] {len(entries)} entries ({counts['by_severity']}) -> {out_path}", file=sys.stderr)
    print(f"[errata] worst open severity: {worst}", file=sys.stderr)
    return 2 if (failed or counts["by_severity"].get("material")) else 0


if __name__ == "__main__":
    sys.exit(main())
