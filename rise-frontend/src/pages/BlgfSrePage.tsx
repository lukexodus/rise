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
 * BLGF SRE viewer (D40) — read-only surface over
 * rise-frontend/public/data/blgf-sre-batac.json (BLGF By-LGU Statement of
 * Receipts and Expenditures, Batac City scope row, FY2024 Final + FY2025
 * Preliminary).
 *
 * Fail-closed posture carried into the UI: the artifact status is FAIL and is
 * rendered VERBATIM — the FY2024 cross-provider reconciliation surfaced a
 * MATERIAL municipalities mismatch (−₱5,857,153.54) that is pending human
 * adjudication in the errata queue; it is NOT resolved here and NOT hidden.
 * The unit determination (label says "In Php Million", values are pesos) is
 * rendered as an INFERENCE with its basis, not as a confirmed fact. Withheld
 * values are null, never zero. Read-only: no citizen-write features.
 */

type BlgfField = { column: string; raw: string; value: string | null; header_path: string };

type BlgfDoc = {
  key: string;
  fiscal_year: number;
  report_status: string;
  source: { url: string; file: string; sha256: string; bytes: number; sheet_name: string; retrieved_utc?: string };
  flags: { code: string; severity: string; detail: string }[];
  status: string;
  pin_verified: boolean;
  title_rows_observed: Record<string, string>;
  unit_label_observed: string;
  lgu_row_count: number;
  excluded_row_count: number;
  excluded_rows_sample?: { row: number; reason: string }[];
  scope_row: { row: number; region: string; province: string; lgu_name: string; lgu_type: string };
  scope_fields: Record<string, BlgfField>;
  identities: Record<string, { status: string; diff: string; detail: string }>;
  all_row_identity_scan: { note: string; lgu_rows_scanned: number; identities: Record<string, { pass: number; fail?: number; withheld?: number }> };
  region1_nta_sums: Record<string, { sum: string; lgu_count: number; withheld_cells: number }>;
};

type CrossProviderCheck = {
  status: string;
  blgf_actuals_sum: string;
  lgu_count: number;
  dbm_share_pinned: string;
  diff: string;
};

type BlgfArtifact = {
  artifact: string;
  generator: string;
  schema: string;
  scope_note: string;
  source_characterization: {
    originator: string;
    submission_chain_observed: string;
    grain: string;
    unit_label_cell: string;
    unit_label_observed: string[];
    unit_determination: { status: string; value: string; basis: string[] };
  };
  documents: Record<string, BlgfDoc>;
  cross_document: {
    fund_balance_continuity: {
      description: string;
      [pair: string]: { status: string; fy2024_balance_end?: string; fy2025_cash_beginning?: string; diff?: string } | string;
    };
    cross_provider_nta: Record<
      string,
      {
        description: string;
        fiscal_year: number;
        region: string;
        dbm_source: { artifact: string; document: string };
        checks: Record<string, CrossProviderCheck>;
      }
    >;
    yoy_nta_growth_scan: {
      description: string;
      region: string;
      years: number[];
      band_percentage_points: string;
      method: string;
      per_type: Record<
        string,
        {
          status: string;
          detail?: string;
          matched_lgus?: number;
          median_growth_pct?: string;
          min_growth_pct?: string;
          max_growth_pct?: string;
          outliers?: {
            lgu_name: string;
            province: string;
            lgu_type: string;
            nta_earlier: string;
            nta_later: string;
            growth_pct: string;
            deviation_from_median_pp: string;
          }[];
        }
      >;
    };
  };
  status: string;
};

const REGEN = "python3 scripts/import_blgf_sre.py --data-dir /tmp/blgf-raw --out rise-frontend/public/data/blgf-sre-batac.json";

