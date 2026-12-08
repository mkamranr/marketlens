import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router-dom";
import { formatPct, formatUtc } from "../lib/format";
import { useAuth } from "./Auth";
import { forecasts, type Forecast } from "../services/api";
import { HORIZON_ORDER, IntervalPlot, modelColor, modelLabel, StatusTag } from "./Forecasts";
import { Card, ErrorState, InfoTip, Loading, Segmented } from "./ui";

const btn = "rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-50";

function Stat({ label, value, help }: { label: string; value: string; help: string }) {
  return (
    <div className="rounded-xl bg-ink-900 p-3">
      <p className="flex items-center gap-1 text-xs text-ink-400">{label} <InfoTip label={label} text={help} /></p>
      <p className="mt-1 whitespace-nowrap text-base font-semibold tabular-nums xl:text-lg">{value}</p>
    </div>
  );
}

function Primary({ f }: { f: Forecast }) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="h-2.5 w-2.5 rounded-full" style={{ background: modelColor(f.model_id) }} aria-hidden />
        <span className="font-medium">{modelLabel(f.model_id)}</span>
        <StatusTag status={f.calibration_status} reason={f.calibration_reason} />
      </div>
      {f.calibration_reason && <p className="text-xs text-ink-400">{f.calibration_reason}</p>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Median return" value={formatPct(f.median_return, 1)}
          help="Middle of the forecast distribution of the return from the last close to the horizon end." />
        <Stat label="80% range" value={`${formatPct(f.lower_interval, 1)} … ${formatPct(f.upper_interval, 1)}`}
          help="10th to 90th percentile of the forecast return. About 1 in 5 outcomes should fall outside it." />
        <Stat label="P(return > 0)" value={`${(f.probability_positive * 100).toFixed(0)}%`}
          help="Model probability that the return over the horizon is positive. 50% means no directional view." />
        <Stat label="Volatility (ann.)" value={formatPct(f.expected_volatility, 1).replace("+", "")}
          help="Forecast volatility scaled to a year." />
      </div>
      <p className="text-xs text-ink-400">
        Expected (mean) return {formatPct(f.expected_return, 2)} · data through {formatUtc(f.as_of)} · horizon ends {f.target_date}
        {f.training_cutoff && ` · training cutoff ${formatUtc(f.training_cutoff)}`} · source {f.data_provider}
      </p>
    </div>
  );
}

export function ForecastCard({ instrumentId }: { instrumentId: string }) {
  const qc = useQueryClient();
  const { can } = useAuth();
  const [horizon, setHorizon] = useState("5d");
  const list = useQuery({ queryKey: ["forecasts", instrumentId], queryFn: () => forecasts.list(instrumentId) });
  const generate = useMutation({
    mutationFn: () => forecasts.generate(instrumentId, HORIZON_ORDER),
    onSuccess: (data) => qc.setQueryData(["forecasts", instrumentId], data),
  });

  const all = list.data?.forecasts ?? [];
  const primaries = HORIZON_ORDER.map((h) => all.find((f) => f.horizon === h && f.is_primary)).filter((f): f is Forecast => !!f);
  const selected = all.filter((f) => f.horizon === horizon).sort((a, b) => Number(b.is_primary) - Number(a.is_primary));
  const primary = selected.find((f) => f.is_primary);

  return (
    <Card title="Quantitative forecast" actions={
      <div className="flex flex-wrap items-center gap-2">
        {all.length > 0 && <Segmented label="Horizon" value={horizon} onChange={setHorizon}
          options={HORIZON_ORDER.map((h) => ({ value: h, label: h }))} />}
        {can("analyst") && (
          <button className={btn} onClick={() => generate.mutate()} disabled={generate.isPending}>
            <span className="flex items-center gap-1">
              <RefreshCw size={12} aria-hidden className={generate.isPending ? "animate-spin" : ""} />
              {generate.isPending ? "Running models…" : all.length ? "Update" : "Generate forecasts"}
            </span>
          </button>
        )}
      </div>}>
      {list.isLoading ? <Loading /> : list.error ? <ErrorState error={list.error} /> : generate.error ? <ErrorState error={generate.error} /> :
        all.length === 0 ? (
          <p className="text-sm text-ink-400">
            No forecasts yet. <strong>Generate forecasts</strong> runs every model on the stored daily bars, evaluates each one
            walk-forward against the random-walk baseline and reports the validated model (or the baseline) for 1 day to 6 months.
          </p>
        ) : (
          <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
            <div className="space-y-4">
              {primary ? <Primary f={primary} /> : <p className="text-sm text-ink-400">No forecast for {horizon}: not enough history.</p>}
              <div>
                <p className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-400">All models · {horizon}</p>
                <table className="w-full text-sm">
                  <thead><tr className="text-left text-xs text-ink-400">
                    <th className="pb-1 font-medium">Model</th><th className="pb-1 text-right font-medium">Median</th>
                    <th className="pb-1 text-right font-medium">80% range</th><th className="pb-1 text-right font-medium">P(&gt;0)</th>
                    <th className="pb-1 pl-3 font-medium">Status</th></tr></thead>
                  <tbody>
                    {selected.map((f) => (
                      <tr key={f.id} className="border-t border-ink-700">
                        <td className="py-1.5 pr-2">
                          <span className="flex items-center gap-1.5">
                            <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: modelColor(f.model_id) }} aria-hidden />
                            {modelLabel(f.model_id)}{f.is_primary && <span className="text-xs text-ink-400">(primary)</span>}
                          </span>
                        </td>
                        <td className="text-right tabular-nums">{formatPct(f.median_return, 1)}</td>
                        <td className="whitespace-nowrap pl-2 text-right tabular-nums">{formatPct(f.lower_interval, 1)} … {formatPct(f.upper_interval, 1)}</td>
                        <td className="text-right tabular-nums">{(f.probability_positive * 100).toFixed(0)}%</td>
                        <td className="pl-3"><StatusTag status={f.calibration_status} reason={f.calibration_reason} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div>
              <p className="mb-2 text-xs font-medium uppercase tracking-wide text-ink-400">Primary forecast by horizon · 80% range and median</p>
              <IntervalPlot rows={primaries} />
              <p className="mt-3 text-xs text-ink-400">
                Bars span the 10th–90th percentile of the forecast return; the dot is the median. Colour shows the model.
                See <Link to="/forecast-performance" className="underline">forecast performance</Link> for out-of-sample accuracy.
              </p>
            </div>
          </div>
        )}
      {list.data && <p className="mt-4 text-xs text-ink-400">{list.data.disclaimer}</p>}
    </Card>
  );
}
