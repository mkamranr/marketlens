import { CircleCheck, CircleDashed, CircleMinus, CircleX, LoaderCircle, Sparkles } from "lucide-react";
import { useMemo, useState } from "react";
import { formatUtc } from "../lib/format";
import type { Progress, StepStatus } from "../services/api";

type Step = Progress["steps"][number];

// Short node titles; the full step label is in the tooltip and the details panel.
const SHORT: Record<string, string> = {
  validate_request: "Validate", market_data: "Market data", technical_analysis: "Technical",
  historical_patterns: "Analogues", quant_forecast: "Forecasts", fundamental_analysis: "Fundamentals",
  event_study: "Event study", correlation: "Correlation", onchain_analysis: "On-chain", news_gathering: "News search", news_analysis: "News", macro_analysis: "Macro",
  sector_analysis: "Sector", risk_assessment: "Risk", contrarian_review: "Contrarian", validation: "Validation",
  synthesis: "Synthesis", report: "Report",
};
// Steps that call a language model (the others are code-only).
const LLM_STEPS = new Set(["technical_analysis", "fundamental_analysis", "news_analysis", "macro_analysis",
  "sector_analysis", "contrarian_review", "synthesis"]);

const NODE_W = 128, NODE_H = 60, COL_W = 146, ROW_H = 72, PAD = 14;

const STYLE: Record<StepStatus, { fill: string; stroke: string; text: string; sub: string; icon: typeof CircleCheck; word: string }> = {
  pending: { fill: "#10183a", stroke: "#24305e", text: "#a3acd1", sub: "#7d88b5", icon: CircleDashed, word: "Waiting" },
  running: { fill: "#1d1a4a", stroke: "#8b7ff0", text: "#ffffff", sub: "#c4bdf7", icon: LoaderCircle, word: "Running" },
  completed: { fill: "#0f2a2f", stroke: "#2f9e7a", text: "#e2fbf1", sub: "#7fd8b5", icon: CircleCheck, word: "Done" },
  failed: { fill: "#2e1626", stroke: "#f87171", text: "#ffe4e4", sub: "#f8a5a5", icon: CircleX, word: "Failed" },
  skipped: { fill: "#0a0f24", stroke: "#18224a", text: "#7d88b5", sub: "#5c6690", icon: CircleMinus, word: "Skipped" },
};

interface Placed { step: Step; x: number; y: number }

/** Columns by longest path from the start; nodes centred on their parents, spread apart without overlap. */
function layout(steps: Step[], edges: [string, string][]): { nodes: Map<string, Placed>; width: number; height: number } {
  const parents = new Map<string, string[]>(steps.map((s) => [s.name, []]));
  edges.forEach(([a, b]) => parents.get(b)?.push(a));
  const depth = new Map<string, number>();
  const depthOf = (n: string): number => {
    if (!depth.has(n)) depth.set(n, Math.max(-1, ...(parents.get(n) ?? []).map(depthOf)) + 1);
    return depth.get(n)!;
  };
  steps.forEach((s) => depthOf(s.name));
  const columns: Step[][] = [];
  steps.forEach((s) => (columns[depth.get(s.name)!] ??= []).push(s));

  const y = new Map<string, number>();
  for (const col of columns) {
    const ideal = (s: Step) => {
      const ps = parents.get(s.name)!.filter((p) => y.has(p));
      return ps.length ? ps.reduce((a, p) => a + y.get(p)!, 0) / ps.length : 0;
    };
    const order = col.map((s, i) => ({ s, i, want: ideal(s) })).sort((a, b) => a.want - b.want || a.i - b.i);
    const centre = order.reduce((a, o) => a + o.want, 0) / order.length;
    order.forEach((o, k) => y.set(o.s.name, centre + (k - (order.length - 1) / 2) * ROW_H));
  }
  const ys = [...y.values()];
  const minY = Math.min(...ys), maxY = Math.max(...ys);
  const nodes = new Map<string, Placed>();
  steps.forEach((s) => nodes.set(s.name, { step: s, x: PAD + depth.get(s.name)! * COL_W, y: PAD + y.get(s.name)! - minY }));
  return { nodes, width: PAD * 2 + (columns.length - 1) * COL_W + NODE_W, height: PAD * 2 + maxY - minY + NODE_H };
}

function edgeState(from: StepStatus, to: StepStatus): "flow" | "done" | "failed" | "idle" {
  if (from === "failed") return "failed";
  if (from === "completed" && to === "running") return "flow";
  if (from === "completed" && (to === "completed" || to === "failed")) return "done";
  return "idle";
}

const EDGE_COLOR = { flow: "#8b7ff0", done: "#2f9e7a", failed: "#f87171", idle: "#24305e" };

function subtitle(s: Step): string {
  if (s.status === "skipped" || s.status === "pending") return STYLE[s.status].word;
  const t = s.duration_s != null ? `${s.duration_s < 10 ? s.duration_s.toFixed(1) : Math.round(s.duration_s)} s` : "";
  return [STYLE[s.status].word, t].filter(Boolean).join(" · ");
}