function ScopeFieldsTable({ fields }: { fields: Record<string, BlgfField> }) {
  // group by the first header_path segment (e.g. CURRENT OPERATING INCOME)
  const groups: Record<string, [string, BlgfField][]> = {};
  for (const [key, f] of Object.entries(fields)) {
    const top = (f.header_path || "UNGROUPED").split(" / ")[0];
    (groups[top] = groups[top] ?? []).push([key, f]);
  }
  return (
    <div className="space-y-3">
      {Object.entries(groups).map(([group, items]) => (
        <Collapse key={group} summary={<span>{group} <span className="text-xs text-gray-500">({items.length} fields)</span></span>}>
          <div className="overflow-x-auto -mx-4 px-4">
            <table className="min-w-full text-sm">
              <caption className="text-left text-xs text-gray-500 pb-2">
                Field-level provenance: column, raw stored value, centavo-grain value, merged-cell-aware header path.
              </caption>
              <thead>
                <tr className="border-b border-gray-300 text-left">
                  <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Field</th>
                  <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Col</th>
                  <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Value</th>
                  <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Header path</th>
                </tr>
              </thead>
              <tbody>
                {items.map(([key, f]) => (
                  <tr key={key} className="border-b border-gray-100 align-top">
                    <th scope="row" className="py-1.5 pr-3 text-left font-mono text-xs font-medium text-gray-800">{key}</th>
                    <td className="py-1.5 pr-3 font-mono text-xs text-gray-600">{f.column}</td>
                    <td className="py-1.5 pr-3 font-mono text-xs">
                      {f.value === null || f.value === undefined ? (
                        <span className="text-red-700 font-semibold">withheld (null)</span>
                      ) : (
                        formatPhp(f.value)
                      )}
                      {f.raw !== f.value && (
                        <div className="text-[10px] text-gray-400">raw: {f.raw}</div>
                      )}
                    </td>
                    <td className="py-1.5 pr-3 text-xs text-gray-600">{f.header_path}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Collapse>
      ))}
    </div>
  );
}

function DocSection({ doc }: { doc: BlgfDoc }) {
  const identityEntries = Object.entries(doc.identities ?? {});
  const passCount = identityEntries.filter(([, v]) => v.status === "pass").length;
  return (
    <Collapse
      summary={
        <span className="flex flex-wrap items-center gap-2">
          <span>
            FY{doc.fiscal_year} workbook — {doc.report_status}
          </span>
          <StatusBadge status={doc.status} />
          <span className="text-xs text-gray-500">pin {doc.pin_verified ? "verified" : "NOT verified"}</span>
        </span>
      }
    >
      <dl className="mb-3">
        <KvRow k="Workbook" v={<span className="font-mono text-xs break-all">{doc.source.url}</span>} />
        <KvRow
          k="SHA-256 pin"
          v={<span className="font-mono text-xs break-all">{doc.source.sha256} ({formatInt(doc.source.bytes)} bytes; sheet “{doc.source.sheet_name}”)</span>}
        />
        <KvRow k="Scope row" v={`row ${doc.scope_row.row + 1}: ${doc.scope_row.region} / ${doc.scope_row.province} / ${doc.scope_row.lgu_name} (${doc.scope_row.lgu_type}) — exact 4-field match`} />
        <KvRow k="LGU rows in workbook" v={formatInt(doc.lgu_row_count)} />
        <KvRow
          k="Excluded rows"
          v={
            doc.excluded_row_count === 0 ? (
              "none"
            ) : (
              <span className="text-amber-800">
                {doc.excluded_row_count} excluded (named for adjudication
                {doc.excluded_rows_sample ? `: ${doc.excluded_rows_sample.map((r) => `row ${r.row + 1} — ${r.reason}`).join("; ")}` : ""})
              </span>
            )
          }
        />
        <KvRow k="Unit label in workbook" v={<span className="font-mono">“{doc.unit_label_observed}”</span>} />
      </dl>

      <h4 className="text-xs uppercase tracking-wide text-gray-500 mb-1">
        Scope-row accounting identities ({passCount}/{identityEntries.length} pass)
      </h4>
      <ul className="space-y-1 mb-4">
        {identityEntries.map(([name, v]) => (
          <li key={name} className="text-xs text-gray-700 flex flex-wrap items-center gap-2">
            <StatusBadge status={v.status} />
            <span className="font-mono">{name}</span>
            <span className="text-gray-500">{v.detail}</span>
          </li>
        ))}
      </ul>

      <h4 className="text-xs uppercase tracking-wide text-gray-500 mb-1">Batac scope row — all fields</h4>
      <ScopeFieldsTable fields={doc.scope_fields} />

      {doc.flags.length > 0 && (
        <div className="mt-3">
          <h4 className="text-xs uppercase tracking-wide text-gray-500 mb-1">Flags ({doc.flags.length})</h4>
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

export default function BlgfSrePage() {
  const [data, setData] = useState<BlgfArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/data/blgf-sre-batac.json")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json() as Promise<BlgfArtifact>;
      })
      .then(setData)
      .catch((reason) => setError(String(reason)));
  }, []);

  if (error) return <ErrorState title="BLGF SRE data unavailable" error={error} regenCommand={REGEN} />;
  if (!data) return <LoadingState what="the BLGF SRE artifact" />;

  const docs = Object.values(data.documents).sort((a, b) => a.fiscal_year - b.fiscal_year);
  const continuity = data.cross_document.fund_balance_continuity;
  const continuityPair = continuity["2024_to_2025"] as { status: string; fy2024_balance_end: string; fy2025_cash_beginning: string; diff: string };
  const xp = data.cross_document.cross_provider_nta;
  const yoy = data.cross_document.yoy_nta_growth_scan;
  const unit = data.source_characterization.unit_determination;

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6">
      <header className="mb-6">
        <h1 className="font-heading text-2xl text-[#1A3E73] mb-2">BLGF Statement of Receipts and Expenditures — Batac City</h1>
        <div className="flex flex-wrap items-center gap-2 mb-2">
          <span className="text-sm text-gray-600">Artifact status:</span>
          <StatusBadge status={data.status} />
          <span className="text-xs text-gray-500 font-mono">{data.generator}</span>
          <span className="text-xs text-gray-500 font-mono">{data.schema}</span>
        </div>
        <p className="text-sm text-gray-700 leading-relaxed">{data.scope_note}</p>
        <p className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-3 mt-3">
          <strong>Status {data.status} is rendered verbatim and is NOT resolved on this page.</strong> The FY2024
          cross-provider reconciliation surfaced a MATERIAL municipalities mismatch (−₱5,857,153.54: BLGF actuals{" "}
          {formatPhp("18579986298.46")} over 116 LGUs vs DBM LBM 87-A pinned shares {formatPhp("18585843452")}). It is
          pending human adjudication in the <Link to="/errata" className="underline font-semibold">errata queue</Link>{" "}
          (entry ERR-BLGF-XP-2024-MUNICIPALITY). FY2025 reconciles exactly at all compared grains.
        </p>
      </header>

      <section aria-labelledby="unit-h" className="mb-6 bg-white border border-gray-200 rounded-lg p-4">
        <h2 id="unit-h" className="font-heading text-base text-[#1A3E73] mb-2 flex items-center gap-2">
          Unit determination <EpistemicLabel label={unit.status} />
        </h2>
        <p className="text-sm text-gray-700 mb-2">
          The workbooks carry the unit label <span className="font-mono">“{data.source_characterization.unit_label_observed[0]}”</span>{" "}
          (cell {data.source_characterization.unit_label_cell}), but the stored values are <strong>{unit.value}</strong>.
          This is an <strong>inference</strong>, not a confirmed fact — its basis:
        </p>
        <ul className="text-sm text-gray-700 space-y-1 list-disc pl-5">
          {unit.basis.map((b, i) => (
            <li key={i}>{b}</li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="continuity-h" className="mb-6">
        <h2 id="continuity-h" className="font-heading text-lg text-[#1A3E73] mb-3">Fund balance continuity (cross-workbook)</h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <p className="text-sm text-gray-700 mb-2">{continuity.description}</p>
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <StatusBadge status={continuityPair.status} />
            <span className="font-mono text-xs">
              FY2024 balance END {formatPhp(continuityPair.fy2024_balance_end)} == FY2025 cash BEGINNING{" "}
              {formatPhp(continuityPair.fy2025_cash_beginning)} (diff {formatPhp(continuityPair.diff)})
            </span>
          </div>
        </div>
      </section>

      <section aria-labelledby="xp-h" className="mb-6">
        <h2 id="xp-h" className="font-heading text-lg text-[#1A3E73] mb-3">Cross-provider NTA reconciliation (BLGF actuals vs pinned DBM shares)</h2>
        <p className="text-sm text-gray-600 mb-3">
          Grain rule (declared): exact diff recorded; sub-peso diffs are classified grain_difference (informational);
          |diff| ≥ ₱1 is a material mismatch (FAIL). Barangays: no BLGF row grain — not compared (grain fact).
        </p>
        <div className="space-y-3">
          {Object.entries(xp).map(([fy, block]) => (
            <Collapse
              key={fy}
              defaultOpen={block.checks && Object.values(block.checks).some((c) => c.status === "fail")}
              summary={
                <span className="flex flex-wrap items-center gap-2">
                  <span>FY{block.fiscal_year} — {block.region} vs {block.dbm_source.document}</span>
                  {block.checks &&
                    Object.entries(block.checks).map(([grain, c]) => (
                      <span key={grain} className="flex items-center gap-1 text-xs">
                        <span className="text-gray-500">{grain}:</span>
                        <StatusBadge status={c.status} />
                      </span>
                    ))}
                </span>
              }
            >
              <p className="text-xs text-gray-600 mb-2">{block.description}</p>
              <div className="overflow-x-auto -mx-4 px-4">
                <table className="min-w-full text-sm">
                  <thead>
                    <tr className="border-b border-gray-300 text-left">
                      <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Grain</th>
                      <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">BLGF actuals sum</th>
                      <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">LGUs</th>
                      <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">DBM share (pinned)</th>
                      <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Diff</th>
                      <th scope="col" className="py-2 pr-3 text-xs uppercase tracking-wide text-gray-500">Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(block.checks).map(([grain, c]) => (
                      <tr key={grain} className="border-b border-gray-100">
                        <th scope="row" className="py-2 pr-3 text-left font-medium">{grain}</th>
                        <td className="py-2 pr-3 font-mono text-xs">{formatPhp(c.blgf_actuals_sum)}</td>
                        <td className="py-2 pr-3 text-xs">{formatInt(c.lgu_count)}</td>
                        <td className="py-2 pr-3 font-mono text-xs">{formatPhp(c.dbm_share_pinned)}</td>
                        <td className={`py-2 pr-3 font-mono text-xs ${c.status === "fail" ? "text-red-700 font-bold" : ""}`}>
                          {formatPhp(c.diff)}
                        </td>
                        <td className="py-2 pr-3"><StatusBadge status={c.status} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {Object.values(block.checks).some((c) => c.status === "fail") && (
                <p className="text-sm text-red-800 bg-red-50 border border-red-200 rounded-lg p-3 mt-3">
                  <strong>Material mismatch — not resolved here.</strong> The diff is recorded exactly and adjudicated
                  in the <Link to="/errata" className="underline font-semibold">errata queue</Link>. No value on this
                  page is adjusted, netted, or averaged to make the conflict disappear.
                </p>
              )}
            </Collapse>
          ))}
        </div>
      </section>

      <section aria-labelledby="yoy-h" className="mb-6">
        <h2 id="yoy-h" className="font-heading text-lg text-[#1A3E73] mb-3 flex items-center gap-2">
          Year-over-year NTA growth scan (Region I rows only) <EpistemicLabel label="observation" />
        </h2>
        <div className="bg-white border border-gray-200 rounded-lg p-4">
          <p className="text-sm text-gray-700 mb-2">{yoy.description}</p>
          <p className="text-xs text-gray-500 mb-3">
            Method: {yoy.method} Band: ±{yoy.band_percentage_points} percentage points from the per-type median.
          </p>
          <div className="space-y-2">
            {Object.entries(yoy.per_type).map(([type, t]) => (
              <div key={type} className="border-b border-gray-100 pb-2 last:border-0">
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="font-medium">{type}</span>
                  <StatusBadge status={t.status} />
                  {t.median_growth_pct && (
                    <span className="text-xs text-gray-600">
                      median {t.median_growth_pct}% (min {t.min_growth_pct}%, max {t.max_growth_pct}%, {t.matched_lgus} matched LGUs)
                    </span>
                  )}
                  {t.detail && <span className="text-xs text-gray-500">{t.detail}</span>}
                </div>
                {t.outliers && t.outliers.length > 0 && (
                  <ul className="mt-1 space-y-1">
                    {t.outliers.map((o) => (
                      <li key={o.lgu_name} className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded p-2">
                        <strong>Review target (not proof of error):</strong> {o.lgu_name} ({o.province}, {o.lgu_type}) —
                        NTA {formatPhp(o.nta_earlier)} → {formatPhp(o.nta_later)} = {o.growth_pct}% growth,{" "}
                        {o.deviation_from_median_pp} pp from the type median. Per-LGU DBM shares are not published
                        (D30), so this cannot be confirmed against the DBM side from posted data. Adjudication:{" "}
                        <Link to="/errata" className="underline">errata queue</Link>.
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ))}
          </div>
        </div>
      </section>

      {docs.map((doc) => (
        <section key={doc.key} aria-labelledby={`${doc.key}-h`} className="mb-6">
          <h2 id={`${doc.key}-h`} className="font-heading text-lg text-[#1A3E73] mb-3">
            {doc.key} (FY{doc.fiscal_year}, {doc.report_status})
          </h2>
          <DocSection doc={doc} />
        </section>
      ))}

      <footer className="mt-10 text-xs text-gray-500 border-t border-gray-200 pt-4">
        <p>
          Read-only viewer over <code className="bg-gray-100 px-1 rounded">public/data/blgf-sre-batac.json</code> (
          <span className="font-mono">{data.generator}</span>). Regenerate:{" "}
          <code className="bg-gray-100 px-1 rounded break-all">{REGEN}</code>. Originator:{" "}
          {data.source_characterization.originator}
        </p>
        <p className="mt-1">
          Grain fact: {data.source_characterization.grain} No citizen-write features on this page. Corrections and
          adjudication: <Link to="/errata" className="underline text-[#1A3E73]">/errata</Link>.
        </p>
      </footer>
    </div>
  );
}
