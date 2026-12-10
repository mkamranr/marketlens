import { useMutation, useQuery } from "@tanstack/react-query";
import { ExternalLink, TriangleAlert } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { HORIZON_ORDER, IntervalPlot, modelColor, modelLabel, StatusTag } from "../components/Forecasts";
import { useAuth } from "../components/Auth";
import { AllFindings, Analogues, BullBear, ContextFactors, Contrarian, Correlation, EventStudyView, Fundamentals, MacroTable, OnChain, OutlookPanel, Risk, Zones } from "../components/ReportSections";
import { RunStatusBadge, stanceTone, StepIcon, Tag } from "../components/research";
import { Card, ErrorState, FreshnessBadge, InfoTip, Loading } from "../components/ui";
import { WorkflowChart } from "../components/Workflow";
import { formatNumber, formatMoney, formatPct, formatUtc, priceUnit, TREND_LABELS } from "../lib/format";
import { research, type Progress, type Report } from "../services/api";

const ACTIVE = new Set(["queued", "running"]);

function Timeline({ progress }: { progress: Progress }) {
  return (
    <ol className="space-y-3" aria-label="Research progress">
      {progress.steps.map((s) => (
        <li key={s.name} className="flex gap-3">
          <StepIcon status={s.status} />
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="text-sm font-medium">{s.label}</span>
              <span className="text-xs text-ink-400">
                {s.status}{s.duration_s != null && ` · ${s.duration_s.toFixed(1)} s`}
                {s.model && ` · ${s.provider_id}/${s.model}`}
              </span>
            </div>
            {s.error && <p className="mt-1 text-xs text-down">{s.error}</p>}
            {s.warnings.map((w) => <p key={w} className="mt-1 text-xs text-warn">{w}</p>)}
          </div>
        </li>
      ))}
    </ol>
  );
}

