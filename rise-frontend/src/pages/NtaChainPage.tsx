import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Collapse,
  ErrorState,
  EpistemicLabel,
  KvRow,
  LoadingState,
  StatusBadge,
  formatInt,
  formatPhp,
} from "./viewerUtils";

/**
 * NTA chain viewer (D40) — read-only surface over
 * rise-frontend/public/data/dbm-nta-regional.json (DBM Local Budget
 * Memoranda Annex A, FY2020–FY2026, indicative/adjusted/final document roles).
 *
 * Fail-closed posture carried into the UI: artifact and document statuses are
 * rendered VERBATIM (this artifact is REVIEW — regional aggregates only,
 * per-LGU shares are not published in the posted documents, open item D30);
 * withheld cells render as "withheld (null)" with their reason codes and the
 * raw per-channel reads preserved for adjudication — never as zero; values are
 * observations from scanner-product PDFs extracted via dual-channel OCR with
 * identity arbiters. Read-only: no citizen-write features.
 */

type NtaCell = {
  column: string;
  value: string | null;
  provenance: string | null;
  raw_by_channel: Record<string, string | null>;
  codes: string[];
};

type NtaRow = {
  region: string;
  cells: NtaCell[];
  present_in?: string[];
  /** Observed row name PER CHANNEL (e.g. text "REGION I" vs ocr "REGION |") —
   *  dual-channel evidence preserved by the pipeline; rendered when any
   *  channel's observed name differs from the canonical region name. */
  name_observed?: Record<string, string>;
};

type NtaFlag = { code: string; severity: string; detail: string };

type NtaDoc = {
  key: string;
  lbm_number: string;
  role: string;
  fiscal_year: number;
  memo_date: string;
  source: {
    article_url: string;
    pdf_url: string;
    file: string;
    sha256_pin: string;
    bytes_pin: number;
    annex_page: number;
    retrieved_utc: string;
    sha256_observed: string;
    bytes_observed: number;
  };
  flags: NtaFlag[];
  status: string;
  pin_verified: boolean;
  pdf_metadata: { producer: string; creator: string; creation_date: string; pages: number; page_size: string };
  channels_configured: string[];
  header: { raw_line: string; stated_total: string; parse_rule: string };
  identities: {
    rows_present: unknown;
    row_identities: { status: string; detail: string; diff: string | null };
    column_identities: unknown;
    grand_row_identity: { status: string; detail: string; diff: string | null };
    header_stated_identity: { status: string; detail: string; diff: string | null };
  };
  rows: NtaRow[];
  withheld_cell_count: number;
};

type NtaArtifact = {
  artifact: string;
  generator: string;
  scope_note: string;
  source_characterization: {
    producer: string;
    text_layer_nature: string;
    ground_truth: string;
    verified_utc: string;
    observed_artifacts: string[];
    channel_independence_note: string;
  };
  documents: Record<string, NtaDoc>;
  cross_document: Record<string, unknown>;
  status: string;
};

const REGEN = "python3 scripts/import_dbm_nta.py --data-dir /tmp/dbm-nta-raw --out rise-frontend/public/data/dbm-nta-regional.json";
const COLUMN_ORDER = ["provinces", "cities", "municipalities", "barangays", "grand_total"];

