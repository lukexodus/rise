import React from "react";

/**
 * Shared helpers for the read-only data viewer pages (D40: /nta, /blgf).
 *
 * Conventions carried from D36 (ErrataPage) and the goal's fail-closed posture:
 * - values are formatted from their STORED STRINGS (never through Number()),
 *   so centavo-grain figures and large aggregates keep exact digits;
 * - null is rendered as "withheld (null)", never as zero or "none";
 * - every status/severity badge renders its TEXT label (never color-only);
 * - observation / inference / confirmed fact stay distinct via explicit labels.
 */

/** Format a stored string/number as pesos with thousands separators, exactly.
 *  null/undefined → "withheld (null)" (fail-closed language, never zero). */
export function formatPhp(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "withheld (null)";
  const s = String(value).trim();
  const neg = s.startsWith("-");
  const body = neg ? s.slice(1) : s;
  const dot = body.indexOf(".");
  const intPart = dot === -1 ? body : body.slice(0, dot);
  const decPart = dot === -1 ? "" : body.slice(dot);
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return (neg ? "-₱" : "₱") + grouped + decPart;
}

/** Thousands separators for plain integer strings (counts, years, pages). */
export function formatInt(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "withheld (null)";
  return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
}

export type BadgeTone = "pass" | "review" | "fail" | "info" | "neutral" | "material";

const TONE_STYLE: Record<BadgeTone, string> = {
  pass: "bg-green-100 text-green-800 border border-green-300",
  review: "bg-amber-100 text-amber-800 border border-amber-300",
  fail: "bg-red-100 text-red-800 border border-red-300",
  info: "bg-blue-100 text-blue-800 border border-blue-300",
  neutral: "bg-gray-100 text-gray-800 border border-gray-300",
  material: "bg-red-100 text-red-800 border border-red-300",
};

/** Map any status/severity vocabulary word to a tone. Text is always rendered. */
export function toneFor(status: string): BadgeTone {
  const s = status.toLowerCase();
  if (s === "pass" || s === "passed" || s === "ok") return "pass";
  if (s === "fail" || s === "failed" || s === "material") return s === "material" ? "material" : "fail";
  if (s === "review" || s === "verified_open") return "review";
  if (s === "grain_difference" || s === "observation" || s === "informational") return "info";
  if (s === "not_verifiable" || s === "withheld" || s === "open") return "neutral";
  return "neutral";
}

/** Text-labeled status badge — the label word is always rendered (not color-only). */
export function StatusBadge({ status, className = "" }: { status: string; className?: string }) {
  return (
    <span
      className={`inline-block px-2 py-0.5 rounded text-xs font-semibold uppercase tracking-wide ${TONE_STYLE[toneFor(status)]} ${className}`}
    >
      {status.replace(/_/g, " ")}
    </span>
  );
}

/** Epistemic label chip: observation / inference / confirmed fact stay distinct. */
export function EpistemicLabel({ label }: { label: string }) {
  const tone = label.toLowerCase() === "inference" ? "info" : label.toLowerCase() === "observation" ? "neutral" : "pass";
  return (
    <span className={`inline-block px-2 py-0.5 rounded text-xs font-medium border ${TONE_STYLE[tone as BadgeTone]}`}>
      {label}
    </span>
  );
}

/** Keyboard-native collapsible section (native <details>/<summary>). */
export function Collapse({
  summary,
  children,
  defaultOpen = false,
  summaryClassName = "",
}: {
  summary: React.ReactNode;
  children: React.ReactNode;
  defaultOpen?: boolean;
  summaryClassName?: string;
}) {
  return (
    <details className="bg-white border border-gray-200 rounded-lg" open={defaultOpen}>
      <summary className={`cursor-pointer px-4 py-3 font-medium text-[#1A3E73] hover:bg-gray-50 rounded-lg focus:outline-none focus:ring-2 focus:ring-[#1A3E73] ${summaryClassName}`}>
        {summary}
      </summary>
      <div className="px-4 pb-4 pt-1 border-t border-gray-100">{children}</div>
    </details>
  );
}

/** Loading state with role="status" (screen-reader announced). */
export function LoadingState({ what }: { what: string }) {
  return (
    <div className="p-8 text-gray-500" role="status">
      Loading {what}…
    </div>
  );
}

/** Error state that NAMES the regeneration command (fail-closed visibility). */
export function ErrorState({ title, error, regenCommand }: { title: string; error: string; regenCommand: string }) {
  return (
    <div className="max-w-3xl mx-auto p-6">
      <div className="bg-white border border-red-200 rounded-lg p-6">
        <h1 className="font-heading text-xl text-red-700 mb-2">{title}</h1>
        <p className="text-sm text-gray-600">{error}</p>
        <p className="text-sm text-gray-600 mt-2">
          Regenerate with <code className="bg-gray-100 px-1 rounded text-xs break-all">{regenCommand}</code>
        </p>
      </div>
    </div>
  );
}

/** Small definition-list row used across viewer pages. */
export function KvRow({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex flex-col sm:flex-row sm:gap-2 py-1 border-b border-gray-100 last:border-0">
      <dt className="text-xs uppercase tracking-wide text-gray-500 sm:w-48 shrink-0">{k}</dt>
      <dd className="text-sm text-gray-800 break-words">{v}</dd>
    </div>
  );
}
