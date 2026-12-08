import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router-dom";
import { AreaChart } from "../components/Charts";
import { Sparkline } from "../components/Sparkline";
import { modelLabel, StatusTag } from "../components/Forecasts";
import { OutlookBadge } from "../components/ReportSections";
import { Card, Change, ErrorState, FreshnessBadge, Loading, Segmented } from "../components/ui";
import { daysAgoIso, formatCompact, formatPrice, formatUtc, priceUnit } from "../lib/format";
import { api, forecasts, research, type SnapshotItem } from "../services/api";

type Range = "1M" | "3M" | "1Y" | "ALL";
const RANGE_DAYS: Record<Range, number | null> = { "1M": 31, "3M": 92, "1Y": 366, ALL: null };

function QuoteCard({ item }: { item: SnapshotItem }) {
  const { instrument: i, quote: q } = item;
  return (
    <Link to={`/instruments/${i.id}`}
      className="group rounded-2xl border border-ink-700 bg-ink-800/80 p-4 transition hover:border-accent/60">
      <p className="text-xs font-semibold uppercase tracking-wide text-ink-300">{i.symbol}</p>
      <p className="truncate text-[11px] text-ink-400">{i.name}</p>
      <p className="mt-2 text-xl font-semibold tabular-nums">{formatPrice(q.price, priceUnit(i))}</p>
      <div className="mt-1 flex items-end justify-between">
        <Change fraction={q.change_pct} className="text-sm" />
        <Sparkline values={item.sparkline} width={90} height={30} />
      </div>
    </Link>
  );
}

function MarketOverviewChart({ item }: { item: SnapshotItem }) {
  const [range, setRange] = useState<Range>("3M");
  const { data, error, isLoading } = useQuery({
    queryKey: ["history", item.instrument.id, "1d", range],
    queryFn: () => api.history(item.instrument.id, "1d", daysAgoIso(RANGE_DAYS[range])),
  });
  return (
    <Card
      title={<span>Market Overview <span className="ml-1 text-sm font-normal text-ink-400">{item.instrument.name}</span></span>}
      actions={<Segmented label="Chart range" value={range} onChange={setRange}
        options={(["1M", "3M", "1Y", "ALL"] as Range[]).map((r) => ({ value: r, label: r }))} />}
      className="lg:col-span-2">
      <div className="mb-2 flex items-baseline gap-3">
        <span className="text-2xl font-semibold tabular-nums">{formatPrice(item.quote.price, priceUnit(item.instrument))}</span>
        <Change fraction={item.quote.change_pct} />
        <span className="text-xs text-ink-400">Daily closes · as of {formatUtc(item.quote.market_timestamp)}</span>
      </div>
      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : <AreaChart bars={data!.bars} />}
    </Card>
  );
}

function DataStatusCard() {
  const { data, error, isLoading } = useQuery({ queryKey: ["data-status"], queryFn: api.dataStatus });
  return (
    <Card title="Data providers & freshness">
      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : (
        <ul className="space-y-3">
          {data!.providers.map((p) => (
            <li key={p.id} className="flex items-start justify-between gap-3 text-sm">
              <div>
                <p className="font-medium">{p.id} <span className="text-ink-400">({p.provider_type})</span></p>
                <p className="text-xs text-ink-400">{p.description}</p>
                <p className="mt-1 text-xs text-ink-400">
                  Latest bar {formatUtc(p.latest_bar)} · {formatCompact(p.bar_count)} bars stored
                </p>
              </div>
              <div className="flex flex-col items-end gap-1">
                <FreshnessBadge status={p.provider_type === "mock" ? "demo" : "ok"} />
                <span className="text-[11px] text-ink-400">{p.enabled ? "Enabled" : "Disabled"}</span>
              </div>
            </li>
          ))}
          <li className="text-[11px] text-ink-400">Checked {formatUtc(data!.checked_at)}</li>
        </ul>
      )}
    </Card>
  );
}

