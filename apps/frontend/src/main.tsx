import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { Planned } from "./components/ui";
import "./index.css";
import { InstrumentDetail } from "./pages/InstrumentDetail";
import { Markets } from "./pages/Markets";
import { Overview } from "./pages/Overview";
import { Research } from "./pages/Research";
import { ResearchRun } from "./pages/ResearchRun";
import { Settings } from "./pages/Settings";

const queryClient = new QueryClient({ defaultOptions: { queries: { staleTime: 30_000, retry: 1 } } });

const PLANNED: { path: string; title: string; phase: string; text: string }[] = [
  { path: "watchlists", title: "Watchlists", phase: "Phase 5", text: "Track instruments and get notified about material changes." },
  { path: "forecast-performance", title: "Forecast performance", phase: "Phase 3", text: "Out-of-sample accuracy, calibration and interval coverage." },
  { path: "alerts", title: "Alerts", phase: "Phase 5", text: "Price, event and outlook-change notifications." },
  { path: "reports", title: "Reports", phase: "Phase 4", text: "Completed research reports with sources and methodology." },
];

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Overview />} />
            <Route path="markets" element={<Markets />} />
            <Route path="instruments/:id" element={<InstrumentDetail />} />
            <Route path="research" element={<Research />} />
            <Route path="research/:id" element={<ResearchRun />} />
            <Route path="settings" element={<Settings />} />
            {PLANNED.map((p) => (
              <Route key={p.path} path={p.path} element={
                <div className="mx-auto max-w-3xl pt-10"><Planned title={p.title} phase={p.phase}>{p.text}</Planned></div>
              } />
            ))}
            <Route path="*" element={<p className="pt-10 text-center text-ink-400">Page not found.</p>} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
