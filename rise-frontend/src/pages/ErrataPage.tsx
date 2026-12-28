import React, { useEffect, useState } from "react";

/**
 * Corrections & Errata — review queue (D36).
 *
 * Read-only surface over rise-frontend/public/data/errata-queue.json, built by
 * scripts/build_errata_queue.py from the committed pipeline artifacts. Every
 * open adjudication item — withheld cells, identity failures, cross-provider
 * conflicts, grain differences, outliers, tensions, declared open items — with
 * evidence, provenance, and the adjudication each needs.
 *
 * Fail-closed posture carried into the UI: withheld values are shown as
 * "withheld (null)", never as zero; observation / inference / confirmed fact
 * stay distinct via the evidence_source label rendered on every entry; no
 * entry is presented as resolved. Read-only: no citizen-write features.
 */

type Evidence = Record<string, unknown> & { evidence_source?: string };

type Entry = {
  id: string;
  class: string;
  severity: "material" | "review" | "observation";
  status: "open" | "verified_open" | "closed";
  title: string;
  detail: string;
  evidence: Evidence;
  adjudication: string;
  related_entries?: string[];
};

type Queue = {
  artifact: string;
  generator: string;
  generated_utc: string;
  scope_note: string;
  legend: {
    classes: Record<string, string>;
    severities: Record<string, string>;
    statuses: Record<string, string>;
    epistemic_labels: string;
  };
  inputs: Record<string, { path: string; sha256: string }>;
  counts: {
    total: number;
    by_class: Record<string, number>;
    by_severity: Record<string, number>;
    by_status: Record<string, number>;
  };
  entries: Entry[];
};

const SEVERITY_STYLE: Record<string, string> = {
  material: "bg-red-100 text-red-800 border border-red-300",
  review: "bg-amber-100 text-amber-800 border border-amber-300",
  observation: "bg-blue-100 text-blue-800 border border-blue-300",
};

const STATUS_STYLE: Record<string, string> = {
  open: "bg-gray-100 text-gray-800 border border-gray-300",
  verified_open: "bg-purple-100 text-purple-800 border border-purple-300",
  closed: "bg-green-100 text-green-800 border border-green-300",
};

function fmt(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number") return value.toLocaleString("en-PH");
  if (typeof value === "string" && /^-?\d+(\.\d+)?$/.test(value)) {
    const n = Number(value);
    if (Number.isFinite(n) && Math.abs(n) >= 1000) return n.toLocaleString("en-PH");
  }
  return String(value);
}

function EvidenceView({ evidence }: { evidence: Evidence }) {
  const { evidence_source, ...rest } = evidence;
  return (
    <div className="space-y-2">
      <p className="text-xs text-gray-600">
        Evidence source:{" "}
        <span className="font-medium">
          {evidence_source === "artifact" ? "machine-derived from committed artifact" : "human-declared from reviewed decision record"}
        </span>
      </p>
      <dl className="text-xs bg-gray-50 border border-gray-200 rounded p-3 space-y-1">
        {Object.entries(rest).map(([k, v]) => (
          <div key={k} className="flex gap-2">
            <dt className="text-gray-500 min-w-[10rem] shrink-0">{k}</dt>
            <dd className="text-gray-800 break-all font-mono">
              {typeof v === "object" && v !== null ? (
                <pre className="whitespace-pre-wrap text-[11px] leading-snug">{JSON.stringify(v, null, 1)}</pre>
              ) : (
                fmt(v)
              )}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function EntryCard({ entry, allIds }: { entry: Entry; allIds: Set<string> }) {
  return (
    <article
      aria-labelledby={`h-${entry.id}`}
      className="bg-white border border-gray-200 rounded-lg p-5 space-y-3"
    >
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-mono text-gray-500">{entry.id}</span>
        <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${SEVERITY_STYLE[entry.severity]}`}>
          {entry.severity}
        </span>
        <span className={`px-2 py-0.5 rounded-full text-xs font-medium ${STATUS_STYLE[entry.status]}`}>
          {entry.status.replace("_", " ")}
        </span>
        <span className="px-2 py-0.5 rounded-full text-xs bg-gray-100 text-gray-700 border border-gray-300">
          {entry.class.replace(/_/g, " ")}
        </span>
      </div>
      <h3 id={`h-${entry.id}`} className="font-heading text-lg text-[#1A3E73]">
        {entry.title}
      </h3>
      <p className="text-sm text-gray-700 leading-relaxed">{entry.detail}</p>
      {entry.related_entries && entry.related_entries.length > 0 && (
        <p className="text-xs text-gray-600">
          Related:{" "}
          {entry.related_entries.map((r, i) => (
            <React.Fragment key={r}>
              {i > 0 && ", "}
              <a href={`#h-${r}`} className="text-[#1A3E73] underline">
                {allIds.has(r) ? r : `${r} (not in queue)`}
              </a>
            </React.Fragment>
          ))}
        </p>
      )}
      <details className="text-sm">
        <summary className="cursor-pointer text-[#1A3E73] font-medium focus:outline-none focus:ring-2 focus:ring-[#1A3E73] rounded">
          Evidence &amp; provenance
        </summary>
        <div className="mt-2">
          <EvidenceView evidence={entry.evidence} />
        </div>
      </details>
      <details className="text-sm">
        <summary className="cursor-pointer text-[#1A3E73] font-medium focus:outline-none focus:ring-2 focus:ring-[#1A3E73] rounded">
          Adjudication needed
        </summary>
        <p className="mt-2 text-sm text-gray-700 leading-relaxed">{entry.adjudication}</p>
      </details>
    </article>
  );
}

