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
 * mPhilGEPS viewer (D41) — read-only surface over
 * rise-frontend/public/data/mphilgeps-batac.json (mPhilGEPS 2026 Q3 extract,
 * Batac scope observations).
 *
 * Fail-closed posture carried into the UI: the artifact status is REVIEW and
 * is rendered VERBATIM with its reason — the parse and pins are fully
 * verified, but the Batac city_lgu scope is EMPTY in this extract (an empty
 * scope never presents as complete) and cross-system semantic integration is
 * unresolved. resolution_effect "none" is binding: this page does not merge
 * with, resolve, or re-open the PhilGEPS 1.5 pilot. Counts are extract-local
 * observations, never universal claims; null is never zero. Read-only.
 */

type ScopeBlock = { rule: string; rows: number; note: string };

type MphilDoc = {
  key: string;
  period: string;
  system: string;
  status: string;
  source: {
    file: string; id: string; url: string; download_url: string; server_filename: string;
    sha256: string; bytes: number; header_line_sha256: string; schema: string;
    retrieved_utc: string; pin_verified: boolean;
  };
  rows_total: number;
  scope: {
    city_lgu: ScopeBlock;
    location: ScopeBlock;
    both: number;
    selected_union: number;
  };
  near_match_pe_observations: { label: string; rule: string; pe_counts: Record<string, number> };
  status_counts: Record<string, number>;
  lot_type_counts: Record<string, number>;
  identities: { name: string; status: string; detail: string; gated: boolean }[];
  selected_rows: Record<string, string | number>[];
  unmapped_columns: Record<string, [string, string]>;
  unmapped_canonical_fields: string[];
  status_vocabulary_note: string;
  date_format_note: string;
  null_marker_cells_observation: {
    label: string; note: string; count: number;
    cells: { row: number; field: string; raw: string }[];
  };
};

type MphilArtifact = {
  artifact: string;
  generator: string;
  schema: string;
  status: string;
  status_reason: string;
  scope_note: string;
  resolution_effect: string;
  provenance: {
    generator: string;
    manifest: string;
    manifest_sha256: string;
    manifest_version: number;
    sources: {
      key: string; period: string; system: string; file: string; id: string;
      url: string; download_url: string; server_filename: string;
      sha256: string; bytes: number; header_line_sha256: string;
      schema: string; retrieved_utc: string; pin_verified: boolean;
    }[];
    parsing: string;
    checks: { name: string; status: string; detail: string; gated: boolean }[];
  };
  source_characterization: {
    system: string;
    discovered_via: string;
    coverage_observed: string;
    shape_findings: string[];
  };
  documents: Record<string, MphilDoc>;
  cross_system: {
    pilot_separation: string;
    status_vocabulary_mapping: string;
    dedup_rules: string;
  };
};

const REGEN = "python3 scripts/import_mphilgeps.py --data-dir /tmp/mphilgeps-raw --out rise-frontend/public/data/mphilgeps-batac.json";
const VERIFY = "python3 scripts/verify_mphilgeps_independent.py --artifact rise-frontend/public/data/mphilgeps-batac.json --data-dir /tmp/mphilgeps-raw";

const SELECTED_COLUMNS: [string, string][] = [
  ["_row_number", "Row"],
  ["pe", "Procuring Entity"],
  ["city", "City/Municipality"],
  ["bid_ref", "Bid Ref"],
  ["title", "Notice Title"],
  ["bid_status", "Status"],
  ["abc", "ABC"],
  ["contract_amount", "Contract Amount"],
];