function Technical({ t }: { t: Report["technical"] }) {
  if (!t.calculated) return <p className="text-sm text-ink-400">Technical analysis {t.status}.</p>;
  const e = t.explanation;
  return (
    <div className="space-y-4">
      <p className="flex items-center gap-2 text-sm">
        Trend regime (calculated): <strong>{TREND_LABELS[t.calculated.trend] ?? t.calculated.trend}</strong>
        <InfoTip label="trend regime" text={t.calculated.trend_methodology} />
        <span className="text-xs text-ink-400">as of {formatUtc(t.calculated.as_of)}</span>
      </p>
      {e ? (
        <>
          <p className="text-sm leading-relaxed text-slate-200">{e.summary}</p>
          <ul className="space-y-2">
            {e.observations.map((o, i) => (
              <li key={i} className="rounded-lg bg-ink-900 p-3 text-sm">
                <div className="mb-1 flex items-center gap-2">
                  <code className="text-xs text-ink-300">{o.indicator}</code>
                  <span className="font-medium tabular-nums">{formatNumber(o.value, 4)}</span>
                  <Tag tone={stanceTone(o.stance)}>{o.stance}</Tag>
                </div>
                <p className="text-ink-300">{o.interpretation}</p>
              </li>
            ))}
          </ul>
          {e.rejected_observations.length > 0 && (
            <p className="text-xs text-warn">
              {e.rejected_observations.length} LLM statement(s) rejected because their values did not match the calculation.
            </p>
          )}
          {e.limitations.length > 0 && (
            <ul className="list-disc pl-5 text-xs text-ink-400">{e.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
          )}
          <p className="text-[11px] text-ink-400">Explained by {t.provider_id}/{t.model}. Values are from code, not the LLM.</p>
        </>
      ) : (
        <p className="text-sm text-warn">No explanation available ({t.status}). Calculated values are still valid.</p>
      )}
      <details className="text-sm">
        <summary className="cursor-pointer text-ink-300">All calculated indicators</summary>
        <dl className="mt-2 grid grid-cols-2 gap-2 sm:grid-cols-4">
          {Object.entries(t.calculated.indicators).map(([k, v]) => (
            <div key={k}><dt className="text-xs text-ink-400">{k}</dt><dd className="tabular-nums">{formatNumber(v, 4)}</dd></div>
          ))}
        </dl>
      </details>
    </div>
  );
}

function News({ n }: { n: Report["news"] }) {
  const articles = new Map((n.articles ?? []).map((a) => [a.id, a]));
  if (!n.analysis) {
    return <p className="text-sm text-ink-400">{n.status === "skipped" ? "News analysis is disabled." : articles.size ? `News analysis ${n.status}.` : "No linked news found."}</p>;
  }
  return (
    <div className="space-y-4">
      <p className="text-sm leading-relaxed text-slate-200">{n.analysis.overall_summary}</p>
      {n.analysis.items.map((item) => {
        const a = articles.get(item.article_id);
        if (!a) return null;
        return (
          <article key={item.article_id} className={`rounded-xl border border-ink-700 p-4 ${item.relevant ? "" : "opacity-60"}`}>
            <header className="mb-2">
              <h4 className="text-sm font-semibold">
                {a.url ? <a href={a.url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 hover:underline">{a.title}<ExternalLink size={12} aria-hidden /></a> : a.title}
              </h4>
              <p className="mt-0.5 text-xs text-ink-400">
                {a.publisher ?? "Unknown publisher"} · published {formatUtc(a.published_at)} · source tier: {a.trust_tier}
              </p>
            </header>
            <div className="mb-2 flex flex-wrap gap-1.5">
              <Tag tone={stanceTone(item.impact)}>impact: {item.impact}</Tag>
              <Tag>materiality: {item.materiality}</Tag>
              <Tag>horizon: {item.impact_horizon}</Tag>
              <Tag tone={item.confirmed_fact ? "neutral" : "warn"}>{item.confirmed_fact ? "confirmed report" : "opinion / speculation"}</Tag>
              <Tag>priced in: {item.priced_in}</Tag>
              {!item.relevant && <Tag>not relevant</Tag>}
            </div>
            {item.claims.map((c, i) => (
              <div key={i} className="mt-2 text-sm">
                <p>{c.claim}</p>
                <blockquote className="mt-1 border-l-2 border-ink-600 pl-3 text-xs italic text-ink-300">“{c.supporting_excerpt}”</blockquote>
              </div>
            ))}
            {item.unsupported_claims.length > 0 && (
              <p className="mt-2 text-xs text-warn">{item.unsupported_claims.length} claim(s) removed: quote not found in the source.</p>
            )}
          </article>
        );
      })}
      <p className="text-[11px] text-ink-400">Assessed by {n.provider_id}/{n.model}. Sentiment is not a trading signal.</p>
    </div>
  );
}

function Forecasts({ f, instrumentId }: { f: NonNullable<Report["forecasts"]>; instrumentId: string }) {
  const rows = (f.forecasts ?? []).filter((x) => x.is_primary)
    .sort((a, b) => HORIZON_ORDER.indexOf(a.horizon) - HORIZON_ORDER.indexOf(b.horizon));
  if (!rows.length) return <p className="text-sm text-ink-400">Quantitative forecasts {f.status}.</p>;
  return (
    <div className="grid gap-6 xl:grid-cols-[3fr_2fr]">
      <table className="w-full whitespace-nowrap text-sm">
        <thead><tr className="text-left text-xs text-ink-400">
          <th className="pb-1 font-medium">Horizon</th><th className="pb-1 font-medium">Model</th>
          <th className="pb-1 text-right font-medium">Median</th><th className="pb-1 text-right font-medium">80% range</th>
          <th className="pb-1 text-right font-medium">P(&gt;0)</th><th className="pb-1 pl-3 font-medium">Status</th></tr></thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id} className="border-t border-ink-700">
              <td className="py-1.5">{r.horizon}<span className="block text-[11px] text-ink-400">to {r.target_date}</span></td>
              <td><span className="flex items-center gap-1.5">
                <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: modelColor(r.model_id) }} aria-hidden />
                {modelLabel(r.model_id)}</span></td>
              <td className="text-right tabular-nums">{formatPct(r.median_return, 1)}</td>
              <td className="pl-2 text-right tabular-nums">{formatPct(r.lower_interval, 1)} … {formatPct(r.upper_interval, 1)}</td>
              <td className="pl-2 text-right tabular-nums">{(r.probability_positive * 100).toFixed(0)}%</td>
              <td className="pl-3"><StatusTag status={r.calibration_status} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      <div>
        <IntervalPlot rows={rows} />
        <p className="mt-3 text-xs text-ink-400">
          Primary model per horizon (validated, otherwise the random-walk baseline), from data through {formatUtc(rows[0].as_of)}.
          {" "}<Link to={`/instruments/${instrumentId}`} className="underline">All models on the instrument page</Link> ·
          {" "}<Link to="/forecast-performance" className="underline">out-of-sample performance</Link>.
        </p>
      </div>
    </div>
  );
}

