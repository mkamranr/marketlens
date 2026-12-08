import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Star } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { OutlookBadge } from "../components/ReportSections";
import { OVERLAY_COLORS, PriceChart, type Overlay } from "../components/Charts";
import { useAuth } from "../components/Auth";
import { RunStatusBadge } from "../components/research";
import { ForecastCard } from "../components/ForecastCard";
import { Card, Change, ErrorState, FreshnessBadge, InfoTip, Loading, Segmented } from "../components/ui";
import { daysAgoIso, formatCompact, formatNumber, formatPct, formatPrice, formatUtc, priceUnit, TREND_LABELS } from "../lib/format";
import { api, monitoring, research, type Instrument, type Quote, type Timeframe } from "../services/api";

type Range = "3M" | "6M" | "1Y" | "5Y" | "ALL";
const RANGE_DAYS: Record<Range, number | null> = { "3M": 92, "6M": 183, "1Y": 366, "5Y": 1827, ALL: null };

const INDICATORS: { key: string; label: string; help: string; fmt: (v: number | null) => string }[] = [
  { key: "rsi14", label: "RSI (14)", fmt: (v) => formatNumber(v, 1),
    help: "Relative Strength Index: momentum oscillator from 0–100 using Wilder smoothing. Readings above 70 / below 30 are often called overbought / oversold; they are not signals on their own." },
  { key: "macd", label: "MACD (12, 26)", fmt: (v) => formatNumber(v, 3),
    help: "Difference between the 12- and 26-period exponential moving averages." },
  { key: "macd_signal", label: "MACD signal (9)", fmt: (v) => formatNumber(v, 3),
    help: "9-period EMA of the MACD line." },
  { key: "macd_hist", label: "MACD histogram", fmt: (v) => formatNumber(v, 3),
    help: "MACD minus its signal line. Positive values mean MACD is above its signal." },
  { key: "sma20", label: "SMA 20", fmt: (v) => formatNumber(v), help: "Simple average of the last 20 closes." },
  { key: "sma50", label: "SMA 50", fmt: (v) => formatNumber(v), help: "Simple average of the last 50 closes." },
  { key: "sma200", label: "SMA 200", fmt: (v) => formatNumber(v), help: "Simple average of the last 200 closes." },
  { key: "ema20", label: "EMA 20", fmt: (v) => formatNumber(v), help: "Exponential moving average; weights recent closes more." },
  { key: "bb_upper", label: "Bollinger upper", fmt: (v) => formatNumber(v), help: "20-period SMA plus two population standard deviations." },
  { key: "bb_lower", label: "Bollinger lower", fmt: (v) => formatNumber(v), help: "20-period SMA minus two population standard deviations." },
  { key: "atr14", label: "ATR (14)", fmt: (v) => formatNumber(v), help: "Average True Range: typical bar range including gaps, in price units." },
  { key: "adx14", label: "ADX (14)", fmt: (v) => formatNumber(v, 1), help: "Average Directional Index: trend strength from 0–100 regardless of direction. Above ~25 is usually considered a strong trend." },
  { key: "volatility20", label: "Volatility (20, ann.)", fmt: (v) => formatPct(v, 1).replace("+", ""), help: "Annualized standard deviation of log returns over the last 20 bars." },
  { key: "momentum20", label: "Momentum (20)", fmt: (v) => formatPct(v, 1), help: "Price change over the last 20 bars." },
  { key: "obv", label: "On-balance volume", fmt: (v) => formatCompact(v), help: "Cumulative volume added on up-closes and subtracted on down-closes." },
];

const OVERLAYS: { key: Overlay; label: string }[] = [
  { key: "sma20", label: "SMA 20" },
  { key: "sma50", label: "SMA 50" },
  { key: "sma200", label: "SMA 200" },
  { key: "ema20", label: "EMA 20" },
  { key: "bollinger", label: "Bollinger" },
];

function Header({ inst, quote }: { inst: Instrument; quote?: Quote }) {
  const { can } = useAuth();
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div>
        <div className="flex items-center gap-3">
          <h1 className="text-2xl font-semibold">{inst.name}</h1>
          <span className="rounded-md bg-ink-700 px-2 py-0.5 text-sm font-semibold text-ink-300">{inst.symbol}</span>
        </div>
        <p className="mt-1 text-sm text-ink-400">
          {inst.asset_class.toUpperCase()} · {inst.exchange} · {inst.currency}
          {inst.sector && ` · ${inst.sector}`}{inst.industry && ` / ${inst.industry}`} · Exchange tz {inst.timezone}
        </p>
        {can("standard") && <div className="mt-2"><WatchButton instrumentId={inst.id} /></div>}
      </div>
      {quote && (
        <div className="text-right">
          <div className="flex items-baseline justify-end gap-3">
            <span className="text-3xl font-semibold tabular-nums">{formatPrice(quote.price, priceUnit(inst))}</span>
            <Change fraction={quote.change_pct} className="text-base" />
          </div>
          <div className="mt-1 flex flex-wrap items-center justify-end gap-2 text-xs text-ink-400">
            <FreshnessBadge status={quote.freshness_status} />
            <span>Market {quote.market_status}</span>
            <span>· Price as of {formatUtc(quote.market_timestamp)}</span>
            <span>· Retrieved {formatUtc(quote.retrieved_at)}</span>
          </div>
        </div>
      )}
    </div>
  );
}

