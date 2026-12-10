import { CheckCircle2, CircleSlash, Info, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { formatPct } from "../lib/format";
import type { CalibrationBin, CalibrationStatus, ReportForecast } from "../services/api";
import { Tag } from "./research";

/** Fixed categorical colour per model (validated for the dark card surface #10183a). Colour follows the model,
 *  never its rank, and is always paired with the model's name. */
export const MODEL_COLORS: Record<string, string> = {
  random_walk: "#3987e5",
  historical_drift: "#d95926",
  ridge_features: "#199e70",
  ar1: "#c98500",
  trend_ewma: "#d55181",
  garch: "#0ca30c",
};
export const MODEL_LABELS: Record<string, string> = {
  random_walk: "Random walk (baseline)",
  historical_drift: "Historical drift",
  ridge_features: "Ridge (technical features)",
  ar1: "AR(1) mean reversion",
  trend_ewma: "EWMA trend",
  garch: "GARCH(1,1) volatility",
};
const SURFACE = "#10183a";

export const modelName = (modelId: string) => modelId.split("@")[0];
export const modelLabel = (modelId: string) => `${MODEL_LABELS[modelName(modelId)] ?? modelName(modelId)} v${modelId.split("@")[1] ?? "?"}`;
export const modelColor = (modelId: string) => MODEL_COLORS[modelName(modelId)] ?? "#7d88b5";

export const HORIZON_ORDER = ["1d", "5d", "10d", "30d", "90d", "6m"];

const STATUS: Record<CalibrationStatus, { label: string; tone: "up" | "down" | "warn" | "neutral"; Icon: typeof Info; help: string }> = {
  validated: { label: "Validated", tone: "up", Icon: CheckCircle2,
    help: "Beat the random-walk baseline on Brier score out of sample, with 80% intervals covering 70–90% of outcomes." },
  baseline: { label: "Baseline", tone: "neutral", Icon: Info,
    help: "Reference model: zero expected log return, EWMA volatility. Other models must beat it to be used." },
  no_skill: { label: "No skill", tone: "warn", Icon: CircleSlash,
    help: "Did not beat the random-walk baseline out of sample. Shown for comparison only." },
  miscalibrated: { label: "Miscalibrated", tone: "down", Icon: TriangleAlert,
    help: "Its 80% intervals covered too many or too few outcomes out of sample." },
  insufficient_data: { label: "Insufficient data", tone: "warn", Icon: TriangleAlert,
    help: "Too few independent out-of-sample forecasts to judge this model." },
};

export function StatusTag({ status, reason }: { status: CalibrationStatus; reason?: string | null }) {
  const s = STATUS[status] ?? STATUS.insufficient_data;
  return (
    <span title={reason ?? s.help}>
      <Tag tone={s.tone}><span className="inline-flex items-center gap-1"><s.Icon size={12} aria-hidden />{s.label}</span></Tag>
    </span>
  );
}

export const statusHelp = (s: CalibrationStatus) => STATUS[s]?.help ?? "";

/** One row per horizon: the 80% interval as a band, the median as a dot, zero as the reference line. */
export function IntervalPlot({ rows }: { rows: ReportForecast[] }) {
  const [hover, setHover] = useState<string | null>(null);
  if (!rows.length) return null;
  const lo = Math.min(0, ...rows.map((r) => r.lower_interval));
  const hi = Math.max(0, ...rows.map((r) => r.upper_interval));
  const pad = (hi - lo) * 0.06 || 0.01;
  const [min, max] = [lo - pad, hi + pad];
  const x = (v: number) => `${((v - min) / (max - min)) * 100}%`;

  return (
    <div className="relative" role="img" aria-label="80% forecast return range by horizon; table with exact values follows">
      <div className="space-y-1.5">
        {rows.map((r) => (
          <div key={r.horizon} className="grid grid-cols-[2.5rem_1fr] items-center gap-2"
            onMouseEnter={() => setHover(r.horizon)} onMouseLeave={() => setHover(null)}>
            <span className="text-xs font-semibold text-ink-300">{r.horizon}</span>
            <div className="relative h-6 rounded hover:bg-ink-700/40">
              <span className="absolute inset-y-0 w-px bg-ink-400/60" style={{ left: x(0) }} aria-hidden />
              <span className="absolute top-1/2 h-2 -translate-y-1/2 rounded"
                style={{ left: x(r.lower_interval), width: `calc(${x(r.upper_interval)} - ${x(r.lower_interval)})`,
                  background: modelColor(r.model_id), opacity: 0.55 }} aria-hidden />
              <span className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full"
                style={{ left: x(r.median_return), background: modelColor(r.model_id), boxShadow: `0 0 0 2px ${SURFACE}` }} aria-hidden />
              {hover === r.horizon && (
                <div role="tooltip" className="absolute bottom-full z-10 mb-1 w-56 -translate-x-1/2 rounded-lg border border-ink-600 bg-ink-900 p-2 text-xs shadow-xl"
                  style={{ left: x(r.median_return) }}>
                  <p className="font-semibold text-slate-100">{r.horizon} · {MODEL_LABELS[modelName(r.model_id)] ?? r.model_id}</p>
                  <p className="text-ink-300">Median {formatPct(r.median_return, 1)} · 80% range {formatPct(r.lower_interval, 1)} to {formatPct(r.upper_interval, 1)}</p>
                  <p className="text-ink-300">P(return &gt; 0): {(r.probability_positive * 100).toFixed(0)}% · target {r.target_date}</p>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
      <div className="relative ml-[3rem] mt-1 h-4 text-[10px] text-ink-400" aria-hidden>
        <span className="absolute -translate-x-0" style={{ left: 0 }}>{formatPct(min, 0)}</span>
        <span className="absolute -translate-x-1/2" style={{ left: x(0) }}>0%</span>
        <span className="absolute -translate-x-full" style={{ left: "100%" }}>{formatPct(max, 0)}</span>
      </div>
    </div>
  );
}

interface CalSeries { modelId: string; bins: CalibrationBin[] }

/** Reliability diagram: mean predicted P(up) vs observed frequency of up moves; the diagonal is perfect calibration. */
export function CalibrationChart({ series }: { series: CalSeries[] }) {
  const [hover, setHover] = useState<{ modelId: string; bin: CalibrationBin } | null>(null);
  const S = 300, P = 36, plot = S - P - 12;
  const px = (v: number) => P + v * plot;
  const py = (v: number) => 12 + (1 - v) * plot;
  const pts = series.map((s) => ({
    modelId: s.modelId,
    points: s.bins.filter((b) => b.count > 0 && b.mean_p != null && b.observed_up != null)
      .sort((a, b) => a.mean_p! - b.mean_p!),
  })).filter((s) => s.points.length);

  // Direct labels in a right-hand gutter (never over the data), at the height of each series' last point,
  // nudged apart vertically so they never collide.
  const labels = pts.map((s) => {
    const last = s.points[s.points.length - 1];
    return { modelId: s.modelId, y: py(last.observed_up!) };
  }).sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) labels[i].y = Math.max(labels[i].y, labels[i - 1].y + 13);

  if (!pts.length) return <p className="py-6 text-center text-sm text-ink-400">No out-of-sample forecasts to plot.</p>;
  return (
    <div className="relative">
      <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-300" aria-label="Legend">
        {pts.map((s) => (
          <li key={s.modelId} className="flex items-center gap-1.5">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: modelColor(s.modelId) }} aria-hidden />
            {modelLabel(s.modelId)}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <span className="w-3 border-t border-dashed border-ink-400" aria-hidden /> Perfect calibration
        </li>
      </ul>
      <svg viewBox={`0 0 ${S + 70} ${S}`} className="w-full max-w-md" role="img"
        aria-label="Calibration curve: predicted probability of a positive return against the observed frequency">
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line x1={px(0)} x2={px(1)} y1={py(t)} y2={py(t)} stroke="#24305e" strokeWidth={1} />
            <text x={P - 6} y={py(t) + 3} textAnchor="end" fontSize={9} fill="#7d88b5">{t * 100}%</text>
            <text x={px(t)} y={py(0) + 14} textAnchor="middle" fontSize={9} fill="#7d88b5">{t * 100}%</text>
          </g>
        ))}
        <line x1={px(0)} y1={py(0)} x2={px(1)} y2={py(1)} stroke="#7d88b5" strokeWidth={1} strokeDasharray="4 4" />
        <text x={px(0.5)} y={S - 2} textAnchor="middle" fontSize={9} fill="#a3acd1">Predicted P(return &gt; 0)</text>
        <text x={10} y={py(0.5)} textAnchor="middle" fontSize={9} fill="#a3acd1" transform={`rotate(-90 10 ${py(0.5)})`}>Observed up share</text>
        {[...pts].reverse().map((s) => ( /* baseline drawn last, on top */
          <g key={s.modelId}>
            {s.points.length > 1 && (
              <polyline fill="none" stroke={modelColor(s.modelId)} strokeWidth={2} strokeLinejoin="round"
                points={s.points.map((b) => `${px(b.mean_p!)},${py(b.observed_up!)}`).join(" ")} />
            )}
            {s.points.map((b) => (
              <g key={b.bin} onMouseEnter={() => setHover({ modelId: s.modelId, bin: b })} onMouseLeave={() => setHover(null)}>
                <circle cx={px(b.mean_p!)} cy={py(b.observed_up!)} r={12} fill="transparent" />
                <circle cx={px(b.mean_p!)} cy={py(b.observed_up!)} r={4.5} fill={modelColor(s.modelId)} stroke={SURFACE} strokeWidth={2} />
              </g>
            ))}
          </g>
        ))}
        {labels.map((l) => (
          <g key={l.modelId}>
            <circle cx={px(1) + 10} cy={l.y} r={3} fill={modelColor(l.modelId)} />
            <text x={px(1) + 16} y={l.y + 3} fontSize={9} fill="#a3acd1">
              {(MODEL_LABELS[modelName(l.modelId)] ?? l.modelId).split(" (")[0]}
            </text>
          </g>
        ))}
      </svg>
      {hover && (
        <div role="tooltip" className="pointer-events-none absolute right-0 top-8 w-52 rounded-lg border border-ink-600 bg-ink-900 p-2 text-xs shadow-xl">
          <p className="font-semibold text-slate-100">{modelLabel(hover.modelId)}</p>
          <p className="text-ink-300">P(up) bin {hover.bin.bin}: mean {(hover.bin.mean_p! * 100).toFixed(1)}%</p>
          <p className="text-ink-300">Observed up: {(hover.bin.observed_up! * 100).toFixed(1)}% of {hover.bin.count}</p>
        </div>
      )}
    </div>
  );
}
