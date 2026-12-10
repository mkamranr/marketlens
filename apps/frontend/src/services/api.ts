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
  demo_instruments: string[];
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

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

/** Fired when the server says the session is missing or expired; the auth provider shows the sign-in page. */
export const AUTH_REQUIRED = "marketlens:auth-required";

async function parse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    if (res.status === 401 && !res.url.endsWith("/auth/login")) window.dispatchEvent(new Event(AUTH_REQUIRED));
    const detail = await res.json().then((j) => j.detail, () => res.statusText);
    throw new ApiError(typeof detail === "string" ? detail : `${res.status} ${JSON.stringify(detail)}`, res.status);
  }
  return (res.status === 204 ? undefined : res.json()) as Promise<T>;
}

async function get<T>(path: string, params?: Record<string, string | string[] | undefined>): Promise<T> {
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(params ?? {})) {
    if (v === undefined) continue;
    for (const item of Array.isArray(v) ? v : [v]) qs.append(k, item);
  }
  return parse<T>(await fetch(`/api/v1${path}${qs.size ? `?${qs}` : ""}`));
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

// ---------------------------------------------------------------- research

export type RunStatus = "queued" | "running" | "completed" | "partial" | "failed";
export type StepStatus = "pending" | "running" | "completed" | "failed" | "skipped";

export interface ResearchRun {
  id: string;
  instrument_id: string;
  symbol: string | null;
  mode: string;
  horizons: string[];
  status: RunStatus;
  started_at: string;
  completed_at: string | null;
  graph_version: string;
  warnings: string[];
}

export interface Progress {
  run_id: string;
  status: RunStatus;
  steps: {
    name: string;
    label: string;
    status: StepStatus;
    started_at: string | null;
    completed_at: string | null;
    duration_s: number | null;
    warnings: string[];
    error: string | null;
    provider_id: string | null;
    model: string | null;
  }[];
  /** Graph edges [from, to] for the workflow chart. */
  edges: [string, string][];
}

export interface IndicatorObservation {
  indicator: string;
  value: number;
  interpretation: string;
  stance: "bullish" | "bearish" | "neutral";
  reason?: string;
}

export interface NewsCitation {
  id: string;
  title: string;
  publisher: string | null;
  url: string | null;
  published_at: string | null;
  trust_tier: string;
  relevance_score: number;
  relation_type: string;
  text: string;
}

export interface NewsItemAssessment {
  article_id: string;
  relevant: boolean;
  topic: string;
  event_type: string;
  impact: "positive" | "negative" | "mixed" | "uncertain";
  materiality: "low" | "medium" | "high";
  impact_horizon: string;
  confirmed_fact: boolean;
  priced_in: string;
  claims: { claim: string; supporting_excerpt: string }[];
  unsupported_claims: { claim: string; supporting_excerpt: string }[];
}

export type OutlookLabel = "strong_bullish" | "bullish" | "neutral" | "bearish" | "strong_bearish" | "insufficient_evidence";

export interface Outlook {
  horizon: string;
  label: OutlookLabel;
  label_text: string;
  rule_label: OutlookLabel;
  score_total: number;
  components: { component: string; score: number | null; available: boolean; detail: string }[];
  conflicting_evidence: boolean;
  contrarian_challenges: number;
  evidence_quality: { level: "low" | "medium" | "high"; reasons: string[] };
  withheld_reason: string | null;
}

export interface Finding { id: string; source: string; stance: "bullish" | "bearish" | "neutral"; statement: string }

interface Dist { n: number; mean?: number; median?: number; q10?: number; q90?: number; pct_positive?: number }
export interface Analogue {
  available: boolean;
  reason?: string;
  horizon?: string;
  methodology: string;
  regime?: { trend: string; rsi: string; volatility: string };
  analogues?: Dist;
  all_windows?: Dist;
  sufficient?: boolean;
  period?: [string, string] | null;
  pct_positive_diff?: number;
  limitations?: string[];
}

export interface ContextFactor {
  factor: string;
  category: string;
  direction: "supportive" | "adverse" | "mixed" | "unclear";
  mechanism: string;
  evidence: { kind: "data" | "article"; ref: string; excerpt: string }[];
}

