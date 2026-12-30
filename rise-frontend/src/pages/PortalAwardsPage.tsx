import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Collapse,
  EpistemicLabel,
  ErrorState,
  KvRow,
  LoadingState,
  StatusBadge,
  formatInt,
  formatPhp,
} from "./viewerUtils";

/**
 * Batac procurement portal awards viewer (D42) — read-only surface over
 * rise-frontend/public/data/batac-portal-awards.json (signed NOA/NTP/PO PDFs
 * from procurement.batac.gov.ph, OCR-primary with fail-closed withholding,
 * D27–D28; WP-JSON byte pins enforced, D38).
 *
 * Fail-closed posture carried into the UI: the artifact status is REVIEW and
 * is rendered VERBATIM — handwritten fields are never OCR-parsed (withheld
 * with reason, never zero), the text layer is cross-check only behind a
 * dictionary-score tripwire, and resolution_effect "none" is binding: this
 * page does not resolve, merge, or re-open any PhilGEPS reconciliation gate.
 * The curated observations name a supplier CONFLICT on the rice set
 * (PhilGEPS record 5303156 names a different supplier than the signed
 * documents) — rendered as evidence only, NOT resolved here. Signatory names
 * are never committed (URL + SHA-256 provenance only). Read-only.
 */

type ChannelObservation = { value: unknown; raw: string | null; parsed: boolean };

type PortalField = {
  status: string;
  value: unknown;
  reason: string | null;
  verification: string | null;
  review_flag: string | null;
  channel_observations: Record<string, ChannelObservation>;
};

type LineItem = {
  item_no: string;
  qty: string;
  unit: string;
  description_raw: string;
  unit_cost: string;
  amount: string;
  raw_line: string;
  description?: string;
  description_normalization?: string;
};

type PortalDoc = {
  key: string;
  doc_type: string;
  award_set: string;
  source: {
    pdf_url: string;
    pdf_sha256: string;
    pdf_bytes: number;
    pin_verification: string;
    post: {
      post_id: number;
      post_date: string;
      post_slug: string;
      philgeps_reference_marker: string;
      wp_json_sha256: string;
      wp_json_bytes: number;
      wp_json_bytes_pin_enforced: boolean;
      pin_verification: string;
    };
  };
  extraction: {
    primary_channel: string;
    ocr_config: { dpi: number; psm: string; engine: string };
    text_layer_tripwire: { status: string; forward_score: number; reverse_score: number; trusted: boolean; note: string };
    text_layer_used_as_cross_check: boolean;
    note: string;
  };
  fields: Record<string, PortalField>;
  identities: Record<string, { holds: boolean; expected?: string; actual?: string; words?: number; digits?: string; note?: string | null }>;
};

type AwardSet = {
  key: string;
  program_title: string;
  item_summary: string;
  document_keys: string[];
  status: string;
  supplier_normalized: string;
  total_amount_php: string;
  total_status: string;
  conflicts: unknown[];
  withheld_fields: { document: string; field: string; reason: string }[];
  review_flags: { document: string; field: string; flag: string }[];
  philgeps_record_refs: string[];
  resolution_effect: string;
  curated_observation: string;
  note: string;
};

type PortalArtifact = {
  artifact: string;
  artifact_version: number;
  generator: string;
  provenance: {
    status: string;
    review_required: boolean;
    generated_at_utc: string;
    manifest: string;
    manifest_sha256: string;
    data_dir: string;
    portal: { base_url: string; wp_json_post_template: string; publisher: string; license_note: string };
    policy: Record<string, string>;
    withheld_fields: { document: string; field: string; reason: string }[];
    review_flags: { document: string; field: string; flag: string }[];
  };
  award_sets: AwardSet[];
  documents: PortalDoc[];
};

const REGEN = "python3 scripts/import_batac_portal.py --data-dir /tmp/batac-portal-raw --out rise-frontend/public/data/batac-portal-awards.json";
const VERIFY = "python3 scripts/verify_batac_portal_independent.py --json rise-frontend/public/data/batac-portal-awards.json --data-dir /tmp/batac-portal-raw";

