import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import type { ReactNode } from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./components/Auth";
import { Layout } from "./components/Layout";
import "./index.css";
import { Alerts } from "./pages/Alerts";
import { ForecastPerformance } from "./pages/ForecastPerformance";
import { InstrumentDetail } from "./pages/InstrumentDetail";
import { Markets } from "./pages/Markets";
import { Overview } from "./pages/Overview";
import { Reports } from "./pages/Reports";
import { Research } from "./pages/Research";
import { ResearchRun } from "./pages/ResearchRun";
import { Settings } from "./pages/Settings";
import { Watchlists } from "./pages/Watchlists";
import type { Role } from "./services/api";

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 } } });

function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const { can } = useAuth();
  return can(role) ? children : <p className="pt-10 text-center text-ink-400">This page requires the {role} role or higher.</p>;
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <AuthProvider>
          <Routes>
            <Route element={<Layout />}>
              <Route index element={<Overview />} />
              <Route path="markets" element={<Markets />} />
              <Route path="instruments/:id" element={<InstrumentDetail />} />
              <Route path="research" element={<Research />} />
              <Route path="research/:id" element={<ResearchRun />} />
              <Route path="forecast-performance" element={<ForecastPerformance />} />
              <Route path="reports" element={<Reports />} />
              <Route path="watchlists" element={<RequireRole role="standard"><Watchlists /></RequireRole>} />
              <Route path="alerts" element={<RequireRole role="standard"><Alerts /></RequireRole>} />
              <Route path="settings" element={<RequireRole role="admin"><Settings /></RequireRole>} />
              <Route path="*" element={<p className="pt-10 text-center text-ink-400">Page not found.</p>} />
            </Route>
          </Routes>
        </AuthProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