export interface ContextAssessment {
  summary: string;
  factors: ContextFactor[];
  removed_factors: ContextFactor[];
  limitations: string[];
}

export interface MacroSeries {
  id: string; label: string; unit: string; date: string; value: number;
  three_months_earlier: number | null; twelve_months_earlier: number | null; change_12m: number | null;
  source_id: string; status: string;
}

export interface Zone { kind: string; low: number; high: number; as_of: string; methodology: string; invalidation: string; uncertainty: string }

interface Section { status: StepStatus; skipped_reason?: string | null; provider_id?: string | null; model?: string | null }

export interface RiskSection {
  status?: StepStatus;
  trend?: string;
  metrics?: {
    as_of: string; volatility_20d: number | null; volatility_60d: number | null; volatility_1y: number | null;
    volatility_percentile_1y: number | null; current_drawdown_from_1y_high: number; worst_day_1y: number | null;
    drawdown_1y: { max_drawdown: number | null; peak_date: string; trough_date: string };
    var95_1d?: number; es95_1d?: number; avg_volume_20d?: number; avg_dollar_volume_20d?: number;
  };
  flags?: { flag: string; severity: string; detail: string }[];
  general?: string[];
}

export interface EventStudy {
  available: boolean;
  reason?: string;
  methodology: string;
  windows: Record<string, { n: number; mean?: number; median?: number; pct_positive?: number; t_stat: number | null }>;
  events: { filed: string; form: string; accession: string; event_day: string; beta: number; car: Record<string, number> }[];
}

export interface OnChainMetric {
  id: string; label: string; value: number; unit: string; change_30d: number | null; as_of: string;
  provider: string; url: string; stance: string; statement: string; status: string;
}

export interface Report {
  schema_version?: number;
  run_id: string;
  status: RunStatus;
  generated_at: string;
  graph_version: string;
  mode: string;
  horizons: string[];
  disclaimer: string;
  instrument: { id: string; symbol: string; name: string; asset_class: string; currency: string; sector?: string | null };
  snapshot: Quote | null;
  technical: {
    status: StepStatus;
    provider_id: string | null;
    model: string | null;
    calculated?: { as_of: string | null; trend: string; trend_methodology: string; indicators: Record<string, number>; freshness_status: string };
    explanation?: {
      summary: string;
      observations: IndicatorObservation[];
      limitations: string[];
      rejected_observations: IndicatorObservation[];
      unverified_numbers: string[];
    } | null;
  };
  news: {
    status: StepStatus;
    provider_id: string | null;
    model: string | null;
    articles?: NewsCitation[];
    analysis?: { overall_summary: string; items: NewsItemAssessment[] } | null;
  };
  forecasts?: { status: StepStatus; forecasts?: ReportForecast[] };
  // Phase 4 (schema_version 2)
  outlooks?: Outlook[];
  completeness?: { completed: number; applicable: number };
  summary?: Section & {
    narrative?: { executive_summary: string; why_bullish: string[]; why_bearish: string[]; what_to_monitor: string[];
      limitations: string[]; unverified_numbers: string[] } | null;
    bullish_findings: Finding[];
    bearish_findings: Finding[];
  };
  historical_patterns?: Section & { by_horizon?: Record<string, Analogue> | null };
  fundamentals?: Section & {
    data?: { available: boolean; reason?: string; status?: string; fetched_at?: string; period_end?: string; filed?: string | null;
      form?: string | null; url?: string; price_used?: number | null; entity_name?: string;
      sector?: string | null; industry?: string | null; currency?: string | null; metrics?: Record<string, number>; source_id?: string } | null;
    assessment?: { summary: string; valuation_context: string; limitations: string[];
      observations: { metric: string; value: number; assessment: "supportive" | "concerning" | "neutral"; interpretation: string }[];
      rejected_observations: unknown[] } | null;
  };
  macro?: Section & { macro?: { available: boolean; series: MacroSeries[]; missing: string[]; region_note: string | null } | null;
    assessment?: ContextAssessment | null; articles?: NewsCitation[] | null };
  sector?: Section & { assessment?: ContextAssessment | null; articles?: NewsCitation[] | null };
  correlation?: Section & { benchmarks?: { benchmark: string; name: string; correlation: number; beta: number | null;
    sessions: number; from: string; to: string }[] | null; methodology?: string | null };
  event_study?: Section & { benchmark?: string | null; study?: EventStudy | null };
  onchain?: Section & { chain?: string | null; metrics?: OnChainMetric[] | null; missing?: string[] | null;
    methodology?: string | null };
  risk?: RiskSection;
  zones?: Zone[];
  invalidation?: string[];
  monitor?: string[];
  findings?: Finding[];
  contrarian?: Section & { review?: { summary: string; leading_stance: string; unsupported_assumptions: string[];
    possibly_priced_in: string[]; removed_challenges: unknown[];
    challenges: { target_finding_id: string; counter_argument: string; evidence_finding_ids: string[]; what_would_change_view: string }[] } | null };
  outlook_rules?: string[];
  evidence_summary: { total: number; by_sentiment: Record<string, number> };
  validation: { passed: boolean; checks: { check: string; ok: boolean; detail: string; severity?: "critical" | "warning" }[] };
  missing_data: string[];
  warnings: string[];
  agents: Record<string, StepStatus>;
  methodology: string[];
}

