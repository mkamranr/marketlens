import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "../components/Auth";
import { RunStatusBadge } from "../components/research";
import { Card, ErrorState, Loading } from "../components/ui";
import { formatUtc } from "../lib/format";
import { api, research } from "../services/api";

const HORIZONS = [
  { value: "1d", label: "1 day" },
  { value: "5d", label: "5 trading days" },
  { value: "10d", label: "10 trading days" },
  { value: "30d", label: "30 calendar days" },
  { value: "90d", label: "90 calendar days" },
  { value: "6m", label: "6 months" },
];

function StartForm() {
  const [params] = useSearchParams();
  const [instrumentId, setInstrumentId] = useState(params.get("instrument") ?? "");
  const [mode, setMode] = useState("standard");
  const [horizons, setHorizons] = useState<string[]>(["5d", "30d"]);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const instruments = useQuery({ queryKey: ["instruments", "all"], queryFn: () => api.search("", undefined, "100") });
  const start = useMutation({
    mutationFn: () => research.start(instrumentId, mode, horizons),
    onSuccess: (run) => {
      qc.invalidateQueries({ queryKey: ["runs"] });
      navigate(`/research/${run.id}`);
    },
  });

  return (
    <Card title="Start a research run">
      <form className="grid gap-4 md:grid-cols-[2fr_1fr]" onSubmit={(e) => { e.preventDefault(); start.mutate(); }}>
        <label className="text-sm">
          <span className="mb-1 block text-ink-300">Instrument</span>
          <select required value={instrumentId} onChange={(e) => setInstrumentId(e.target.value)}
            className="w-full rounded-lg border border-ink-700 bg-ink-900 px-3 py-2">
            <option value="">Select…</option>
            {instruments.data?.map((i) => <option key={i.id} value={i.id}>{i.symbol} — {i.name}{i.asset_class === "equity" && i.exchange ? ` · ${i.exchange}` : ""}</option>)}
          </select>
        </label>
        <label className="text-sm">
          <span className="mb-1 block text-ink-300">Mode</span>
          <select value={mode} onChange={(e) => setMode(e.target.value)}
            className="w-full rounded-lg border border-ink-700 bg-ink-900 px-3 py-2">
            <option value="standard">Standard: all agents and contrarian review</option>
            <option value="quick">Quick: price, technicals, forecasts, news, risk</option>
          </select>
        </label>
        <fieldset className="md:col-span-2">
          <legend className="mb-1 text-sm text-ink-300">Forecast horizons <span className="text-ink-400">(one outlook per horizon)</span></legend>
          <div className="flex flex-wrap gap-3">
            {HORIZONS.map((h) => (
              <label key={h.value} className="flex items-center gap-1.5 text-sm">
                <input type="checkbox" checked={horizons.includes(h.value)}
                  onChange={(e) => setHorizons((cur) => e.target.checked ? [...cur, h.value] : cur.filter((x) => x !== h.value))} />
                {h.label}
              </label>
            ))}
          </div>
        </fieldset>
        <div className="flex items-center gap-3 md:col-span-2">
          <button type="submit" disabled={!instrumentId || start.isPending}
            className="rounded-lg bg-accent px-4 py-2 text-sm font-semibold text-white disabled:opacity-50">
            {start.isPending ? "Starting…" : "Run research"}
          </button>
          {start.error && <span role="alert" className="text-sm text-down">{(start.error as Error).message}</span>}
        </div>
      </form>
    </Card>
  );
}

export function Research() {
  const { can } = useAuth();
  const runs = useQuery({ queryKey: ["runs"], queryFn: () => research.list(undefined, "50"), refetchInterval: 5000 });
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Research</h1>
        <p className="text-sm text-ink-400">
          Multi-agent research: technical, historical, fundamental, news, macro, sector, correlation and risk analysis,
          challenged by a contrarian review. The outlook label comes from fixed rules over code-calculated evidence;
          language models only explain it, and every claim cites its source.
        </p>
      </div>
      {can("analyst") ? <StartForm /> : <p className="text-sm text-ink-400">Running research requires the analyst role.</p>}
      <Card title="Recent runs">
        {runs.isLoading ? <Loading /> : runs.error ? <ErrorState error={runs.error} /> : runs.data!.length === 0 ? (
          <p className="text-sm text-ink-400">No research runs yet.</p>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs uppercase tracking-wide text-ink-400">
                <th className="pb-2 font-medium">Instrument</th><th className="pb-2 font-medium">Status</th>
                <th className="pb-2 font-medium">Mode</th><th className="pb-2 font-medium">Started</th>
              </tr>
            </thead>
            <tbody>
              {runs.data!.map((r) => (
                <tr key={r.id} className="border-t border-ink-700">
                  <td className="py-2"><Link className="font-semibold hover:underline" to={`/research/${r.id}`}>{r.symbol}</Link></td>
                  <td><RunStatusBadge status={r.status} /></td>
                  <td className="text-ink-300">{r.mode}</td>
                  <td className="text-xs text-ink-400">{formatUtc(r.started_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </div>
  );
}
