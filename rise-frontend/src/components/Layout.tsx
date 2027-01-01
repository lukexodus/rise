import React, { useEffect } from "react";
import { Outlet, useLocation, useNavigate } from "react-router-dom";
import { BottomNavigation } from "./BottomNavigation";

interface NavItem {
  id: string;
  label: string;
  path: string;
  icon: string; // SVG path data
}

interface NavGroup {
  label: string;
  items: NavItem[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    label: "Overview",
    items: [
      {
        id: "home",
        label: "Home",
        path: "/",
        icon: "M3 12l2-2m0 0l7-7 7 7M5 10v10a1 1 0 001 1h3m10-11l2 2m-2-2v10a1 1 0 01-1 1h-3m-6 0a1 1 0 001-1v-4a1 1 0 011-1h2a1 1 0 011 1v4a1 1 0 001 1m-6 0h6",
      },
    ],
  },
  {
    label: "Financial Data",
    items: [
      {
        id: "budget",
        label: "National Budget",
        path: "/budget",
        icon: "M12 8c-1.657 0-3 .895-3 2s1.343 2 3 2 3 .895 3 2-1.343 2-3 2m0-8c1.11 0 2.08.402 2.599 1M12 8V7m0 1v8m0 0v1m0-1c-1.11 0-2.08-.402-2.599-1M21 12a9 9 0 11-18 0 9 9 0 0118 0z",
      },
      {
        id: "nta",
        label: "NTA / IRA Chain",
        path: "/nta",
        icon: "M19 21V5a2 2 0 00-2-2H7a2 2 0 00-2 2v16m14 0h2m-2 0h-5m-9 0H3m2 0h5M9 7h1m-1 4h1m4-4h1m-1 4h1m-5 10v-5a1 1 0 011-1h2a1 1 0 011 1v5m-4 0h4",
      },
      {
        id: "blgf",
        label: "BLGF Financial Reports",
        path: "/blgf",
        icon: "M9 17v-2m3 2v-4m3 4v-6m2 10H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z",
      },
    ],
  },
  {
    label: "Procurement",
    items: [
      {
        id: "procurement",
        label: "PhilGEPS Notices",
        path: "/procurement",
        icon: "M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-3 7h3m-3 4h3m-6-4h.01M9 16h.01",
      },
      {
        id: "mphilgeps",
        label: "mPhilGEPS",
        path: "/mphilgeps",
        icon: "M4 7v10c0 2.21 3.582 4 8 4s8-1.79 8-4V7M4 7c0 2.21 3.582 4 8 4s8-1.79 8-4M4 7c0-2.21 3.582-4 8-4s8 1.79 8 4m0 5c0 2.21-3.582 4-8 4s-8-1.79-8-4",
      },
      {
        id: "portal-awards",
        label: "Portal Awards",
        path: "/portal-awards",
        icon: "M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z",
      },
    ],
  },
  {
    label: "Accountability",
    items: [
      {
        id: "errata",
        label: "Corrections & Errata",
        path: "/errata",
        icon: "M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z",
      },
    ],
  },
];

function NavIcon({ path }: { path: string }) {
  return (
    <svg
      className="w-5 h-5 shrink-0"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={1.5}
      aria-hidden="true"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d={path} />
    </svg>
  );
}

export function Layout() {
  const location = useLocation();
  const navigate = useNavigate();

  useEffect(() => {
    window.scrollTo(0, 0);
    const desktopScrollContainer = document.querySelector(".desktop-main-content");
    if (desktopScrollContainer) {
      desktopScrollContainer.scrollTop = 0;
    }
  }, [location.pathname]);

  const showBottomNav =
    !location.pathname.startsWith("/project/") &&
    !location.pathname.startsWith("/list/") &&
    !location.pathname.startsWith("/community/post/") &&
    !location.pathname.startsWith("/notifications") &&
    !location.pathname.startsWith("/profile");

  return (
    <div className="min-h-screen bg-gray-50 relative">
      <div className="flex min-h-screen lg:h-screen bg-gray-50">
        {/* Sidebar Navigation — desktop/tablet only */}
        <div className="hidden lg:flex w-64 bg-white border-r border-gray-200 flex-col">
          {/* Brand */}
          <div className="p-5 border-b border-gray-200">
            <div className="flex items-center gap-3">
              <div className="w-10 h-10 rounded-full bg-white border-2 border-[#1A3E73] flex items-center justify-center overflow-hidden shrink-0">
                <img
                  src="/src/assets/rise.png"
                  alt="RISE Logo"
                  className="w-[2.45rem] h-[2.45rem] object-cover"
                />
              </div>
              <div>
                <p className="text-sm font-heading font-bold text-[#1A3E73] leading-tight">
                  RISE
                </p>
                <p className="text-[10px] text-gray-500 font-body leading-tight">
                  Every Peso. Every Voice.<br />Accounted For.
                </p>
              </div>
            </div>
            <p className="text-[10px] text-gray-400 mt-2 leading-relaxed">
              Batac City · Provenance-first civic accountability
            </p>
          </div>

          {/* Grouped navigation */}
          <nav className="flex-1 overflow-y-auto p-3" aria-label="Main navigation">
            {NAV_GROUPS.map((group) => (
              <div key={group.label} className="mb-4">
                <p className="px-3 mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-gray-400">
                  {group.label}
                </p>
                <div className="space-y-0.5">
                  {group.items.map((item) => {
                    const isActive =
                      location.pathname === item.path ||
                      (item.id === "home" && location.pathname === "/") ||
                      (item.id !== "home" &&
                        location.pathname.startsWith(item.path) &&
                        item.path !== "/");

                    return (
                      <button
                        key={item.id}
                        onClick={() => navigate(item.path)}
                        aria-current={isActive ? "page" : undefined}
                        className={`w-full flex items-center gap-3 px-3 py-2 rounded-md text-left transition-colors ${
                          isActive
                            ? "bg-[#1A3E73] text-white"
                            : "text-gray-600 hover:bg-gray-100 hover:text-[#1A3E73]"
                        }`}
                      >
                        <NavIcon path={item.icon} />
                        <span className="font-heading text-sm font-medium">
                          {item.label}
                        </span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </nav>

          {/* Footer */}
          <div className="p-4 border-t border-gray-200">
            <p className="text-[10px] text-gray-400 leading-relaxed">
              Public official data only · Read-only · No citizen-write features
            </p>
          </div>
        </div>

        {/* Main content */}
        <div className="flex-1 min-w-0 flex flex-col min-h-0">
          <div className="flex-1 min-h-0 lg:overflow-hidden">
            <div
              className={`bg-gray-50 desktop-main-content lg:h-full lg:overflow-y-auto lg:pb-8 ${
                showBottomNav ? "pb-20" : ""
              }`}
            >
              <Outlet />
            </div>
          </div>
        </div>
      </div>

      {/* Bottom Navigation - mobile only */}
      {showBottomNav && (
        <div className="lg:hidden">
          <BottomNavigation />
        </div>
      )}
    </div>
  );
}