export default function ErrataPage() {
  const [queue, setQueue] = useState<Queue | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetch("/data/errata-queue.json")
      .then((r) => {
        if (!r.ok) throw new Error(`errata-queue: HTTP ${r.status}`);
        return r.json() as Promise<Queue>;
      })
      .then(setQueue)
      .catch((e) => setError(String(e)));
  }, []);

  if (error) {
    return (
      <div className="max-w-3xl mx-auto p-6">
        <div className="bg-white border border-red-200 rounded-lg p-6" role="alert">
          <h1 className="font-heading text-xl text-red-700 mb-2">Errata queue unavailable</h1>
          <p className="text-sm text-gray-600 mb-2">{error}</p>
          <p className="text-sm text-gray-600">
            Generate it with:{" "}
            <code className="bg-gray-100 px-1 rounded text-xs">python3 scripts/build_errata_queue.py</code>
          </p>
        </div>
      </div>
    );
  }
  if (!queue) return <div className="p-8 text-gray-500">Loading errata queue…</div>;

  const allIds = new Set(queue.entries.map((e) => e.id));
  const severities = ["material", "review", "observation"] as const;

  return (
    <div className="max-w-5xl mx-auto p-4 lg:p-8 space-y-6">
      <section className="bg-white border border-gray-200 rounded-lg p-6">
        <h1 className="font-heading text-2xl text-[#1A3E73]">Corrections &amp; Errata — Review Queue</h1>
        <p className="text-sm text-gray-500 mt-1">
          Generated {queue.generated_utc} · {queue.generator}
        </p>
        <p className="text-sm text-gray-700 mt-3 leading-relaxed">{queue.scope_note}</p>
        <div className="flex flex-wrap gap-2 mt-4" aria-label="Queue summary">
          {severities.map((s) => (
            <span
              key={s}
              className={`px-3 py-1 rounded-full text-sm font-medium ${SEVERITY_STYLE[s]}`}
            >
              {queue.counts.by_severity[s] ?? 0} {s}
            </span>
          ))}
          <span className="px-3 py-1 rounded-full text-sm bg-gray-100 text-gray-800 border border-gray-300">
            {queue.counts.total} total entries
          </span>
        </div>
      </section>

      <section aria-labelledby="legend-h" className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 id="legend-h" className="font-heading text-lg text-[#1A3E73] mb-2">
          How to read this queue
        </h2>
        <p className="text-sm text-gray-700 leading-relaxed mb-3">{queue.legend.epistemic_labels}</p>
        <div className="grid gap-4 md:grid-cols-3 text-sm">
          <div>
            <h3 className="font-medium text-gray-800 mb-1">Severities</h3>
            <ul className="space-y-1 text-gray-600">
              {Object.entries(queue.legend.severities).map(([k, v]) => (
                <li key={k}>
                  <span className="font-medium text-gray-800">{k}:</span> {v}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="font-medium text-gray-800 mb-1">Statuses</h3>
            <ul className="space-y-1 text-gray-600">
              {Object.entries(queue.legend.statuses).map(([k, v]) => (
                <li key={k}>
                  <span className="font-medium text-gray-800">{k.replace("_", " ")}:</span> {v}
                </li>
              ))}
            </ul>
          </div>
          <div>
            <h3 className="font-medium text-gray-800 mb-1">Entry classes</h3>
            <ul className="space-y-1 text-gray-600">
              {Object.entries(queue.legend.classes).map(([k, v]) => (
                <li key={k}>
                  <span className="font-medium text-gray-800">{k.replace(/_/g, " ")}:</span> {v}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>

      <section aria-labelledby="inputs-h" className="bg-white border border-gray-200 rounded-lg p-6">
        <h2 id="inputs-h" className="font-heading text-lg text-[#1A3E73] mb-2">
          Input artifacts (SHA-256 pinned)
        </h2>
        <ul className="text-xs text-gray-600 space-y-1">
          {Object.entries(queue.inputs).map(([name, v]) => (
            <li key={name} className="break-all">
              <span className="font-medium text-gray-800">{name}</span> · {v.path} · sha256{" "}
              <span className="font-mono">{v.sha256}</span>
            </li>
          ))}
        </ul>
      </section>

      <section aria-labelledby="entries-h" className="space-y-4">
        <h2 id="entries-h" className="font-heading text-lg text-[#1A3E73]">
          Open items ({queue.entries.length})
        </h2>
        {queue.entries.map((e) => (
          <EntryCard key={e.id} entry={e} allIds={allIds} />
        ))}
      </section>
    </div>
  );
}
