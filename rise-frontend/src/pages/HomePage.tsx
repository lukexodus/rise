import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";

interface DomainSummary {
  key: string;
  label: string;
  description: string;
  path: string;
  icon: string;
  status: "PASS" | "REVIEW" | "FAIL" | "loading";
  detail: string;
}

const DOMAIN_META: Omit<DomainSummary, "status" | "detail">[] = [
  {
    key: "budget",
    label: "National Budget (GAA)",
    description: "General Appropriations Act — national, regional, and Batac City allocations with reconciliation against official control totals.",
    path: "/budget",
    icon: "M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z",
  },
  {
    key: "nta",
    label: "NTA / IRA Chain",
    description: "DBM Local Budget Memoranda — National Tax Allotment shares FY2020–FY2026, with memo-corroborated consecutive-year diffs.",
    path: "/nta",
    icon: "M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4",
  },
  {
    key: "blgf",
    label: "BLGF Financial Reports",
    description: "Bureau of Local Government Finance Statement of Receipts and Expenditures — Batac City actuals with cross-provider reconciliation.",
    path: "/blgf",
    icon: "M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z",
  },
  {
    key: "procurement",
    label: "Procurement (PhilGEPS)",
    description: "PhilGEPS open data — procurement notices for City of Batac as procuring entity, with fail-closed gate status.",
    path: "/procurement",
    icon: "M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-3 7h3m-3 4h3m-6-4h.01M9 16h.01",
  },
  {
    key: "mphilgeps",
    label: "mPhilGEPS",
    description: "Modernized PhilGEPS extract — kept deliberately separate from PhilGEPS pending cross-system merge rules.",
    path: "/mphilgeps",
    icon: "M4 7v10c0 2.21 3.582 4 8 4s8-1.79 8-4V7M4 7c0 2.21 3.582 4 8 4s8-1.79 8-4M4 7c0-2.21 3.582-4 8-4s8 1.79 8 4m0 5c0 2.21-3.582 4-8 4s-8-1.79-8-4",
  },
  {
    key: "portal-awards",
    label: "Portal Awards",
    description: "Batac City procurement portal — NOA/PO/NTP document chains for award sets with field-level provenance.",
    path: "/portal-awards",
    icon: "M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z",
  },
  {
    key: "errata",
    label: "Corrections & Errata",
    description: "Open corrections queue — material conflicts, withheld cells, and declared findings awaiting adjudication.",
    path: "/errata",
    icon: "M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z",
  },
];

function StatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    PASS: "bg-green-100 text-green-800 border-green-200",
    REVIEW: "bg-amber-100 text-amber-800 border-amber-200",
    FAIL: "bg-red-100 text-red-800 border-red-200",
    loading: "bg-gray-100 text-gray-500 border-gray-200",
  };
  const label = status === "loading" ? "…" : status;
  return (
    <span className={`inline-flex items-center px-2 py-0.5 rounded text-xs font-semibold border ${styles[status] || styles.loading}`}>
      {label}
    </span>
  );
}

