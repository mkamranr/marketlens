import { ArrowDownRight, ArrowRight, ArrowUpRight, CircleHelp, ExternalLink } from "lucide-react";
import { useState } from "react";
import { formatCompact, formatMoney, formatNumber, formatPct, formatPrice, formatUtc, TREND_LABELS } from "../lib/format";
import type { ContextAssessment, Finding, OnChainMetric, Outlook, OutlookLabel, Report, ReportForecast } from "../services/api";
import { StatusTag } from "./Forecasts";
import { stanceTone, Tag } from "./research";
import { InfoTip, Segmented } from "./ui";

/** Outlook labels always pair colour with an icon and text. */
const LABEL_STYLE: Record<OutlookLabel, { cls: string; Icon: typeof ArrowUpRight }> = {
  strong_bullish: { cls: "border-up/50 bg-up/15 text-up", Icon: ArrowUpRight },
  bullish: { cls: "border-up/40 bg-up/10 text-up", Icon: ArrowUpRight },
  neutral: { cls: "border-ink-500 bg-ink-700 text-slate-200", Icon: ArrowRight },
  bearish: { cls: "border-down/40 bg-down/10 text-down", Icon: ArrowDownRight },
  strong_bearish: { cls: "border-down/50 bg-down/15 text-down", Icon: ArrowDownRight },
  insufficient_evidence: { cls: "border-warn/40 bg-warn/10 text-warn", Icon: CircleHelp },
};

const COMPONENT_LABELS: Record<string, string> = {
  trend: "Trend", forecast: "Validated forecast", historical_analogues: "Historical analogues", news: "Material news",
  downside_risk: "Downside risk",
};

const signed = (n: number) => (n > 0 ? `+${n}` : `${n}`);