function LatestResearchCard() {
  const { data, error, isLoading } = useQuery({ queryKey: ["reports", ""], queryFn: () => research.reports() });
  // Newest report per instrument (the list is newest first).
  const latest = (data ?? []).filter((r, i, all) => all.findIndex((x) => x.instrument_id === r.instrument_id) === i).slice(0, 5);
  return (
    <Card title="Latest research" actions={<Link to="/reports" className="text-xs text-accent-soft hover:underline">All reports</Link>}>
      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : latest.length === 0 ? (
        <p className="text-sm text-ink-400">No research yet. <Link to="/research" className="underline">Start a research run</Link>.</p>
      ) : (
        <ul className="divide-y divide-ink-700">
          {latest.map((r) => (
            <li key={r.run_id} className="py-2.5 first:pt-0">
              <div className="flex items-baseline justify-between gap-2">
                <Link to={`/research/${r.run_id}`} className="font-semibold hover:underline">{r.symbol}</Link>
                <span className="text-[11px] text-ink-400">{formatUtc(r.generated_at)}</span>
              </div>
              {r.outlooks.length ? (
                <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                  {r.outlooks.map((o) => (
                    <span key={o.horizon} className="flex items-center gap-1">
                      <span className="text-xs text-ink-400">{o.horizon}</span>
                      <OutlookBadge label={o.label} text={o.label_text} />
                    </span>
                  ))}
                </div>
              ) : <p className="text-xs text-ink-400">No outlook in this report</p>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function ForecastModelsCard() {
  const { data, error, isLoading } = useQuery({ queryKey: ["forecast-performance", "overview-5d"], queryFn: () => forecasts.performance("5d") });
  const rows = (data?.backtest ?? []).filter((r) => r.horizon === "5d");
  return (
    <Card title="Forecast performance"
      actions={<Link to="/forecast-performance" className="text-xs text-accent-soft hover:underline">Details</Link>}>
      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : rows.length === 0 ? (
        <p className="text-sm text-ink-400">No backtest yet. Models are evaluated walk-forward against the random-walk baseline.</p>
      ) : (
        <>
          <p className="mb-2 text-xs text-ink-400">Walk-forward backtest · 5-day horizon</p>
          <ul className="space-y-2.5">
            {rows.map((r) => (
              <li key={r.model_id} className="flex items-center justify-between gap-3 text-sm">
                <div>
                  <p className="font-medium">{modelLabel(r.model_id)}</p>
                  <p className="text-xs text-ink-400">
                    {r.n} forecasts{r.directional_accuracy != null && ` · direction hit ${(r.directional_accuracy * 100).toFixed(1)}%`}
                  </p>
                </div>
                <StatusTag status={r.status} reason={r.status_reason} />
              </li>
            ))}
          </ul>
          <p className="mt-3 text-[11px] text-ink-400">Updated {formatUtc(data!.generated_at)}</p>
        </>
      )}
    </Card>
  );
}

export function Overview() {
  const { data, error, isLoading } = useQuery({
    queryKey: ["snapshot", "overview"],
    queryFn: () => api.snapshot(["index", "crypto"]),
    refetchInterval: 60_000,
  });
  const spx = data?.find((d) => d.instrument.symbol === "SPX") ?? data?.[0];

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">Market overview</h1>
        <p className="text-sm text-ink-400">Major indices and crypto · {formatUtc(new Date().toISOString())}</p>
      </div>

      {isLoading ? <Loading /> : error ? <ErrorState error={error} /> : (
        <div className="grid grid-cols-2 gap-4 md:grid-cols-3 xl:grid-cols-6">
          {data!.map((item) => <QuoteCard key={item.instrument.id} item={item} />)}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        {spx && <MarketOverviewChart item={spx} />}
        <LatestResearchCard />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <DataStatusCard />
        <ForecastModelsCard />
      </div>
    </div>
  );
}
