import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { PlayCircle } from "lucide-react";
import { useState } from "react";
import { useAuth } from "../components/Auth";
import { CalibrationChart, HORIZON_ORDER, modelColor, modelLabel, StatusTag } from "../components/Forecasts";
import { Card, ErrorState, InfoTip, Loading, Segmented } from "../components/ui";
import { formatNumber, formatUtc } from "../lib/format";
import { admin, forecasts, type PerformanceRow } from "../services/api";

export const ASSET_CLASSES = [["", "All asset classes"], ["equity", "Stocks"], ["etf", "ETFs"], ["index", "Indices"],
  ["crypto", "Crypto"], ["forex", "Forex"], ["commodity", "Commodities"]] as const;
const pct = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

const COLUMNS: { label: string; help: string }[] = [
  { label: "Forecasts", help: "Out-of-sample forecasts scored (every 5th session), pooled over instruments." },
  { label: "Independent", help: "Effective sample size: overlapping horizons are counted roughly once per horizon length." },
  { label: "Brier", help: "Mean squared error of P(return > 0). Lower is better; 0.25 = always saying 50%." },
  { label: "Log loss", help: "Penalizes confident wrong probabilities. Lower is better; 0.693 = always 50%." },
  { label: "80% coverage", help: "Share of outcomes inside the 80% interval. Well calibrated is close to 80%." },
  { label: "Direction hit", help: "Share of correct up/down calls among forecasts that had a direction." },
  { label: "MAE", help: "Mean absolute error of the expected log return." },
];

function Row({ r, baselineBrier }: { r: PerformanceRow; baselineBrier?: number }) {
  const better = r.brier != null && baselineBrier != null && !r.model_id.startsWith("random_walk") ? baselineBrier - r.brier : null;
  return (
    <tr className="border-t border-ink-700">
      <td className="py-2 pr-3">
        <span className="flex items-center gap-1.5">
          <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: modelColor(r.model_id) }} aria-hidden />
          {modelLabel(r.model_id)}
        </span>
        <span className="text-xs text-ink-400">{r.instruments} instrument(s)</span>
      </td>
      <td className="text-right tabular-nums">{r.n}</td>
      <td className="text-right tabular-nums">{r.n_eff ?? "—"}</td>
      <td className="text-right tabular-nums">
        {formatNumber(r.brier, 4)}
        {better != null && <span className="block text-[11px] text-ink-400">{better > 0 ? "−" : "+"}{Math.abs(better).toFixed(4)} vs baseline</span>}
      </td>
      <td className="text-right tabular-nums">{formatNumber(r.log_loss, 3)}</td>
      <td className="text-right tabular-nums">{pct(r.coverage_80)}</td>
      <td className="text-right tabular-nums">{pct(r.directional_accuracy)}</td>
      <td className="text-right tabular-nums">{formatNumber(r.mae, 4)}</td>
      <td className="pl-3"><StatusTag status={r.status} reason={r.status_reason} /></td>
    </tr>
  );
}