function ReportView({ report }: { report: Report }) {
  const v2 = (report.schema_version ?? 1) >= 2;
  const articles = new Map([...(report.news.articles ?? []), ...(report.macro?.articles ?? []),
    ...(report.sector?.articles ?? [])].map((a) => [a.id, a]));
  const findings = report.findings ?? [];
  return (
    <div className="space-y-6">
      {(report.warnings.length > 0 || report.missing_data.length > 0) && (
        <Card title={<span className="flex items-center gap-2"><TriangleAlert size={18} className="text-warn" aria-hidden /> Data freshness, warnings & missing information</span>}>
          <ul className="list-disc space-y-1 pl-5 text-sm text-warn">{report.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
          <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-ink-300">{report.missing_data.map((m) => <li key={m}>{m}</li>)}</ul>
        </Card>
      )}
      {v2 && <Card title="Outlook"><OutlookPanel report={report} /></Card>}
      {report.forecasts && (
        <Card title="Forecast distribution"><Forecasts f={report.forecasts} instrumentId={report.instrument.id} /></Card>
      )}
      {report.summary && <Card title="Bullish and bearish case"><BullBear s={report.summary} /></Card>}
      {report.historical_patterns && <Card title="Historical patterns"><Analogues h={report.historical_patterns} /></Card>}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Technical analysis"><Technical t={report.technical} /></Card>
        {report.fundamentals && <Card title="Fundamental analysis"><Fundamentals f={report.fundamentals} /></Card>}
      </div>
      <Card title={`News & events (${report.evidence_summary.total} evidence items)`}><News n={report.news} /></Card>
      {v2 && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card title="Macroeconomic & geopolitical factors">
            <div className="space-y-4">
              {report.macro?.macro && <MacroTable m={report.macro.macro} />}
              <ContextFactors a={report.macro?.assessment} articles={articles}
                emptyText={report.macro?.status === "skipped" ? `Skipped: ${report.macro.skipped_reason}.` : `Macro analysis ${report.macro?.status ?? "unavailable"}.`} />
            </div>
          </Card>
          <Card title="Sector & technology factors">
            <ContextFactors a={report.sector?.assessment} articles={articles}
              emptyText={report.sector?.status === "skipped" ? `Skipped: ${report.sector.skipped_reason}.` : `Sector analysis ${report.sector?.status ?? "unavailable"}.`} />
          </Card>
        </div>
      )}
      {v2 && (
        <div className="grid gap-6 lg:grid-cols-2">
          {report.correlation && <Card title="Correlation & broader market"><Correlation c={report.correlation} /></Card>}
          {report.risk && <Card title="Risk assessment"><Risk r={report.risk} /></Card>}
        </div>
      )}
      {report.event_study && report.instrument.asset_class === "equity" && (
        <Card title="Event study: reactions to past SEC filings"><EventStudyView e={report.event_study} /></Card>
      )}
      {report.onchain && report.instrument.asset_class === "crypto" && (
        <Card title="On-chain activity"><OnChain o={report.onchain} /></Card>
      )}
      {v2 && (
        <div className="grid gap-6 lg:grid-cols-2">
          <Card title="Analytical zones"><Zones zones={report.zones ?? []} currency={priceUnit(report.instrument)} /></Card>
          <Card title="Invalidation & what to monitor">
            <p className="mb-1 text-xs font-medium uppercase tracking-wide text-ink-400">The view would be invalidated by</p>
            <ul className="list-disc space-y-1 pl-5 text-sm">{(report.invalidation ?? []).map((x) => <li key={x}>{x}</li>)}</ul>
            <p className="mb-1 mt-4 text-xs font-medium uppercase tracking-wide text-ink-400">Monitor next</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-ink-300">{(report.monitor ?? []).map((x) => <li key={x}>{x}</li>)}</ul>
          </Card>
        </div>
      )}
      {report.contrarian && (
        <Card title="Contrarian review">
          <div className="space-y-4"><Contrarian c={report.contrarian} findings={findings} />{findings.length > 0 && <AllFindings findings={findings} />}</div>
        </Card>
      )}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card title={<span className="flex items-center gap-2">Validation {report.validation.passed ? <Tag tone="up">passed</Tag> : <Tag tone="down">failed</Tag>}</span>}>
          <ul className="space-y-1.5 text-sm">
            {report.validation.checks.map((c) => (
              <li key={c.check} className="flex items-start justify-between gap-3">
                <span>{c.ok ? "✓" : "✗"} {c.check}{c.severity === "critical" && <span className="ml-1.5 text-[10px] uppercase tracking-wide text-ink-400">critical</span>}</span>
                <span className={`text-right text-xs ${c.ok ? "text-ink-400" : c.severity === "warning" ? "text-warn" : "text-down"}`}>{c.detail}</span>
              </li>
            ))}
          </ul>
        </Card>
        <Card title="Sources, methodology & limitations">
          <ul className="list-disc space-y-1 pl-5 text-sm text-ink-300">{report.methodology.map((m) => <li key={m}>{m}</li>)}</ul>
          <p className="mt-3 text-xs text-ink-400">
            Graph {report.graph_version} · generated {formatUtc(report.generated_at)} ·
            {" "}<Link to="/forecast-performance" className="underline">model performance</Link>
          </p>
        </Card>
      </div>
      <p className="text-xs text-ink-400">{report.disclaimer}</p>
    </div>
  );
}