export interface NewsArticle {
  id: string;
  title: string;
  url: string | null;
  publisher: string | null;
  published_at: string | null;
  retrieved_at: string;
  summary: string | null;
  trust_tier: string;
  source_id: string;
  relevance_score: number;
  relation_type: string;
}

async function send<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  return parse<T>(await fetch(`/api/v1${path}`, {
    method,
    headers: { "Content-Type": "application/json", ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  }));
}

// crypto.randomUUID only exists in secure contexts (https/localhost); plain-http deployments need a fallback.
const requestKey = () => globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;

export const research = {
  start: (instrument_id: string, mode: string, horizons: string[]) =>
    send<ResearchRun>("POST", "/research", { instrument_id, mode, horizons }, { "Idempotency-Key": requestKey() }),
  list: (instrument_id?: string, limit = "20") => get<ResearchRun[]>("/research", { instrument_id, limit }),
  get: (id: string) => get<ResearchRun>(`/research/${id}`),
  progress: (id: string) => get<Progress>(`/research/${id}/progress`),
  report: (id: string) => get<Report>(`/research/${id}/report`),
  retry: (id: string) => send<ResearchRun>("POST", `/research/${id}/retry`),
  news: (instrumentId: string) => get<NewsArticle[]>(`/instruments/${instrumentId}/news`),
  reports: (asset_class?: string, instrument_id?: string) => get<ReportSummary[]>("/reports", { asset_class, instrument_id }),
};

export interface ReportSummary {
  run_id: string;
  instrument_id: string;
  symbol: string;
  name: string;
  asset_class: string;
  mode: string;
  status: RunStatus;
  generated_at: string | null;
  schema_version: number;
  outlooks: { horizon: string; label: OutlookLabel; label_text: string; evidence_quality: string }[];
  validation_passed: boolean;
  freshness_status: string | null;
  warnings: number;
}

// ---------------------------------------------------------------- forecasts

export type CalibrationStatus = "baseline" | "validated" | "no_skill" | "miscalibrated" | "insufficient_data";

export interface CalibrationBin { bin: string; count: number; mean_p: number | null; observed_up: number | null }

export interface EvaluationSummary {
  n: number;
  n_eff?: number;
  mae?: number;
  rmse?: number;
  brier?: number;
  log_loss?: number;
  coverage_80?: number;
  directional_accuracy?: number | null;
  base_rate_up?: number;
  calibration_curve?: CalibrationBin[];
}

export interface ReportForecast {
  id: string;
  horizon: string;
  model_id: string;
  is_primary: boolean;
  calibration_status: CalibrationStatus;
  as_of: string;
  target_date: string;
  expected_return: number;
  median_return: number;
  probability_positive: number;
  lower_interval: number;
  upper_interval: number;
  expected_volatility: number;
}

