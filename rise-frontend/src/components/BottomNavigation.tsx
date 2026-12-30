import React, { useEffect, useRef, useState } from "react";
import { NavLink, useLocation, useNavigate } from "react-router-dom";
import { Home, Search, Map, Users, BarChart3, Landmark, Database, X,
         FileText, AlertCircle, Building2, Receipt, Archive, ScrollText } from "lucide-react";

/**
 * Mobile bottom navigation (D43).
 *
 * The six primary destinations stay on the bar. The verified-data viewer pages
 * (/procurement, /errata, /nta, /blgf, /mphilgeps, /portal-awards) — which are
 * read-only surfaces over committed, independently verified artifacts — are
 * reachable through the "Data" overflow button, which opens an accessible
 * bottom sheet. This follows the standard mobile overflow-navigation pattern:
 * cramming 11 items into a 375px bar would make every target too small to tap
 * reliably (WCAG 2.5.5 target-size) and too ambiguous to label.
 *
 * Accessibility: the sheet is a native <div role="dialog" aria-modal="true">
 * with a visible heading, Escape-to-close, focus moved into the sheet on open
 * and restored to the trigger on close, and a focus trap while open. Every
 * destination renders a text label (never icon-only).
 */

const DATA_PAGES = [
  { id: "procurement",    label: "Procurement",   icon: Receipt,     path: "/procurement",
    desc: "PhilGEPS 1.5 pilot — gated award records" },
  { id: "errata",         label: "Errata",        icon: AlertCircle, path: "/errata",
    desc: "Corrections & adjudication queue" },
  { id: "nta",            label: "NTA Chain",     icon: Building2,   path: "/nta",
    desc: "DBM LBM allotment chain FY2024–FY2026" },
  { id: "blgf",           label: "BLGF SRE",      icon: FileText,    path: "/blgf",
    desc: "Statement of Receipts & Expenditures" },
  { id: "mphilgeps",      label: "mPhilGEPS",     icon: Archive,     path: "/mphilgeps",
    desc: "mPhilGEPS 2026 Q3 scope observations" },
  { id: "portal-awards",  label: "Portal Awards", icon: ScrollText,  path: "/portal-awards",
    desc: "Signed NOA/NTP/PO award documents" },
];