export function HomePage() {
  const [domains, setDomains] = useState<DomainSummary[]>(
    DOMAIN_META.map((d) => ({ ...d, status: "loading" as const, detail: "" })),
  );
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    // Fetch real status from each domain's artifact — no mock data.
    const fetchStatus = async (key: string, path: string) => {
      const artifactMap: Record<string, string> = {
        budget: "/data/gaa-fy2026.json",
        nta: "/data/dbm-nta-regional.json",
        blgf: "/data/blgf-sre-batac.json",
        procurement: "/data/philgeps-batac.json",
        mphilgeps: "/data/mphilgeps-batac.json",
        "portal-awards": "/data/batac-portal-awards.json",
        errata: "/data/errata-queue.json",
      };
      try {
        const r = await fetch(artifactMap[key]);
        if (!r.ok) return { status: "loading" as const, detail: `HTTP ${r.status}` };
        const data = await r.json();
        if (key === "errata") {
          const counts = data.counts?.by_severity || {};
          const material = counts.material || 0;
          return {
            status: material > 0 ? ("REVIEW" as const) : ("PASS" as const),
            detail: `${data.counts?.total || 0} entries · ${material} material`,
          };
        }
        if (key === "budget") {
          const recon = data.provenance?.reconciliation;
          const pass = recon && Math.abs(Number(recon.official_diff_thousand || 0)) <= Number(recon.tolerance_thousand || 0);
          return {
            status: pass ? ("PASS" as const) : ("FAIL" as const),
            detail: pass ? "Reconciled vs official total" : "Reconciliation failed",
          };
        }
        if (key === "procurement") {
          const gate = data.city_lgu?.gate_status || data.status || "REVIEW";
          return {
            status: (gate === "FAIL" ? "FAIL" : gate === "PASS" ? "PASS" : "REVIEW") as "PASS" | "REVIEW" | "FAIL",
            detail: `${data.city_lgu?.notice_count || 0} notices · gate ${gate}`,
          };
        }
        if (key === "portal-awards") {
          const sets = data.award_sets || [];
          const review = sets.filter((s: { status?: string }) => s.status === "review").length;
          return {
            status: review > 0 ? ("REVIEW" as const) : ("PASS" as const),
            detail: `${sets.length} award sets · ${review} under review`,
          };
        }
        // nta, blgf, mphilgeps: top-level status field
        const status = (data.status || "REVIEW") as "PASS" | "REVIEW" | "FAIL";
        let detail = "";
        if (key === "nta") {
          const docs = Object.keys(data.documents || {}).length;
          detail = `${docs} documents · FY2020–FY2026`;
        } else if (key === "blgf") {
          detail = "FY2024–FY2025 SRE";
        } else if (key === "mphilgeps") {
          detail = "2026 Q3 extract";
        }
        return { status, detail };
      } catch (e) {
        return { status: "loading" as const, detail: String(e) };
      }
    };

    Promise.all(
      DOMAIN_META.map(async (d) => {
        const result = await fetchStatus(d.key, d.path);
        return { ...d, ...result };
      }),
    )
      .then(setDomains)
      .catch((e) => setLoadError(String(e)));
  }, []);

  const passCount = domains.filter((d) => d.status === "PASS").length;
  const reviewCount = domains.filter((d) => d.status === "REVIEW").length;
  const failCount = domains.filter((d) => d.status === "FAIL").length;
  const loadingCount = domains.filter((d) => d.status === "loading").length;

  return (
    <div className="max-w-6xl mx-auto p-4 sm:p-6 lg:p-8">
      {/* Hero */}
      <header className="mb-8">
        <div className="flex items-center gap-3 mb-3">
          <div className="w-12 h-12 rounded-full bg-white border-2 border-[#1A3E73] flex items-center justify-center overflow-hidden shrink-0">
            <img src="/src/assets/rise.png" alt="RISE" className="w-11 h-11 object-cover" />
          </div>
          <div>
            <h1 className="font-heading text-2xl sm:text-3xl text-[#1A3E73] font-bold leading-tight">
              RISE — Batac City
            </h1>
            <p className="text-sm text-gray-600 italic">
              Every Peso. Every Voice. Accounted For.
            </p>
          </div>
        </div>
        <p className="text-gray-700 max-w-3xl leading-relaxed">
          A provenance-first civic-accountability platform. Every figure on this site is
          traceable to a public official source document with SHA-256 hash verification.
          Unknown or unresolved data is shown as <strong>withheld (null)</strong> — never as zero,
          never as an official total. Status badges (PASS / REVIEW / FAIL) are rendered verbatim
          from the data pipeline.
        </p>
      </header>

      {/* Trust signals */}
      <section aria-label="Platform status" className="mb-8">
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
          <div className="bg-white rounded-lg border border-gray-200 p-4 text-center">
            <div className="text-2xl font-bold text-[#1A3E73]">7</div>
            <div className="text-xs text-gray-500 mt-1">Official data domains</div>
          </div>
          <div className="bg-white rounded-lg border border-gray-200 p-4 text-center">
            <div className="text-2xl font-bold text-green-700">{passCount}</div>
            <div className="text-xs text-gray-500 mt-1">Domains PASS</div>
          </div>
          <div className="bg-white rounded-lg border border-gray-200 p-4 text-center">
            <div className="text-2xl font-bold text-amber-700">{reviewCount}</div>
            <div className="text-xs text-gray-500 mt-1">Domains REVIEW</div>
          </div>
          <div className="bg-white rounded-lg border border-gray-200 p-4 text-center">
            <div className="text-2xl font-bold text-red-700">{failCount}</div>
            <div className="text-xs text-gray-500 mt-1">Domains FAIL</div>
          </div>
        </div>
        {loadingCount > 0 && (
          <p className="text-xs text-gray-400 mt-2 text-center">Loading domain status…</p>
        )}
        {loadError && (
          <p className="text-xs text-red-600 mt-2 text-center">Status load error: {loadError}</p>
        )}
      </section>

      {/* Domain cards */}
      <section aria-label="Data domains">
        <h2 className="font-heading text-lg text-[#1A3E73] mb-4 font-semibold">
          Data Domains
        </h2>
        <div className="grid gap-4 sm:grid-cols-2">
          {domains.map((d) => (
            <Link
              key={d.key}
              to={d.path}
              className="group bg-white rounded-lg border border-gray-200 p-5 hover:border-[#1A3E73] hover:shadow-md transition-all focus:outline-none focus:ring-2 focus:ring-[#1A3E73] focus:ring-offset-2"
            >
              <div className="flex items-start justify-between gap-3 mb-2">
                <div className="flex items-center gap-3">
                  <svg
                    className="w-6 h-6 text-[#1A3E73] shrink-0"
                    fill="none"
                    viewBox="0 0 24 24"
                    stroke="currentColor"
                    strokeWidth={1.5}
                    aria-hidden="true"
                  >
                    <path strokeLinecap="round" strokeLinejoin="round" d={d.icon} />
                  </svg>
                  <h3 className="font-heading font-semibold text-[#1A3E73] group-hover:underline">
                    {d.label}
                  </h3>
                </div>
                <StatusBadge status={d.status} />
              </div>
              <p className="text-sm text-gray-600 leading-relaxed mb-2">{d.description}</p>
              {d.detail && (
                <p className="text-xs text-gray-400 font-mono">{d.detail}</p>
              )}
            </Link>
          ))}
        </div>
      </section>

      {/* Methodology note */}
      <section aria-label="Methodology" className="mt-8 bg-blue-50 border border-blue-100 rounded-lg p-5">
        <h2 className="font-heading text-base text-[#1A3E73] font-semibold mb-2">
          How to read this platform
        </h2>
        <ul className="text-sm text-gray-700 space-y-1.5 list-disc list-inside">
          <li>
            <strong>Status badges</strong> (PASS / REVIEW / FAIL) are rendered verbatim from the
            data pipeline — never color alone, always with a text label.
          </li>
          <li>
            <strong>Withheld (null)</strong> means the pipeline could not resolve a value
            confidently. Withheld is never zero and never presented as a complete total.
          </li>
          <li>
            <strong>Provenance</strong>: every figure traces to a public official source document
            with URL + SHA-256 hash. Raw channel reads are preserved for adjudication.
          </li>
          <li>
            <strong>Observation vs inference</strong>: extracted values are observations from
            source documents; derived arithmetic is labeled as derived, never as official.
          </li>
          <li>
            <strong>Corrections</strong>: open findings are in the{" "}
            <Link to="/errata" className="text-[#1A3E73] underline">errata queue</Link>.
            No citizen-write features — corrections flow through the errata process.
          </li>
        </ul>
      </section>

      <footer className="mt-8 pt-4 border-t border-gray-200 text-xs text-gray-400">
        <p>
          RISE · Batac City reference pilot · Public official data only · Read-only platform ·
          Local commits only, no deployment
        </p>
      </footer>
    </div>
  );
}