export interface Forecast extends ReportForecast {
  instrument_id: string;
  research_run_id: string | null;
  horizon_label: string;
  interval_level: number;
  model_version: string;
  training_cutoff: string | null;
  calibration_reason: string | null;
  evaluation: (EvaluationSummary & { evaluated_at: string; data_cutoff: string; method: Record<string, unknown> }) | null;
  data_provider: string;
  inputs_hash: string;
  created_at: string;
  outcome: { realized_return: number; inside_interval: boolean; direction_correct: boolean | null; outcome_bar_time: string } | null;
}

export interface ForecastsResponse { disclaimer: string; horizons: Record<string, string>; forecasts: Forecast[] }

export interface PerformanceRow extends EvaluationSummary {
  horizon: string;
  model_id: string;
  model: string;
  instruments: number;
  status: CalibrationStatus;
  status_reason: string;
  instrument_statuses: Record<string, number>;
}

export interface Performance {
  generated_at: string;
  backtest: PerformanceRow[];
  live: { horizon: string; model_id: string; n: number; mae: number; coverage_80: number; brier: number; directional_accuracy: number | null }[];
  pending_outcomes: number;
  thresholds: { min_samples: number; min_effective: number; brier_margin: number; coverage_tolerance: number };
  models: { id: string; name: string; version: string; description: string; is_baseline: boolean }[];
}

export const forecasts = {
  list: (instrumentId: string) => get<ForecastsResponse>(`/instruments/${instrumentId}/forecasts`),
  generate: (instrumentId: string, horizons: string[]) =>
    send<ForecastsResponse>("POST", `/instruments/${instrumentId}/forecasts`, { horizons }),
  performance: (horizon?: string, asset_class?: string) =>
    get<Performance>("/forecasts/performance", { horizon, asset_class }),
};

// ---------------------------------------------------------------- admin

export interface LLMProvider {
  id: string;
  name: string;
  provider_type: "openai_compatible" | "ollama" | "mock";
  base_url: string | null;
  enabled: boolean;
  configuration: { timeout_s?: number; max_retries?: number; thinking?: "default" | "on" | "off"; max_concurrent?: number };
  credential_reference: string | null;
  has_api_key: boolean;
  api_key_source: "encrypted" | "env" | null;
  models: { id: string; model_name: string; enabled: boolean }[];
  updated_at: string;
}

export interface ReferenceSettings { sec_user_agent: string | null; sec_user_agent_source: "settings" | "env" | null }

export interface AgentConfig {
  name: string;
  label: string;
  task: string;
  enabled: boolean;
  provider: string | null;
  model: string | null;
  fallback: { provider: string; model: string } | null;
}

export interface NewsSourceStatus {
  id: string;
  type: string;
  enabled: boolean;
  trust_tier: string;
  url?: string | null;
  directory?: string;
  last: { status: string; added: number; last_sync: string; error?: string; notes?: string[] } | null;
  bundles?: { name: string; status: string; articles_added: number | null; detail: string | null }[];
}

export interface AuditEntry {
  id: number;
  actor: string;
  action: string;
  resource_type: string;
  resource_id: string | null;
  metadata: Record<string, unknown>;
  at: string;
}

export interface SystemHealth {
  checked_at: string;
  database: boolean;
  cache: { backend: string; ok: boolean };
  recent_agent_failures: { research_run_id: string; agent: string; error: string; at: string }[];
}

export type BudgetWindow = "per_minute" | "per_day" | "per_month";

export interface DataProviderConfig {
  id: string;
  provider_type: string;
  enabled: boolean;
  description: string | null;
  requires_api_key: boolean;
  has_api_key: boolean | null;
  api_key_source: "encrypted" | "env" | null;
  credential_reference: string | null;
  settings: { base_url?: string; channel?: string; history_days?: number; limits?: Partial<Record<BudgetWindow, number>> };
  license: Record<string, string>;
  usage: Record<BudgetWindow, number> | null;
  last_error: string | null;
  last_success_at: string | null;
}

export interface DataRouting {
  routing: Record<string, string[]>;
  serving: Record<string, string[]>;
  available: string[];
}

