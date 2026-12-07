export type AssetClass = "equity" | "etf" | "index" | "crypto" | "forex" | "commodity";
export type Timeframe = "1d" | "1w" | "1mo";

export interface Instrument {
  id: string;
  symbol: string;
  name: string;
  asset_class: AssetClass;
  exchange: string;
  currency: string;
  timezone: string;
  sector: string | null;
  industry: string | null;
}

export interface Quote {
  instrument_id: string;
  price: number;
  previous_close: number | null;
  change: number | null;
  change_pct: number | null;
  currency: string;
  market_timestamp: string;
  retrieved_at: string;
  provider_id: string;
  freshness_status: "live" | "delayed" | "demo" | "stale" | "ok" | "unavailable";
  market_status: "open" | "closed";
}

export interface Bar {
  time: string;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
}

export interface History {
  instrument_id: string;
  timeframe: Timeframe;
  provider_id: string;
  freshness_status: string;
  bars: Bar[];
}

export interface TechnicalPoint {
  time: string;
  sma20: number | null;
  sma50: number | null;
  sma200: number | null;
  ema20: number | null;
  bb_upper: number | null;
  bb_lower: number | null;
  rsi14: number | null;
  macd: number | null;
  macd_signal: number | null;
  macd_hist: number | null;
}

export interface Technicals {
  instrument_id: string;
  timeframe: Timeframe;
  as_of: string | null;
  latest: Record<string, number | null>;
  trend: string;
  trend_methodology: string;
  freshness_status: string;
  series: TechnicalPoint[];
}

export interface SnapshotItem {
  instrument: Instrument;
  quote: Quote;
  sparkline: number[];
}

export interface DataStatus {
  demo_mode: boolean;
  checked_at: string;
  providers: {
    id: string;
    provider_type: string;
    enabled: boolean;
    description: string | null;
    license_metadata: Record<string, string>;
    latest_bar: string | null;
    bar_count: number;
  }[];
}

async function get<T>(path: string, params?: Record<string, string | string[] | undefined>): Promise<T> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v === undefined) continue;
    for (const item of Array.isArray(v) ? v : [v]) qs.append(k, item);
  }
  const res = await fetch(`/api/v1${path}${qs.size ? `?${qs}` : ""}`);
  if (!res.ok) throw new Error(`${res.status} ${res.statusText}`);
  return res.json() as Promise<T>;
}

export const api = {
  search: (q: string, asset_class?: AssetClass, limit = "10") =>
    get<Instrument[]>("/instruments/search", { q, asset_class, limit }),
  instrument: (id: string) => get<Instrument>(`/instruments/${id}`),
  quote: (id: string) => get<Quote>(`/instruments/${id}/quote`),
  history: (id: string, timeframe: Timeframe, start?: string) =>
    get<History>(`/instruments/${id}/history`, { timeframe, start }),
  technicals: (id: string, timeframe: Timeframe) => get<Technicals>(`/instruments/${id}/technicals`, { timeframe }),
  snapshot: (asset_class?: AssetClass[]) => get<SnapshotItem[]>("/market/snapshot", { asset_class }),
  dataStatus: () => get<DataStatus>("/system/data-status"),
};