export default function MphilgepsPage() {
  const [data, setData] = useState<MphilArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/data/mphilgeps-batac.json")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json() as Promise<MphilArtifact>;
      })
      .then(setData)
      .catch((reason) => setError(String(reason)));
  }, []);

  if (error) return <ErrorState title="mPhilGEPS data unavailable" error={error} regenCommand={REGEN} />;
  if (!data) return <LoadingState what="the mPhilGEPS artifact" />;

  const docs = Object.values(data.documents);

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6">
      <header className="mb-6">
        <h1 className="font-heading text-2xl text-[#1A3E73] mb-2">mPhilGEPS — Batac scope observations (2026 Q3)</h1>
        <div className="flex flex-wrap items-center gap-2 mb-2">
          <span className="text-sm text-gray-600">Artifact status:</span>
          <StatusBadge status={data.status} />
          <span className="text-xs text-gray-500 font-mono">{data.generator}</span>
          <span className="text-xs text-gray-500 font-mono">{data.schema}</span>
        </div>
        <p className="text-sm text-gray-700 leading-relaxed">{data.scope_note}</p>
        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-3 mt-3">
          <strong>Status {data.status} is rendered verbatim.</strong> {data.status_reason}.{" "}
          <strong>resolution_effect: {data.resolution_effect}</strong>
        </p>
      </header>

      {docs.map((doc) => (
        <div key={doc.key}>
          <section aria-labelledby="scope-h" className="mb-6">
            <h2 id="scope-h" className="font-heading text-lg text-[#1A3E73] mb-3 flex items-center gap-2">
              Scope observations ({doc.period}, {doc.system}) <EpistemicLabel label="observation" />
            </h2>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <dl>
                <KvRow
                  k="city_lgu scope"
                  v={
                    <span>
                      <strong>{formatInt(doc.scope.city_lgu.rows)} rows</strong> — {doc.scope.city_lgu.rule}.{" "}
                      <span className="text-gray-600">{doc.scope.city_lgu.note}</span>
                    </span>
                  }
                />
                <KvRow
                  k="location scope"
                  v={
                    <span>
                      <strong>{formatInt(doc.scope.location.rows)} rows</strong> — {doc.scope.location.rule}.{" "}
                      <span className="text-gray-600">{doc.scope.location.note}</span>
                    </span>
                  }
                />
                <KvRow k="both scopes" v={formatInt(doc.scope.both)} />
                <KvRow k="selected (union)" v={formatInt(doc.scope.selected_union)} />
                <KvRow k="rows total in extract" v={formatInt(doc.rows_total)} />
              </dl>
            </div>
          </section>

          <section aria-labelledby="nearmatch-h" className="mb-6">
            <h2 id="nearmatch-h" className="font-heading text-lg text-[#1A3E73] mb-3 flex items-center gap-2">
              Near-match PE observations <EpistemicLabel label={doc.near_match_pe_observations.label} />
            </h2>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-sm text-gray-700 mb-2">{doc.near_match_pe_observations.rule}</p>
              {Object.keys(doc.near_match_pe_observations.pe_counts).length === 0 ? (
                <p className="text-sm text-gray-500">none in this extract</p>
              ) : (
                <div className="overflow-x-auto -mx-4 px-4">
                  <table className="min-w-full text-sm">
                    <thead>
                      <tr className="border-b border-gray-300 text-left">
                        <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">
                          PE name (NOT an exact city_lgu match)
                        </th>
                        <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Rows</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(doc.near_match_pe_observations.pe_counts).map(([pe, n]) => (
                        <tr key={pe} className="border-b border-gray-100">
                          <td className="py-2 pr-3 text-sm">{pe}</td>
                          <td className="py-2 pr-3 font-mono text-sm">{formatInt(n)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <p className="text-xs text-gray-500 mt-2">
                These entities are located in Batac but are NOT the city LGU — the exact-match rule excludes them
                from the city_lgu scope. Recorded so a reviewer sees exactly what was excluded.
              </p>
            </div>
          </section>

          <section aria-labelledby="counts-h" className="mb-6">
            <h2 id="counts-h" className="font-heading text-lg text-[#1A3E73] mb-3">Extract-wide counts (observations)</h2>
            <div className="grid sm:grid-cols-2 gap-4">
              <Collapse summary={<span>Bid status counts (sum {formatInt(Object.values(doc.status_counts).reduce((a, b) => a + b, 0))} = rows total)</span>} defaultOpen>
                <table className="min-w-full text-sm">
                  <tbody>
                    {Object.entries(doc.status_counts).map(([k, v]) => (
                      <tr key={k} className="border-b border-gray-100">
                        <th scope="row" className="py-1.5 pr-3 text-left font-mono text-xs">{k}</th>
                        <td className="py-1.5 font-mono text-xs text-right">{formatInt(v)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <p className="text-xs text-gray-500 mt-2">{doc.status_vocabulary_note}</p>
              </Collapse>
              <Collapse summary={<span>Lot type counts (sum {formatInt(Object.values(doc.lot_type_counts).reduce((a, b) => a + b, 0))} = rows total)</span>} defaultOpen>
                <table className="min-w-full text-sm">
                  <tbody>
                    {Object.entries(doc.lot_type_counts).map(([k, v]) => (
                      <tr key={k} className="border-b border-gray-100">
                        <th scope="row" className="py-1.5 pr-3 text-left text-xs">{k}</th>
                        <td className="py-1.5 font-mono text-xs text-right">{formatInt(v)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </Collapse>
            </div>
          </section>

          <section aria-labelledby="ident-h" className="mb-6">
            <h2 id="ident-h" className="font-heading text-lg text-[#1A3E73] mb-3">Gated identities</h2>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <ul className="space-y-1">
                {doc.identities.map((c) => (
                  <li key={c.name} className="text-sm text-gray-700 flex flex-wrap items-center gap-2">
                    <StatusBadge status={c.status} />
                    <span className="font-mono text-xs">{c.name}</span>
                    <span className="text-xs text-gray-500">{c.detail}</span>
                  </li>
                ))}
              </ul>
            </div>
          </section>

          <section aria-labelledby="null-h" className="mb-6">
            <h2 id="null-h" className="font-heading text-lg text-[#1A3E73] mb-3 flex items-center gap-2">
              NULL-marker cells in numeric columns <EpistemicLabel label={doc.null_marker_cells_observation.label} />
            </h2>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <p className="text-sm text-gray-700 mb-2">{doc.null_marker_cells_observation.note}</p>
              <p className="text-sm font-mono mb-2">count: {formatInt(doc.null_marker_cells_observation.count)}</p>
              {doc.null_marker_cells_observation.cells.length > 0 && (
                <ul className="text-xs text-gray-600 space-y-0.5">
                  {doc.null_marker_cells_observation.cells.map((c, i) => (
                    <li key={i} className="font-mono">
                      row {formatInt(c.row)} · field {c.field} · raw “{c.raw}”
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </section>

          <section aria-labelledby="rows-h" className="mb-6">
            <h2 id="rows-h" className="font-heading text-lg text-[#1A3E73] mb-3">
              Selected rows ({formatInt(doc.selected_rows.length)} — location-scope entities, NOT the city LGU)
            </h2>
            <Collapse summary={<span>Show all {formatInt(doc.selected_rows.length)} selected rows</span>}>
              <div className="overflow-x-auto -mx-4 px-4">
                <table className="min-w-full text-sm">
                  <caption className="text-left text-xs text-gray-500 pb-2">
                    Canonical-model rows materialized from the pinned extract; extract-local observations only.
                  </caption>
                  <thead>
                    <tr className="border-b border-gray-300 text-left">
                      {SELECTED_COLUMNS.map(([key, label]) => (
                        <th key={key} scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500 whitespace-nowrap">
                          {label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {doc.selected_rows.map((r, i) => (
                      <tr key={i} className="border-b border-gray-100 align-top">
                        {SELECTED_COLUMNS.map(([key]) => (
                          <td key={key} className="py-1.5 pr-3 text-xs">
                            {key === "abc" || key === "contract_amount" ? (
                              <span className="font-mono">{formatPhp(r[key] as string)}</span>
                            ) : key === "_row_number" ? (
                              <span className="font-mono">{formatInt(r[key] as number)}</span>
                            ) : (
                              String(r[key] ?? "")
                            )}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Collapse>
          </section>

          <section aria-labelledby="grain-h" className="mb-6">
            <h2 id="grain-h" className="font-heading text-lg text-[#1A3E73] mb-3">Documented grain losses (never silently dropped)</h2>
            <div className="bg-white border border-gray-200 rounded-lg p-4">
              <h3 className="text-sm font-semibold text-gray-700 mb-1">Unmapped source columns</h3>
              <ul className="text-sm text-gray-700 space-y-1 mb-3">
                {Object.entries(doc.unmapped_columns).map(([idx, [name, reason]]) => (
                  <li key={idx}>
                    <span className="font-mono text-xs">col {idx}</span> — <strong>{name}</strong>: {reason}
                  </li>
                ))}
              </ul>
              <h3 className="text-sm font-semibold text-gray-700 mb-1">Canonical fields with no mPhilGEPS source column</h3>
              <p className="text-sm text-gray-700 font-mono text-xs">{doc.unmapped_canonical_fields.join(", ")}</p>
              <p className="text-xs text-gray-500 mt-2">{doc.date_format_note}</p>
            </div>
          </section>
        </div>
      ))}

      <section aria-labelledby="xsys-h" className="mb-6">
        <h2 id="xsys-h" className="font-heading text-lg text-[#1A3E73] mb-3">Cross-system separation (binding)</h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <dl>
            <KvRow k="Pilot separation" v={data.cross_system.pilot_separation} />
            <KvRow k="Status vocabulary mapping" v={data.cross_system.status_vocabulary_mapping} />
            <KvRow k="Dedup rules" v={data.cross_system.dedup_rules} />
          </dl>
        </div>
      </section>

      <section aria-labelledby="shape-h" className="mb-6">
        <h2 id="shape-h" className="font-heading text-lg text-[#1A3E73] mb-3">Shape findings (this provider shape)</h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <ul className="text-sm text-gray-700 space-y-1 list-disc pl-5">
            {data.source_characterization.shape_findings.map((f, i) => (
              <li key={i}>{f}</li>
            ))}
          </ul>
          <p className="text-xs text-gray-500 mt-2">
            Discovered via {data.source_characterization.discovered_via}. {data.source_characterization.coverage_observed}
          </p>
        </div>
      </section>

      <footer className="mt-10 text-xs text-gray-500 border-t border-gray-200 pt-4">
        <p>
          Read-only viewer over <code className="bg-gray-100 px-1 rounded">public/data/mphilgeps-batac.json</code> (
          <span className="font-mono">{data.generator}</span>; manifest{" "}
          <span className="font-mono">{data.provenance.manifest}</span> v{data.provenance.manifest_version},{" "}
          sha256 <span className="font-mono">{data.provenance.manifest_sha256.slice(0, 16)}…</span>). Regenerate:{" "}
          <code className="bg-gray-100 px-1 rounded break-all">{REGEN}</code>. Independently verify:{" "}
          <code className="bg-gray-100 px-1 rounded break-all">{VERIFY}</code>.
        </p>
        <p className="mt-1">
          No citizen-write features on this page. Corrections and adjudication:{" "}
          <Link to="/errata" className="underline text-[#1A3E73]">/errata</Link>. PhilGEPS 1.5 pilot:{" "}
          <Link to="/procurement" className="underline text-[#1A3E73]">/procurement</Link> (separate artifact, separate gates).
        </p>
      </footer>
    </div>
  );
}
