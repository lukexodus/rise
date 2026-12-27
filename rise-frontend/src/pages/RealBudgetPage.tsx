import React, { useEffect, useState } from "react";

type Group = { name: string; amount_php: number };
type OperatingUnit = { department: string; operating_unit: string; amount_php: number };
type LineItem = {
  department: string | null;
  agency: string | null;
  program: string | null;
  operating_unit: string | null;
  division: string | null;
  region_id: number | null;
  expenditure_class: string | null;
  object_code: string | null;
  object: string | null;
  amount_php: number;
};
type Provenance = {
  source_url: string;
  file_sha256: string;
  accessed_at_utc: string;
  fiscal_year: number;
  units: string;
  generator: string;
  rows_total: number;
  rows_with_amounts: number;
  grand_total_rows: number;
  reconciliation: {
    detail_sum_thousand: number;
    grand_total_row_thousand: number | null;
    expected_official_thousand: number | null;
    official_reference: string | null;
    detail_matches_grand_total_row: boolean;
    detail_matches_official: boolean | null;
    status: "PASS" | "FAIL";
  };
  caveats: string[];
};
type Data = {
  provenance: Provenance;
  national: {
    fiscal_year: number;
    total_php: number;
    detail_rows: number;
    by_department: Group[];
    by_expenditure_class: Group[];
    by_fund_top10: Group[];
  };
  batac: {
    mention_rows_total: number;
    rows_with_amounts: number;
    total_php: number;
    by_department: Group[];
    operating_units: OperatingUnit[];
    line_items: LineItem[];
    projects_without_amount_on_row: { department: string | null; program: string | null }[];
  };
  region1: {
    total_php: number;
    detail_rows: number;
    top_operating_units: Group[];
    top_divisions: Group[];
  };
  ilocos_norte: { mention_rows: number; total_php: number };
};

const php = (n: number) => "₱" + Math.round(n).toLocaleString("en-US");
const compact = (n: number) => {
  if (n >= 1e12) return "₱" + (n / 1e12).toFixed(3) + "T";
  if (n >= 1e9) return "₱" + (n / 1e9).toFixed(2) + "B";
  if (n >= 1e6) return "₱" + (n / 1e6).toFixed(1) + "M";
  if (n >= 1e3) return "₱" + Math.round(n / 1e3) + "K";
  return php(n);
};

