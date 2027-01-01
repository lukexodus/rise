import React from "react";
import { BrowserRouter as Router, Routes, Route } from "react-router-dom";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { NotFound } from "./components/NotFound";
import { Layout } from "./components/Layout";
import { HomePage } from "./pages/HomePage";
import { RealBudgetPage } from "./pages/RealBudgetPage";
import { RealProcurementPage } from "./pages/RealProcurementPage";
import ErrataPage from "./pages/ErrataPage";
import NtaChainPage from "./pages/NtaChainPage";
import BlgfSrePage from "./pages/BlgfSrePage";
import MphilgepsPage from "./pages/MphilgepsPage";
import PortalAwardsPage from "./pages/PortalAwardsPage";

// D59: Removed generic template routes (search, map, community, analytics,
// notifications, profile, project detail/list, report post). These were
// placeholder pages with no real data — misleading for a civic-accountability
// platform. Only real-data routes remain.
function AppLayout() {
  return (
    <ErrorBoundary>
      <div className="min-h-screen bg-gray-50">
        <Routes>
          <Route path="/" element={<Layout />}>
            <Route index element={
              <ErrorBoundary>
                <HomePage />
              </ErrorBoundary>
            } />
            <Route path="budget" element={
              <ErrorBoundary>
                <RealBudgetPage />
              </ErrorBoundary>
            } />
            <Route path="procurement" element={
              <ErrorBoundary>
                <RealProcurementPage />
              </ErrorBoundary>
            } />
            <Route path="errata" element={
              <ErrorBoundary>
                <ErrataPage />
              </ErrorBoundary>
            } />
            <Route path="nta" element={
              <ErrorBoundary>
                <NtaChainPage />
              </ErrorBoundary>
            } />
            <Route path="blgf" element={
              <ErrorBoundary>
                <BlgfSrePage />
              </ErrorBoundary>
            } />
            <Route path="mphilgeps" element={
              <ErrorBoundary>
                <MphilgepsPage />
              </ErrorBoundary>
            } />
            <Route path="portal-awards" element={
              <ErrorBoundary>
                <PortalAwardsPage />
              </ErrorBoundary>
            } />
          </Route>

          {/* 404 Route - Must be last */}
          <Route path="*" element={<NotFound />} />
        </Routes>
      </div>
    </ErrorBoundary>
  );
}

export default function App() {
  return (
    <Router>
      <AppLayout />
    </Router>
  );
}