export function InstrumentDetail() {
  const { id = "" } = useParams();
  const [timeframe, setTimeframe] = useState<Timeframe>("1d");
  const [range, setRange] = useState<Range>("1Y");
  const [overlays, setOverlays] = useState<Overlay[]>(["sma50", "sma200"]);

  const inst = useQuery({ queryKey: ["instrument", id], queryFn: () => api.instrument(id) });
  const quote = useQuery({ queryKey: ["quote", id], queryFn: () => api.quote(id), refetchInterval: 60_000 });
  const history = useQuery({
    queryKey: ["history", id, timeframe, range],
    queryFn: () => api.history(id, timeframe, daysAgoIso(RANGE_DAYS[range])),
  });
  const tech = useQuery({ queryKey: ["technicals", id, timeframe], queryFn: () => api.technicals(id, timeframe) });

  if (inst.isLoading) return <Loading />;
  if (inst.error) return <ErrorState error={inst.error} />;

  const toggle = (o: Overlay) => setOverlays((cur) => (cur.includes(o) ? cur.filter((x) => x !== o) : [...cur, o]));

  return (
    <div className="mx-auto max-w-7xl space-y-6">
      <Header inst={inst.data!} quote={quote.data} />

      <Card
        title="Price & volume"
        actions={
          <div className="flex flex-wrap items-center gap-2">
            <Segmented label="Bar size" value={timeframe} onChange={setTimeframe}
              options={[{ value: "1d", label: "Daily" }, { value: "1w", label: "Weekly" }, { value: "1mo", label: "Monthly" }]} />
            <Segmented label="Range" value={range} onChange={setRange}
              options={(Object.keys(RANGE_DAYS) as Range[]).map((r) => ({ value: r, label: r }))} />
          </div>
        }>
        <div className="mb-3 flex flex-wrap gap-2" role="group" aria-label="Chart overlays">
          {OVERLAYS.map((o) => (
            <button key={o.key} type="button" aria-pressed={overlays.includes(o.key)} onClick={() => toggle(o.key)}
              className={`flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs ${overlays.includes(o.key) ? "border-ink-400 text-white" : "border-ink-700 text-ink-400"}`}>
              <span className="h-0.5 w-3 rounded" aria-hidden
                style={{ background: o.key === "bollinger" ? "#94a3b8" : OVERLAY_COLORS[o.key as keyof typeof OVERLAY_COLORS] }} />
              {o.label}
            </button>
          ))}
        </div>
        {history.isLoading || tech.isLoading ? <Loading label="Loading chart…" /> :
          history.error ? <ErrorState error={history.error} /> :
          history.data!.bars.length === 0 ? <p className="py-10 text-center text-sm text-ink-400">No price history available for this range.</p> :
          <PriceChart bars={history.data!.bars} technicals={tech.data?.series ?? []} overlays={overlays} />}
        <p className="mt-2 text-xs text-ink-400">
          Candles show {timeframe === "1d" ? "daily" : timeframe === "1w" ? "weekly" : "monthly"} OHLC; bars are labelled by
          the first session they contain (UTC). Volume is shown at the bottom. Source: {history.data?.provider_id ?? "—"}.
        </p>
      </Card>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card title="Technical indicators" className="lg:col-span-2"
          actions={tech.data && <span className="text-xs text-ink-400">As of {formatUtc(tech.data.as_of)}</span>}>
          {tech.isLoading ? <Loading /> : tech.error ? <ErrorState error={tech.error} /> : (
            <>
              <div className="mb-4 rounded-xl bg-ink-900 p-3">
                <p className="flex items-center gap-2 text-sm">
                  Trend regime: <strong>{TREND_LABELS[tech.data!.trend] ?? tech.data!.trend}</strong>
                  <InfoTip label="trend regime" text={tech.data!.trend_methodology} />
                </p>
              </div>
              <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">
                {INDICATORS.map((ind) => (
                  <div key={ind.key} className="border-b border-ink-700 pb-2">
                    <dt className="flex items-center gap-1 text-xs text-ink-400">{ind.label} <InfoTip label={ind.label} text={ind.help} /></dt>
                    <dd className="text-sm font-medium tabular-nums">{ind.fmt(tech.data!.latest[ind.key] ?? null)}</dd>
                  </div>
                ))}
              </dl>
              <p className="mt-3 text-xs text-ink-400">
                All values are computed deterministically from stored price bars ({timeframe} timeframe). “—” means not enough history.
              </p>
            </>
          )}
        </Card>
        <ResearchCard instrumentId={id} />
      </div>
      <ForecastCard instrumentId={id} />
      <NewsCard instrumentId={id} />
    </div>
  );
}