/** Render a field value fail-closed: null → "withheld (null)", never zero. */
function FieldValue({ field }: { field: PortalField }) {
  if (field.status === "withheld" || field.value === null || field.value === undefined) {
    return (
      <span className="text-red-700 font-semibold">
        withheld (null)
        {field.reason && <span className="block text-[10px] font-normal text-gray-500">reason: {field.reason}</span>}
      </span>
    );
  }
  if (Array.isArray(field.value)) {
    // line_items array
    const items = field.value as LineItem[];
    return (
      <div className="overflow-x-auto -mx-4 px-4">
        <table className="min-w-full text-xs">
          <thead>
            <tr className="border-b border-gray-200 text-left">
              <th scope="col" className="py-1 pr-2 text-[10px] uppercase tracking-wide text-gray-500">#</th>
              <th scope="col" className="py-1 pr-2 text-[10px] uppercase tracking-wide text-gray-500">Qty</th>
              <th scope="col" className="py-1 pr-2 text-[10px] uppercase tracking-wide text-gray-500">Unit</th>
              <th scope="col" className="py-1 pr-2 text-[10px] uppercase tracking-wide text-gray-500">Description</th>
              <th scope="col" className="py-1 pr-2 text-[10px] uppercase tracking-wide text-gray-500">Unit cost</th>
              <th scope="col" className="py-1 pr-2 text-[10px] uppercase tracking-wide text-gray-500">Amount</th>
            </tr>
          </thead>
          <tbody>
            {items.map((it, i) => (
              <tr key={i} className="border-b border-gray-100 align-top">
                <td className="py-1 pr-2 font-mono">{it.item_no}</td>
                <td className="py-1 pr-2 font-mono">{formatInt(it.qty)}</td>
                <td className="py-1 pr-2">{it.unit}</td>
                <td className="py-1 pr-2">
                  {it.description ?? it.description_raw}
                  {it.description_normalization && (
                    <div className="text-[10px] text-gray-400">
                      raw: “{it.description_raw}” ({it.description_normalization})
                    </div>
                  )}
                </td>
                <td className="py-1 pr-2 font-mono">{formatPhp(it.unit_cost)}</td>
                <td className="py-1 pr-2 font-mono">{formatPhp(it.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  }
  const s = String(field.value);
  // amount-like fields get peso formatting; everything else renders as stored
  const isAmount = /amount|cost|total/i.test(String(field.verification ?? "")) || /^\d+\.\d{2}$/.test(s);
  return (
    <span className={isAmount ? "font-mono" : ""}>
      {isAmount ? formatPhp(s) : s}
      {field.channel_observations &&
        Object.entries(field.channel_observations).map(([ch, obs]) =>
          obs.raw && obs.raw !== s ? (
            <div key={ch} className="text-[10px] text-gray-400">
              raw ({ch}): “{obs.raw}”
            </div>
          ) : null,
        )}
    </span>
  );
}

function DocSection({ doc }: { doc: PortalDoc }) {
  const identityEntries = Object.entries(doc.identities ?? {});
  const heldCount = identityEntries.filter(([, v]) => v.holds).length;
  const fieldEntries = Object.entries(doc.fields ?? {});
  const withheldCount = fieldEntries.filter(([, f]) => f.status === "withheld").length;
  const flaggedCount = fieldEntries.filter(([, f]) => f.review_flag).length;

  return (
    <Collapse
      summary={
        <span className="flex flex-wrap items-center gap-2">
          <span className="font-mono">
            {doc.key} ({doc.doc_type})
          </span>
          <span className="text-xs text-gray-500">
            pin {doc.source.pin_verification === "passed" ? "verified" : "NOT verified"}
          </span>
          {withheldCount > 0 && (
            <span className="text-xs text-red-700 font-semibold">{withheldCount} withheld</span>
          )}
          {flaggedCount > 0 && (
            <span className="text-xs text-amber-700 font-semibold">{flaggedCount} review-flagged</span>
          )}
        </span>
      }
    >
      <dl className="mb-3">
        <KvRow k="Signed PDF (URL + SHA-256 only)" v={<span className="font-mono text-xs break-all">{doc.source.pdf_url}</span>} />
        <KvRow
          k="PDF pin"
          v={
            <span className="font-mono text-xs break-all">
              {doc.source.pdf_sha256} ({formatInt(doc.source.pdf_bytes)} bytes) — {doc.source.pin_verification}
            </span>
          }
        />
        <KvRow
          k="WP-JSON post pin"
          v={
            <span className="font-mono text-xs break-all">
              post {doc.source.post.post_id} ({doc.source.post.post_date}) — wp-json sha256 {doc.source.post.wp_json_sha256.slice(0, 16)}… ({formatInt(doc.source.post.wp_json_bytes)} bytes, pin {doc.source.post.wp_json_bytes_pin_enforced ? "enforced" : "NOT enforced"}: {doc.source.post.pin_verification})
            </span>
          }
        />
        <KvRow k="PhilGEPS reference marker" v={doc.source.post.philgeps_reference_marker} />
        <KvRow
          k="Extraction"
          v={
            <span className="text-xs">
              primary channel <span className="font-mono">{doc.extraction.primary_channel}</span> (tesseract{" "}
              {doc.extraction.ocr_config.dpi} dpi, psm {doc.extraction.ocr_config.psm}); text-layer tripwire{" "}
              <StatusBadge status={doc.extraction.text_layer_tripwire.status} /> (forward{" "}
              {doc.extraction.text_layer_tripwire.forward_score}, reverse {doc.extraction.text_layer_tripwire.reverse_score},{" "}
              trusted: {String(doc.extraction.text_layer_tripwire.trusted)}); text layer used as cross-check:{" "}
              {String(doc.extraction.text_layer_used_as_cross_check)}
            </span>
          }
        />
      </dl>

      {identityEntries.length > 0 && (
        <>
          <h4 className="text-xs uppercase tracking-wide text-gray-500 mb-1">
            Accounting identities ({heldCount}/{identityEntries.length} hold)
          </h4>
          <ul className="space-y-1 mb-4">
            {identityEntries.map(([name, v]) => (
              <li key={name} className="text-xs text-gray-700 flex flex-wrap items-center gap-2">
                <StatusBadge status={v.holds ? "pass" : "fail"} />
                <span className="font-mono">{name}</span>
                {v.expected !== undefined && v.actual !== undefined && (
                  <span className="text-gray-500 font-mono">
                    expected {formatPhp(v.expected)} vs actual {formatPhp(v.actual)}
                  </span>
                )}
                {v.words !== undefined && v.digits !== undefined && (
                  <span className="text-gray-500 font-mono">
                    words {formatPhp(String(v.words))} vs digits {formatPhp(v.digits)}
                  </span>
                )}
                {v.note && <span className="text-gray-500">{v.note}</span>}
              </li>
            ))}
          </ul>
        </>
      )}

      <h4 className="text-xs uppercase tracking-wide text-gray-500 mb-1">
        Extracted fields ({fieldEntries.length}; {withheldCount} withheld, {flaggedCount} review-flagged)
      </h4>
      <div className="overflow-x-auto -mx-4 px-4">
        <table className="min-w-full text-sm">
          <caption className="text-left text-xs text-gray-500 pb-2">
            Field-level provenance: status, value (null never zero), verification basis, per-channel raw reads.
          </caption>
          <thead>
            <tr className="border-b border-gray-300 text-left">
              <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Field</th>
              <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Status</th>
              <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Value</th>
              <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Verification</th>
            </tr>
          </thead>
          <tbody>
            {fieldEntries.map(([name, f]) => (
              <tr key={name} className="border-b border-gray-100 align-top">
                <th scope="row" className="py-1.5 pr-3 text-left font-mono text-xs font-medium text-gray-800">{name}</th>
                <td className="py-1.5 pr-3">
                  <StatusBadge status={f.status} />
                  {f.review_flag && (
                    <div className="text-[10px] text-amber-700 mt-0.5">flag: {f.review_flag}</div>
                  )}
                </td>
                <td className="py-1.5 pr-3 text-xs max-w-md">
                  <FieldValue field={f} />
                </td>
                <td className="py-1.5 pr-3 text-xs text-gray-600">{f.verification ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="text-[10px] text-gray-400 mt-2">{doc.extraction.note}</p>
    </Collapse>
  );
}

export default function PortalAwardsPage() {
  const [data, setData] = useState<PortalArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/data/batac-portal-awards.json")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json() as Promise<PortalArtifact>;
      })
      .then(setData)
      .catch((reason) => setError(String(reason)));
  }, []);

  if (error) return <ErrorState title="Batac portal awards data unavailable" error={error} regenCommand={REGEN} />;
  if (!data) return <LoadingState what="the Batac portal awards artifact" />;

  const prov = data.provenance;
  const docsByKey = Object.fromEntries(data.documents.map((d) => [d.key, d]));

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6">
      <header className="mb-6">
        <h1 className="font-heading text-2xl text-[#1A3E73] mb-2">Batac procurement portal — signed award documents</h1>
        <div className="flex flex-wrap items-center gap-2 mb-2">
          <span className="text-sm text-gray-600">Artifact status:</span>
          <StatusBadge status={prov.status} />
          <span className="text-xs text-gray-500 font-mono">{data.generator}</span>
          <span className="text-xs text-gray-500 font-mono">artifact v{data.artifact_version}</span>
        </div>
        <p className="text-sm text-gray-700 leading-relaxed">
          Signed NOA / NTP / PO PDFs published by {prov.portal.publisher} at{" "}
          <span className="font-mono text-xs">{prov.portal.base_url}</span>, parsed OCR-primary with fail-closed
          withholding. {prov.portal.license_note}
        </p>
        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-3 mt-3">
          <strong>Status {prov.status} is rendered verbatim and is NOT resolved on this page.</strong>{" "}
          Handwritten fields are never OCR-parsed — they are withheld with a reason, never zero. The PDF text layer
          is cross-check only, behind a dictionary-score tripwire.{" "}
          <strong>resolution_effect: none — binding:</strong> this artifact does not resolve, merge, or re-open any
          PhilGEPS reconciliation gate (D27 rule 4). Signatory names are never committed — documents are referenced
          by public URL + SHA-256 only (D27 rule 5).
        </p>
      </header>

      <section aria-labelledby="policy-h" className="mb-6">
        <h2 id="policy-h" className="font-heading text-lg text-[#1A3E73] mb-3">Extraction policy (D27 rules, binding)</h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <dl>
            {Object.entries(prov.policy).map(([k, v]) => (
              <KvRow key={k} k={k.replace(/_/g, " ")} v={v} />
            ))}
          </dl>
        </div>
      </section>

      {data.award_sets.map((set) => (
        <section key={set.key} aria-labelledby={`${set.key}-h`} className="mb-6">
          <h2 id={`${set.key}-h`} className="font-heading text-lg text-[#1A3E73] mb-3 flex flex-wrap items-center gap-2">
            Award set: {set.item_summary}
            <StatusBadge status={set.status} />
          </h2>
          <div className="bg-white border border-gray-200 rounded-lg p-4 mb-3">
            <dl>
              <KvRow k="Program title" v={set.program_title} />
              <KvRow k="Supplier (normalized)" v={<span className="font-semibold">{set.supplier_normalized}</span>} />
              <KvRow
                k="Total amount"
                v={
                  <span className="font-mono font-semibold">
                    {formatPhp(set.total_amount_php)} <StatusBadge status={set.total_status} />
                  </span>
                }
              />
              <KvRow k="Documents" v={<span className="font-mono text-xs">{set.document_keys.join(", ")}</span>} />
              <KvRow
                k="PhilGEPS record refs"
                v={
                  <span className="font-mono text-xs">
                    {set.philgeps_record_refs.join(", ")}{" "}
                    <span className="text-gray-500">(references only — gates NOT resolved)</span>
                  </span>
                }
              />
              <KvRow k="resolution_effect" v={<strong>{set.resolution_effect} — binding</strong>} />
            </dl>

            {set.withheld_fields.length > 0 && (
              <div className="mt-3">
                <h3 className="text-xs uppercase tracking-wide text-gray-500 mb-1">
                  Withheld fields in this set ({set.withheld_fields.length}) — null, never zero
                </h3>
                <ul className="space-y-1">
                  {set.withheld_fields.map((w, i) => (
                    <li key={i} className="text-xs text-red-800 bg-red-50 border border-red-200 rounded p-2">
                      <span className="font-mono">{w.document}.{w.field}</span> — withheld (null), reason:{" "}
                      <span className="font-mono">{w.reason}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {set.review_flags.length > 0 && (
              <div className="mt-3">
                <h3 className="text-xs uppercase tracking-wide text-gray-500 mb-1">
                  Review flags in this set ({set.review_flags.length})
                </h3>
                <ul className="space-y-1">
                  {set.review_flags.map((f, i) => (
                    <li key={i} className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded p-2">
                      <span className="font-mono">{f.document}.{f.field}</span> — <span className="font-mono">{f.flag}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            <div className="mt-3">
              <h3 className="text-xs uppercase tracking-wide text-gray-500 mb-1 flex items-center gap-2">
                Curated observation <EpistemicLabel label="observation" />
              </h3>
              <p className="text-sm text-gray-700 bg-gray-50 border border-gray-200 rounded-lg p-3">
                {set.curated_observation}
              </p>
              <p className="text-xs text-gray-500 mt-1">{set.note}</p>
            </div>
          </div>

          <div className="space-y-3">
            {set.document_keys.map((dk) =>
              docsByKey[dk] ? <DocSection key={dk} doc={docsByKey[dk]} /> : null,
            )}
          </div>
        </section>
      ))}

      <section aria-labelledby="withheld-h" className="mb-6">
        <h2 id="withheld-h" className="font-heading text-lg text-[#1A3E73] mb-3">
          All withheld fields (artifact-wide, {prov.withheld_fields.length}) — null, never zero
        </h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <ul className="space-y-1">
            {prov.withheld_fields.map((w, i) => (
              <li key={i} className="text-xs text-gray-700 flex flex-wrap items-center gap-2">
                <StatusBadge status="withheld" />
                <span className="font-mono">{w.document}.{w.field}</span>
                <span className="text-gray-500">reason: {w.reason}</span>
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section aria-labelledby="flags-h" className="mb-6">
        <h2 id="flags-h" className="font-heading text-lg text-[#1A3E73] mb-3">
          All review flags (artifact-wide, {prov.review_flags.length}) — channel parse asymmetry, pending adjudication
        </h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <ul className="space-y-1">
            {prov.review_flags.map((f, i) => (
              <li key={i} className="text-xs text-gray-700 flex flex-wrap items-center gap-2">
                <StatusBadge status="review" />
                <span className="font-mono">{f.document}.{f.field}</span>
                <span className="text-gray-500">{f.flag}</span>
              </li>
            ))}
          </ul>
          <p className="text-xs text-gray-500 mt-2">
            Channel parse asymmetry means the OCR channels disagreed on the field; the value is published only where
            policy allows and the disagreement is preserved for human adjudication in the{" "}
            <Link to="/errata" className="underline text-[#1A3E73]">errata queue</Link>.
          </p>
        </div>
      </section>

      <footer className="mt-10 text-xs text-gray-500 border-t border-gray-200 pt-4">
        <p>
          Read-only viewer over <code className="bg-gray-100 px-1 rounded">public/data/batac-portal-awards.json</code> (
          <span className="font-mono">{data.generator}</span>; manifest{" "}
          <span className="font-mono">{prov.manifest}</span>, sha256{" "}
          <span className="font-mono">{prov.manifest_sha256.slice(0, 16)}…</span>). Regenerate:{" "}
          <code className="bg-gray-100 px-1 rounded break-all">{REGEN}</code>. Independently verify:{" "}
          <code className="bg-gray-100 px-1 rounded break-all">{VERIFY}</code>.
        </p>
        <p className="mt-1">
          No citizen-write features on this page. Corrections and adjudication:{" "}
          <Link to="/errata" className="underline text-[#1A3E73]">/errata</Link>. PhilGEPS 1.5 pilot (separate
          artifact, separate gates): <Link to="/procurement" className="underline text-[#1A3E73]">/procurement</Link>.
        </p>
      </footer>
    </div>
  );
}