export interface ModelPrice { id: string; provider_id: string; model_name: string; input_cost_per_mtok: number | null; output_cost_per_mtok: number | null }

export interface JobRun {
  id: number;
  job: string;
  trigger: "schedule" | "manual";
  status: "running" | "ok" | "failed";
  started_at: string;
  finished_at: string | null;
  detail: Record<string, unknown>;
}

export interface Schedule {
  job: string;
  description: string;
  enabled: boolean;
  interval_minutes: number;
  max_runs?: number;
  next_due: string | null;
  running: boolean;
  last_run: JobRun | null;
}

export interface Usage {
  days: number;
  since: string;
  llm: {
    models: { provider_id: string; model: string; calls: number; prompt_tokens: number; completion_tokens: number; cost_usd: number | null }[];
    daily: { date: string; prompt_tokens: number; completion_tokens: number; cost_usd: number }[];
    total_cost_usd: number | null;
    unpriced_models: string[];
  };
  research_runs: ({ user: string; total: number } & Record<string, number | string>)[];
  provider_calls: ({ provider_id: string; total: number } & Record<string, number | string>)[];
}

function adminSend<T>(method: string, path: string, body?: unknown) {
  return send<T>(method, `/admin${path}`, body);
}

export const admin = {
  providers: () => adminSend<LLMProvider[]>("GET", "/providers"),
  createProvider: (body: Record<string, unknown>) => adminSend<LLMProvider>("POST", "/providers", body),
  updateProvider: (id: string, body: Record<string, unknown>) => adminSend<LLMProvider>("PATCH", `/providers/${id}`, body),
  testProvider: (id: string) =>
    adminSend<{ ok: boolean; error: string | null; models: string[]; latency_ms: number }>("POST", `/providers/${id}/test`),
  addModel: (provider_id: string, model_name: string) => adminSend("POST", "/models", { provider_id, model_name }),
  referenceData: () => adminSend<ReferenceSettings>("GET", "/reference-data"),
  setReferenceData: (sec_user_agent: string | null) => adminSend<ReferenceSettings>("PATCH", "/reference-data", { sec_user_agent }),
  agents: () => adminSend<AgentConfig[]>("GET", "/agents"),
  updateAgent: (name: string, body: Partial<AgentConfig>) => adminSend<AgentConfig>("PATCH", `/agents/${name}`, body),
  newsSources: () => adminSend<NewsSourceStatus[]>("GET", "/news/sources"),
  syncNews: () => adminSend<Record<string, unknown>>("POST", "/news/sync"),
  health: () => adminSend<SystemHealth>("GET", "/system/health"),
  auditLogs: () => adminSend<AuditEntry[]>("GET", "/audit-logs?limit=50"),
  dataProviders: () => adminSend<DataProviderConfig[]>("GET", "/data-providers"),
  updateDataProvider: (id: string, body: Record<string, unknown>) =>
    adminSend<DataProviderConfig>("PATCH", `/data-providers/${id}`, body),
  testDataProvider: (id: string) => adminSend<{ ok: boolean; detail: string }>("POST", `/data-providers/${id}/test`),
  dataRouting: () => adminSend<DataRouting>("GET", "/data-routing"),
  updateDataRouting: (routing: Record<string, string[]>) => adminSend<DataRouting>("PATCH", "/data-routing", { routing }),
  syncMarketData: () => adminSend<{ status: string }>("POST", "/market-data/sync"),
  backtestForecasts: () => adminSend<{ status: string }>("POST", "/forecasts/backtest", {}),
  evaluateOutcomes: () => adminSend<{ evaluated: number }>("POST", "/forecasts/evaluate-outcomes"),
  users: () => adminSend<User[]>("GET", "/users"),
  createUser: (body: { email: string; name: string; role: Role; password: string }) => adminSend<User>("POST", "/users", body),
  updateUser: (id: string, body: Partial<{ name: string; role: Role; active: boolean; password: string }>) =>
    adminSend<User>("PATCH", `/users/${id}`, body),
  schedules: () => adminSend<Schedule[]>("GET", "/schedules"),
  scheduleRuns: () => adminSend<JobRun[]>("GET", "/schedules/runs?limit=30"),
  updateSchedule: (job: string, body: Partial<Pick<Schedule, "enabled" | "interval_minutes" | "max_runs">>) =>
    adminSend<Schedule>("PATCH", `/schedules/${job}`, body),
  runSchedule: (job: string) => adminSend<{ status: string }>("POST", `/schedules/${job}/run`),
  usage: (days: number) => adminSend<Usage>("GET", `/usage?days=${days}`),
  models: () => adminSend<ModelPrice[]>("GET", "/models"),
  setModelPrice: (id: string, body: { input_cost_per_mtok: number | null; output_cost_per_mtok: number | null }) =>
    adminSend<ModelPrice>("PATCH", `/models/${id}`, body),
};