function ResearchCard({ instrumentId }: { instrumentId: string }) {
  const { can } = useAuth();
  const runs = useQuery({ queryKey: ["runs", instrumentId], queryFn: () => research.list(instrumentId, "5") });
  const reports = useQuery({ queryKey: ["reports", instrumentId], queryFn: () => research.reports(undefined, instrumentId) });
  const active = runs.data?.filter((r) => r.status === "queued" || r.status === "running") ?? [];
  const history = reports.data ?? [];
  return (
    <Card title="Research history" actions={can("analyst") &&
      <Link to={`/research?instrument=${instrumentId}`} className="rounded-lg bg-accent px-3 py-1.5 text-xs font-semibold text-white">Run research</Link>}>
      {active.map((r) => (
        <p key={r.id} className="mb-2 flex items-center justify-between text-sm">
          <Link to={`/research/${r.id}`} className="hover:underline">{formatUtc(r.started_at)}</Link><RunStatusBadge status={r.status} />
        </p>
      ))}
      {reports.isLoading ? <Loading /> : history.length ? (
        <ol className="max-h-96 space-y-3 overflow-auto text-sm">
          {history.map((rep, idx) => {
            const prev = history[idx + 1];
            return (
              <li key={rep.run_id} className="border-t border-ink-700 pt-2">
                <div className="flex items-center justify-between gap-2">
                  <Link to={`/research/${rep.run_id}`} className="hover:underline">{rep.generated_at ? formatUtc(rep.generated_at) : rep.run_id.slice(0, 8)}</Link>
                  <span className="text-xs text-ink-400">{rep.mode}{rep.status !== "completed" && ` · ${rep.status}`}</span>
                </div>
                <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1">
                  {rep.outlooks.map((o) => {
                    const before = prev?.outlooks.find((p) => p.horizon === o.horizon);
                    const changed = before && before.label !== o.label;
                    return (
                      <span key={o.horizon} className="flex items-center gap-1 text-xs text-ink-400">
                        {o.horizon}<OutlookBadge label={o.label} text={o.label_text} />
                        {changed && <span className="text-warn" title={`Was ${before.label_text}`}>changed</span>}
                      </span>
                    );
                  })}
                </div>
              </li>
            );
          })}
        </ol>
      ) : !active.length && <p className="text-sm text-ink-400">No research reports for this instrument yet.</p>}
    </Card>
  );
}

function WatchButton({ instrumentId }: { instrumentId: string }) {
  const qc = useQueryClient();
  const lists = useQuery({ queryKey: ["watchlists"], queryFn: monitoring.watchlists });
  const refresh = () => qc.invalidateQueries({ queryKey: ["watchlists"] });
  const add = useMutation({
    mutationFn: async (id: string) => {
      const target = id === "new" ? (await monitoring.createWatchlist("My watchlist")).id : id;
      return monitoring.addItem(target, instrumentId);
    },
    onSuccess: refresh,
  });
  const remove = useMutation({ mutationFn: (id: string) => monitoring.removeItem(id, instrumentId), onSuccess: refresh });
  if (!lists.data) return null;
  const containing = lists.data.filter((w) => w.items.some((i) => i.instrument.id === instrumentId));
  const others = lists.data.filter((w) => !containing.includes(w));
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      {containing.map((w) => (
        <span key={w.id} className="flex items-center gap-1 rounded-full border border-accent/40 px-2 py-0.5 text-accent-soft">
          <Star size={12} aria-hidden className="fill-current" /> {w.name}
          <button aria-label={`Remove from ${w.name}`} className="hover:text-white" onClick={() => remove.mutate(w.id)}>×</button>
        </span>
      ))}
      {(others.length > 0 || lists.data.length === 0) && (
        <select aria-label="Add to watchlist" value="" onChange={(e) => add.mutate(e.target.value)}
          className="rounded-lg border border-ink-700 bg-ink-900 px-2 py-1">
          <option value="" disabled>+ Watchlist</option>
          {others.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          {lists.data.length === 0 && <option value="new">Create “My watchlist”</option>}
        </select>
      )}
      <Link to="/alerts" className="text-accent-soft hover:underline">Alerts</Link>
      {(add.error ?? remove.error) && <span role="alert" className="text-down">{((add.error ?? remove.error) as Error).message}</span>}
    </div>
  );
}

function NewsCard({ instrumentId }: { instrumentId: string }) {
  const news = useQuery({ queryKey: ["news", instrumentId], queryFn: () => research.news(instrumentId) });
  return (
    <Card title="News (last 30 days)">
      {news.isLoading ? <Loading /> : news.error ? <ErrorState error={news.error} /> : news.data!.length === 0 ? (
        <p className="text-sm text-ink-400">No linked news. News is collected from configured sources when research runs or when an admin syncs.</p>
      ) : (
        <ul className="divide-y divide-ink-700">
          {news.data!.map((a) => (
            <li key={a.id} className="py-2.5">
              <p className="text-sm font-medium">
                {a.url ? <a href={a.url} target="_blank" rel="noopener noreferrer" className="hover:underline">{a.title}</a> : a.title}
              </p>
              <p className="mt-0.5 text-xs text-ink-400">
                {a.publisher ?? "Unknown publisher"} · {formatUtc(a.published_at)} · tier: {a.trust_tier} ·
                match: {a.relation_type.replace("_", " ")}
              </p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