function Node({ p, selected, onSelect }: { p: Placed; selected: boolean; onSelect: () => void }) {
  const { step: s, x, y } = p;
  const st = STYLE[s.status];
  const Icon = st.icon;
  const llm = LLM_STEPS.has(s.name);
  return (
    <g transform={`translate(${x},${y})`} role="button" tabIndex={0} aria-pressed={selected}
      aria-label={`${s.label}: ${st.word}`} className="cursor-pointer outline-none"
      onClick={onSelect} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect(); } }}
      opacity={s.status === "skipped" ? 0.6 : 1}>
      <title>{`${s.label} — ${st.word}${s.error ? `: ${s.error}` : ""}`}</title>
      {s.status === "running" && (
        <rect x={-4} y={-4} width={NODE_W + 8} height={NODE_H + 8} rx={14} fill="none" stroke="#8b7ff0" strokeWidth={2}
          className="wf-pulse" />
      )}
      <rect width={NODE_W} height={NODE_H} rx={11} fill={st.fill} stroke={selected ? "#ffffff" : st.stroke}
        strokeWidth={selected ? 2 : 1.5} strokeDasharray={s.status === "pending" ? "4 3" : undefined} />
      <g transform="translate(9,10)">
        <g className={s.status === "running" ? "wf-spin" : undefined}>
          <Icon width={16} height={16} color={st.stroke === "#24305e" ? st.sub : st.stroke} aria-hidden />
        </g>
      </g>
      <text x={30} y={25} fill={st.text} fontSize={14} fontWeight={600}>{SHORT[s.name] ?? s.label}</text>
      <text x={30} y={46} fill={st.sub} fontSize={12.5}>{subtitle(s)}</text>
      {llm && (
        <g transform="translate(10,34)">
          <title>Uses a language model{s.model ? ` (${s.provider_id}/${s.model})` : ""}</title>
          <Sparkles width={13} height={13} color={s.status === "pending" || s.status === "skipped" ? "#5c6690" : "#c4bdf7"} aria-hidden />
        </g>
      )}
    </g>
  );
}

export function WorkflowChart({ progress }: { progress: Progress }) {
  const { nodes, width, height } = useMemo(() => layout(progress.steps, progress.edges), [progress.steps, progress.edges]);
  const [picked, setPicked] = useState<string | null>(null);
  const focus = picked ?? progress.steps.find((s) => s.status === "running" || s.status === "failed")?.name ?? null;
  const selected = progress.steps.find((s) => s.name === focus);
  const counts = progress.steps.reduce<Record<string, number>>((a, s) => ({ ...a, [s.status]: (a[s.status] ?? 0) + 1 }), {});

  return (
    <div>
      <div className="overflow-x-auto">
        <svg viewBox={`0 0 ${width} ${height}`} className="h-auto w-full min-w-[900px]" role="group"
          aria-label={`Research workflow: ${counts.completed ?? 0} done, ${counts.running ?? 0} running, ${counts.pending ?? 0} waiting, ${counts.failed ?? 0} failed, ${counts.skipped ?? 0} skipped`}>
          <defs>
            {Object.entries(EDGE_COLOR).map(([k, c]) => (
              <marker key={k} id={`wf-arrow-${k}`} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
                <path d="M0,1 L9,5 L0,9 z" fill={c} />
              </marker>
            ))}
          </defs>
          {progress.edges.map(([a, b]) => {
            const from = nodes.get(a), to = nodes.get(b);
            if (!from || !to) return null;
            const x1 = from.x + NODE_W, y1 = from.y + NODE_H / 2, x2 = to.x - 3, y2 = to.y + NODE_H / 2;
            const mid = (x1 + x2) / 2;
            const state = edgeState(from.step.status, to.step.status);
            return (
              <path key={`${a}-${b}`} d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`} fill="none"
                stroke={EDGE_COLOR[state]} strokeWidth={state === "idle" ? 1.5 : 2} markerEnd={`url(#wf-arrow-${state})`}
                strokeDasharray={state === "idle" ? "4 4" : undefined} className={state === "flow" ? "wf-flow" : undefined}
                opacity={to.step.status === "skipped" ? 0.4 : 1} />
            );
          })}
          {[...nodes.values()].map((p) => (
            <Node key={p.step.name} p={p} selected={p.step.name === focus}
              onSelect={() => setPicked(p.step.name === focus ? null : p.step.name)} />
          ))}
        </svg>
      </div>

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-400">
        {(["completed", "running", "pending", "failed", "skipped"] as StepStatus[]).map((k) => {
          const Icon = STYLE[k].icon;
          return (
            <span key={k} className="flex items-center gap-1">
              <Icon size={13} color={k === "pending" ? "#7d88b5" : STYLE[k].stroke} aria-hidden /> {STYLE[k].word} {counts[k] ?? 0}
            </span>
          );
        })}
        <span className="flex items-center gap-1"><Sparkles size={13} color="#c4bdf7" aria-hidden /> uses a language model</span>
        <span className="ml-auto">Click a step for details</span>
      </div>

      {selected && (
        <div className="mt-3 rounded-xl border border-ink-700 bg-ink-900 p-3 text-sm">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="font-semibold">{selected.label}</span>
            <span className="text-xs text-ink-400">
              {STYLE[selected.status].word}
              {selected.duration_s != null && ` · ${selected.duration_s.toFixed(1)} s`}
              {selected.started_at && ` · started ${formatUtc(selected.started_at)}`}
              {selected.model && ` · ${selected.provider_id}/${selected.model}`}
            </span>
          </div>
          {selected.error && <p className="mt-1 text-xs text-down">{selected.error}</p>}
          {selected.warnings.map((w) => <p key={w} className="mt-1 text-xs text-warn">{w}</p>)}
          {!selected.error && !selected.warnings.length && (
            <p className="mt-1 text-xs text-ink-400">
              {selected.status === "pending" ? "Waits for the steps that feed into it." :
                selected.status === "skipped" ? "Not applicable to this instrument or research mode." :
                  selected.status === "running" ? "Working…" : "No warnings."}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