function GroupTable({ rows, limit }: { rows: Group[]; limit?: number }) {
  const list = limit ? rows.slice(0, limit) : rows;
  return (
    <table className="w-full text-sm">
      <tbody>
        {list.map((g) => (
          <tr key={g.name} className="border-t border-gray-100">
            <td className="py-1.5 pr-2 text-gray-700">{g.name}</td>
            <td
              className="py-1.5 text-right font-medium tabular-nums text-[#1A3E73] whitespace-nowrap"
              title={php(g.amount_php)}
            >
              {compact(g.amount_php)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function RealBudgetPage() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/data/gaa-fy2026.json")
      .then((r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return r.json();
      })
      .then(setData)
      .catch((e) => setError(String(e)));
  }, []);

  if (error) {
    return (
      <div className="max-w-3xl mx-auto p-6">
        <div className="bg-white border border-red-200 rounded-lg p-6">
          <h1 className="font-heading text-xl text-red-700 mb-2">Real budget data unavailable</h1>
          <p className="text-sm text-gray-600 mb-2">{error}</p>
          <p className="text-sm text-gray-600">
            Generate it with:{" "}
            <code className="bg-gray-100 px-1 rounded text-xs">
              python scripts/import_gaa.py --input &lt;gaa.xlsx&gt; --out rise-frontend/public/data --fy 2026
            </code>
          </p>
        </div>
      </div>
    );
  }
  if (!data) return <div className="p-8 text-gray-500">Loading real budget data…</div>;

  const p = data.provenance;
  const recon = p.reconciliation;
  const pass = recon.status === "PASS";
  const fy = p.fiscal_year;

  return (
    <div className="max-w-5xl mx-auto p-4 lg:p-8 space-y-6">
      {/* Header / provenance */}
      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="font-heading text-2xl text-[#1A3E73]">Real Budget Data — FY{fy}</h1>
            <p className="text-sm text-gray-500 mt-1">
              General Appropriations Act · {recon.official_reference ?? "official total not configured"}
            </p>
          </div>
          <span
            className={`px-3 py-1 rounded-full text-sm font-medium ${
              pass ? "bg-green-100 text-green-800" : "bg-red-100 text-red-800"
            }`}
          >
            {pass ? "✓ Reconciled" : "✗ Reconciliation failed"}
          </span>
        </div>
        <dl className="grid grid-cols-1 sm:grid-cols-2 gap-x-6 gap-y-2 mt-4 text-xs text-gray-500">
          <div>
            <dt className="inline font-medium text-gray-600">Source: </dt>
            <dd className="inline">
              <a className="text-[#1A3E73] underline break-all" href={p.source_url} target="_blank" rel="noreferrer">
                {p.source_url}
              </a>
            </dd>
          </div>
          <div>
            <dt className="inline font-medium text-gray-600">SHA-256: </dt>
            <dd className="inline font-mono">{p.file_sha256.slice(0, 24)}…</dd>
          </div>
          <div>
            <dt className="inline font-medium text-gray-600">Accessed (UTC): </dt>
            <dd className="inline">{p.accessed_at_utc}</dd>
          </div>
          <div>
            <dt className="inline font-medium text-gray-600">Units: </dt>
            <dd className="inline">{p.units}</dd>
          </div>
          <div>
            <dt className="inline font-medium text-gray-600">Rows: </dt>
            <dd className="inline">
              {p.rows_total.toLocaleString()} total · {p.rows_with_amounts.toLocaleString()} with amounts ·{" "}
              {p.grand_total_rows} grand-total row(s) excluded
            </dd>
          </div>
          <div>
            <dt className="inline font-medium text-gray-600">Generator: </dt>
            <dd className="inline font-mono">{p.generator}</dd>
          </div>
        </dl>
        <div className="mt-3 text-xs text-gray-500">
          Reconciliation: detail sum {recon.detail_sum_thousand.toLocaleString()} thousand PHP
          {recon.grand_total_row_thousand != null && (
            <> vs file grand-total row {recon.grand_total_row_thousand.toLocaleString()}</>
          )}
          {recon.expected_official_thousand != null && (
            <> vs official {recon.expected_official_thousand.toLocaleString()}</>
          )}{" "}
          → <span className={pass ? "text-green-700 font-medium" : "text-red-700 font-medium"}>{recon.status}</span>
        </div>
      </section>

      {/* National */}
      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 className="font-heading text-lg text-[#1A3E73]">National budget FY{fy}</h2>
        <p className="text-3xl font-heading text-[#1A3E73] mt-2">{compact(data.national.total_php)}</p>
        <p className="text-xs text-gray-400">
          {php(data.national.total_php)} · {data.national.detail_rows.toLocaleString()} detail line items
          (grand-total row excluded)
        </p>
        <div className="grid lg:grid-cols-2 gap-6 mt-4">
          <div>
            <h3 className="text-sm font-medium text-gray-600 mb-2">Top departments</h3>
            <GroupTable rows={data.national.by_department} limit={15} />
          </div>
          <div className="space-y-6">
            <div>
              <h3 className="text-sm font-medium text-gray-600 mb-2">By expenditure class</h3>
              <GroupTable rows={data.national.by_expenditure_class} />
            </div>
            <div>
              <h3 className="text-sm font-medium text-gray-600 mb-2">Top funds</h3>
              <GroupTable rows={data.national.by_fund_top10} />
            </div>
          </div>
        </div>
      </section>

      {/* Batac pilot slice */}
      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 className="font-heading text-lg text-[#1A3E73]">Batac City slice (pilot)</h2>
        <p className="text-2xl font-heading text-[#1A3E73] mt-2">{compact(data.batac.total_php)}</p>
        <p className="text-xs text-gray-400 mt-1">
          {data.batac.rows_with_amounts} line items mentioning “Batac” (of {data.batac.mention_rows_total}{" "}
          mentions) · Ilocos Norte mentions: {compact(data.ilocos_norte.total_php)}
        </p>
        <div className="grid lg:grid-cols-2 gap-6 mt-4">
          <div>
            <h3 className="text-sm font-medium text-gray-600 mb-2">By department</h3>
            <GroupTable rows={data.batac.by_department} />
            <h3 className="text-sm font-medium text-gray-600 mt-4 mb-2">Batac operating units / schools</h3>
            <table className="w-full text-sm">
              <tbody>
                {data.batac.operating_units.slice(0, 10).map((o) => (
                  <tr key={o.department + o.operating_unit} className="border-t border-gray-100">
                    <td className="py-1.5 pr-2 text-gray-700">
                      {o.operating_unit}
                      <span className="text-gray-400 text-xs"> · {o.department}</span>
                    </td>
                    <td
                      className="py-1.5 text-right font-medium tabular-nums text-[#1A3E73] whitespace-nowrap"
                      title={php(o.amount_php)}
                    >
                      {compact(o.amount_php)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div>
            <h3 className="text-sm font-medium text-gray-600 mb-2">Largest line items</h3>
            <div className="max-h-96 overflow-y-auto">
              <table className="w-full text-sm">
                <tbody>
                  {data.batac.line_items.slice(0, 25).map((li, i) => (
                    <tr key={i} className="border-t border-gray-100 align-top">
                      <td className="py-1.5 pr-2 text-gray-700">
                        <div className="font-medium">{li.object ?? li.program ?? "(unnamed)"}</div>
                        <div className="text-xs text-gray-400">
                          {li.department} · {li.agency}
                          {li.operating_unit ? ` · ${li.operating_unit}` : ""}
                        </div>
                      </td>
                      <td
                        className="py-1.5 text-right font-medium tabular-nums text-[#1A3E73] whitespace-nowrap"
                        title={php(li.amount_php)}
                      >
                        {compact(li.amount_php)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {data.batac.projects_without_amount_on_row.length > 0 && (
              <div className="mt-4 text-xs text-gray-500">
                <p className="font-medium text-gray-600 mb-1">
                  {data.batac.projects_without_amount_on_row.length} Batac-named project rows carry no amount on
                  the row itself (amounts may sit on sibling rows):
                </p>
                <ul className="list-disc ml-4 space-y-0.5">
                  {data.batac.projects_without_amount_on_row.slice(0, 5).map((pr, i) => (
                    <li key={i}>
                      {pr.program} <span className="text-gray-400">({pr.department})</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
      </section>

      {/* Region I context */}
      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 className="font-heading text-lg text-[#1A3E73]">Region I (Ilocos Region) context</h2>
        <p className="text-2xl font-heading text-[#1A3E73] mt-2">{compact(data.region1.total_php)}</p>
        <p className="text-xs text-gray-400">{data.region1.detail_rows.toLocaleString()} detail rows with region code 1</p>
        <div className="grid lg:grid-cols-2 gap-6 mt-4">
          <div>
            <h3 className="text-sm font-medium text-gray-600 mb-2">Top operating units</h3>
            <GroupTable rows={data.region1.top_operating_units} limit={10} />
          </div>
          <div>
            <h3 className="text-sm font-medium text-gray-600 mb-2">Top divisions</h3>
            <GroupTable rows={data.region1.top_divisions} limit={10} />
          </div>
        </div>
      </section>

      {/* Caveats */}
      <section className="bg-amber-50 border border-amber-200 rounded-lg p-6">
        <h2 className="font-heading text-sm text-amber-900 mb-2">Read before citing these figures</h2>
        <ul className="list-disc ml-5 text-xs text-amber-900 space-y-1">
          {p.caveats.map((c, i) => (
            <li key={i}>{c}</li>
          ))}
          <li>
            Batac’s own NTA share and the LGU’s corporate budget are NOT in the GAA file — sourced separately
            (DBM NTA-per-LGU publication / BLGF / LGU).
          </li>
        </ul>
      </section>
    </div>
  );
}