// ---------------------------------------------------------------- accounts

export type Role = "admin" | "analyst" | "standard" | "readonly";
export const ROLE_RANK: Record<Role, number> = { readonly: 0, standard: 1, analyst: 2, admin: 3 };

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
  active: boolean;
  must_change_password: boolean;
  created_at: string;
  last_login_at: string | null;
}

export const auth = {
  me: () => get<User>("/auth/me"),
  login: (email: string, password: string) => send<User>("POST", "/auth/login", { email, password }),
  logout: () => send<void>("POST", "/auth/logout"),
  changePassword: (current_password: string, new_password: string) =>
    send<void>("POST", "/auth/password", { current_password, new_password }),
};

// ---------------------------------------------------------------- watchlists, alerts, notifications

export interface LatestResearch {
  run_id: string;
  generated_at: string | null;
  status: RunStatus;
  outlooks: { horizon: string; label: OutlookLabel; label_text: string }[];
}

export interface Watchlist {
  id: string;
  name: string;
  created_at: string;
  items: {
    instrument: Pick<Instrument, "id" | "symbol" | "name" | "asset_class" | "currency">;
    added_at: string;
    quote: Quote | null;
    latest_research: LatestResearch | null;
  }[];
}

export type AlertKind = "price_above" | "price_below" | "data_stale" | "outlook_change" | "material_news";

export interface AlertRule {
  id: string;
  instrument: Pick<Instrument, "id" | "symbol" | "name">;
  kind: AlertKind;
  params: { threshold?: number };
  condition: string;
  active: boolean;
  armed: boolean;
  last_triggered_at: string | null;
  created_at: string;
}

export interface Notification {
  id: string;
  kind: AlertKind | "research_finished";
  title: string;
  body: string;
  trigger_condition: string;
  link: string | null;
  instrument_id: string | null;
  alert_id: string | null;
  created_at: string;
  read_at: string | null;
}

export const monitoring = {
  watchlists: () => get<Watchlist[]>("/watchlists"),
  createWatchlist: (name: string) => send<Watchlist>("POST", "/watchlists", { name }),
  renameWatchlist: (id: string, name: string) => send<Watchlist>("PATCH", `/watchlists/${id}`, { name }),
  deleteWatchlist: (id: string) => send<void>("DELETE", `/watchlists/${id}`),
  addItem: (id: string, instrument_id: string) => send<Watchlist>("POST", `/watchlists/${id}/items`, { instrument_id }),
  removeItem: (id: string, instrumentId: string) => send<void>("DELETE", `/watchlists/${id}/items/${instrumentId}`),
  alerts: (instrument_id?: string) => get<AlertRule[]>("/alerts", { instrument_id }),
  createAlert: (instrument_id: string, kind: AlertKind, params: Record<string, number> = {}) =>
    send<AlertRule>("POST", "/alerts", { instrument_id, kind, params }),
  updateAlert: (id: string, body: { active?: boolean; params?: Record<string, number> }) =>
    send<AlertRule>("PATCH", `/alerts/${id}`, body),
  deleteAlert: (id: string) => send<void>("DELETE", `/alerts/${id}`),
  notifications: (unread = false) =>
    get<{ unread: number; items: Notification[] }>("/notifications", { unread: unread ? "true" : undefined }),
  markRead: (id: string) => send<void>("POST", `/notifications/${id}/read`),
  markAllRead: () => send<void>("POST", "/notifications/read-all"),
};