export function BottomNavigation() {
  const [sheetOpen, setSheetOpen] = useState(false);
  const sheetRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const location = useLocation();
  const navigate = useNavigate();

  const navItems = [
    { id: "home",      label: "Home",      icon: Home,       path: "/" },
    { id: "search",    label: "Search",    icon: Search,     path: "/search" },
    { id: "map",       label: "Map",       icon: Map,        path: "/map" },
    { id: "community", label: "Community", icon: Users,      path: "/community" },
    { id: "analytics", label: "Analytics", icon: BarChart3,  path: "/analytics" },
    { id: "budget",    label: "Budget",    icon: Landmark,   path: "/budget" },
  ];

  const isDataPageActive = DATA_PAGES.some((p) => location.pathname.startsWith(p.path));

  // Close the sheet on route change
  useEffect(() => {
    setSheetOpen(false);
  }, [location.pathname]);

  // Focus management + Escape + focus trap while the sheet is open
  useEffect(() => {
    if (!sheetOpen) return;
    const sheet = sheetRef.current;
    if (!sheet) return;

    const focusable = sheet.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])'
    );
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    first?.focus();

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        setSheetOpen(false);
        triggerRef.current?.focus();
        return;
      }
      if (e.key !== "Tab" || !first || !last) return;
      if (e.shiftKey && document.activeElement === first) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [sheetOpen]);

  return (
    <>
      <div className="fixed bottom-0 left-0 right-0 bg-white border-t border-gray-200 z-50">
        <div className="grid grid-cols-7">
          {navItems.map((item) => {
            const IconComponent = item.icon;
            return (
              <NavLink
                key={item.id}
                to={item.path}
                className={({ isActive }) =>
                  `flex flex-col items-center justify-center py-2 px-1 text-xs transition-colors ${
                    isActive
                      ? "text-[#1A3E73] bg-[#1A3E73]/5"
                      : "text-gray-600 hover:text-[#1A3E73] hover:bg-gray-50"
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    <IconComponent className={`w-5 h-5 mb-0.5 ${isActive ? "text-[#1A3E73]" : ""}`} />
                    <span className={`font-medium text-[10px] leading-tight ${isActive ? "text-[#1A3E73]" : ""}`}>
                      {item.label}
                    </span>
                  </>
                )}
              </NavLink>
            );
          })}
          {/* Data overflow button — opens the verified-data viewer sheet */}
          <button
            ref={triggerRef}
            type="button"
            onClick={() => setSheetOpen((v) => !v)}
            aria-expanded={sheetOpen}
            aria-haspopup="dialog"
            aria-label="Data viewers — open verified data pages"
            className={`flex flex-col items-center justify-center py-2 px-1 text-xs transition-colors ${
              isDataPageActive || sheetOpen
                ? "text-[#1A3E73] bg-[#1A3E73]/5"
                : "text-gray-600 hover:text-[#1A3E73] hover:bg-gray-50"
            }`}
          >
            <Database className={`w-5 h-5 mb-0.5 ${isDataPageActive || sheetOpen ? "text-[#1A3E73]" : ""}`} />
            <span className={`font-medium text-[10px] leading-tight ${isDataPageActive || sheetOpen ? "text-[#1A3E73]" : ""}`}>
              Data
            </span>
          </button>
        </div>
      </div>

      {/* Accessible bottom sheet with the verified-data viewer pages */}
      {sheetOpen && (
        <div
          className="fixed inset-0 z-[60] flex items-end"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              setSheetOpen(false);
              triggerRef.current?.focus();
            }
          }}
        >
          <div className="absolute inset-0 bg-black/40" aria-hidden="true" />
          <div
            ref={sheetRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby="data-sheet-title"
            className="relative w-full bg-white rounded-t-2xl border-t border-gray-200 shadow-xl max-h-[80vh] overflow-y-auto"
          >
            <div className="flex items-center justify-between px-4 py-3 border-b border-gray-100">
              <h2 id="data-sheet-title" className="font-heading text-base text-[#1A3E73]">
                Verified data viewers
              </h2>
              <button
                type="button"
                onClick={() => {
                  setSheetOpen(false);
                  triggerRef.current?.focus();
                }}
                aria-label="Close data viewers sheet"
                className="p-2 rounded-lg text-gray-500 hover:bg-gray-100 hover:text-[#1A3E73] focus:outline-none focus:ring-2 focus:ring-[#1A3E73]"
              >
                <X className="w-5 h-5" />
              </button>
            </div>
            <p className="px-4 pt-2 text-xs text-gray-500">
              Read-only surfaces over committed, independently verified artifacts. Statuses are rendered
              verbatim — nothing on these pages is resolved or adjusted.
            </p>
            <nav aria-label="Verified data pages" className="p-2">
              {DATA_PAGES.map((p) => {
                const IconComponent = p.icon;
                const active = location.pathname.startsWith(p.path);
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => navigate(p.path)}
                    className={`w-full flex items-center gap-3 px-3 py-3 rounded-lg text-left transition-colors ${
                      active ? "bg-[#1A3E73]/5 text-[#1A3E73]" : "text-gray-700 hover:bg-gray-50"
                    }`}
                  >
                    <IconComponent className="w-5 h-5 shrink-0" />
                    <span className="min-w-0">
                      <span className="block font-heading font-medium text-sm">{p.label}</span>
                      <span className="block text-xs text-gray-500 truncate">{p.desc}</span>
                    </span>
                  </button>
                );
              })}
            </nav>
          </div>
        </div>
      )}
    </>
  );
}