export function OutlookBadge({ label, text }: { label: OutlookLabel; text: string }) {
  const { cls, Icon } = LABEL_STYLE[label] ?? LABEL_STYLE.insufficient_evidence;
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1 text-sm font-semibold ${cls}`}>
      <Icon size={16} aria-hidden />{text}
    </span>
  );
}

function Tile({ label, value, help, sub }: { label: string; value: React.ReactNode; help: string; sub?: string }) {
  return (
    <div className="rounded-xl bg-ink-900 p-3">
      <p className="flex items-center gap-1 text-xs text-ink-400">{label} <InfoTip label={label} text={help} /></p>
      <div className="mt-1 whitespace-nowrap text-base font-semibold tabular-nums">{value}</div>
      {sub && <p className="mt-0.5 text-[11px] text-ink-400">{sub}</p>}
    </div>
  );
}

/** Spec §8.4: probability, interval, evidence quality, calibration and completeness shown separately. */
export function OutlookPanel({ report }: { report: Report }) {
  const outlooks = report.outlooks ?? [];
  const [horizon, setHorizon] = useState(outlooks[0]?.horizon ?? "");
  const o: Outlook | undefined = outlooks.find((x) => x.horizon === horizon) ?? outlooks[0];
  if (!o) return <p className="text-sm text-ink-400">No outlook was produced for this run.</p>;
  const f: ReportForecast | undefined = report.forecasts?.forecasts?.find((x) => x.horizon === o.horizon && x.is_primary);
  const c = report.completeness;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <OutlookBadge label={o.label} text={o.label_text} />
          <span className="text-sm text-ink-300">Horizon {o.horizon}</span>
          {o.label === "insufficient_evidence" && o.rule_label !== "insufficient_evidence" && (
            <span className="text-xs text-ink-400">(the rules alone would give “{o.rule_label.replace("_", " ")}”; withheld)</span>
          )}
        </div>
        {outlooks.length > 1 && (
          <Segmented label="Outlook horizon" value={o.horizon} onChange={setHorizon}
            options={outlooks.map((x) => ({ value: x.horizon, label: x.horizon }))} />
        )}
      </div>
      {o.withheld_reason && <p className="text-sm text-warn">Label withheld: {o.withheld_reason}.</p>}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Tile label="P(return > 0)" value={f ? `${(f.probability_positive * 100).toFixed(0)}%` : "—"}
          help="Primary model's probability of a positive return over the horizon. Not a confidence score." />
        <Tile label="80% range" value={f ? `${formatPct(f.lower_interval, 1)} … ${formatPct(f.upper_interval, 1)}` : "—"}
          help="10th to 90th percentile of the forecast return." />
        <Tile label="Evidence quality" value={<span className="capitalize">{o.evidence_quality.level}</span>}
          help="Rule-based: low when data is synthetic or stale, validation failed, or fewer than 2 directional components were scored." />
        <Tile label="Model calibration" value={f ? <StatusTag status={f.calibration_status} /> : "—"}
          help="Whether the primary forecast model beat the random-walk baseline out of sample." />
        <Tile label="Completeness" value={c ? `${c.completed} / ${c.applicable}` : "—"}
          help="Research steps completed out of those that apply to this instrument and mode." sub="steps completed" />
      </div>
      <div className="grid gap-4 lg:grid-cols-[3fr_2fr]">
        <table className="w-full text-sm">
          <caption className="mb-1 text-left text-xs font-medium uppercase tracking-wide text-ink-400">Rule components</caption>
          <thead><tr className="text-left text-xs text-ink-400">
            <th className="pb-1 font-medium">Component</th><th className="pb-1 text-right font-medium">Score</th>
            <th className="pb-1 pl-4 font-medium">Basis</th></tr></thead>
          <tbody>
            {o.components.map((x) => (
              <tr key={x.component} className="border-t border-ink-700 align-top">
                <td className="whitespace-nowrap py-1.5">{COMPONENT_LABELS[x.component] ?? x.component}</td>
                <td className="text-right font-semibold tabular-nums">{x.available ? signed(x.score!) : <span className="text-ink-400">n/a</span>}</td>
                <td className="py-1.5 pl-4 text-xs text-ink-300">{x.detail}</td>
              </tr>
            ))}
            <tr className="border-t border-ink-600">
              <td className="py-1.5 font-semibold">Total</td>
              <td className="text-right font-semibold tabular-nums">{signed(o.score_total)}</td>
              <td className="pl-4 text-xs text-ink-300">
                {o.conflicting_evidence ? "Strong evidence on both sides: label moved one step toward neutral." : "No strong conflict."}
                {o.contrarian_challenges > 0 && ` ${o.contrarian_challenges} contrarian challenge(s) below.`}
              </td>
            </tr>
          </tbody>
        </table>
        <div className="text-xs text-ink-400">
          <p className="mb-1 font-medium uppercase tracking-wide">Evidence quality</p>
          <ul className="list-disc space-y-0.5 pl-4">{o.evidence_quality.reasons.map((r) => <li key={r}>{r}</li>)}</ul>
          {report.outlook_rules && (
            <details className="mt-3">
              <summary className="cursor-pointer text-ink-300">How the label is decided</summary>
              <ul className="mt-1 list-disc space-y-0.5 pl-4">{report.outlook_rules.map((r) => <li key={r}>{r}</li>)}</ul>
            </details>
          )}
        </div>
      </div>
      <p className="text-xs text-ink-400">
        An outlook is not a buy or sell instruction. The label comes from fixed rules over code-calculated evidence; the language model only explains it.
      </p>
    </div>
  );
}

function FindingList({ items, empty, collapsed }: { items: Finding[]; empty: string; collapsed?: boolean }) {
  if (!items.length) return <p className="text-sm text-ink-400">{empty}</p>;
  if (collapsed) {
    return (
      <details className="text-xs">
        <summary className="cursor-pointer text-ink-400">Underlying findings ({items.length})</summary>
        <div className="mt-2"><FindingList items={items} empty={empty} /></div>
      </details>
    );
  }
  return (
    <ul className="space-y-1.5 text-sm">
      {items.map((f) => (
        <li key={f.id} className="flex gap-2">
          <span className="shrink-0 font-mono text-[11px] text-ink-400">{f.id}</span>
          <span>{f.statement} <span className="text-[11px] text-ink-400">· {f.source.replace("_", " ")}</span></span>
        </li>
      ))}
    </ul>
  );
}

export function BullBear({ s }: { s: NonNullable<Report["summary"]> }) {
  const n = s.narrative;
  return (
    <div className="space-y-4">
      {n ? <p className="text-sm leading-relaxed text-slate-200">{n.executive_summary}</p>
        : <p className="text-sm text-ink-400">No written summary ({s.skipped_reason ?? s.status}). The findings below are code-built.</p>}
      <div className="grid gap-6 md:grid-cols-2">
        <div>
          <h4 className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-up"><ArrowUpRight size={16} aria-hidden /> Why the outlook could be bullish</h4>
          {n && n.why_bullish.length > 0 && <ul className="mb-3 list-disc space-y-1 pl-5 text-sm">{n.why_bullish.map((x) => <li key={x}>{x}</li>)}</ul>}
          <FindingList items={s.bullish_findings} empty="No bullish findings." collapsed={!!n && n.why_bullish.length > 0} />
        </div>
        <div>
          <h4 className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-down"><ArrowDownRight size={16} aria-hidden /> Why the outlook could be bearish</h4>
          {n && n.why_bearish.length > 0 && <ul className="mb-3 list-disc space-y-1 pl-5 text-sm">{n.why_bearish.map((x) => <li key={x}>{x}</li>)}</ul>}
          <FindingList items={s.bearish_findings} empty="No bearish findings." collapsed={!!n && n.why_bearish.length > 0} />
        </div>
      </div>
      {n && n.unverified_numbers.length > 0 && (
        <p className="text-xs text-warn">The summary mentions numbers not found in the findings: {n.unverified_numbers.join(", ")}.</p>
      )}
      {s.model && <p className="text-[11px] text-ink-400">Written by {s.provider_id}/{s.model}.</p>}
    </div>
  );
}

function skipped(sec: { status: string; skipped_reason?: string | null } | undefined, what: string) {
  if (!sec) return `${what} not available in this report version.`;
  if (sec.status === "skipped") return `${what} skipped: ${sec.skipped_reason ?? "not applicable"}.`;
  return `${what} ${sec.status}.`;
}

export function Analogues({ h }: { h: NonNullable<Report["historical_patterns"]> }) {
  const rows = Object.entries(h.by_horizon ?? {});
  if (!rows.length) return <p className="text-sm text-ink-400">{skipped(h, "Historical analogues")}</p>;
  const method = rows.find(([, a]) => a.methodology)?.[1];
  return (
    <div className="space-y-3">
      {method?.regime && (
        <p className="text-sm">Current regime: price <strong>{method.regime.trend.replace("_", " ")}</strong> 50/200-day averages,
          RSI <strong>{method.regime.rsi}</strong>, volatility <strong>{method.regime.volatility}</strong></p>
      )}
      <div className="overflow-x-auto">
        <table className="w-full whitespace-nowrap text-sm">
          <thead><tr className="text-left text-xs text-ink-400">
            <th className="pb-1 font-medium">Horizon</th>
            <th className="pb-1 pl-3 text-right font-medium" title="Past sessions in the same regime (non-overlapping)">Cases</th>
            <th className="pb-1 pl-3 text-right font-medium" title="Share of cases followed by a rise">Rose</th>
            <th className="pb-1 pl-3 text-right font-medium" title="Share of all windows followed by a rise">All rose</th>
            <th className="pb-1 pl-3 text-right font-medium">Median</th>
            <th className="pb-1 pl-3 text-right font-medium">10th–90th</th>
            <th className="pb-1 pl-3 font-medium">Scored</th></tr></thead>
          <tbody>
            {rows.map(([hz, a]) => a.available && a.analogues && a.analogues.n > 0 ? (
              <tr key={hz} className="border-t border-ink-700">
                <td className="py-1.5">{hz}</td>
                <td className="pl-3 text-right tabular-nums">{a.analogues.n}</td>
                <td className="pl-3 text-right tabular-nums">{formatPct(a.analogues.pct_positive, 0).replace("+", "")}</td>
                <td className="pl-3 text-right tabular-nums">{formatPct(a.all_windows?.pct_positive, 0).replace("+", "")}</td>
                <td className="pl-3 text-right tabular-nums">{formatPct(a.analogues.median, 1)}</td>
                <td className="pl-3 text-right tabular-nums">{formatPct(a.analogues.q10, 1)} … {formatPct(a.analogues.q90, 1)}</td>
                <td className="pl-3">{a.sufficient ? <Tag tone="up">yes</Tag> : <Tag tone="warn">too few</Tag>}</td>
              </tr>
            ) : (
              <tr key={hz} className="border-t border-ink-700"><td className="py-1.5">{hz}</td>
                <td colSpan={6} className="text-xs text-ink-400">{a.reason ?? "no analogues in the same regime"}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      {method && <p className="text-xs text-ink-400">{method.methodology}</p>}
      {method?.limitations && <ul className="list-disc pl-5 text-xs text-ink-400">{method.limitations.map((l) => <li key={l}>{l}</li>)}</ul>}
    </div>
  );
}

const METRIC_LABELS: Record<string, [string, "pct" | "num" | "money"]> = {
  market_cap: ["Market cap", "money"], pe_ratio: ["P/E (trailing)", "num"], forward_pe: ["P/E (forward)", "num"],
  price_to_sales: ["Price / sales", "num"], price_to_book: ["Price / book", "num"], ev_to_ebitda: ["EV / EBITDA", "num"],
  profit_margin: ["Profit margin", "pct"], operating_margin: ["Operating margin", "pct"], return_on_equity: ["Return on equity", "pct"],
  revenue_growth_yoy: ["Revenue growth (YoY)", "pct"], earnings_growth_yoy: ["Earnings growth (YoY)", "pct"],
  eps_ttm: ["EPS (TTM)", "num"], revenue_ttm: ["Revenue (TTM)", "money"], dividend_yield: ["Dividend yield", "pct"],
  revenue_fy: ["Revenue (fiscal year)", "money"], net_income_fy: ["Net income (fiscal year)", "money"],
  eps_fy: ["Diluted EPS (fiscal year)", "num"],
  payout_ratio: ["Payout ratio", "pct"], beta: ["Beta", "num"],
};

function metric(key: string, v: number) {
  const kind = METRIC_LABELS[key]?.[1] ?? "num";
  return kind === "pct" ? formatPct(v, 1).replace(/^\+/, "") : kind === "money" ? formatCompact(v) : formatNumber(v, 2);
}

export function Fundamentals({ f }: { f: NonNullable<Report["fundamentals"]> }) {
  const d = f.data;
  if (!d || !d.available || !d.metrics) return <p className="text-sm text-ink-400">{d?.reason ? `Not available: ${d.reason.replace(/^unavailable: /, "")}.` : skipped(f, "Fundamental analysis")}</p>;
  const a = f.assessment;
  const tone = { supportive: "up", concerning: "down", neutral: "neutral" } as const;
  return (
    <div className="space-y-4">
      {a && <p className="text-sm leading-relaxed text-slate-200">{a.summary}</p>}
      {a && a.observations.length > 0 && (
        <ul className="space-y-2">
          {a.observations.map((o) => (
            <li key={o.metric} className="rounded-lg bg-ink-900 p-3 text-sm">
              <div className="mb-1 flex items-center gap-2">
                <span className="text-xs text-ink-300">{METRIC_LABELS[o.metric]?.[0] ?? o.metric}</span>
                <span className="font-medium tabular-nums">{metric(o.metric, o.value)}</span>
                <Tag tone={tone[o.assessment]}>{o.assessment}</Tag>
              </div>
              <p className="text-ink-300">{o.interpretation}</p>
            </li>
          ))}
        </ul>
      )}
      {a && <p className="text-sm text-ink-300"><span className="text-ink-400">Valuation context:</span> {a.valuation_context}</p>}
      <details className="text-sm">
        <summary className="cursor-pointer text-ink-300">All reported metrics</summary>
        <dl className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-3">
          {Object.entries(d.metrics).map(([k, v]) => (
            <div key={k}><dt className="text-xs text-ink-400">{METRIC_LABELS[k]?.[0] ?? k}</dt><dd className="tabular-nums">{metric(k, v)}</dd></div>
          ))}
        </dl>
      </details>
      <p className="text-[11px] text-ink-400">
        {d.url ? <a href={d.url} target="_blank" rel="noopener noreferrer" className="underline">SEC {d.form ?? "10-K"}</a> : `SEC ${d.form ?? "10-K"}`}
        {" "}fiscal year ended {d.period_end ?? "n/a"} (filed {d.filed ?? "n/a"}) · valuation at the latest close
        {d.price_used != null && ` ${formatNumber(d.price_used, 2)}`} · fetched {formatUtc(d.fetched_at)}
        {d.status === "stale_cache" && " (older cached copy)"}{f.model && ` · assessed by ${f.provider_id}/${f.model}`}
      </p>
    </div>
  );
}

export function ContextFactors({ a, articles, emptyText }: {
  a: ContextAssessment | null | undefined; articles: Map<string, { title: string; url: string | null; publisher: string | null }>;
  emptyText: string;
}) {
  if (!a) return <p className="text-sm text-ink-400">{emptyText}</p>;
  const tone = { supportive: "up", adverse: "down", mixed: "warn", unclear: "neutral" } as const;
  return (
    <div className="space-y-3">
      <p className="text-sm leading-relaxed text-slate-200">{a.summary}</p>
      {a.factors.map((f, i) => (
        <div key={i} className="rounded-lg bg-ink-900 p-3 text-sm">
          <div className="mb-1 flex flex-wrap items-center gap-2">
            <span className="font-medium">{f.factor}</span>
            <Tag>{f.category}</Tag><Tag tone={tone[f.direction]}>{f.direction}</Tag>
          </div>
          <p className="text-ink-300">{f.mechanism}</p>
          <ul className="mt-1.5 space-y-1 text-xs text-ink-400">
            {f.evidence.map((e, j) => {
              const art = e.kind === "article" ? articles.get(e.ref) : undefined;
              return (
                <li key={j}>
                  {e.kind === "data" ? <>Data: <code>{e.ref}</code></> : art ? (
                    <>{art.url ? <a href={art.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 underline">{art.title}<ExternalLink size={11} aria-hidden /></a> : art.title}
                      {art.publisher && ` · ${art.publisher}`}</>
                  ) : <>Article {e.ref}</>}
                  {e.excerpt && <blockquote className="mt-0.5 border-l-2 border-ink-600 pl-2 italic text-ink-300">“{e.excerpt}”</blockquote>}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {a.removed_factors.length > 0 && <p className="text-xs text-warn">{a.removed_factors.length} factor(s) removed: evidence missing or quote not found.</p>}
    </div>
  );
}

export function MacroTable({ m }: { m: NonNullable<NonNullable<Report["macro"]>["macro"]> }) {
  if (!m.series.length) return null;
  return (
    <div className="overflow-x-auto">
      <table className="w-full whitespace-nowrap text-sm">
        <thead><tr className="text-left text-xs text-ink-400">
          <th className="pb-1 font-medium">Series</th><th className="pb-1 text-right font-medium">Latest</th>
          <th className="pb-1 text-right font-medium">3 months ago</th><th className="pb-1 text-right font-medium">12 months ago</th>
          <th className="pb-1 pl-3 font-medium">As of</th></tr></thead>
        <tbody>
          {m.series.map((s) => (
            <tr key={s.id} className="border-t border-ink-700">
              <td className="py-1.5">{s.label}</td>
              <td className="text-right tabular-nums">{formatNumber(s.value, 2)}{s.unit === "%" ? "%" : ""}</td>
              <td className="text-right tabular-nums">{s.three_months_earlier != null ? `${formatNumber(s.three_months_earlier, 2)}${s.unit === "%" ? "%" : ""}` : "—"}</td>
              <td className="text-right tabular-nums">{s.twelve_months_earlier != null ? `${formatNumber(s.twelve_months_earlier, 2)}${s.unit === "%" ? "%" : ""}` : "—"}</td>
              <td className="pl-3 text-xs text-ink-400">{s.date}{s.status === "stale_cache" && " (cached)"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {m.region_note && <p className="mt-1 text-[11px] text-ink-400">{m.region_note} Source: Alpha Vantage.</p>}
    </div>
  );
}

export function Correlation({ c }: { c: NonNullable<Report["correlation"]> }) {
  const rows = c.benchmarks ?? [];
  if (!rows.length) return <p className="text-sm text-ink-400">{c.status === "completed" ? "No comparable benchmark data." : skipped(c, "Correlation")}</p>;
  return (
    <div className="space-y-2">
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-ink-400">
          <th className="pb-1 font-medium">Benchmark</th><th className="pb-1 text-right font-medium">Correlation</th>
          <th className="pb-1 text-right font-medium">Beta</th><th className="pb-1 text-right font-medium">Sessions</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.benchmark} className="border-t border-ink-700">
              <td className="py-1.5">{r.benchmark} <span className="text-xs text-ink-400">{r.name}</span></td>
              <td className="text-right tabular-nums">{formatNumber(r.correlation, 2)}</td>
              <td className="text-right tabular-nums">{r.beta != null ? formatNumber(r.beta, 2) : "—"}</td>
              <td className="text-right tabular-nums">{r.sessions}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {c.methodology && <p className="text-xs text-ink-400">{c.methodology} Period {rows[0].from} to {rows[0].to}.</p>}
    </div>
  );
}

export function EventStudyView({ e }: { e: NonNullable<Report["event_study"]> }) {
  const s = e.study;
  if (!s) return <p className="text-sm text-ink-400">{skipped(e, "Event study")}</p>;
  const pct = (v: number | undefined) => (v == null ? "—" : formatPct(v, 2));
  return (
    <div className="space-y-2">
      {!s.available && <p className="text-sm text-warn">{s.reason}; shown for reference only.</p>}
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-ink-400">
          <th className="pb-1 font-medium">Window (sessions)</th><th className="pb-1 text-right font-medium">Events</th>
          <th className="pb-1 text-right font-medium">Mean CAR</th><th className="pb-1 text-right font-medium">Median</th>
          <th className="pb-1 text-right font-medium">Positive</th><th className="pb-1 text-right font-medium">t-stat</th></tr></thead>
        <tbody>
          {Object.entries(s.windows).map(([w, r]) => (
            <tr key={w} className="border-t border-ink-700">
              <td className="py-1.5">{w}</td><td className="text-right tabular-nums">{r.n}</td>
              <td className="text-right tabular-nums">{pct(r.mean)}</td><td className="text-right tabular-nums">{pct(r.median)}</td>
              <td className="text-right tabular-nums">{r.pct_positive != null ? Math.round(r.pct_positive * 100) + "%" : "—"}</td>
              <td className="text-right tabular-nums">{r.t_stat != null ? formatNumber(r.t_stat, 1) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {s.events.length > 0 && (
        <details className="text-xs text-ink-300">
          <summary className="cursor-pointer text-ink-400">Events used ({s.events.length})</summary>
          <ul className="mt-1 space-y-0.5">
            {s.events.map((ev) => (
              <li key={ev.accession} className="tabular-nums">{ev.form} filed {ev.filed} (event day {ev.event_day}):
                {" "}{formatPct(ev.car["[-1,+1]"], 2)} over [-1,+1], beta {formatNumber(ev.beta, 2)}</li>
            ))}
          </ul>
        </details>
      )}
      <p className="text-xs text-ink-400">{s.methodology} Benchmark: {e.benchmark}. Describes past reactions; not scored and not a forecast.</p>
    </div>
  );
}

function onchainValue(m: OnChainMetric): string {
  if (m.unit === "USD") return "$" + formatNumber(m.value / 1e9, 1) + "B";
  if (m.unit === "fraction") return formatPct(m.value, 1);
  return formatNumber(m.value, m.value >= 100 ? 0 : 1) + " " + m.unit;
}

export function OnChain({ o }: { o: NonNullable<Report["onchain"]> }) {
  const rows = o.metrics ?? [];
  if (!rows.length) return <p className="text-sm text-ink-400">{skipped(o, "On-chain analysis")}</p>;
  return (
    <div className="space-y-2">
      <table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-ink-400">
          <th className="pb-1 font-medium">{o.chain} metric</th><th className="pb-1 text-right font-medium">Value</th>
          <th className="pb-1 text-right font-medium">30-day change</th><th className="pb-1 pl-3 font-medium">Reading</th>
          <th className="pb-1 pl-3 font-medium">Source</th></tr></thead>
        <tbody>
          {rows.map((m) => (
            <tr key={m.id} className="border-t border-ink-700">
              <td className="py-1.5">{m.label}</td>
              <td className="text-right tabular-nums">{onchainValue(m)}</td>
              <td className="text-right tabular-nums">{m.change_30d != null ? formatPct(m.change_30d, 1) : "—"}</td>
              <td className="pl-3"><Tag tone={stanceTone(m.stance)}>{m.stance === "bullish" ? "supportive" : m.stance === "bearish" ? "adverse" : "context"}</Tag></td>
              <td className="pl-3 text-xs text-ink-400"><a href={m.url} target="_blank" rel="noreferrer" className="underline">{m.provider}</a>
                {" "}{m.as_of}{m.status === "stale_cache" && " (cached)"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {(o.missing ?? []).length > 0 && <p className="text-xs text-warn">Unavailable: {o.missing!.join("; ")}.</p>}
      {o.methodology && <p className="text-xs text-ink-400">{o.methodology}</p>}
    </div>
  );
}

export function Risk({ r }: { r: NonNullable<Report["risk"]> }) {
  const m = r.metrics;
  if (!m) return <p className="text-sm text-ink-400">Risk assessment {r.status ?? "unavailable"}.</p>;
  const pct = (v: number | null | undefined) => (v == null ? "—" : formatPct(v, 1).replace(/^\+/, ""));
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile label="Volatility 20d" value={pct(m.volatility_20d)} help="Annualized standard deviation of daily log returns, last 20 sessions."
          sub={m.volatility_percentile_1y != null ? `${(m.volatility_percentile_1y * 100).toFixed(0)}th percentile of the past year` : undefined} />
        <Tile label="From 1-year high" value={pct(m.current_drawdown_from_1y_high)} help="Last close relative to the highest close of the past year." />
        <Tile label="Max drawdown 1y" value={pct(m.drawdown_1y.max_drawdown)} help="Largest peak-to-trough fall in closing prices over the past year."
          sub={`${m.drawdown_1y.peak_date} → ${m.drawdown_1y.trough_date}`} />
        <Tile label="1-day VaR 95%" value={m.var95_1d != null ? pct(m.var95_1d) : "—"}
          help="Historical: on 1 day in 20 over the past two years, the loss was at least this large. ES is the average loss on those days."
          sub={m.es95_1d != null ? `expected shortfall ${pct(m.es95_1d)}` : undefined} />
      </div>
      {(r.flags ?? []).length > 0 && (
        <ul className="space-y-1 text-sm text-warn">{r.flags!.map((f) => <li key={f.flag}>⚠ {f.detail}</li>)}</ul>
      )}
      <p className="text-xs text-ink-400">
        Worst day in the past year {pct(m.worst_day_1y)}
        {m.avg_dollar_volume_20d != null && ` · average traded value ${formatCompact(m.avg_dollar_volume_20d)} per day (20 sessions)`}
        {r.trend && ` · trend regime ${TREND_LABELS[r.trend] ?? r.trend}`}
      </p>
      {(r.general ?? []).length > 0 && <ul className="list-disc space-y-0.5 pl-5 text-sm text-ink-300">{r.general!.map((g) => <li key={g}>{g}</li>)}</ul>}
    </div>
  );
}

export function Zones({ zones, currency }: { zones: NonNullable<Report["zones"]>; currency: string }) {
  if (!zones.length) return <p className="text-sm text-ink-400">No zones could be derived (too little history).</p>;
  return (
    <div className="space-y-2">
      <ul className="space-y-2">
        {zones.map((z) => (
          <li key={z.kind} className="rounded-lg bg-ink-900 p-3 text-sm">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="font-medium capitalize">{z.kind.replace(/_/g, " ")}</span>
              <span className="tabular-nums">{formatPrice(z.low, currency)} – {formatMoney(z.high, currency)}</span>
            </div>
            <p className="mt-1 text-xs text-ink-300">{z.methodology}. Invalidation: {z.invalidation}. Uncertainty: {z.uncertainty}.</p>
            <p className="mt-0.5 text-[11px] text-ink-400">as of {formatUtc(z.as_of)}</p>
          </li>
        ))}
      </ul>
      <p className="text-xs text-ink-400">Analytical zones, not price targets or entry/exit instructions.</p>
    </div>
  );
}

export function Contrarian({ c, findings }: { c: NonNullable<Report["contrarian"]>; findings: Finding[] }) {
  const r = c.review;
  if (!r) return <p className="text-sm text-ink-400">{skipped(c, "Contrarian review")}</p>;
  const byId = new Map(findings.map((f) => [f.id, f]));
  return (
    <div className="space-y-3">
      <p className="text-sm leading-relaxed text-slate-200">{r.summary}</p>
      {r.challenges.map((ch, i) => (
        <div key={i} className="rounded-lg bg-ink-900 p-3 text-sm">
          <p className="text-xs text-ink-400">Challenges <span className="font-mono">{ch.target_finding_id}</span>: {byId.get(ch.target_finding_id)?.statement}</p>
          <p className="mt-1">{ch.counter_argument}</p>
          <p className="mt-1 text-xs text-ink-400">Based on {ch.evidence_finding_ids.map((id) => (
            <span key={id} className="mr-1 font-mono" title={byId.get(id)?.statement}>{id}</span>))}
            · would change with: {ch.what_would_change_view}</p>
        </div>
      ))}
      {r.unsupported_assumptions.length > 0 && (
        <div><p className="text-xs font-medium uppercase tracking-wide text-ink-400">Unsupported assumptions</p>
          <ul className="list-disc pl-5 text-sm text-ink-300">{r.unsupported_assumptions.map((u) => <li key={u}>{u}</li>)}</ul></div>
      )}
      {r.possibly_priced_in.length > 0 && <p className="text-xs text-ink-400">Possibly priced in: {r.possibly_priced_in.join(", ")}</p>}
      {c.model && <p className="text-[11px] text-ink-400">Reviewed by {c.provider_id}/{c.model}.</p>}
    </div>
  );
}

export function AllFindings({ findings }: { findings: Finding[] }) {
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-ink-300">All {findings.length} findings</summary>
      <ul className="mt-2 space-y-1">
        {findings.map((f) => (
          <li key={f.id} className="flex gap-2">
            <span className="w-8 shrink-0 font-mono text-[11px] text-ink-400">{f.id}</span>
            <Tag tone={stanceTone(f.stance)}>{f.stance}</Tag>
            <span className="text-ink-300">{f.statement}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