function CellView({ cell }: { cell: NtaCell }) {
  const withheld = cell.value === null || cell.value === undefined;
  return (
    <div className="min-w-[7rem]">
      {withheld ? (
        <div>
          <span className="text-sm font-semibold text-red-700">withheld (null)</span>
          {cell.codes.length > 0 && (
            <div className="flex flex-wrap gap-1 mt-1">
              {cell.codes.map((c) => (
                <span key={c} className="inline-block px-1.5 py-0.5 rounded text-[10px] bg-red-50 text-red-700 border border-red-200">
                  {c.replace(/_/g, " ")}
                </span>
              ))}
            </div>
          )}
          {Object.keys(cell.raw_by_channel ?? {}).length > 0 && (
            <details className="mt-1">
              <summary className="cursor-pointer text-[11px] text-gray-500 hover:text-[#1A3E73] focus:outline-none focus:ring-2 focus:ring-[#1A3E73] rounded">
                raw channel reads (preserved for adjudication)
              </summary>
              <ul className="mt-1 text-[11px] text-gray-600 space-y-0.5">
                {Object.entries(cell.raw_by_channel).map(([ch, raw]) => (
                  <li key={ch}>
                    <span className="font-mono">{ch}</span>: {raw === null || raw === undefined ? "—" : raw}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      ) : (
        <div>
          <span className="text-sm font-mono text-gray-900">{formatPhp(cell.value)}</span>
          {cell.provenance && (
            <div className="mt-0.5">
              <span className="inline-block px-1.5 py-0.5 rounded text-[10px] bg-gray-100 text-gray-600 border border-gray-200">
                {cell.provenance.replace(/_/g, " ")}
              </span>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function DocSection({ doc }: { doc: NtaDoc }) {
  const cellsByColumn = (row: NtaRow) => {
    const map: Record<string, NtaCell> = {};
    for (const c of row.cells) map[c.column] = c;
    return map;
  };
  return (
    <Collapse
      summary={
        <span className="flex flex-wrap items-center gap-2">
          <span>
            LBM No. {doc.lbm_number} — FY{doc.fiscal_year} ({doc.memo_date})
          </span>
          <StatusBadge status={doc.status} />
          {doc.withheld_cell_count > 0 && (
            <span className="text-xs text-red-700 font-semibold">
              {doc.withheld_cell_count} withheld cell{doc.withheld_cell_count === 1 ? "" : "s"}
            </span>
          )}
          <span className="text-xs text-gray-500">
            pin {doc.pin_verified ? "verified" : "NOT verified"}
          </span>
        </span>
      }
    >
      <p className="text-sm text-gray-700 mb-3">{doc.role}</p>

      <dl className="mb-3">
        <KvRow k="Source PDF" v={<span className="font-mono text-xs break-all">{doc.source.pdf_url}</span>} />
        <KvRow
          k="SHA-256 pin"
          v={
            <span className="font-mono text-xs break-all">
              {doc.source.sha256_pin} ({formatInt(doc.source.bytes_pin)} bytes; annex page {doc.source.annex_page})
            </span>
          }
        />
        <KvRow
          k="Pin check"
          v={
            doc.pin_verified && doc.source.sha256_observed === doc.source.sha256_pin ? (
              <span className="text-green-700 text-sm">observed file matches the pin exactly</span>
            ) : (
              <span className="text-red-700 text-sm font-semibold">PIN MISMATCH — do not trust this document's figures</span>
            )
          }
        />
        <KvRow k="Channels" v={doc.channels_configured.join(" + ")} />
        <KvRow
          k="Header stated total"
          v={
            <span>
              <span className="font-mono">{formatPhp(doc.header.stated_total)}</span>{" "}
              <span className="text-xs text-gray-500">
                (raw line “{doc.header.raw_line}”, parse rule: {doc.header.parse_rule})
              </span>
            </span>
          }
        />
      </dl>

      <div className="flex flex-wrap gap-2 mb-3">
        <span className="text-xs text-gray-600 flex items-center gap-1">
          Row identities: <StatusBadge status={doc.identities.row_identities.status} />
          <span className="text-gray-500">{doc.identities.row_identities.detail}</span>
        </span>
        <span className="text-xs text-gray-600 flex items-center gap-1">
          GRAND TOTAL row: <StatusBadge status={doc.identities.grand_row_identity.status} />
        </span>
        <span className="text-xs text-gray-600 flex items-center gap-1">
          Header vs GRAND TOTAL: <StatusBadge status={doc.identities.header_stated_identity.status} />
        </span>
      </div>

      <div className="overflow-x-auto -mx-4 px-4">
        <table className="min-w-full text-sm border-collapse">
          <caption className="text-left text-xs text-gray-500 pb-2">
            Region × LGU-type aggregates as posted (regional grain only — per-LGU shares are not published in these
            documents). Withheld cells are null, never zero.
          </caption>
          <thead>
            <tr className="border-b border-gray-300 text-left">
              <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Region</th>
              {COLUMN_ORDER.map((col) => (
                <th key={col} scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">
                  {col.replace(/_/g, " ")}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {doc.rows.map((row) => {
              const map = cellsByColumn(row);
              return (
                <tr key={row.region} className="border-b border-gray-100 align-top">
                  <th scope="row" className="py-2 pr-3 text-left font-medium text-gray-800 whitespace-nowrap">
                    {row.region}
                    {row.name_observed &&
                      Object.entries(row.name_observed).some(([, observed]) => observed !== row.region) && (
                        <div className="text-[10px] text-gray-400 font-normal">
                          observed per channel:{" "}
                          {Object.entries(row.name_observed)
                            .map(([ch, observed]) => `${ch} “${observed}”`)
                            .join(" · ")}
                        </div>
                      )}
                  </th>
                  {COLUMN_ORDER.map((col) => (
                    <td key={col} className="py-2 pr-3">
                      {map[col] ? <CellView cell={map[col]} /> : <span className="text-xs text-gray-400">not in table</span>}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {doc.flags.length > 0 && (
        <div className="mt-3">
          <h4 className="text-xs uppercase tracking-wide text-gray-500 mb-1">Extraction flags ({doc.flags.length})</h4>
          <ul className="space-y-1">
            {doc.flags.map((f, i) => (
              <li key={i} className="text-xs text-gray-600 flex flex-wrap items-center gap-2">
                <StatusBadge status={f.severity} />
                <span className="font-mono">{f.code}</span>
                <span>{f.detail}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Collapse>
  );
}

function CrossDocumentSection({ cross }: { cross: Record<string, unknown> }) {
  const region1 = cross["region1_row_chain"] as Record<string, { fiscal_year: number; role: string; cells: Record<string, { value: string | null; provenance: string | null }> }> | undefined;
  const memoChecks = cross["memo_stated_increase_checks_by_document"] as Record<string, { fiscal_year: number; memo_stated: string; status: string; detail: string; implied_prior_year_pool?: string }> | undefined;
  const poolDiffs = cross["consecutive_fy_pool_diffs"] as Record<string, { status: string; from_document: string; to_document: string; gt_overall_from: string; gt_overall_to: string; diff: string; memo_stated?: string }> | undefined;
  const invariance = cross["fy2026_grand_total_row_invariance"] as { status: string; detail: string } | undefined;
  const memoCheck = cross["memo_stated_increase_check"] as { computed_annex_diff: string; memo_stated: string; status: string } | undefined;
  const fyDiff = cross["fy2026_minus_fy2025_pool_diff"] as Record<string, string> | undefined;

  return (
    <section aria-labelledby="xdoc-h" className="mt-8">
      <h2 id="xdoc-h" className="font-heading text-lg text-[#1A3E73] mb-3">
        Cross-document checks (identities across the chain)
      </h2>
      <div className="space-y-3">
        {invariance && (
          <Collapse summary={<span className="flex items-center gap-2">FY2026 GRAND TOTAL row invariance <StatusBadge status={invariance.status} /></span>}>
            <p className="text-sm text-gray-700">{invariance.detail}</p>
          </Collapse>
        )}

        {poolDiffs && (
          <Collapse summary={<span>Consecutive-FY pool diffs (final→final)</span>}>
            <div className="overflow-x-auto -mx-4 px-4">
              <table className="min-w-full text-sm">
                <thead>
                  <tr className="border-b border-gray-300 text-left">
                    <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Period</th>
                    <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">From (GT overall)</th>
                    <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">To (GT overall)</th>
                    <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Diff</th>
                    <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Status</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(poolDiffs).map(([period, d]) => (
                    <tr key={period} className="border-b border-gray-100">
                      <th scope="row" className="py-2 pr-3 text-left font-medium">{period.replace(/_/g, " ")}</th>
                      <td className="py-2 pr-3 font-mono text-xs">{formatPhp(d.gt_overall_from)}</td>
                      <td className="py-2 pr-3 font-mono text-xs">{formatPhp(d.gt_overall_to)}</td>
                      <td className="py-2 pr-3 font-mono text-xs">{formatPhp(d.diff)}</td>
                      <td className="py-2 pr-3"><StatusBadge status={d.status} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-gray-500 mt-2">
              Pool invariance across document roles holds within each fiscal year where multiple documents exist (the pool does not change between indicative/adjusted/final documents; only its distribution across LGU types does).
            </p>
          </Collapse>
        )}

        {memoChecks && (
          <Collapse summary={<span>Memo-stated increase checks (prose vs annex diff)</span>}>
            <ul className="space-y-2">
              {Object.entries(memoChecks).map(([key, m]) => (
                <li key={key} className="text-sm border-b border-gray-100 pb-2 last:border-0">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium">FY{m.fiscal_year}</span>
                    <StatusBadge status={m.status} />
                    {m.status === "not_verifiable" && <EpistemicLabel label="not verifiable from posted data" />}
                  </div>
                  <p className="text-xs text-gray-600 mt-1">{m.detail}</p>
                  <p className="text-xs font-mono text-gray-700 mt-1">
                    memo stated: {formatPhp(m.memo_stated)}
                    {m.implied_prior_year_pool && <> · implied prior-year pool (derived, labeled): {formatPhp(m.implied_prior_year_pool)}</>}
                  </p>
                </li>
              ))}
            </ul>
            {memoCheck && (
              <p className="text-xs text-gray-600 mt-2">
                FY2026 memo check: computed annex diff {formatPhp(memoCheck.computed_annex_diff)} vs memo stated{" "}
                {formatPhp(memoCheck.memo_stated)} — <StatusBadge status={memoCheck.status} />
                {fyDiff && <> · FY2026−FY2025 pool diff identical across all three FY2026 documents: {formatPhp(Object.values(fyDiff)[0])}</>}
              </p>
            )}
          </Collapse>
        )}

        {region1 && (
          <Collapse summary={<span>Region I row chain (all document roles per fiscal year)</span>}>
            <div className="overflow-x-auto -mx-4 px-4">
              <table className="min-w-full text-sm">
                <thead>
                  <tr className="border-b border-gray-300 text-left">
                    <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Document</th>
                    {COLUMN_ORDER.map((col) => (
                      <th key={col} scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">
                        {col.replace(/_/g, " ")}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(region1).map(([key, chain]) => (
                    <tr key={key} className="border-b border-gray-100 align-top">
                      <th scope="row" className="py-2 pr-3 text-left font-medium whitespace-nowrap">
                        FY{chain.fiscal_year} <span className="font-mono text-xs">{key.replace(/^lbm-/, "LBM ")}</span>
                      </th>
                      {COLUMN_ORDER.map((col) => {
                        const c = chain.cells[col];
                        return (
                          <td key={col} className="py-2 pr-3 font-mono text-xs">
                            {c ? (c.value === null ? <span className="text-red-700 font-semibold">withheld (null)</span> : formatPhp(c.value)) : "—"}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-xs text-gray-500 mt-2">
              The FY2024 indicative→final shift in cities/municipalities is exactly ±₱286,373,393 — the Carmona
              municipality-to-city conversion (RA No. 11938) documented in the LBM 87-A memo. Derived arithmetic is
              labeled as such; it is not an official value.
            </p>
          </Collapse>
        )}
      </div>
    </section>
  );
}

export default function NtaChainPage() {
  const [data, setData] = useState<NtaArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/data/dbm-nta-regional.json")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json() as Promise<NtaArtifact>;
      })
      .then(setData)
      .catch((reason) => setError(String(reason)));
  }, []);

  if (error) return <ErrorState title="NTA chain data unavailable" error={error} regenCommand={REGEN} />;
  if (!data) return <LoadingState what="the NTA chain artifact" />;

  const docs = Object.values(data.documents).sort((a, b) =>
    a.fiscal_year === b.fiscal_year ? a.memo_date.localeCompare(b.memo_date) : a.fiscal_year - b.fiscal_year,
  );
  const byFy = docs.reduce<Record<number, NtaDoc[]>>((acc, d) => {
    (acc[d.fiscal_year] = acc[d.fiscal_year] ?? []).push(d);
    return acc;
  }, {});

  /** D50: derive the chain role label from document keys rather than
   *  hardcoding "indicative → final". Document keys end with the role
   *  (indicative|adjusted|final). FY2020 has final only; FY2022 has
   *  indicative → adjusted; FY2023 has indicative only; FY2026 has
   *  indicative → adjusted → final. */
  function chainRoleLabel(fyDocs: NtaDoc[]): string {
    const roles = fyDocs.map((d) => {
      const m = d.key.match(/(indicative|adjusted|final)$/);
      return m ? m[1] : "unknown";
    });
    return roles.join(" → ");
  }

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6">
      <header className="mb-6">
        <h1 className="font-heading text-2xl text-[#1A3E73] mb-2">National Tax Allotment — DBM LBM chain (FY2020–FY2026)</h1>
        <div className="flex flex-wrap items-center gap-2 mb-2">
          <span className="text-sm text-gray-600">Artifact status:</span>
          <StatusBadge status={data.status} />
          <span className="text-xs text-gray-500 font-mono">{data.generator}</span>
        </div>
        <p className="text-sm text-gray-700 leading-relaxed">{data.scope_note}</p>
        <p className="text-sm text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-3 mt-3">
          <strong>Status {data.status} is rendered verbatim.</strong> This artifact carries regional aggregates under
          review: per-LGU shares are NOT published in the posted DBM documents (open item D30), so no cross-LGU
          comparison is made or implied here. Withheld cells are null, never zero. Open adjudication items are in the{" "}
          <Link to="/errata" className="underline text-[#1A3E73]">errata queue</Link>.
        </p>
      </header>

      <section aria-labelledby="howto-h" className="mb-6 bg-white border border-gray-200 rounded-lg p-4">
        <h2 id="howto-h" className="font-heading text-base text-[#1A3E73] mb-2">How to read this page</h2>
        <ul className="text-sm text-gray-700 space-y-1 list-disc pl-5">
          <li><strong>Provenance badges</strong> on each cell state how the value was established (e.g. “dual channel agreement”, “single channel ocr”).</li>
          <li><strong>withheld (null)</strong> means the pipeline could not resolve the cell confidently; the raw per-channel reads are preserved under each withheld cell for adjudication. Withheld is never zero.</li>
          <li><strong>Status badges</strong> render their text label (pass / review / fail / not verifiable / grain difference) — never color alone.</li>
          <li><strong>Observation vs inference:</strong> extracted values are observations from the posted PDFs; derived arithmetic (e.g. implied prior-year pools) is labeled as derived.</li>
          <li>All sections are keyboard-operable (native collapsibles: Enter/Space toggles).</li>
        </ul>
      </section>

      {Object.entries(byFy).map(([fy, fyDocs]) => (
        <section key={fy} aria-labelledby={`fy-${fy}-h`} className="mb-8">
          <h2 id={`fy-${fy}-h`} className="font-heading text-lg text-[#1A3E73] mb-3">
            FY{fy} chain ({fyDocs.length} document{fyDocs.length === 1 ? "" : "s"}: {chainRoleLabel(fyDocs)})
          </h2>
          <div className="space-y-3">
            {fyDocs.map((d) => (
              <DocSection key={d.key} doc={d} />
            ))}
          </div>
        </section>
      ))}

      <CrossDocumentSection cross={data.cross_document} />

      <footer className="mt-10 text-xs text-gray-500 border-t border-gray-200 pt-4">
        <p>
          Read-only viewer over <code className="bg-gray-100 px-1 rounded">public/data/dbm-nta-regional.json</code> (
          <span className="font-mono">{data.generator}</span>). Regenerate:{" "}
          <code className="bg-gray-100 px-1 rounded break-all">{REGEN}</code>. Source characterization:{" "}
          {data.source_characterization.text_layer_nature} Ground truth: {data.source_characterization.ground_truth}
        </p>
        <p className="mt-1">
          No citizen-write features on this page. Corrections and adjudication:{" "}
          <Link to="/errata" className="underline text-[#1A3E73]">/errata</Link>.
        </p>
      </footer>
    </div>
  );
}