export function ForecastPerformance() {
  const qc = useQueryClient();
  const [horizon, setHorizon] = useState("5d");
  const [assetClass, setAssetClass] = useState("");
  const perf = useQuery({
    queryKey: ["forecast-performance", assetClass],
    queryFn: () => forecasts.performance(undefined, assetClass || undefined),
  });
  const backtest = useMutation({ mutationFn: admin.backtestForecasts,
    onSuccess: () => setTimeout(() => qc.invalidateQueries({ queryKey: ["forecast-performance"] }), 15_000) });
  const isAdmin = useAuth().can("admin");

  const rows = (perf.data?.backtest ?? []).filter((r) => r.horizon === horizon);
  const baseline = rows.find((r) => r.model_id.startsWith("random_walk"));
  const live = (perf.data?.live ?? []).filter((r) => r.horizon === horizon);

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold">Forecast performance</h1>
          <p className="text-sm text-ink-400">
            Out-of-sample (walk-forward) accuracy and calibration of each model against the random-walk baseline.
          </p>
        </div>
        {isAdmin && (
          <button onClick={() => backtest.mutate()} disabled={backtest.isPending || backtest.isSuccess}
            className="rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-800 disabled:opacity-50">
            <span className="flex items-center gap-1"><PlayCircle size={14} aria-hidden />
              {backtest.isSuccess ? "Backtest running in background…" : "Backtest all instruments"}</span>
          </button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Segmented label="Horizon" value={horizon} onChange={setHorizon} options={HORIZON_ORDER.map((h) => ({ value: h, label: h }))} />
        <select aria-label="Asset class" value={assetClass} onChange={(e) => setAssetClass(e.target.value)}
          className="rounded-lg border border-ink-700 bg-ink-900 px-3 py-1.5 text-sm">
          {ASSET_CLASSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        {backtest.error && <span role="alert" className="text-sm text-down">{(backtest.error as Error).message}</span>}
      </div>

      {perf.isLoading ? <Loading /> : perf.error ? <ErrorState error={perf.error} /> : (
        <>
          <Card title={`Walk-forward backtest · ${horizon}`}>
            {rows.length === 0 ? (
              <p className="text-sm text-ink-400">
                No evaluations for this selection yet. They are created when forecasts are generated on an instrument page
                {isAdmin ? " or with Backtest all instruments." : " or by an admin backtest."}
              </p>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[760px] text-sm">
                  <thead><tr className="text-left text-xs text-ink-400">
                    <th className="pb-2 font-medium">Model</th>
                    {COLUMNS.map((c) => (
                      <th key={c.label} className="pb-2 text-right font-medium">
                        <span className="inline-flex items-center gap-1">{c.label}<InfoTip label={c.label} text={c.help} /></span>
                      </th>
                    ))}
                    <th className="pb-2 pl-3 font-medium">Status</th>
                  </tr></thead>
                  <tbody>{rows.map((r) => <Row key={r.model_id} r={r} baselineBrier={baseline?.brier} />)}</tbody>
                </table>
              </div>
            )}
            {perf.data && (
              <p className="mt-3 text-xs text-ink-400">
                A model is <em>validated</em> only with at least {perf.data.thresholds.min_samples} forecasts and
                {" "}{perf.data.thresholds.min_effective} independent ones, 80% coverage within ±{perf.data.thresholds.coverage_tolerance * 100} points,
                and a Brier score at least {perf.data.thresholds.brier_margin} below the baseline. Training data for every
                forecast ends before the forecast date (purged walk-forward). Updated {formatUtc(perf.data.generated_at)}.
              </p>
            )}
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card title={`Calibration · ${horizon}`}>
              <CalibrationChart series={rows.map((r) => ({ modelId: r.model_id, bins: r.calibration_curve ?? [] }))} />
              <p className="mt-2 text-xs text-ink-400">
                Points group forecasts by predicted probability of a positive return; a calibrated model sits on the diagonal.
                The baseline always predicts 50%, so it is a single point at the observed share of up moves.
              </p>
              {rows.length > 0 && (
                <details className="mt-3 text-xs">
                  <summary className="cursor-pointer text-ink-300">Data table</summary>
                  <table className="mt-2 w-full">
                    <thead><tr className="text-left text-ink-400"><th>Model</th><th>Bin</th><th className="text-right">Count</th>
                      <th className="text-right">Mean P</th><th className="text-right">Observed</th></tr></thead>
                    <tbody>
                      {rows.flatMap((r) => (r.calibration_curve ?? []).filter((b) => b.count).map((b) => (
                        <tr key={r.model_id + b.bin} className="border-t border-ink-700">
                          <td>{modelLabel(r.model_id)}</td><td>{b.bin}</td><td className="text-right">{b.count}</td>
                          <td className="text-right">{pct(b.mean_p)}</td><td className="text-right">{pct(b.observed_up)}</td>
                        </tr>
                      )))}
                    </tbody>
                  </table>
                </details>
              )}
            </Card>
            <Card title={`Live forecasts · ${horizon}`}>
              {live.length === 0 ? (
                <p className="text-sm text-ink-400">No stored forecast for this horizon has reached its end date yet.</p>
              ) : (
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-xs text-ink-400">
                    <th className="pb-2 font-medium">Model</th><th className="pb-2 text-right font-medium">Scored</th>
                    <th className="pb-2 text-right font-medium">Brier</th><th className="pb-2 text-right font-medium">80% coverage</th>
                    <th className="pb-2 text-right font-medium">Direction hit</th></tr></thead>
                  <tbody>
                    {live.map((r) => (
                      <tr key={r.model_id} className="border-t border-ink-700">
                        <td className="py-1.5">{modelLabel(r.model_id)}</td><td className="text-right">{r.n}</td>
                        <td className="text-right">{formatNumber(r.brier, 4)}</td><td className="text-right">{pct(r.coverage_80)}</td>
                        <td className="text-right">{pct(r.directional_accuracy)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
              <p className="mt-3 text-xs text-ink-400">
                {perf.data!.pending_outcomes} stored forecast(s) are waiting for their horizon to end. Outcomes are scored
                against the stored daily close at the horizon end.
              </p>
              <ul className="mt-4 space-y-2 text-xs text-ink-300">
                {perf.data!.models.map((m) => (
                  <li key={m.id}><span className="font-medium text-slate-200">{modelLabel(m.id)}</span>: {m.description}</li>
                ))}
              </ul>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
