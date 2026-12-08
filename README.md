# MarketLens

*See the signals. Understand the risks. Make informed decisions.*

AI-assisted, quantitative-first market research and decision-support platform. Full requirements:
[`MarketLens_Project_Specification.md`](MarketLens_Project_Specification.md). Plan, status and roadmap:
[`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

> **Current status: Phase 4 done** (full multi-agent research with a rule-based outlook, risk, zones, contrarian
> review and the complete report) on top of walk-forward forecasts and real market-data providers (Massive,
> Marketstack, Pyth Pro, Alpha Vantage) configured in **Settings**. Without API keys the deterministic **mock**
> provider serves **synthetic demo data**, the UI says so, and the outlook label is withheld. No trading.
> Research software, not investment advice.

## What works

- Instrument registry (18 seeded instruments across equities, ETFs, indices, crypto, forex, commodities) and search
- Provider adapter interface (`app/providers/base.py`) with a mock provider routed per asset class (`config/providers.yaml`)
- OHLCV ingestion with normalization (UTC, de-duplication, ordering, OHLC sanity checks) into `market_bars`
- History API with daily / weekly / monthly bars, quotes with explicit freshness labels and market status
- Technical indicators computed in code: SMA, EMA, RSI, MACD, Bollinger, ATR, ADX, OBV, volatility, momentum, trend regime
- React UI: overview dashboard, markets table, instrument detail with candlestick/volume chart, overlays and indicators
- JSON structured logs with `x-request-id`, health endpoint, Alembic migrations, Docker Compose

Phase 2:
- **LLM gateway**: OpenAI-compatible (vLLM, OpenRouter, LM Studio…), Ollama and a mock backend. Providers, models and
  per-agent routing are configured at runtime in **Settings**; API keys are encrypted at rest and never returned.
  Every LLM response is validated against a typed schema, with retry and optional fallback provider.
- **News**: allow-listed sources only (`config/news.yaml`): demo feed, official RSS/Atom feeds and offline
  `.7z` bundles of parquet files. De-duplicated by canonical URL, linked to instruments by symbol/alias.
- **Agents**: technical explanation (values come from code; invented numbers are rejected) and news analysis
  (every claim must quote its source verbatim; unsupported claims are removed and reported).
- **Research workflow (LangGraph)**: technical and news branches run in parallel, with checkpointing (runs resume
  after a restart), live progress, failed agents shown as failed, partial reports, validation checks and evidence.

Phase 3:
- **Forecasts** for 1d, 5d, 10d, 30d, 90d and 6m: median return, 80% range, P(return > 0) and volatility per model
  (random-walk baseline, historical drift, ridge on technical features), each with its out-of-sample status.
  A model is primary only if it is *validated* against the baseline; otherwise the baseline is shown and the reason given.
- **Forecast Performance** page: pooled walk-forward metrics (Brier, log loss, 80% coverage, direction hit rate, MAE),
  calibration curve and live outcomes of stored forecasts. Research reports include the forecasts and check them.

Phase 4:
- **Research graph** (16 steps): technical, historical analogues, forecasts, fundamentals, correlation and news run in
  parallel; macro/geopolitical and sector analysis follow news gathering; then risk assessment, contrarian review,
  validation (critical vs warning checks, look-ahead checks), synthesis and the report. *Quick* mode runs price,
  technicals, forecasts, news and risk only; steps that do not apply (fundamentals for crypto) are marked skipped.
- **Outlook per horizon** decided by fixed, published rules (`app/quantitative/outlook.py`): trend, validated forecast,
  analogues, material news and downside risk. Conflicting evidence moves the label toward neutral; it is withheld as
  *Insufficient evidence* when data is synthetic or stale, validation fails or too little can be scored. LLMs explain
  but never set the label. Probability, interval, evidence quality, calibration and completeness are shown separately.
- **Fundamentals** from SEC EDGAR XBRL filings (latest 10-K; P/E, price/sales and market cap computed from the latest
  close) and **US macro series** from Alpha Vantage (cached in `reference_snapshots`, 7 / 3 days), risk metrics
  (volatility, drawdown, VaR/ES, liquidity), benchmark correlation/beta, analytical zones with methodology,
  invalidation and uncertainty. Every LLM factor must cite a data series or quote an article; contrarian challenges
  must cite existing findings.
- **Reports** page listing finished runs with their outlook, validation and data freshness.

Phase 5:
- **Accounts and roles**: local accounts (argon2id), server-side sessions in an httpOnly cookie, login throttling.
  Roles: *readonly* (view) < *standard* (+ watchlists, alerts) < *analyst* (+ run research and forecasts) < *admin*
  (+ Settings). The first admin comes from `INITIAL_ADMIN_EMAIL` / `INITIAL_ADMIN_PASSWORD`; admins add users in
  **Settings → Users** (users choose their own password at first sign-in).
- **Watchlists** with latest price, freshness and research outlook per instrument; add from the instrument page.
- **Alerts** (in-app): price closes above/below, stale data, research outlook change, high-materiality news. Each
  notification shows its trigger condition, time and a link; price/stale alerts fire once and re-arm when cleared.
  The creator of a research run is notified when it finishes.
- **Scheduler** inside the backend (**Settings → Schedules**): market-data sync, news sync, alert checks, forecast
  outcome scoring, cleanup, and optional daily quick research for watched instruments. Every run is recorded.
- **Usage & cost**: LLM tokens per model with cost from admin-entered prices, research runs per user, provider calls.
- **Research history** on the instrument page, marking horizons whose outlook changed since the previous report.

Phase 6 (production hardening):
- **Live agent workflow chart** on each research run: steps as a left-to-right flowchart (parallel agents stacked),
  showing which step is running, done, waiting, failed or skipped, with timings and the model used.
- **Research worker** (`python -m app.worker`, `RESEARCH_EXECUTOR=worker`): research and scheduled jobs run outside
  the API; runs are claimed atomically and resume from checkpoints after a restart. Compose runs it as `worker`.
- **Exchange holiday calendars** (NYSE calendar for US listings and futures) for market status, data top-ups and
  forecast target dates.
- **Monitoring**: Prometheus `/metrics` (HTTP traffic, research runs and queue, worker liveness, job results),
  enabled with `METRICS_TOKEN`; worker status in Settings → System & audit.
- **Security**: security headers (API and nginx CSP), cross-site write requests refused, dependency audit clean
  (FastAPI/Starlette and Vitest upgraded).
- **Backup/restore** scripts (`infra/scripts/backup.sh`, `restore.sh`; SQLite: `app.scripts.backup_sqlite`) and an
  operations **runbook** (`docs/RUNBOOK.md`): deployment, upgrades, monitoring, provider failures, recovery.

## Repository layout

```
apps/backend/    FastAPI + SQLAlchemy + Alembic (Python ≥3.10)
apps/frontend/   React + TypeScript + Vite + Tailwind + Lightweight Charts
config/          providers.yaml, instruments.seed.yaml
infra/docker/    Dockerfiles, nginx config
docs/            implementation plan and roadmap
```

## 1. Run Postgres + Redis on the server

```bash
# on the server, in a checkout of this repo
cp .env.example .env          # set POSTGRES_PASSWORD and REDIS_PASSWORD
docker compose up -d          # starts postgres (TimescaleDB) and redis only
docker compose ps             # both should become "healthy"
```

By default the ports bind to `127.0.0.1` on the server. Reach them from your PC with an SSH tunnel:

```bash
ssh -N -L 5432:localhost:5432 -L 6379:localhost:6379 user@your-server
```

(Alternatively set `POSTGRES_BIND=0.0.0.0` / `REDIS_BIND=0.0.0.0` and restrict access with a firewall.)

## 2. Local development (this PC)

Create `.env` in the repo root with `DATABASE_URL` / `REDIS_URL` pointing at the tunnel (see `.env.example`).
No server handy? Use `DATABASE_URL=sqlite:///./marketlens.db` and leave `REDIS_URL` empty.

```bash
# backend
cd apps/backend
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"     # Linux/macOS: .venv/bin/python
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m app.scripts.seed            # idempotent; backfills demo history
# first start only: creates the first admin account when no user exists
INITIAL_ADMIN_EMAIL=you@example.com INITIAL_ADMIN_PASSWORD='at-least-10-chars' \
  .venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
# API docs: http://localhost:8000/docs

# frontend (Node 20+)
cd apps/frontend
npm install
npm run dev                                          # http://localhost:5173 (proxies /api to :8000)
```

## 3. Deploy the full stack on the server

```bash
docker compose --profile app up -d --build
# UI: http://server:8080   API health: http://server:8080/api/v1/health
```

The backend container runs migrations and the (idempotent) seed on start.

## Configure market data (Settings page)

1. Set `MARKETLENS_SECRET_KEY`, sign in as an admin, open **Settings -> Market data providers**.
2. For each provider press **Configure**, paste the API key (stored encrypted, never shown again), **Enable**, then **Test**.
   Alternatively set `MASSIVE_API_KEY`, `MARKETSTACK_API_KEY`, `PYTH_PRO_API_KEY`, `ALPHAVANTAGE_API_KEY` in the environment.
3. **Market data routing** picks a primary and a fallback provider per asset class. Defaults:

| Asset class | Primary | Fallback | Notes |
|---|---|---|---|
| Stocks, ETFs | Massive (free: US stocks, EOD, 2 years, 5 calls/min) | Marketstack (free: 100 calls/month) | |
| Crypto, forex | Pyth Pro (daily bars from `/history`) | Alpha Vantage (free: 25 calls/day) | |
| Commodities | Pyth Pro for gold (`Metal.XAU/USD`) | Alpha Vantage for WTI (`WTI` series) | WTI is one daily price (open = high = low = close) |
| Indices | demo data | | no free source of official SPX/NDX/DJI levels |

How it behaves:
- Each provider's request budget (per minute/day/month, editable) is enforced from a call log that survives restarts.
  A fallback is used only when a provider **errors**, never because a budget is exhausted, so Marketstack's monthly
  quota is not burned by Massive's per-minute limit.
- Data is end-of-day: the quote is the last completed session. Providers are called only when a newer session should
  exist (at most hourly per instrument from page views, plus a background top-up every `MARKET_SYNC_INTERVAL_MINUTES`).
  **Sync now** triggers the background top-up immediately.
- When an instrument switches between demo and real data, its stored bars, quotes and model evaluations are replaced;
  synthetic and real prices are never mixed. Each bar records the provider that supplied it.
- API keys are sent in headers where the vendor allows it (Massive, Pyth); Marketstack and Alpha Vantage only accept
  query parameters, so HTTP client request logging is disabled to keep keys out of logs.
- With 2 years of Massive history (~500 sessions), forecast backtests report `insufficient_data` and use the random-walk
  baseline until more history accumulates; thresholds are intentionally not relaxed.

## Configure your LLM (Settings page)

1. Set `MARKETLENS_SECRET_KEY` in `.env` and restart the backend.
2. Sign in as an admin, open **Settings → LLM & agents**, click **Add provider**:
   - vLLM / LM Studio / OpenRouter → type *OpenAI-compatible*, base URL like `http://your-server:8000/v1`
   - Ollama → type *Ollama*, base URL like `http://your-server:11434`
   - From inside Docker, an LLM on the same host is reachable at `http://host.docker.internal:<port>`.
3. Press **Test**: the models the server reports are registered automatically.
4. Under **Agents**, pick the provider and model for every agent (technical, news, fundamental, macro, sector,
   contrarian, synthesis). Settings warns about agents routed to a missing or disabled provider.
5. For a self-hosted reasoning model (e.g. Qwen3 on vLLM), edit the provider: set **Thinking** to *Off* for much
   faster answers (sent as `chat_template_kwargs.enable_thinking`; Ollama: `think`), limit **Max simultaneous
   requests** to 1–2 on a single GPU, and raise the **Timeout** if needed. Timed-out requests are not retried.

Until then the **mock LLM** is used and every report says so.

## News bundles

Drop files named `news_bundle_YYYY_MM_DD_HH_MM.7z` (1–3 parquet files each, columns as in the RSS collector:
`id, title, url, summary, content, published, collected_at, publisher_name, language, keywords, …`) into the bundle
folder (`NEWS_BUNDLE_HOST_DIR` for Docker, `NEWS_BUNDLE_DIR` for local dev). They are imported on the next research run
or via **Settings → News sources → Sync now**; each bundle is processed once. Timestamps without a timezone are read as
UTC (`config/news.yaml`). Only a 1,500-character excerpt of each article is stored. Disable the `mock-news` demo source
in `config/news.yaml` for production.

## Operations

See [docs/RUNBOOK.md](docs/RUNBOOK.md): deployment, upgrades, monitoring and alerts, backup/restore, provider
failures, worker and scheduler, security operations and an incident checklist.

## Tests

```bash
cd apps/backend && .venv/Scripts/python -m pytest      # unit + API tests on a temporary SQLite DB, no network
cd apps/frontend && npm test && npm run typecheck && npm run build
```

## API (v1)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/health` | DB + cache status (the only endpoint without sign-in) |
| GET | `/metrics` | Prometheus metrics; `Authorization: Bearer $METRICS_TOKEN` (disabled while unset) |
| POST | `/api/v1/auth/login`, `/logout`, `/refresh`, `/password`; GET `/auth/me` | session cookie `ml_session` |
| * | `/api/v1/watchlists[/{id}[/items[/{instrument_id}]]]` | own watchlists (standard+) |
| * | `/api/v1/alerts[/{id}]`; GET `/notifications`, POST `/notifications/{id}/read`, `/notifications/read-all` | own alerts and notifications |
| GET | `/api/v1/instruments/search?q=&asset_class=&limit=` | exact symbol matches ranked first |
| GET | `/api/v1/instruments/{id}` | |
| GET | `/api/v1/instruments/{id}/quote` | price, previous close, change, freshness, market status |
| GET | `/api/v1/instruments/{id}/history?timeframe=1d\|1w\|1mo&start=&end=` | `start`/`end` must be timezone-aware ISO 8601 |
| GET | `/api/v1/instruments/{id}/technicals?timeframe=` | latest values, series for overlays, trend regime + methodology |
| GET | `/api/v1/market/snapshot?asset_class=` | quotes + 30-session sparklines |
| GET | `/api/v1/system/data-status` | provider list, latest bar, bar count, demo mode |
| GET | `/api/v1/instruments/{id}/news` | linked articles with source, timestamps, trust tier |
| POST | `/api/v1/research` | `{instrument_id, mode, horizons}`; optional `Idempotency-Key` header; returns 202 |
| GET | `/api/v1/research`, `/research/{id}`, `/progress`, `/report`, `/agents`, `/evidence` | run status, live steps, report, evidence |
| POST | `/api/v1/research/{id}/retry` | new run for a failed/partial run |
| GET/POST | `/api/v1/instruments/{id}/forecasts` | latest forecasts per horizon/model; POST `{horizons}` generates |
| GET | `/api/v1/forecasts/{id}`, `/api/v1/forecasts/performance?horizon=&asset_class=` | forecast detail with evaluation; pooled backtest + live outcome metrics |
| * | `/api/v1/admin/providers`, `/models`, `/agents`, `/news/*`, `/system/health`, `/audit-logs` | admin session, or `Authorization: Bearer $ADMIN_API_TOKEN` for scripts |
| * | `/api/v1/admin/users`, `/schedules[/{job}[/run]]`, `/schedules/runs`, `/usage?days=`, PATCH `/models/{id}` | users, jobs, usage and model prices |
| * | `/api/v1/admin/data-providers[/{id}[/test]]`, `/data-routing`, `/market-data/sync` | market-data keys, budgets, routing, sync |
| POST | `/api/v1/admin/forecasts/backtest`, `/admin/forecasts/evaluate-outcomes` | re-run walk-forward evaluation; score due forecasts |

## Known limitations

- Real providers are end-of-day only. The adapters follow the vendors' docs and are tested against simulated
  responses, not yet against live accounts.
- Daily bars only (weekly/monthly are resampled); no intraday data or VWAP.
- Exchange calendars cover US venues (NYSE holidays); early closes are not modelled; other exchanges use weekends only.
- Notifications are in-app only (no email/webhook). Set `COOKIE_SECURE=true` when serving over HTTPS.
- Local development runs research inside the API (`RESEARCH_EXECUTOR=inline`); the Compose stack uses the worker.
- Docker Compose files have not been run on this development PC (no Docker); verify on the server.
