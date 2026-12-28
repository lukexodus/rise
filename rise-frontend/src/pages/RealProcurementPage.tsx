import React, { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";

type Check = { name: string; status: string; detail: string; gated: boolean };
type Source = {
  key: string; period: string; system: string; url: string; sha256: string; bytes: number;
  schema: string; rows_total: number; rows_city_lgu: number; rows_location: number;
};
type LineItem = {
  line_item_no: string; item_name: string; item_description: string; quantity: string;
  uom: string; item_budget_php: number | null; source_keys?: string[]; periods?: string[];
  award_ref?: string; contract_amount_php?: number | null; bid_status?: string;
  published_date_raw?: string; source_row_count?: number;
  variant_count?: number; variants?: LineItem[];
};
type Notice = {
  id: string; pe: string; title: string; period: string; periods?: string[];
  published_date_raw: string; closing_date_raw?: string; bid_reference_no?: string;
  solicitation_no?: string; classification?: string; procurement_mode?: string; category?: string;
  source_of_funds?: string; delivery_location?: string; delivery_locations?: string[]; bid_notice_status: string;
  bid_notice_statuses?: string[]; abc_php: number | null; abc_status: string;
  contract_amount_php: number | null; contract_status?: string; award_data_present: boolean;
  award_grain_status?: string; award_grain_conflict?: boolean; award_grain_conflict_reason?: string;
  reconciliation_status?: string; anonymous_line_conflict?: boolean;
  award_reference_nos?: string[]; award_titles?: string[]; awardees?: string[];
  award_dates_raw?: string[]; award_statuses?: string[]; line_item_count?: number;
  source_row_count?: number; duplicate_row_count?: number; line_variant_count?: number;
  item_budget_total_php?: number | null; item_budget_total_status?: string;
  item_budget_available_total_php?: number | null;
  line_item_conflict_fields?: string[]; bid_reference_nos?: string[]; line_items?: LineItem[];
  source_keys: string[];
};
type Group = {
  name: string; notice_count: number; abc_php: number | null;
  abc_available_php: number | null; abc_complete: boolean; abc_withheld: boolean;
};
type PeriodRow = { period: string; notice_count: number; abc_php: number | null; abc_available_php: number | null; abc_complete: boolean; abc_withheld: boolean };
type ReconciliationFinding = {
  pe: string; title: string; titles?: string[]; gated: boolean; reason: string;
  date_relation: string; exact_match: boolean; notice_ids: string[]; notice_keys: string[];
  amount_signature_match?: boolean; title_relation?: string; distinct_real_references?: boolean;
  resolution?: string; distinctness_evidence?: string[];
};
type Aggregate = {
  notice_count: number; source_row_count: number; line_item_count: number; duplicate_row_count: number;
  line_variant_count: number;
  abc_total_php: number | null; abc_available_total_php: number | null; abc_total_status: string; abc_basis: string;
  abc_with_amount_count: number; abc_missing_count: number; abc_conflict_count: number; abc_unresolved_count: number;
  contract_total_php: number | null; contract_available_total_php: number | null; contract_total_status: string; contract_basis: string;
  contract_with_amount_count: number; contract_missing_count: number; contract_conflict_count: number;
  contract_multi_award_count: number;
  award_data_notice_count: number; status_counts: { name: string; count: number }[];
  by_period: PeriodRow[]; by_procuring_entity: Group[]; top_notices: Notice[]; top_notices_withheld: boolean;
  notices?: Notice[]; reconciliation_findings?: ReconciliationFinding[];
  scope_caveat?: string; gate_status?: string; gate_failures?: string[]; gate_reviews?: string[];
};
type IdentityEvidence = {
  references: string[]; pe: string; checked_at_utc: string; urls: string[];
  amount_provenance?: "signed_lgu_documents" | "philgeps_notice_review";
  observation: string; conclusion: string;
  notice_ids?: string[]; effect?: string;
  documents?: { label: string; url: string; sha256: string }[];
};
type ProcurementData = {
  provenance: {
    generator: string; accessed_at_utc: string; source_page: string; source_page_data_as_of: string;
    sources: Source[]; checks: Check[]; status: string; review_required: boolean; caveats: string[];
    identity_evidence?: IdentityEvidence[];
  };
  coverage: { periods: string[]; source_count: number; q4_2026_included: boolean };
  city_lgu: Aggregate; location_context: Aggregate;
};

const php = (value: number | null | undefined) =>
  value == null ? "—" : "₱" + value.toLocaleString("en-US", { maximumFractionDigits: 2 });
const compact = (value: number | null | undefined) => {
  if (value == null) return "—";
  if (Math.abs(value) >= 1e12) return "₱" + (value / 1e12).toFixed(3) + "T";
  if (Math.abs(value) >= 1e9) return "₱" + (value / 1e9).toFixed(2) + "B";
  if (Math.abs(value) >= 1e6) return "₱" + (value / 1e6).toFixed(1) + "M";
  if (Math.abs(value) >= 1e3) return "₱" + Math.round(value / 1e3) + "K";
  return php(value);
};
const statusClass = (status: string) =>
  status === "PASS" ? "bg-green-100 text-green-800" :
  status === "FAIL" ? "bg-red-100 text-red-800" : "bg-amber-100 text-amber-900";
const StatusBadge = ({ status }: { status: string }) => (
  <span className={`inline-flex px-2.5 py-1 rounded-full text-xs font-medium ${statusClass(status)}`}>
    {status === "PASS" ? "✓" : status === "FAIL" ? "✗" : "!"} {status}
  </span>
);
const SourceStatusBadge = ({ status }: { status: string }) => (
  <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-medium bg-gray-100 text-gray-700">
    {status}
  </span>
);
const amountLabel = (status?: string) =>
  status === "withheld" ? "Withheld" :
  status === "multi_award" ? "Multi-award — ambiguous" :
  status === "conflict" ? "Conflict" :
  status === "missing" ? "Missing" :
  status === "no_award_data" || status === "no_data" ? "No data" : "Incomplete";
const Amount = ({ value, status }: { value: number | null; status?: string }) => {
  if (value != null) return <span className="font-medium tabular-nums text-[#1A3E73]" title={php(value)}>{compact(value)}</span>;
  // No numeric available amount and no amount-bearing tooltip on any
  // non-complete headline or grouped row — not inline, not in a title
  // attribute. Audit figures live only inside the AuditAmounts detail.
  return <span className="text-amber-800 text-xs font-medium">{amountLabel(status)}</span>;
};
/** Withheld scopes keep numeric available amounts out of headline/grouped
 *  displays; they remain available here, explicitly labeled as unresolved. */
const AuditAmounts = ({ aggregate }: { aggregate: Aggregate }) => {
  if (aggregate.abc_total_status !== "withheld" && aggregate.contract_total_status !== "withheld") return null;
  return (
    <details className="mt-3 text-xs">
      <summary className="cursor-pointer text-[#1A3E73] font-medium">Audit-only available amounts — unresolved, not reconciled</summary>
      <div className="mt-2 space-y-2 text-gray-600">
        <p>These figures can include unresolved duplicate suspects. They are preserved for audit only and must never be cited as totals.</p>
        <p>ABC available across source-consistent notices: <span className="font-medium tabular-nums">{php(aggregate.abc_available_total_php)}</span></p>
        <p>Contract available: <span className="font-medium tabular-nums">{php(aggregate.contract_available_total_php)}</span></p>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead><tr className="text-left text-gray-400"><th className="py-1 pr-2">Period</th><th className="py-1 pr-2 text-right">Notices</th><th className="py-1 text-right">ABC available (audit-only)</th></tr></thead>
            <tbody>{aggregate.by_period.map((row) => (
              <tr key={row.period} className="border-t border-gray-100"><td className="py-1 pr-2">{row.period}</td><td className="py-1 pr-2 text-right tabular-nums">{row.notice_count}</td><td className="py-1 text-right tabular-nums">{php(row.abc_available_php)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </div>
    </details>
  );
};
const groupStatus = (row: { abc_complete: boolean; abc_withheld: boolean }) =>
  row.abc_withheld ? "withheld" : row.abc_complete ? "complete" : "incomplete";

/** Monetary figures may appear inline only when the notice's identity and the
 *  specific figure are fully clear. Unresolved reconciliation, award-grain or
 *  anonymous-line conflicts, and conflicting/incomplete source values all fail
 *  closed: the figures are preserved inside an audit-only collapsible with a
 *  never-cite warning instead of being displayed as additive facts. */
const identityBlocked = (notice: Notice) =>
  notice.reconciliation_status !== "clear" || Boolean(notice.award_grain_conflict) || Boolean(notice.anonymous_line_conflict);
const abcBlocked = (notice: Notice) => identityBlocked(notice) || notice.abc_status !== "ok";
const contractBlocked = (notice: Notice) =>
  identityBlocked(notice) || Boolean(notice.award_data_present && notice.contract_status !== "ok");
const itemsBlocked = (notice: Notice) =>
  identityBlocked(notice) || (notice.line_item_conflict_fields?.length ?? 0) > 0 ||
  Boolean(notice.item_budget_total_status && notice.item_budget_total_status !== "ok");

function LineItemsTable({ notice, maskAmounts }: { notice: Notice; maskAmounts: boolean }) {
  const lineItems = notice.line_items ?? [];
  if (lineItems.length === 0) return <p className="text-gray-500">No line-item detail is included in this summary.</p>;
  return (
    <table className="w-full text-xs">
      <thead><tr className="text-left text-gray-400"><th className="py-1 pr-2">#</th><th className="py-1 pr-2">Item</th><th className="py-1 pr-2">Description</th><th className="py-1 text-right">Budget</th></tr></thead>
      <tbody>{lineItems.map((item, index) => (
        <React.Fragment key={`${item.line_item_no}-${index}`}>
          <tr className="border-t border-gray-100 align-top">
            <td className="py-1.5 pr-2 text-gray-500">{item.line_item_no || "—"}</td>
            <td className="py-1.5 pr-2 text-gray-700">{item.item_name || "—"}<span className="block text-gray-400">{item.quantity} {item.uom}</span>{item.award_ref && <span className="block text-gray-400">award ref {item.award_ref}</span>}</td>
            <td className="py-1.5 pr-2 text-gray-500">{item.item_description || "—"}</td>
            <td className="py-1.5 text-right tabular-nums text-[#1A3E73]">{maskAmounts ? <span className="text-amber-800">withheld</span> : php(item.item_budget_php)}</td>
          </tr>
          {(item.variant_count ?? 1) > 1 && (
            <tr className="border-t border-gray-100">
              <td colSpan={4} className="py-2">
                <details>
                  <summary className="cursor-pointer text-amber-800 font-medium">{item.variant_count} source variants — preserved, never summed</summary>
                  <ul className="mt-1 space-y-1">
                    {item.variants?.map((variant, variantIndex) => (
                      <li key={variantIndex} className="text-gray-600 border-l-2 border-amber-200 pl-2">
                        <span className="font-medium">{variant.item_name || "—"}</span> · award ref {variant.award_ref || "—"} · budget {maskAmounts ? "withheld" : php(variant.item_budget_php)} · contract {maskAmounts ? "withheld" : php(variant.contract_amount_php ?? null)}
                        <span className="block text-gray-400">periods {variant.periods?.join(", ") || "—"} · sources {variant.source_keys?.join(", ") || "—"} · {variant.source_row_count ?? 1} source row(s)</span>
                      </li>
                    ))}
                  </ul>
                </details>
              </td>
            </tr>
          )}
        </React.Fragment>
      ))}</tbody>
    </table>
  );
}

function NoticeCard({ notice, allowInlineAmounts }: { notice: Notice; allowInlineAmounts: boolean }) {
  const lineItems = notice.line_items ?? [];
  // Fail-closed default: no inline amounts while a scope's totals are
  // withheld. The opt-in toggle shows source amounts inline ONLY for notices
  // whose identity and figures are fully clear; flagged notices always keep
  // their figures inside the audit-only collapsible.
  const flagged = abcBlocked(notice) || contractBlocked(notice) || itemsBlocked(notice);
  // Masking is CARD-LEVEL, never per figure: any flag — including multi-award
  // grain without a conflict — keeps ALL of the card's amounts inside the
  // audit-only collapsible, so a card can never show a warning badge next to
  // unmasked amounts.
  const cardBlocked = flagged || notice.award_grain_status === "multi_award";
  const maskAbc = !allowInlineAmounts || cardBlocked;
  const maskContract = !allowInlineAmounts || cardBlocked;
  const maskItems = !allowInlineAmounts || cardBlocked;
  const auditNeeded = maskAbc || maskContract || maskItems;
  return (
    <article data-notice-id={notice.id} data-card-blocked={cardBlocked ? "true" : "false"} className="border border-gray-200 rounded-lg p-4 bg-white">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="font-medium text-gray-900">{notice.title || "(untitled notice)"}</h3>
          <p className="text-xs text-gray-500 mt-1">
            {notice.pe} · {notice.period} · published: {notice.published_date_raw || "not supplied"}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {notice.award_grain_status === "multi_award" && (
            <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-medium bg-amber-100 text-amber-900">multi-award grain</span>
          )}
          {notice.award_grain_conflict && (
            <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-medium bg-red-100 text-red-800">award identity conflict</span>
          )}
          {notice.reconciliation_status === "unresolved" && (
            <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-medium bg-amber-100 text-amber-900">unresolved reconciliation</span>
          )}
          {notice.reconciliation_status === "resolved_distinct" && (
            <span className="inline-flex px-2.5 py-1 rounded-full text-xs font-medium bg-gray-100 text-gray-700">resolved distinct</span>
          )}
          <SourceStatusBadge status={notice.bid_notice_status} />
        </div>
      </div>
      <dl className="grid grid-cols-2 lg:grid-cols-4 gap-3 mt-3 text-xs">
        <div><dt className="text-gray-400">ABC (source)</dt><dd className="mt-1"><Amount value={maskAbc ? null : notice.abc_php} status={maskAbc ? "withheld" : notice.abc_status} /></dd></div>
        <div><dt className="text-gray-400">Contract amount</dt><dd className="mt-1"><Amount value={maskContract ? null : notice.contract_amount_php} status={maskContract ? "withheld" : notice.award_data_present ? notice.contract_status : "no_award_data"} /></dd></div>
        <div><dt className="text-gray-400">Solicitation</dt><dd className="mt-1 text-gray-700 break-words">{notice.solicitation_no || "—"}</dd></div>
        <div><dt className="text-gray-400">Bid reference</dt><dd className="mt-1 text-gray-700 break-words">{notice.bid_reference_no && notice.bid_reference_no !== "0" ? notice.bid_reference_no : "placeholder (0)"}</dd></div>
      </dl>
      <div className="mt-3 text-xs text-gray-600">
        {notice.award_data_present ? (
          <p><span className="font-medium">Award fields present:</span> {notice.award_reference_nos?.join(", ") || "reference not supplied"} · {notice.awardees?.join("; ") || "awardee not supplied"}</p>
        ) : (
          <p className="text-amber-800">No award reference, contract amount, or awardee is populated in this extract. Status is not proof of award or completion.</p>
        )}
      </div>
      {(notice.line_item_conflict_fields?.length ?? 0) > 0 && (
        <p className="mt-2 text-xs text-amber-800">Corrected/conflicting line-item fields: {notice.line_item_conflict_fields?.join(", ")}. Latest-period representative retained; affected item-budget total is null, never summed across variants.</p>
      )}
      {notice.item_budget_total_status && notice.item_budget_total_status !== "ok" && (
        <p className="mt-2 text-xs text-amber-800">
          Item-budget total: {amountLabel(notice.item_budget_total_status)}
          {(notice.line_variant_count ?? 0) > 0 && ` · ${notice.line_variant_count} preserved variant(s)`}
          {maskItems && " · amounts preserved in the audit-only detail below, never summed"}
        </p>
      )}
      {notice.award_grain_conflict && notice.award_grain_conflict_reason && (
        <p className="mt-2 text-xs text-red-700">Award identity conflict: {notice.award_grain_conflict_reason}.</p>
      )}
      {notice.anonymous_line_conflict && (
        <p className="mt-2 text-xs text-red-700">Unnumbered line items have incompatible source fingerprints, so no stable line identity exists. Item-budget totals are null rather than summed.</p>
      )}
      {(notice.delivery_locations?.length ?? 0) > 1 && (
        <p className="mt-2 text-xs text-gray-500">Delivery locations: {notice.delivery_locations?.join(" · ")}</p>
      )}
      <details className="mt-3 text-xs">
        <summary className="cursor-pointer text-[#1A3E73] font-medium">Line items ({notice.line_item_count ?? lineItems.length}) and provenance</summary>
        <div className="mt-2 overflow-x-auto">
          <LineItemsTable notice={notice} maskAmounts={maskItems} />
        </div>
        <p className="mt-2 text-gray-400">Source extract keys: {notice.source_keys.join(", ") || "—"}</p>
      </details>
      {auditNeeded && (
        <details className="mt-3 text-xs border border-amber-200 rounded p-2 bg-amber-50/40">
          <summary className="cursor-pointer text-[#1A3E73] font-medium">Audit-only available amounts — unresolved, not reconciled</summary>
          <div className="mt-2 space-y-2 text-gray-600">
            <p>{cardBlocked
              ? "This notice has unresolved reconciliation, multi-award, conflicting, or incomplete source data. Its source-reported figures are preserved for audit only and must never be cited as totals or summed with other notices."
              : "Inline amounts are hidden by default while this scope's totals are withheld. These source-reported figures are preserved for audit only and must never be cited as totals or summed with other notices."}</p>
            <p>ABC (source): <span className="font-medium tabular-nums">{php(notice.abc_php)}</span> · Contract amount: <span className="font-medium tabular-nums">{php(notice.contract_amount_php)}</span></p>
            {notice.item_budget_available_total_php != null && (
              <p>Item-budget available across representatives: <span className="font-medium tabular-nums">{php(notice.item_budget_available_total_php)}</span></p>
            )}
            {maskItems && <div className="overflow-x-auto"><LineItemsTable notice={notice} maskAmounts={false} /></div>}
          </div>
        </details>
      )}
    </article>
  );
}

export function RealProcurementPage() {
  const [data, setData] = useState<ProcurementData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [period, setPeriod] = useState("all");
  const [status, setStatus] = useState("all");
  const [visible, setVisible] = useState(25);
  const [showAllFindings, setShowAllFindings] = useState(false);
  const [allowInlineAmounts, setAllowInlineAmounts] = useState(false);
  const [linkedNoticeIds, setLinkedNoticeIds] = useState<string[] | null>(null);

  useEffect(() => {
    fetch("/data/philgeps-batac.json")
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.json() as Promise<ProcurementData>;
      })
      .then(setData)
      .catch((reason) => setError(String(reason)));
  }, []);
  useEffect(() => setVisible(25), [query, period, status, linkedNoticeIds]);

  const notices = useMemo(() => data?.city_lgu.notices ?? [], [data]);
  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return notices.filter((notice) => {
      if (linkedNoticeIds && !linkedNoticeIds.includes(notice.id)) return false;
      if (period !== "all" && notice.period !== period) return false;
      if (status !== "all" && notice.bid_notice_status !== status) return false;
      if (!needle) return true;
      return [notice.id, notice.title, notice.pe, notice.solicitation_no, notice.bid_reference_no, ...(notice.awardees ?? [])]
        .filter(Boolean).join(" ").toLowerCase().includes(needle);
    });
  }, [notices, query, period, status, linkedNoticeIds]);

  if (error) return (
    <div className="max-w-3xl mx-auto p-6"><div className="bg-white border border-red-200 rounded-lg p-6">
      <h1 className="font-heading text-xl text-red-700 mb-2">Procurement data unavailable</h1>
      <p className="text-sm text-gray-600">{error}</p>
      <p className="text-sm text-gray-600 mt-2">Run <code className="bg-gray-100 px-1 rounded text-xs">python scripts/import_philgeps.py</code> with the downloaded public extracts.</p>
    </div></div>
  );
  if (!data) return <div className="p-8 text-gray-500" role="status">Loading procurement notices…</div>;

  const { provenance: p, city_lgu: city, location_context: location } = data;
  const statuses = Array.from(new Set(notices.map((notice) => notice.bid_notice_status))).sort();
  const findings = city.reconciliation_findings ?? [];
  const resolutionRank = (finding: ReconciliationFinding) => finding.gated ? 0 : finding.resolution === "resolved_distinct" ? 2 : 1;
  const orderedFindings = [...findings].sort((a, b) => resolutionRank(a) - resolutionRank(b));
  const gatedFindingCount = findings.filter((finding) => finding.gated).length;
  const unresolvedFindingCount = findings.filter((finding) => !finding.gated && finding.resolution !== "resolved_distinct").length;
  const resolvedDistinctCount = findings.filter((finding) => finding.resolution === "resolved_distinct").length;
  return (
    <div className="max-w-6xl mx-auto p-4 lg:p-8 space-y-6">
      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div><h1 className="font-heading text-2xl text-[#1A3E73]">Procurement notices — Batac City</h1>
            <p className="text-sm text-gray-500 mt-1">PhilGEPS Open Data · notice-level view · PHP as published</p></div>
          <StatusBadge status={p.status} />
        </div>
        <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded p-3 mt-4">
          These are source-reported procurement notices, not proof of payment, implementation, or project completion. Read the coverage and review checks before citing any total.
        </p>
        <div className="flex flex-wrap gap-4 mt-4 text-sm">
          <Link className="text-[#1A3E73] underline" to="/budget">← Real budget data</Link>
          <a className="text-[#1A3E73] underline" href={p.source_page} target="_blank" rel="noreferrer">PhilGEPS source datasets ↗</a>
        </div>
        <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 mt-4 text-xs text-gray-500">
          <div><dt className="font-medium text-gray-600">Coverage</dt><dd>{data.coverage.periods.join(", ")}</dd></div>
          <div><dt className="font-medium text-gray-600">Source files</dt><dd>{data.coverage.source_count} · data as of {p.source_page_data_as_of}</dd></div>
          <div><dt className="font-medium text-gray-600">Accessed (UTC)</dt><dd>{p.accessed_at_utc}</dd></div>
          <div><dt className="font-medium text-gray-600">Generator</dt><dd className="font-mono">{p.generator}</dd></div>
        </dl>
        {p.review_required && <p className="text-xs text-amber-800 mt-3">Review required: one or more non-gated coverage checks need attention. See “Validation & review” below.</p>}
      </section>

      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-heading text-lg text-[#1A3E73]">City of Batac LGU — own procuring entity</h2>
          {city.gate_status && <StatusBadge status={city.gate_status} />}
        </div>
        <p className="text-xs text-gray-500 mt-1">{city.scope_caveat}</p>
        {(city.gate_failures?.length ?? 0) > 0 && <p className="text-xs text-red-700 mt-2">Headlines withheld: {city.gate_failures?.join("; ")}</p>}
        {(city.gate_reviews?.length ?? 0) > 0 && <p className="text-xs text-amber-800 mt-2">{city.gate_reviews?.join("; ")}</p>}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mt-4">
          <div className="bg-gray-50 rounded p-3"><p className="text-xs text-gray-500">Notices</p><p className="text-2xl font-heading text-[#1A3E73]">{city.notice_count.toLocaleString()}</p><p className="text-xs text-gray-400">{city.line_item_count.toLocaleString()} line items{(city.line_variant_count ?? 0) > 0 && ` · ${city.line_variant_count} variants preserved`}</p></div>
          <div className="bg-gray-50 rounded p-3"><p className="text-xs text-gray-500">ABC total</p><p className="text-xl font-heading text-[#1A3E73]"><Amount value={city.abc_total_php} status={city.abc_total_status} /></p><p className="text-xs text-gray-400">{city.abc_with_amount_count}/{city.notice_count} with consistent ABC · {city.abc_unresolved_count} in unresolved pairs</p></div>
          <div className="bg-gray-50 rounded p-3"><p className="text-xs text-gray-500">Contract total</p><p className="text-xl font-heading text-[#1A3E73]"><Amount value={city.contract_total_php} status={city.contract_total_status} /></p><p className="text-xs text-gray-400">{city.contract_with_amount_count}/{city.award_data_notice_count} award records with amounts{(city.contract_multi_award_count ?? 0) > 0 && ` · ${city.contract_multi_award_count} multi-award withheld`}</p></div>
          <div className="bg-gray-50 rounded p-3"><p className="text-xs text-gray-500">Award data present</p><p className="text-2xl font-heading text-[#1A3E73]">{city.award_data_notice_count.toLocaleString()}</p><p className="text-xs text-gray-400">of {city.notice_count.toLocaleString()} notices</p></div>
        </div>
        <p className="text-xs text-gray-400 mt-3">{city.abc_basis}</p>
        <p className="text-xs text-gray-400 mt-1">{city.contract_basis}</p>
        <AuditAmounts aggregate={city} />
        <div className="grid lg:grid-cols-2 gap-6 mt-5">
          <div><h3 className="text-sm font-medium text-gray-600 mb-2">By source period</h3>
            <table className="w-full text-sm"><thead><tr className="text-xs text-gray-400"><th className="text-left font-medium">Period</th><th className="text-right font-medium">Notices</th><th className="text-right font-medium">ABC</th></tr></thead>
              <tbody>{city.by_period.map((row) => <tr key={row.period} className="border-t border-gray-100"><td className="py-1.5">{row.period}</td><td className="py-1.5 text-right tabular-nums">{row.notice_count}</td><td className="py-1.5 text-right"><Amount value={row.abc_php} status={groupStatus(row)} /></td></tr>)}</tbody>
            </table><p className="text-xs text-gray-400 mt-1">* Available amounts are audit-only, not reconciled totals. When a gate fails they can include unresolved duplicate or conflicting source records — see the reconciliation queue before citing any figure.</p>
          </div>
          <div><h3 className="text-sm font-medium text-gray-600 mb-2">Source-reported notice status</h3>
            <table className="w-full text-sm"><tbody>{city.status_counts.map((row) => <tr key={row.name} className="border-t border-gray-100"><td className="py-1.5 text-gray-700">{row.name}</td><td className="py-1.5 text-right tabular-nums text-[#1A3E73]">{row.count}</td></tr>)}</tbody></table>
            <p className="text-xs text-gray-400 mt-2">Status labels are not independently verified and do not measure physical progress.</p>
          </div>
        </div>
      </section>

      {findings.length > 0 && (
        <section className="bg-white border border-gray-200 rounded-lg p-6" id="reconciliation-queue">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="font-heading text-lg text-[#1A3E73]">Reconciliation queue — City LGU</h2>
            <span className="text-xs text-gray-500">{gatedFindingCount} gated · {unresolvedFindingCount} unresolved · {resolvedDistinctCount} resolved distinct</span>
          </div>
          <p className="text-xs text-gray-500 mt-1">
            Notice pairs that may be reposts or may be genuinely distinct, pending reconciliation against primary sources. <strong>Gated</strong> pairs failed a strong duplicate/identity check. <strong>Unresolved</strong> pairs lack positive distinctness evidence and block complete headlines — distinct real bid references alone are not enough. <strong>Resolved distinct</strong> pairs have positive distinctness evidence (disjoint solicitation numbers or delivery locations) or curated primary-source evidence reviewed against primary documents. Nothing here is silently deleted, merged, or summed.
          </p>
          <ul className="mt-3 space-y-3">
            {orderedFindings.slice(0, showAllFindings ? orderedFindings.length : 10).map((finding, index) => (
              <li key={`${finding.notice_ids.join("-")}-${index}`} className="border-t border-gray-100 pt-3 first:border-0 first:pt-0">
                <div className="flex flex-wrap items-center gap-2">
                  {finding.gated ? <StatusBadge status="FAIL" /> : <SourceStatusBadge status={finding.resolution === "resolved_distinct" ? "resolved distinct" : "unresolved · review"} />}
                  <span className="text-xs text-gray-400">
                    dates: {finding.date_relation}
                    {finding.exact_match ? " · exact line/amount/award-date match" : ""}
                    {finding.amount_signature_match ? ` · identical supplier/award-date/amount signature · titles ${finding.title_relation ?? "differ"}` : ""}
                    {(finding.distinctness_evidence?.length ?? 0) > 0 && ` · evidence: ${finding.distinctness_evidence?.join(", ")}`}
                  </span>
                </div>
                <p className="text-sm text-gray-800 mt-1">{finding.title}</p>
                <p className="text-xs text-gray-500 mt-0.5">{finding.pe} · {finding.reason}</p>
                <p className="text-xs text-gray-400 mt-1 break-all">notice IDs: {finding.notice_ids.join(" ↔ ")}</p>
                {(p.identity_evidence ?? []).some((evidence) => evidence.notice_ids?.some((id) => finding.notice_ids.includes(id))) && (
                  <p className="text-xs text-amber-800 mt-1">Primary-source documents for these notices are recorded in <a href="#identity-evidence" className="underline">identity evidence</a>. Evidence does not change the gate.</p>
                )}
                <button
                  type="button"
                  onClick={() => { setLinkedNoticeIds(finding.notice_ids); setQuery(""); setPeriod("all"); setStatus("all"); setVisible(25); }}
                  className="mt-1 text-xs text-[#1A3E73] underline focus:outline-none focus:ring-2 focus:ring-[#1A3E73]"
                >
                  Show these {finding.notice_ids.length} linked notices in the explorer
                </button>
              </li>
            ))}
          </ul>
          {orderedFindings.length > 10 && (
            <button type="button" onClick={() => setShowAllFindings((current) => !current)} className="mt-4 px-4 py-2 border border-[#1A3E73] text-[#1A3E73] rounded text-sm font-medium hover:bg-[#1A3E73] hover:text-white focus:outline-none focus:ring-2 focus:ring-[#1A3E73]">
              {showAllFindings ? "Show fewer findings" : `Show all ${orderedFindings.length} findings`}
            </button>
          )}
        </section>
      )}

      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 className="font-heading text-lg text-[#1A3E73]">Largest notices by source ABC</h2>
        {city.top_notices_withheld ? (
          <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded p-3 mt-3">
            Ranking withheld because this scope failed a reconciliation gate. A “largest notices” list would imply an authoritative total that the data cannot currently support. Individual notices remain searchable below.
          </p>
        ) : (
          <div className="overflow-x-auto mt-3"><table className="w-full text-sm"><thead><tr className="text-left text-xs text-gray-400"><th className="pb-2 pr-3">Notice</th><th className="pb-2 pr-3">Period</th><th className="pb-2 pr-3">Status</th><th className="pb-2 text-right">ABC</th></tr></thead>
            <tbody>{city.top_notices.slice(0, 8).map((notice) => <tr key={notice.id} className="border-t border-gray-100 align-top"><td className="py-2 pr-3 text-gray-700">{notice.title}</td><td className="py-2 pr-3 text-gray-500 whitespace-nowrap">{notice.period}</td><td className="py-2 pr-3"><SourceStatusBadge status={notice.bid_notice_status} /></td><td className="py-2 text-right"><Amount value={notice.abc_php} status={notice.abc_status} /></td></tr>)}</tbody>
          </table></div>
        )}
      </section>

      <section className="bg-white border border-gray-200 rounded-lg p-6" id="notice-explorer">
        <h2 className="font-heading text-lg text-[#1A3E73]">Notice explorer</h2>
        <div className="grid md:grid-cols-3 gap-3 mt-4">
          <label className="text-xs text-gray-600">Search notices<input value={query} onChange={(event) => { setQuery(event.target.value); setLinkedNoticeIds(null); }} placeholder="Title, reference, awardee, notice ID…" className="mt-1 block w-full border border-gray-300 rounded px-3 py-2 text-sm text-gray-900 focus:outline-none focus:ring-2 focus:ring-[#1A3E73]" /></label>
          <label className="text-xs text-gray-600">Period<select value={period} onChange={(event) => setPeriod(event.target.value)} className="mt-1 block w-full border border-gray-300 rounded px-3 py-2 text-sm bg-white text-gray-900"><option value="all">All periods</option>{data.coverage.periods.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
          <label className="text-xs text-gray-600">Status<select value={status} onChange={(event) => setStatus(event.target.value)} className="mt-1 block w-full border border-gray-300 rounded px-3 py-2 text-sm bg-white text-gray-900"><option value="all">All statuses</option>{statuses.map((item) => <option key={item} value={item}>{item}</option>)}</select></label>
        </div>
        <label className="flex items-start gap-2 mt-3 text-xs text-gray-600 cursor-pointer">
          <input type="checkbox" checked={allowInlineAmounts} onChange={(event) => setAllowInlineAmounts(event.target.checked)} className="mt-0.5" />
          <span>Show source amounts inline for fully clear notices (off by default while totals are withheld). Notices with unresolved reconciliation or conflicting data always keep amounts inside their audit-only collapsible.</span>
        </label>
        {linkedNoticeIds && (
          <p className="mt-3 text-xs text-[#1A3E73] bg-blue-50 border border-blue-200 rounded p-2 flex flex-wrap items-center gap-2">
            <span>Filtered to {linkedNoticeIds.length} notices linked by the selected finding.</span>
            <button type="button" onClick={() => setLinkedNoticeIds(null)} className="underline focus:outline-none focus:ring-2 focus:ring-[#1A3E73]">Clear linked-notice filter</button>
          </p>
        )}
        <p className="text-xs text-gray-500 mt-3" aria-live="polite">Showing {Math.min(visible, filtered.length)} of {filtered.length} matching notices ({notices.length} total).</p>
        <div className="space-y-3 mt-3">{filtered.slice(0, visible).map((notice) => <NoticeCard key={notice.id} notice={notice} allowInlineAmounts={allowInlineAmounts} />)}</div>
        {visible < filtered.length && <button type="button" onClick={() => setVisible((count) => count + 25)} className="mt-4 px-4 py-2 border border-[#1A3E73] text-[#1A3E73] rounded text-sm font-medium hover:bg-[#1A3E73] hover:text-white focus:outline-none focus:ring-2 focus:ring-[#1A3E73]">Show 25 more</button>}
      </section>

      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-heading text-lg text-[#1A3E73]">Batac location context — separate scope</h2>
          {location.gate_status && <StatusBadge status={location.gate_status} />}
        </div>
        <p className="text-sm text-amber-900 bg-amber-50 border border-amber-200 rounded p-3 mt-2">{location.scope_caveat}</p>
        {(location.gate_failures?.length ?? 0) > 0 && <p className="text-xs text-red-700 mt-2">Headlines withheld: {location.gate_failures?.join("; ")}</p>}
        {(location.gate_reviews?.length ?? 0) > 0 && <p className="text-xs text-amber-800 mt-2">{location.gate_reviews?.join("; ")}</p>}
        {(location.reconciliation_findings?.length ?? 0) > 0 && <p className="text-xs text-gray-500 mt-2">{location.reconciliation_findings?.length} reconciliation findings (same-title and cross-title) flagged in this scope. Location notices are not shipped to the browser; full findings with stable IDs are in the generated JSON grouping audit.</p>}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 mt-4 text-sm">
          <div><p className="text-xs text-gray-500">Notices</p><p className="text-xl font-heading text-[#1A3E73]">{location.notice_count.toLocaleString()}</p></div>
          <div><p className="text-xs text-gray-500">ABC total</p><Amount value={location.abc_total_php} status={location.abc_total_status} /></div>
          <div><p className="text-xs text-gray-500">Contract total</p><Amount value={location.contract_total_php} status={location.contract_total_status} /></div>
          <div><p className="text-xs text-gray-500">Duplicate rows removed</p><p className="text-xl font-heading text-[#1A3E73]">{location.duplicate_row_count.toLocaleString()}</p></div>
        </div>
        <AuditAmounts aggregate={location} />
        <h3 className="text-sm font-medium text-gray-600 mt-5 mb-2">Top procuring entities in this context</h3>
        <div className="overflow-x-auto"><table className="w-full text-sm"><thead><tr className="text-left text-xs text-gray-400"><th className="pb-2">Entity</th><th className="pb-2 text-right">Notices</th><th className="pb-2 text-right">ABC</th></tr></thead><tbody>{location.by_procuring_entity.slice(0, 10).map((row) => <tr key={row.name} className="border-t border-gray-100"><td className="py-1.5 pr-3 text-gray-700">{row.name}</td><td className="py-1.5 text-right tabular-nums">{row.notice_count}</td><td className="py-1.5 text-right"><Amount value={row.abc_php} status={groupStatus(row)} /></td></tr>)}</tbody></table></div>
      </section>

      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 className="font-heading text-lg text-[#1A3E73]">Validation & review</h2>
        <ul className="mt-3 space-y-3">{p.checks.map((check) => <li key={check.name} className="border-t border-gray-100 pt-3 first:border-0 first:pt-0"><div className="flex flex-wrap items-center gap-2"><StatusBadge status={check.status} /><code className="text-xs text-gray-700">{check.name}</code><span className="text-xs text-gray-400">{check.gated ? "gated" : "review"}</span></div><p className="text-xs text-gray-600 mt-1">{check.detail}</p></li>)}</ul>
      </section>

      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <details><summary className="cursor-pointer font-heading text-lg text-[#1A3E73]">Source files & SHA-256 provenance ({p.sources.length})</summary>
          <ul className="mt-3 space-y-2 text-xs text-gray-600">{p.sources.map((source) => <li key={source.key} className="border-t border-gray-100 pt-2 first:border-0"><a href={source.url} target="_blank" rel="noreferrer" className="text-[#1A3E73] underline">{source.period} · {source.system}</a><span className="block text-gray-400">{source.schema} · {source.rows_total.toLocaleString()} rows · {source.bytes.toLocaleString()} bytes</span><code className="break-all text-gray-500">{source.sha256}</code></li>)}</ul>
        </details>
      </section>

      {(p.identity_evidence?.length ?? 0) > 0 && (
        <section className="bg-white border border-gray-200 rounded-lg p-6" id="identity-evidence">
          <h2 className="font-heading text-lg text-[#1A3E73]">Primary-source identity evidence</h2>
          <p className="text-xs text-gray-500 mt-1">External primary documents and curated notice reviews used to interpret identity conflicts. Evidence informs reconciliation; it never silently overrides a gate or changes an amount. Each entry states its own amount provenance: signed-document entries quote the signed primary documents; curated PhilGEPS notice-review entries preserve source-reported amounts inside an audit-only collapsible. Available totals never appear here.</p>
          {p.identity_evidence?.map((evidence) => (
            <article key={evidence.references.join("-")} data-amount-provenance={evidence.amount_provenance ?? "unpinned"} className="mt-3 text-xs text-gray-600">
              <p className="font-medium text-gray-800">{evidence.pe} · references {evidence.references.join(", ")}</p>
              <p className="text-xs text-gray-500 mt-1">Amount provenance: {evidence.amount_provenance === "signed_lgu_documents" ? "signed LGU documents (NOA/PO/NTP PDFs, SHA-256 pinned)" : evidence.amount_provenance === "philgeps_notice_review" ? "curated PhilGEPS notice review — source-reported amounts, audit only" : "unpinned"}</p>
              {evidence.amount_provenance === "philgeps_notice_review" ? (
                <details className="mt-1">
                  <summary className="cursor-pointer text-[#1A3E73] font-medium">Audit-only source amounts — curated PhilGEPS notice review</summary>
                  <p className="mt-1">{evidence.observation}</p>
                  <p className="mt-1 text-[#1A3E73] font-medium">{evidence.conclusion}</p>
                </details>
              ) : (
                <>
                  <p className="mt-1">{evidence.observation}</p>
                  <p className="mt-1 text-[#1A3E73] font-medium">{evidence.conclusion}</p>
                </>
              )}
              <div className="flex flex-wrap gap-3 mt-2">{evidence.urls.map((url, index) => <a key={url} href={url} target="_blank" rel="noreferrer" className="text-[#1A3E73] underline">{evidence.documents?.length ? `Open landing page ${index + 1} ↗` : `Open notice ${evidence.references[index] ?? index + 1} ↗`}</a>)}</div>
              {(evidence.documents?.length ?? 0) > 0 && (
                <ul className="mt-2 space-y-1">
                  {evidence.documents?.map((doc) => (
                    <li key={doc.url} className="text-gray-600">
                      <a href={doc.url} target="_blank" rel="noreferrer" className="text-[#1A3E73] underline">{doc.label} ↗</a>
                      <code className="block text-gray-400 break-all text-[10px]">sha256 {doc.sha256}</code>
                    </li>
                  ))}
                </ul>
              )}
              {(evidence.notice_ids?.length ?? 0) > 0 && <p className="mt-2 text-gray-400 break-all">Linked notice IDs: {evidence.notice_ids?.join(", ")}</p>}
              {evidence.effect && <p className="mt-2 text-amber-800 font-medium">{evidence.effect}</p>}
              <p className="mt-2 text-gray-400">Checked {evidence.checked_at_utc}</p>
            </article>
          ))}
        </section>
      )}

      <section className="bg-amber-50 border border-amber-200 rounded-lg p-6">
        <h2 className="font-heading text-sm text-amber-900 mb-2">Read before citing these figures</h2>
        <ul className="list-disc ml-5 text-xs text-amber-900 space-y-1">{p.caveats.map((caveat, index) => <li key={index}>{caveat}</li>)}</ul>
      </section>
    </div>
  );
}