export function ResearchRun() {
  const { id = "" } = useParams();
  const navigate = useNavigate();
  const progress = useQuery({
    queryKey: ["progress", id],
    queryFn: () => research.progress(id),
    refetchInterval: (q) => (q.state.data && !ACTIVE.has(q.state.data.status) ? false : 1000),
  });
  const done = progress.data && !ACTIVE.has(progress.data.status);
  const report = useQuery({ queryKey: ["report", id], queryFn: () => research.report(id), enabled: !!done });
  const { can } = useAuth();
  const retry = useMutation({ mutationFn: () => research.retry(id), onSuccess: (r) => navigate(`/research/${r.id}`) });

  if (progress.isLoading) return <Loading />;
  if (progress.error) return <ErrorState error={progress.error} />;
  const r = report.data;

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs text-ink-400"><Link to="/research" className="hover:underline">Research</Link> / run {id.slice(0, 8)}</p>
          <h1 className="mt-1 flex items-center gap-3 text-2xl font-semibold">
            {r ? <Link to={`/instruments/${r.instrument.id}`} className="hover:underline">{r.instrument.name} ({r.instrument.symbol})</Link> : "Research run"}
            <RunStatusBadge status={progress.data!.status} />
          </h1>
          {r?.snapshot && (
            <p className="mt-1 flex items-center gap-2 text-sm text-ink-300">
              {formatMoney(r.snapshot.price, priceUnit(r.instrument))} as of {formatUtc(r.snapshot.market_timestamp)}
              <FreshnessBadge status={r.snapshot.freshness_status} />
            </p>
          )}
        </div>
        {done && progress.data!.status !== "completed" && can("analyst") && (
          <button onClick={() => retry.mutate()} disabled={retry.isPending}
            className="rounded-lg border border-ink-600 px-3 py-1.5 text-sm hover:bg-ink-800">Retry run</button>
        )}
      </div>
      <Card title="Agent workflow"><WorkflowChart progress={progress.data!} /></Card>
      <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
        <Card title="Steps"><Timeline progress={progress.data!} /></Card>
        <div>
          {!done ? <Card><Loading label="Research in progress…" /></Card> :
            report.isLoading ? <Loading /> : report.error ? <ErrorState error={report.error} /> : <ReportView report={r!} />}
        </div>
      </div>
    </div>
  );
}
